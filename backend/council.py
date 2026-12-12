"""3-stage LLM Council orchestration."""

import asyncio
import random
from typing import List, Dict, Any, Tuple, Optional, Callable
from . import pricing
from .providers import call_target, get_provider, collect, safe_error_message
from .config import COUNCIL_MEMBERS, CHAIRMAN, TITLE_MODEL, model_timeout

CHAIRMAN_MEMBER_ID = "chairman"

# member_id and stage of the title call in usage records
TITLE_MEMBER_ID = "title"
TITLE_STAGE = "title"

# Stage 2 needs at least this many successful Stage 1 answers (spec)
MIN_ANSWERS_FOR_REVIEW = 2

# Stage 1 system instructions by answer length (settings "answer_length");
# "off" sends none. Plain full sentences, never a forced language.
STAGE1_NORMAL_INSTRUCTION = (
    "Answer directly and completely. Match the length to the question: no preamble, "
    "no restating the question, no closing summary or offers. Use full sentences. "
    "Answer in the language of the question."
)
STAGE1_TIGHT_INSTRUCTION = (
    STAGE1_NORMAL_INSTRUCTION + " Keep it brief - prefer under about 200 words unless "
    "the question clearly needs more; omit secondary details."
)
STAGE1_SYSTEM_PROMPTS = {
    "off": None,
    "normal": STAGE1_NORMAL_INSTRUCTION,
    "tight": STAGE1_TIGHT_INSTRUCTION,
}
DEFAULT_ANSWER_LENGTH = "normal"


def stage1_system_prompt(answer_length: Optional[str]) -> Optional[str]:
    """System instruction for Stage 1 calls; unknown values use the default."""
    if answer_length not in STAGE1_SYSTEM_PROMPTS:
        answer_length = DEFAULT_ANSWER_LENGTH
    return STAGE1_SYSTEM_PROMPTS[answer_length]


def stage1_member_system(member: Dict[str, Any], answer_length: Optional[str]) -> Optional[str]:
    """
    System instruction of one member's Stage 1 call: the persona's prompt
    (from the council snapshot), then the answer-length instruction; either
    alone when the other is absent; None when neither.
    """
    persona = member.get("persona")
    persona_prompt = persona.get("system_prompt") if isinstance(persona, dict) else None
    length_prompt = stage1_system_prompt(answer_length)
    parts = [part for part in (persona_prompt, length_prompt) if part]
    return "\n\n".join(parts) if parts else None


# Added to the chairman prompt when a council member has a persona
CHAIRMAN_PERSONA_NOTE = (
    "Some council members answered from an assigned perspective (shown after the model name)."
)


# Receives stream events (dicts with a "type" key); must not block
Emit = Callable[[Dict[str, Any]], None]

# Receives the usage record of a call (see pricing.usage_record); must not block
OnUsage = Callable[[Dict[str, Any]], None]


def unknown_usage_record(
    member: Dict[str, Any], stage: Any, key_mode: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Usage record with nothing known, for a call whose usage never arrived."""
    try:
        provider, model = call_target(member, key_mode)
        return pricing.usage_record(
            member.get("id", CHAIRMAN_MEMBER_ID), stage, provider, model, member["model"], None
        )
    except Exception as e:
        print(f"Error building usage record: {type(e).__name__}")
        return None


async def query_member(
    member: Dict[str, Any],
    messages: List[Dict[str, str]],
    timeout: Optional[float] = None,
    *,
    stage: Optional[Any] = None,
    emit: Optional[Emit] = None,
    on_usage: Optional[OnUsage] = None,
    key_mode: Optional[str] = None,
    system: Optional[str] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Query one member (or the chairman / title model) through the provider registry.

    Args:
        member: Dict with 'provider' and 'model' (OpenRouter id); 'id' for
            council members (the chairman has none and uses "chairman")
        messages: List of message dicts with 'role' and 'content'
        timeout: Per-call timeout in seconds (defaults to the model's timeout)
        stage: Stage put on emitted events and the usage record (1-3 or "title")
        emit: If set, receives member_delta for every text fragment and then
            member_complete or member_error, both with the usage record
            (member_error has usage None when no call was made)
        on_usage: If set, receives the usage record of every call made,
            including a call cancelled half-way (usage unknown)
        key_mode: Key mode of the run (None = current setting)
        system: System instruction for the call (None = none)

    Returns:
        Tuple of (content or None, short safe error message or None)
    """
    member_id = member.get("id", CHAIRMAN_MEMBER_ID)

    on_delta = None
    if emit is not None:
        def on_delta(text: str) -> None:
            emit({"type": "member_delta", "stage": stage, "member_id": member_id, "text": text})

    record = None
    provider, model, error = get_provider(member, key_mode)
    if error is None:
        if timeout is None:
            timeout = model_timeout(member["model"])
        provider_name = call_target(member, key_mode)[0]
        try:
            content, usage, error = await collect(
                provider, model, messages, system, timeout=timeout, on_delta=on_delta
            )
        except asyncio.CancelledError:
            # The call was made; its usage is unknown
            if on_usage is not None:
                on_usage(pricing.usage_record(member_id, stage, provider_name, model, member["model"], None))
            raise
        # Usage seen before an error still counts
        record = pricing.usage_record(member_id, stage, provider_name, model, member["model"], usage)
        if on_usage is not None:
            on_usage(record)
        if error is None:
            if emit is not None:
                emit({
                    "type": "member_complete",
                    "stage": stage,
                    "member_id": member_id,
                    "usage": record,
                })
            return content, None

    print(f"Error querying {member.get('label') or member['model']}: {error}")
    if emit is not None:
        emit({
            "type": "member_error",
            "stage": stage,
            "member_id": member_id,
            "message": error,
            "usage": record,
        })
    return None, error


async def query_members_parallel(
    members: List[Dict[str, Any]],
    messages: List[Dict[str, str]],
    *,
    stage: Optional[int] = None,
    emit: Optional[Emit] = None,
    key_mode: Optional[str] = None,
    system: Optional[str] = None,
    systems: Optional[List[Optional[str]]] = None
) -> List[Tuple[Optional[str], Optional[str]]]:
    """
    Query multiple members in parallel.

    Every entry is an independent call, so the same model may appear more
    than once. A failure in one call never affects the others. If this
    coroutine is cancelled, every call is cancelled and awaited (so its
    connection is closed) before the cancellation propagates.

    Args:
        system: System instruction for every call (None = none)
        systems: Per-member system instructions aligned with `members`;
            overrides `system` when given

    Returns:
        List aligned with `members` of (content or None, error or None)
    """
    if systems is None:
        systems = [system] * len(members)
    tasks = [
        asyncio.create_task(query_member(
            member, messages, stage=stage, emit=emit, key_mode=key_mode, system=member_system
        ))
        for member, member_system in zip(members, systems)
    ]
    if not tasks:
        return []

    try:
        await asyncio.wait(tasks)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks)
        for task in tasks:
            # Retrieve exceptions so none is reported as "never retrieved"
            if not task.cancelled():
                task.exception()
        raise

    # Keep results by position; turn unexpected exceptions into safe errors
    results = []
    for member, task in zip(members, tasks):
        if task.cancelled():
            error = "Cancelled"
        elif task.exception() is not None:
            error = safe_error_message(task.exception())
        else:
            results.append(task.result())
            continue
        if emit is not None:
            emit({
                "type": "member_error",
                "stage": stage,
                "member_id": member.get("id", CHAIRMAN_MEMBER_ID),
                "message": error,
                "usage": unknown_usage_record(member, stage, key_mode),
            })
        results.append((None, error))
    return results


def _members_by_id(members: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Index members by their id."""
    return {member["id"]: member for member in members}


def _is_success(entry: Dict[str, Any]) -> bool:
    """True if a stage entry holds an answer and no error."""
    return entry.get("error") is None and entry.get("content") is not None


def count_successful(stage1_results: List[Dict[str, Any]]) -> int:
    """Number of Stage 1 entries that hold an answer."""
    return sum(1 for r in stage1_results if _is_success(r))


def build_history(conversation_messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Earlier exchanges of a conversation as chat messages for the next question.

    Only user questions and final Stage 3 answers are passed (no Stages 1-2).
    An exchange counts if its assistant message has status "complete" (or no
    status: older messages) and a final answer. Cancelled or failed answers
    and unanswered questions are left out.

    Returns:
        Alternating {"role": "user"} / {"role": "assistant"} messages
    """
    history: List[Dict[str, str]] = []
    for question, answer in zip(conversation_messages, conversation_messages[1:]):
        if question.get("role") != "user" or answer.get("role") != "assistant":
            continue
        if answer.get("status", "complete") != "complete":
            continue
        stage3 = answer.get("stage3")
        if not isinstance(stage3, dict):
            continue
        # Messages saved before stage 1 used "response" instead of "content"
        content = stage3.get("content") if "content" in stage3 else stage3.get("response")
        if not isinstance(content, str) or not isinstance(question.get("content"), str):
            continue
        history.append({"role": "user", "content": question["content"]})
        history.append({"role": "assistant", "content": content})
    return history


async def stage1_collect_responses(
    user_query: str,
    members: Optional[List[Dict[str, Any]]] = None,
    *,
    history: Optional[List[Dict[str, str]]] = None,
    emit: Optional[Emit] = None,
    key_mode: Optional[str] = None,
    answer_length: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Stage 1: Collect individual responses from all council members.

    Args:
        user_query: The user's question
        members: Council members (defaults to COUNCIL_MEMBERS)
        history: Earlier exchanges of the conversation (see build_history)
        emit: Receives member_* events with stage 1
        key_mode: Key mode of the run (None = current setting)
        answer_length: "off", "normal" or "tight" (None = default); selects
            the length instruction, which follows each member's persona
            prompt (see stage1_member_system)

    Returns:
        List aligned with `members` of dicts with 'member_id', 'content'
        and 'error' keys (failures included, content None)
    """
    if members is None:
        members = COUNCIL_MEMBERS

    messages = list(history or []) + [{"role": "user", "content": user_query}]

    # Query all members in parallel (one independent call per member, each
    # with its own persona)
    responses = await query_members_parallel(
        members, messages, stage=1, emit=emit, key_mode=key_mode,
        systems=[stage1_member_system(member, answer_length) for member in members]
    )

    # Format results
    stage1_results = []
    for member, (content, error) in zip(members, responses):
        if content is not None:
            stage1_results.append({
                "member_id": member["id"],
                "content": content or '',
                "error": None
            })
        else:
            stage1_results.append({
                "member_id": member["id"],
                "content": None,
                "error": error or "Request failed"
            })

    return stage1_results


def build_stage2_plan(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    members: Optional[List[Dict[str, Any]]] = None,
    rng: Optional[random.Random] = None
) -> Tuple[List[Dict[str, Any]], Dict[str, str], List[Dict[str, str]]]:
    """
    Prepare Stage 2 without calling any model.

    Successful Stage 1 answers are shuffled, then labelled A, B, C, ... so a
    label says nothing about council order.

    Args:
        user_query: The original user query
        stage1_results: Results from Stage 1 (in council order)
        members: Council members (defaults to COUNCIL_MEMBERS)
        rng: Random generator for the shuffle (seeded in tests)

    Returns:
        Tuple of (rankers in council order, label_to_member like {"A": "m2"},
        messages for the ranking call)
    """
    if members is None:
        members = COUNCIL_MEMBERS
    if rng is None:
        rng = random.Random()
    by_id = _members_by_id(members)

    # Only successful Stage 1 answers get labels
    successful = [r for r in stage1_results if _is_success(r)]
    if not successful:
        return [], {}, []

    shuffled = list(successful)
    rng.shuffle(shuffled)

    labels = [chr(65 + i) for i in range(len(shuffled))]  # A, B, C, ...

    # Create mapping from label to member id
    label_to_member = {
        label: result['member_id']
        for label, result in zip(labels, shuffled)
    }

    # Build the ranking prompt
    responses_text = "\n\n".join([
        f"Response {label}:\n{result['content']}"
        for label, result in zip(labels, shuffled)
    ])

    ranking_prompt = f"""You are evaluating different responses to the following question:

Question: {user_query}

Here are the responses from different models (anonymized):

{responses_text}

Your task:
1. First, evaluate each response individually in 1-3 sentences: its main strength, its main flaw, and any factual error. Judge correctness and usefulness; do not reward length or style.
2. Then, at the very end of your response, provide a final ranking.

IMPORTANT: Your final ranking MUST be formatted EXACTLY as follows:
- Start with the line "FINAL RANKING:" (all caps, with colon)
- Then list the responses from best to worst as a numbered list
- Each line should be: number, period, space, then ONLY the response label (e.g., "1. Response A")
- Do not add any other text or explanations in the ranking section

Example of the correct format for your ENTIRE response:

Response A provides good detail on X but misses Y...
Response B is accurate but lacks depth on Z...
Response C offers the most comprehensive answer...

FINAL RANKING:
1. Response C
2. Response A
3. Response B

Now provide your evaluation and ranking:"""

    messages = [{"role": "user", "content": ranking_prompt}]

    # Only members that answered Stage 1 rank, in council order
    rankers = [by_id[r['member_id']] for r in successful]
    return rankers, label_to_member, messages


async def stage2_run_rankings(
    rankers: List[Dict[str, Any]],
    messages: List[Dict[str, str]],
    *,
    emit: Optional[Emit] = None,
    key_mode: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Stage 2 calls: every ranker evaluates the anonymized answers (no history).

    Returns:
        List aligned with `rankers` of dicts with 'member_id', 'content',
        'parsed_ranking' and 'error'
    """
    responses = await query_members_parallel(rankers, messages, stage=2, emit=emit, key_mode=key_mode)

    # Format results
    stage2_results = []
    for member, (content, error) in zip(rankers, responses):
        if content is not None:
            full_text = content or ''
            stage2_results.append({
                "member_id": member["id"],
                "content": full_text,
                "parsed_ranking": parse_ranking_from_text(full_text),
                "error": None
            })
        else:
            stage2_results.append({
                "member_id": member["id"],
                "content": None,
                "parsed_ranking": [],
                "error": error or "Request failed"
            })

    return stage2_results


async def stage2_collect_rankings(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    members: Optional[List[Dict[str, Any]]] = None,
    *,
    rng: Optional[random.Random] = None,
    emit: Optional[Emit] = None,
    key_mode: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Stage 2: Each member that answered in Stage 1 ranks the anonymized responses.

    Skipped (empty results) when fewer than MIN_ANSWERS_FOR_REVIEW answers exist.

    Returns:
        Tuple of (rankings list, label_to_member mapping like {"A": "m2"})
    """
    if count_successful(stage1_results) < MIN_ANSWERS_FOR_REVIEW:
        return [], {}
    rankers, label_to_member, messages = build_stage2_plan(user_query, stage1_results, members, rng)
    stage2_results = await stage2_run_rankings(rankers, messages, emit=emit, key_mode=key_mode)
    return stage2_results, label_to_member


async def stage3_synthesize_final(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    stage2_results: List[Dict[str, Any]],
    members: Optional[List[Dict[str, Any]]] = None,
    chairman: Optional[Dict[str, Any]] = None,
    *,
    history: Optional[List[Dict[str, str]]] = None,
    emit: Optional[Emit] = None,
    key_mode: Optional[str] = None,
    label_to_member: Optional[Dict[str, str]] = None,
    aggregate_rankings: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """
    Stage 3: Chairman synthesizes final response.

    Args:
        user_query: The original user query
        stage1_results: Individual member responses from Stage 1
        stage2_results: Rankings from Stage 2
        members: Council members (defaults to COUNCIL_MEMBERS)
        chairman: Chairman config (defaults to CHAIRMAN)
        history: Earlier exchanges, sent before the chairman prompt
        emit: Receives member_* events with stage 3 and member_id "chairman"
        key_mode: Key mode of the run (None = current setting)
        label_to_member: Stage 2 mapping like {"A": "m2"}; when given, answers
            are shown as "Response A (label)" in letter order (chairman only;
            Stage 2 rankers never see it)
        aggregate_rankings: Result of calculate_aggregate_rankings (computed
            from stage2_results when omitted and a mapping is given)

    Returns:
        Dict with 'member_id' ("chairman"), 'content' and 'error' keys
    """
    if members is None:
        members = COUNCIL_MEMBERS
    if chairman is None:
        chairman = CHAIRMAN
    by_id = _members_by_id(members)

    def label_of(member_id: str) -> str:
        member = by_id.get(member_id)
        return member["label"] if member else member_id

    # Build comprehensive context for chairman (successful entries only)
    successful = [result for result in stage1_results if _is_success(result)]
    content_by_member = {result['member_id']: result['content'] for result in successful}
    label_to_member = label_to_member or {}
    # Lettered format only when the Stage 2 mapping covers exactly the answers
    lettered = bool(label_to_member) and sorted(label_to_member.values()) == sorted(content_by_member)

    if lettered:
        # Answers in letter order, so the chairman can read "Response A" in evaluations
        letters = sorted(label_to_member)
        stage1_text = "\n\n".join([
            f"Response {letter} ({label_of(label_to_member[letter])}):\n"
            f"{content_by_member[label_to_member[letter]]}"
            for letter in letters
        ])
    else:
        stage1_text = "\n\n".join([
            f"Model: {label_of(result['member_id'])}\nResponse: {result['content']}"
            for result in successful
        ])

    stage2_text = "\n\n".join([
        f"Model: {label_of(result['member_id'])}\nRanking: {result['content']}"
        for result in stage2_results if _is_success(result)
    ])

    if lettered:
        if aggregate_rankings is None:
            aggregate_rankings = calculate_aggregate_rankings(stage2_results, label_to_member)
        letter_of = {member_id: letter for letter, member_id in label_to_member.items()}
        aggregate_lines = [
            f"{position}. Response {letter_of[entry['member_id']]} ({label_of(entry['member_id'])})"
            f" - avg position {entry['avg_position']:g}, {entry['votes']} "
            f"{'vote' if entry['votes'] == 1 else 'votes'}"
            for position, entry in enumerate(aggregate_rankings, start=1)
            if entry['member_id'] in letter_of
        ]
        if aggregate_lines:
            stage2_text = (
                "Aggregate peer ranking (best first):\n" + "\n".join(aggregate_lines)
                + ("\n\n" + stage2_text if stage2_text else "")
            )

    # Labels carry persona names; the chairman itself has no persona
    persona_note = (
        "\n" + CHAIRMAN_PERSONA_NOTE if any(member.get("persona") for member in members) else ""
    )

    chairman_prompt = f"""You are the Chairman of an LLM Council. Multiple AI models have provided responses to a user's question, and then ranked each other's responses.{persona_note}

Original Question: {user_query}

STAGE 1 - Individual Responses:
{stage1_text}

STAGE 2 - Peer Rankings:
{stage2_text}

Your task as Chairman is to synthesize all of this information into a single, comprehensive, accurate answer to the user's original question. Consider:
- The individual responses and their insights
- The peer rankings and what they reveal about response quality
- Any patterns of agreement or disagreement

Write the final answer for the user directly; no preamble about the council process unless it matters. Answer in the language of the question.

Provide a clear, well-reasoned final answer that represents the council's collective wisdom:"""

    messages = list(history or []) + [{"role": "user", "content": chairman_prompt}]

    # Query the chairman model (its id in results and events is "chairman")
    chairman_member = {**chairman, "id": CHAIRMAN_MEMBER_ID}
    content, error = await query_member(chairman_member, messages, stage=3, emit=emit, key_mode=key_mode)

    if content is None:
        # Chairman failure goes into the error field, not the content
        return {
            "member_id": CHAIRMAN_MEMBER_ID,
            "content": None,
            "error": error or "Unable to generate final synthesis"
        }

    return {
        "member_id": CHAIRMAN_MEMBER_ID,
        "content": content or '',
        "error": None
    }


def parse_ranking_from_text(ranking_text: str) -> List[str]:
    """
    Parse the FINAL RANKING section from the model's response.

    Args:
        ranking_text: The full text response from the model

    Returns:
        List of bare response labels in ranked order (e.g. ["C", "A", "B"]),
        each label at most once
    """
    import re

    if not ranking_text:
        return []

    def letters(matches: List[str]) -> List[str]:
        # Keep the first occurrence of each label only
        result = []
        for m in matches:
            letter = re.search(r'Response ([A-Z])\b', m).group(1)
            if letter not in result:
                result.append(letter)
        return result

    # Look for "FINAL RANKING:" section
    if "FINAL RANKING:" in ranking_text:
        # Extract everything after "FINAL RANKING:"
        parts = ranking_text.split("FINAL RANKING:")
        if len(parts) >= 2:
            ranking_section = parts[1]
            # Try to extract numbered list format (e.g., "1. Response A")
            # This pattern looks for: number, period, optional space, "Response X"
            numbered_matches = re.findall(r'\d+\.\s*Response [A-Z]\b', ranking_section)
            if numbered_matches:
                return letters(numbered_matches)

            # Fallback: Extract all "Response X" patterns in order
            matches = re.findall(r'Response [A-Z]\b', ranking_section)
            return letters(matches)

    # Fallback: try to find any "Response X" patterns in order
    matches = re.findall(r'Response [A-Z]\b', ranking_text)
    return letters(matches)


def calculate_aggregate_rankings(
    stage2_results: List[Dict[str, Any]],
    label_to_member: Dict[str, str]
) -> List[Dict[str, Any]]:
    """
    Calculate aggregate rankings across all rankers.

    Args:
        stage2_results: Rankings from each member (with 'parsed_ranking')
        label_to_member: Mapping from anonymous labels to member ids

    Returns:
        List of dicts with member_id, avg_position and votes, sorted best to worst
    """
    from collections import defaultdict

    # Track positions for each member
    member_positions = defaultdict(list)

    for ranking in stage2_results:
        parsed_ranking = ranking.get('parsed_ranking') or []

        for position, label in enumerate(parsed_ranking, start=1):
            if label in label_to_member:
                member_positions[label_to_member[label]].append(position)

    # Calculate average position for each member
    aggregate = []
    for member_id, positions in member_positions.items():
        if positions:
            avg_position = sum(positions) / len(positions)
            aggregate.append({
                "member_id": member_id,
                "avg_position": round(avg_position, 2),
                "votes": len(positions)
            })

    # Sort by average position (lower is better)
    aggregate.sort(key=lambda x: x['avg_position'])

    return aggregate


async def generate_conversation_title(
    user_query: str,
    on_usage: Optional[OnUsage] = None,
    key_mode: Optional[str] = None
) -> str:
    """
    Generate a short title for a conversation based on the first user message.

    Args:
        user_query: The first user message
        on_usage: Receives the usage record of the title call (stage "title")
        key_mode: Key mode of the run (None = current setting)

    Returns:
        A short title (3-5 words)
    """
    title_prompt = f"""Generate a very short title (3-5 words maximum) that summarizes the following question.
The title should be concise and descriptive. Do not use quotes or punctuation in the title.

Question: {user_query}

Title:"""

    messages = [{"role": "user", "content": title_prompt}]

    # Use a fast and cheap model for title generation
    title_member = {**TITLE_MODEL, "id": TITLE_MEMBER_ID}
    content, _error = await query_member(
        title_member, messages, timeout=30.0, stage=TITLE_STAGE, on_usage=on_usage,
        key_mode=key_mode
    )

    if content is None:
        # Fallback to a generic title
        return "New Conversation"

    title = (content or 'New Conversation').strip()

    # Clean up the title - remove quotes, limit length
    title = title.strip('"\'')

    # Truncate if too long
    if len(title) > 50:
        title = title[:47] + "..."

    return title
