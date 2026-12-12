"""FastAPI backend for LLM Council."""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict, Any
import uuid
import asyncio
import copy

from . import storage
from .config import COUNCIL_MEMBERS, CHAIRMAN
from .providers import providers_status
from .council import build_history
from .run import ACTIVE_RUNS, CLOSE_TIMEOUT, CouncilRun, RunStreamResponse

app = FastAPI(title="LLM Council API")

# Enable CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateConversationRequest(BaseModel):
    """Request to create a new conversation."""
    pass


class SendMessageRequest(BaseModel):
    """Request to send a message in a conversation."""
    content: str


class ConversationMetadata(BaseModel):
    """Conversation metadata for list view."""
    id: str
    created_at: str
    title: str
    message_count: int


class Conversation(BaseModel):
    """Full conversation with all messages."""
    id: str
    created_at: str
    title: str
    messages: List[Dict[str, Any]]


@app.get("/")
async def root():
    """Health check endpoint."""
    return {"status": "ok", "service": "LLM Council API"}


@app.get("/api/providers/status")
async def get_providers_status():
    """Key mode and, per provider, whether its key is set (never key values)."""
    return providers_status()


@app.get("/api/conversations", response_model=List[ConversationMetadata])
async def list_conversations():
    """List all conversations (metadata only)."""
    return await asyncio.to_thread(storage.list_conversations)


@app.post("/api/conversations", response_model=Conversation)
async def create_conversation(request: CreateConversationRequest):
    """Create a new conversation."""
    conversation_id = str(uuid.uuid4())
    conversation = await asyncio.to_thread(storage.create_conversation, conversation_id)
    return conversation


@app.get("/api/conversations/{conversation_id}", response_model=Conversation)
async def get_conversation(conversation_id: str):
    """Get a specific conversation with all its messages."""
    conversation = await asyncio.to_thread(storage.get_conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    # Questions whose answer was never saved get an error placeholder (file unchanged)
    conversation["messages"] = storage.with_missing_answers(
        conversation["messages"], run_active=conversation_id in ACTIVE_RUNS
    )
    return conversation


@app.post("/api/conversations/{conversation_id}/message/stream")
async def send_message_stream(conversation_id: str, request: SendMessageRequest):
    """
    Send a message and stream the 3-stage council process.

    Returns Server-Sent Events: stage events and per-member token deltas.
    Closing the connection (Stop) cancels the run; what arrived so far is
    saved with status "cancelled".
    """
    # A newer question replaces a run still going in this conversation.
    # Accepted race: two POSTs that both arrive before the first run's start()
    # registers it in ACTIVE_RUNS both go ahead (single-user app, one UI).
    previous = ACTIVE_RUNS.get(conversation_id)
    if previous is not None:
        previous.stop()
        try:
            await asyncio.wait_for(previous.wait_closed(), CLOSE_TIMEOUT)
        except asyncio.TimeoutError as e:
            # The old run keeps saving in the background; go on with the new one
            print(f"Previous run did not close in time: {type(e).__name__}")

    # Check if conversation exists
    conversation = await asyncio.to_thread(storage.get_conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Earlier questions and final answers of this conversation only
    history = build_history(conversation["messages"])
    generate_title = conversation.get("title", storage.DEFAULT_TITLE) == storage.DEFAULT_TITLE

    # Snapshot of the council used for this message
    members = copy.deepcopy(COUNCIL_MEMBERS)
    chairman = copy.deepcopy(CHAIRMAN)

    # The question is saved right away; the run saves the answer when it ends
    await asyncio.to_thread(storage.add_user_message, conversation_id, request.content)

    run = CouncilRun(
        conversation_id,
        request.content,
        members,
        chairman,
        history=history,
        generate_title=generate_title,
    )
    return RunStreamResponse(run)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
