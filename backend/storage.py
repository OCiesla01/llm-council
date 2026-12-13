"""JSON-based storage for conversations."""

import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pathlib import Path
from .config import DATA_DIR

DEFAULT_TITLE = "New Conversation"

# Shown when a question has no saved answer and no run is active for it
CRASH_ERROR = "No answer was saved (the backend stopped before finishing)"

# Every read-modify-write holds this lock (writes come from worker threads)
_lock = threading.RLock()

# os.replace retries (Windows: antivirus/indexer may briefly hold the target)
REPLACE_ATTEMPTS = 3
REPLACE_RETRY_DELAY = 0.02


def utc_now_iso() -> str:
    """Current UTC time in the stored ISO format (no offset, as before)."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def local_now_iso() -> str:
    """Current local time as timezone-aware ISO (assistant message created_at)."""
    return datetime.now().astimezone().isoformat()


def _replace_with_retry(src: str, dst: str):
    """os.replace, retried on PermissionError (runs in a worker thread, so sleep is fine)."""
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(REPLACE_RETRY_DELAY)


def _write_json(path: str, data: Dict[str, Any]):
    """Write JSON atomically: temp file in the same directory, then os.replace."""
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, indent=2)
        _replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def ensure_data_dir():
    """Ensure the data directory exists."""
    Path(DATA_DIR).mkdir(parents=True, exist_ok=True)


# Ids are uuids; anything else (path separators, "..") never reaches the filesystem
_ID_PATTERN = re.compile(r'[A-Za-z0-9_-]+')


def is_valid_id(conversation_id: Any) -> bool:
    """True if the id is a plain file name (uuid characters only)."""
    return isinstance(conversation_id, str) and _ID_PATTERN.fullmatch(conversation_id) is not None


def get_conversation_path(conversation_id: str) -> str:
    """
    Get the file path for a conversation.

    Raises:
        ValueError: the id is not a plain file name (callers check is_valid_id first)
    """
    if not is_valid_id(conversation_id):
        raise ValueError("Invalid conversation id")
    return os.path.join(DATA_DIR, f"{conversation_id}.json")


def create_conversation(conversation_id: str) -> Dict[str, Any]:
    """
    Create a new conversation.

    Args:
        conversation_id: Unique identifier for the conversation

    Returns:
        New conversation dict

    Raises:
        ValueError: the id is not valid (ids are generated uuids)
    """
    if not is_valid_id(conversation_id):
        raise ValueError("Invalid conversation id")
    ensure_data_dir()

    conversation = {
        "id": conversation_id,
        "created_at": utc_now_iso(),
        "title": DEFAULT_TITLE,
        "messages": []
    }

    # Save to file
    with _lock:
        _write_json(get_conversation_path(conversation_id), conversation)

    return conversation


def get_conversation(conversation_id: str) -> Optional[Dict[str, Any]]:
    """
    Load a conversation from storage.

    Args:
        conversation_id: Unique identifier for the conversation

    Returns:
        Conversation dict or None if not found (or the id is not valid)
    """
    if not is_valid_id(conversation_id):
        return None
    path = get_conversation_path(conversation_id)

    with _lock:
        if not os.path.exists(path):
            return None

        with open(path, 'r') as f:
            return json.load(f)


def save_conversation(conversation: Dict[str, Any]) -> bool:
    """
    Save a conversation to storage.

    Args:
        conversation: Conversation dict to save

    Returns:
        False if the id is not valid (nothing is written)
    """
    if not is_valid_id(conversation.get('id')):
        return False
    ensure_data_dir()

    with _lock:
        _write_json(get_conversation_path(conversation['id']), conversation)
    return True


def delete_conversation(conversation_id: str) -> bool:
    """
    Delete a conversation file.

    Returns:
        False if it did not exist (or the id is not a plain file name)
    """
    if not is_valid_id(conversation_id):
        return False
    path = get_conversation_path(conversation_id)

    with _lock:
        if not os.path.exists(path):
            return False
        os.remove(path)
        return True


def list_conversations() -> List[Dict[str, Any]]:
    """
    List all conversations (metadata only).

    Returns:
        List of conversation metadata dicts
    """
    ensure_data_dir()

    conversations = []
    with _lock:
        for filename in os.listdir(DATA_DIR):
            # Skip temp files of an atomic write
            if filename.endswith('.json') and not filename.startswith('.tmp-'):
                path = os.path.join(DATA_DIR, filename)
                with open(path, 'r') as f:
                    data = json.load(f)
                    # Return metadata only
                    conversations.append({
                        "id": data["id"],
                        "created_at": data["created_at"],
                        "title": data.get("title", DEFAULT_TITLE),
                        "message_count": len(data["messages"])
                    })

    # Sort by creation time, newest first
    conversations.sort(key=lambda x: x["created_at"], reverse=True)

    return conversations


def new_message_id() -> str:
    """Id of a stored user message (its answer is saved right after it)."""
    return uuid.uuid4().hex


def add_user_message(conversation_id: str, content: str, message_id: Optional[str] = None) -> bool:
    """
    Add a user message to a conversation.

    The message gets an "id" so the run answering it can save its assistant
    message right after it, even if a newer question was saved in between
    (see add_assistant_message). Messages saved before this have no id.

    Args:
        conversation_id: Conversation identifier
        content: User message content
        message_id: Id for the message (generated if None)

    Returns:
        False if the conversation does not exist (e.g. just deleted)
    """
    with _lock:
        conversation = get_conversation(conversation_id)
        if conversation is None:
            return False

        conversation["messages"].append({
            "role": "user",
            "content": content,
            "id": message_id or new_message_id()
        })

        return save_conversation(conversation)


def build_assistant_message(
    *,
    status: str,
    error: Optional[str],
    council: Optional[Dict[str, Any]],
    stage1: List[Dict[str, Any]],
    stage2: List[Dict[str, Any]],
    stage2_skipped: bool,
    stage3: Optional[Dict[str, Any]],
    label_to_member: Dict[str, str],
    aggregate_rankings: List[Dict[str, Any]],
    usage: List[Dict[str, Any]],
    created_at: Optional[str]
) -> Dict[str, Any]:
    """
    Assistant message with all 3 stages, keys in the stored order.

    Args:
        status: "complete", "cancelled" or "error"
        error: Short error text or None
        council: Snapshot of the council used: {"members": [...], "chairman": {...}}
        stage1: Individual member responses (every member, council order)
        stage2: Member rankings ([] if skipped or not reached)
        stage2_skipped: True when fewer than 2 answers made Stage 2 pointless
        stage3: Final synthesized response
        label_to_member: Mapping from anonymous labels to member ids
        aggregate_rankings: Average positions per member
        usage: Usage records of every call made for this message
        created_at: Timezone-aware ISO time the message was saved
    """
    return {
        "role": "assistant",
        "status": status,
        "error": error,
        "council": council,
        "stage1": stage1,
        "stage2": stage2,
        "stage2_skipped": stage2_skipped,
        "stage3": stage3,
        "label_to_member": label_to_member,
        "aggregate_rankings": aggregate_rankings,
        "usage": usage,
        "created_at": created_at
    }


def _answer_slot(messages: List[Dict[str, Any]], question_id: Optional[str]) -> Optional[int]:
    """
    Index where the answer to a question goes; None if it is already answered.

    The slot is right after the user message with this id (before any newer
    question). Without an id, or when no message has it, the answer is
    appended (old callers and conversations).
    """
    if question_id is not None:
        for i, message in enumerate(messages):
            if message.get("role") == "user" and message.get("id") == question_id:
                slot = i + 1
                if slot < len(messages) and messages[slot].get("role") == "assistant":
                    return None
                return slot
    return len(messages)


def add_assistant_message(
    conversation_id: str,
    message: Dict[str, Any],
    question_id: Optional[str] = None
) -> bool:
    """
    Save an assistant message (see build_assistant_message) as the answer to a question.

    With question_id the message goes right after that user message, so a
    run that saves late (a newer question was stored while it was stopping)
    still lands next to its own question. A question that already has an
    answer gets no second one. Without question_id the message is appended.

    Args:
        conversation_id: Conversation identifier
        message: The assistant message
        question_id: Id of the user message it answers (add_user_message)

    Returns:
        False if the conversation does not exist (deleted while the run was
        still saving) or the question is already answered; nothing is written
    """
    with _lock:
        conversation = get_conversation(conversation_id)
        if conversation is None:
            return False

        messages = conversation["messages"]
        slot = _answer_slot(messages, question_id)
        if slot is None:
            return False
        messages.insert(slot, message)

        return save_conversation(conversation)


def crash_placeholder() -> Dict[str, Any]:
    """Assistant message shown for a question whose answer was never saved."""
    return build_assistant_message(
        status="error",
        error=CRASH_ERROR,
        council=None,
        stage1=[],
        stage2=[],
        stage2_skipped=False,
        stage3=None,
        label_to_member={},
        aggregate_rankings=[],
        usage=[],
        created_at=None
    )


def with_missing_answers(messages: List[Dict[str, Any]], run_active: bool) -> List[Dict[str, Any]]:
    """
    Messages for display, with a placeholder after every unanswered question.

    A user message not followed by an assistant message means the backend
    stopped before saving the answer. The last question is left alone while
    a run for the conversation is still active. The file is not changed.

    Args:
        messages: Stored messages of a conversation
        run_active: True if a council run for this conversation is running

    Returns:
        New list of messages
    """
    result = []
    for i, message in enumerate(messages):
        result.append(message)
        if message.get("role") != "user":
            continue
        is_last = i == len(messages) - 1
        answered = not is_last and messages[i + 1].get("role") == "assistant"
        if not answered and not (is_last and run_active):
            result.append(crash_placeholder())
    return result


def update_conversation_title(conversation_id: str, title: str) -> bool:
    """
    Update the title of a conversation.

    Args:
        conversation_id: Conversation identifier
        title: New title for the conversation

    Returns:
        False if the conversation does not exist; nothing is written
    """
    with _lock:
        conversation = get_conversation(conversation_id)
        if conversation is None:
            return False

        conversation["title"] = title
        return save_conversation(conversation)


def _month_of(timestamp: Any) -> Optional[str]:
    """Local "YYYY-MM" of an ISO timestamp; naive times are UTC (conversation created_at)."""
    try:
        moment = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m")


def usage_summary(month: Optional[str] = None) -> Dict[str, Any]:
    """
    Cost of all calls in one month (local time), summed over every conversation.

    A message counts in the month of its created_at; messages saved before
    stage 4 (no created_at) use the conversation's created_at.

    Args:
        month: "YYYY-MM" (defaults to the current local month)

    Returns:
        {month, cost_usd (known costs only), calls, unknown_calls, estimated}
    """
    if month is None:
        month = datetime.now().astimezone().strftime("%Y-%m")
    ensure_data_dir()

    cost = 0.0
    calls = 0
    unknown_calls = 0
    estimated = False
    with _lock:
        for filename in os.listdir(DATA_DIR):
            if not filename.endswith('.json') or filename.startswith('.tmp-'):
                continue
            try:
                with open(os.path.join(DATA_DIR, filename), 'r') as f:
                    conversation = json.load(f)
            except Exception as e:
                print(f"Warning: skipping unreadable conversation ({type(e).__name__})")
                continue
            for message in conversation.get("messages") or []:
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    continue
                records = message.get("usage")
                if not isinstance(records, list):
                    continue
                stamp = message.get("created_at") or conversation.get("created_at")
                if _month_of(stamp) != month:
                    continue
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    calls += 1
                    value = record.get("cost_usd")
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        cost += value
                    else:
                        unknown_calls += 1
                    if record.get("cost_source") == "estimated":
                        estimated = True

    return {
        "month": month,
        "cost_usd": cost,
        "calls": calls,
        "unknown_calls": unknown_calls,
        "estimated": estimated,
    }
