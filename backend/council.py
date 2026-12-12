"""3-stage LLM Council orchestration."""

import asyncio
from typing import List, Dict, Any, Tuple, Optional
from .providers import get_provider, collect, safe_error_message
from .config import COUNCIL_MEMBERS, CHAIRMAN, TITLE_MODEL, model_timeout

CHAIRMAN_MEMBER_ID = "chairman"


async def query_member(
    member: Dict[str, Any],
    messages: List[Dict[str, str]],
    timeout: Optional[float] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Query one member (or the chairman / title model) through the provider registry.

    Args:
        member: Dict with 'provider' and 'model' (OpenRouter id)
        messages: List of message dicts with 'role' and 'content'
        timeout: Per-call timeout in seconds (defaults to the model's timeout)

    Returns:
        Tuple of (content or None, short safe error message or None)
    """
    provider, model, error = get_provider(member)
    if error is None:
        if timeout is None:
            timeout = model_timeout(member["model"])
        # Usage is collected but not stored yet (usage records come in stage 4)
        content, _usage, error = await collect(provider, model, messages, timeout=timeout)
        if error is None:
            return content, None

    print(f"Error querying {member.get('label') or member['model']}: {error}")
    return None, error


async def query_members_parallel(
    members: List[Dict[str, Any]],
    messages: List[Dict[str, str]]
) -> List[Tuple[Optional[str], Optional[str]]]:
    """
    Query multiple members in parallel.

    Every entry is an independent call, so the same model may appear more
    than once. A failure in one call never affects the others.

    Returns:
        List aligned with `members` of (content or None, error or None)
    """
    results = await asyncio.gather(
        *[query_member(member, messages) for member in members],
        return_exceptions=True
    )

    # Keep results by position; turn unexpected exceptions into safe errors
    return [
        (None, safe_error_message(r)) if isinstance(r, BaseException) else r
        for r in results
    ]


def _members_by_id(members: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Index members by their id."""
    return {member["id"]: member for member in members}


def _is_success(entry: Dict[str, Any]) -> bool:
    """True if a stage entry holds an answer and no error."""
    return entry.get("error") is None and entry.get("content") is not None


async def stage1_collect_responses(
    user_query: str,
    members: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    """
    Stage 1: Collect individual responses from all council members.

    Args:
        user_query: The user's question
        members: Council members (defaults to COUNCIL_MEMBERS)

    Returns:
        List aligned with `members` of dicts with 'member_id', 'content'
        and 'error' keys (failures included, content None)
    """
    if members is None:
        members = COUNCIL_MEMBERS

    messages = [{"role": "user", "content": user_query}]

    # Query all members in parallel (one independent call per member)
    responses = await query_members_parallel(members, messages)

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


async def stage2_collect_rankings(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    members: Optional[List[Dict[str, Any]]] = None
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Stage 2: Each member that answered in Stage 1 ranks the anonymized responses.

    Args:
        user_query: The original user query
        stage1_results: Results from Stage 1 (in council order)
        members: Council members (defaults to COUNCIL_MEMBERS)

    Returns:
        Tuple of (rankings list, label_to_member mapping like {"A": "m2"})
    """
    if members is None:
        members = COUNCIL_MEMBERS
    by_id = _members_by_id(members)

    # Only successful Stage 1 answers get labels, in council order
    successful = [r for r in stage1_results if _is_success(r)]
    if not successful:
        return [], {}

    labels = [chr(65 + i) for i in range(len(successful))]  # A, B, C, ...

    # Create mapping from label to member id
    label_to_member = {
        label: result['member_id']
        for label, result in zip(labels, successful)
    }

    # Build the ranking prompt
    responses_text = "\n\n".join([
        f"Response {label}:\n{result['content']}"
        for label, result in zip(labels, successful)
    ])

    ranking_prompt = f"""You are evaluating different responses to the following question:

Question: {user_query}

Here are the responses from different models (anonymized):

{responses_text}

Your task:
1. First, evaluate each response individually. For each response, explain what it does well and what it does poorly.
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
    responses = await query_members_parallel(rankers, messages)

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

    return stage2_results, label_to_member


async def stage3_synthesize_final(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    stage2_results: List[Dict[str, Any]],
    members: Optional[List[Dict[str, Any]]] = None,
    chairman: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Stage 3: Chairman synthesizes final response.

    Args:
        user_query: The original user query
        stage1_results: Individual member responses from Stage 1
        stage2_results: Rankings from Stage 2
        members: Council members (defaults to COUNCIL_MEMBERS)
        chairman: Chairman config (defaults to CHAIRMAN)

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
    stage1_text = "\n\n".join([
        f"Model: {label_of(result['member_id'])}\nResponse: {result['content']}"
        for result in stage1_results if _is_success(result)
    ])

    stage2_text = "\n\n".join([
        f"Model: {label_of(result['member_id'])}\nRanking: {result['content']}"
        for result in stage2_results if _is_success(result)
    ])

    chairman_prompt = f"""You are the Chairman of an LLM Council. Multiple AI models have provided responses to a user's question, and then ranked each other's responses.

Original Question: {user_query}

STAGE 1 - Individual Responses:
{stage1_text}

STAGE 2 - Peer Rankings:
{stage2_text}

Your task as Chairman is to synthesize all of this information into a single, comprehensive, accurate answer to the user's original question. Consider:
- The individual responses and their insights
- The peer rankings and what they reveal about response quality
- Any patterns of agreement or disagreement

Provide a clear, well-reasoned final answer that represents the council's collective wisdom:"""

    messages = [{"role": "user", "content": chairman_prompt}]

    # Query the chairman model
    content, error = await query_member(chairman, messages)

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


async def generate_conversation_title(user_query: str) -> str:
    """
    Generate a short title for a conversation based on the first user message.

    Args:
        user_query: The first user message

    Returns:
        A short title (3-5 words)
    """
    title_prompt = f"""Generate a very short title (3-5 words maximum) that summarizes the following question.
The title should be concise and descriptive. Do not use quotes or punctuation in the title.

Question: {user_query}

Title:"""

    messages = [{"role": "user", "content": title_prompt}]

    # Use a fast and cheap model for title generation
    content, _error = await query_member(TITLE_MODEL, messages, timeout=30.0)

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
