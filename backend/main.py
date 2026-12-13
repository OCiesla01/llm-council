"""FastAPI backend for LLM Council."""

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import uuid
import asyncio
from contextlib import asynccontextmanager

from . import config, direct_models, exchange_rate, model_list, pricing, settings, storage
from .providers import providers_status
from .providers.check import check_providers
from .council import build_history
from .run import ACTIVE_RUNS, CLOSE_TIMEOUT, CouncilRun, RunStreamResponse


async def startup_fetches():
    """Startup work that needs the network; runs in the background."""
    # Failure keeps the last saved rate (stale)
    await exchange_rate.refresh_rate()
    # Direct mode estimates costs from prices; warm the catalog cache
    if await asyncio.to_thread(settings.get_key_mode) == "direct":
        await pricing.ensure_catalog()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # data/models.json from the committed seed (local file, quick)
    try:
        await asyncio.to_thread(direct_models.ensure_models_file)
    except Exception as e:
        print(f"Error creating models file: {type(e).__name__}")
    # data/settings.json: missing keys seeded (key mode from KEY_MODE on first run)
    try:
        await asyncio.to_thread(settings.ensure_settings)
    except Exception as e:
        print(f"Error seeding settings: {type(e).__name__}")
    # Not awaited: startup must not wait for the network
    task = asyncio.create_task(startup_fetches())
    try:
        yield
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


app = FastAPI(title="LLM Council API", lifespan=lifespan)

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
    # {"members": [{provider, model, persona_id?}], "chairman": {provider, model}};
    # persona_id must name an existing persona; the chairman has none.
    # absent = the default preset. Validated by the endpoint (400, not 422).
    council: Optional[Any] = None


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


@app.post("/api/providers/check")
async def check_providers_endpoint():
    """Test each set key with a free request (only when the user clicks)."""
    return await check_providers()


@app.get("/api/settings")
async def get_settings():
    """Settings without secrets (exchange_rate included, read-only)."""
    return await asyncio.to_thread(settings.get_settings)


@app.put("/api/settings")
async def put_settings(changes: Any = Body(...)):
    """
    Save a partial update of key_mode, currency, theme, presets,
    default_preset_id, personas and answer_length; returns the full settings.
    """
    try:
        return await asyncio.to_thread(settings.apply_user_settings, changes)
    except settings.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except settings.SettingsFileError as e:
        # The file is left as it is (fix or remove it by hand)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/personas/defaults")
async def get_default_personas():
    """The starter personas (for "Restore starters" in the UI)."""
    return {"personas": settings.starter_personas()}


@app.get("/api/models")
async def get_models():
    """Models available in the current key mode, with prices per million tokens."""
    return await model_list.list_models()


@app.get("/api/exchange-rate")
async def get_exchange_rate():
    """Last known USD/PLN rate (NBP table A) with its date."""
    return await exchange_rate.get_rate()


@app.post("/api/exchange-rate/refresh")
async def refresh_exchange_rate():
    """Fetch the current rate; on failure the last saved one, stale, with an error."""
    return await exchange_rate.refresh_rate()


@app.get("/api/usage/summary")
async def get_usage_summary():
    """Cost of all calls in the current month (local time), in USD."""
    return await asyncio.to_thread(storage.usage_summary)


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


async def stop_active_run(conversation_id: str) -> bool:
    """
    Stop a run still going in this conversation and wait for it to save.

    Returns:
        False if the run did not close within CLOSE_TIMEOUT (it keeps saving
        in the background); True otherwise
    """
    previous = ACTIVE_RUNS.get(conversation_id)
    if previous is not None:
        previous.stop()
        try:
            await asyncio.wait_for(previous.wait_closed(), CLOSE_TIMEOUT)
        except asyncio.TimeoutError as e:
            # The old run keeps saving in the background
            print(f"Previous run did not close in time: {type(e).__name__}")
            return False
    return True


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    """Delete a conversation; a run still going in it is stopped first."""
    # If the run does not close within CLOSE_TIMEOUT the conversation is still
    # deleted: the run's late save finds no conversation and is a no-op
    # (storage returns False, _finalize treats it as fine).
    await stop_active_run(conversation_id)
    deleted = await asyncio.to_thread(storage.delete_conversation, conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"ok": True}


def resolve_council(requested: Any) -> Dict[str, Any]:
    """
    Council snapshot for a message: the requested council or the default preset.

    Personas are resolved here, once per run (name and prompt go into the
    snapshot).

    Raises:
        settings.SettingsError: the requested council is invalid or names an
            unknown persona
    """
    personas = settings.get_personas()
    if requested is None:
        members, chairman = settings.default_council()
    else:
        members, chairman = settings.validate_council(requested)
        settings.check_persona_refs(members, personas)
    return config.build_council(members, chairman, personas)


@app.post("/api/conversations/{conversation_id}/message/stream")
async def send_message_stream(conversation_id: str, request: SendMessageRequest):
    """
    Send a message and stream the 3-stage council process.

    Returns Server-Sent Events: stage events and per-member token deltas.
    Closing the connection (Stop) cancels the run; what arrived so far is
    saved with status "cancelled".
    """
    # Snapshot of the council used for this message (ids m1..mN, labels);
    # an invalid council is rejected before anything is saved or stopped
    try:
        council_snapshot = await asyncio.to_thread(resolve_council, request.council)
    except settings.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # The whole run uses the key mode and answer length of this moment
    key_mode = await asyncio.to_thread(settings.get_key_mode)
    answer_length = await asyncio.to_thread(settings.get_answer_length)

    # A newer question replaces a run still going in this conversation.
    # Accepted race: two POSTs that both arrive before the first run's start()
    # registers it in ACTIVE_RUNS both go ahead (single-user app, one UI).
    await stop_active_run(conversation_id)

    # Check if conversation exists
    conversation = await asyncio.to_thread(storage.get_conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Earlier questions and final answers of this conversation only
    history = build_history(conversation["messages"])
    generate_title = conversation.get("title", storage.DEFAULT_TITLE) == storage.DEFAULT_TITLE

    # The question is saved right away; the run saves the answer when it ends,
    # right after this question (by id), even if a stopped run saves late.
    # False: the conversation was deleted after the check above
    question_id = storage.new_message_id()
    if not await asyncio.to_thread(
        storage.add_user_message, conversation_id, request.content, question_id
    ):
        raise HTTPException(status_code=404, detail="Conversation not found")

    run = CouncilRun(
        conversation_id,
        request.content,
        council_snapshot["members"],
        council_snapshot["chairman"],
        history=history,
        generate_title=generate_title,
        key_mode=key_mode,
        answer_length=answer_length,
        question_id=question_id,
    )
    return RunStreamResponse(run)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)
