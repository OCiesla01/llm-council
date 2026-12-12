@docs/WORKFLOW.md

# CLAUDE.md - Technical Notes for LLM Council

## Project Docs and Workflow

- Spec (source of truth): `docs/DESIGN.pl.md` (PDF: `docs/DESIGN.pl.pdf`)
- Current state: `docs/STATUS.md`
- Rule: **One stage = one commit.**

This file contains technical details, architectural decisions, and important implementation notes for future development sessions.

## Project Overview

LLM Council is a 3-stage deliberation system where multiple LLMs collaboratively answer user questions. The key innovation is anonymized peer review in Stage 2, preventing models from playing favorites.

## Architecture

### Backend Structure (`backend/`)

**`config.py`**
- `COUNCIL_MEMBERS`: list of `{id, provider, model, label}` built by `build_members()`. Ids are `m1..mN`; the same model may appear more than once (duplicates allowed). Labels are the model name after the last "/", with ` #2`, ` #3` suffixes for repeats.
- `CHAIRMAN`: dict `{provider, model, label}`. Its results use member_id `"chairman"`.
- `TITLE_MODEL`: dict `{provider, model, label}` used for conversation titles (provider deepseek)
- `KEY_MODE`: `openrouter` or `direct`, read from the `KEY_MODE` env var (default `openrouter`; invalid values fall back to openrouter with a warning). Moves to `data/settings.json` in stage 5.
- `PROVIDERS`: table of 8 providers `{env, base_url, send_include_usage}`: `openrouter`, `openai`, `anthropic`, `google`, `xai`, `deepseek`, `zai`, `moonshot`. `env` is the variable holding the key; `anthropic` has no base URL (native Messages API). `send_include_usage` is off for openrouter (always reports usage) and zai (support unverified).
- `get_api_key(provider)`: key from the environment, or None if unset/empty
- Member `provider` is the vendor derived from the OpenRouter prefix (`OPENROUTER_PREFIX_TO_PROVIDER`, e.g. `x-ai` -> `xai`, `z-ai` -> `zai`, `moonshotai` -> `moonshot`); member `model` is always the OpenRouter id
- `DIRECT_MODEL_IDS` + `direct_model_id()`: model id for the vendor's own API; overrides for ids that differ from the part after "/" (e.g. `anthropic/claude-opus-5.5` -> `claude-opus-5-5`). These move to `data/models.json` in stage 4. Unverified ids are confirmed by the user's live check.
- Timeouts: `DEFAULT_TIMEOUT` (120 s) and `MODEL_TIMEOUTS` (keyed by OpenRouter id), via `model_timeout()`
- `ANTHROPIC_MAX_TOKENS` (required by the Messages API) and `ANTHROPIC_MAX_TOKENS_BY_MODEL` (keyed by direct id)
- `CHAIRMAN` uses provider `anthropic`
- Keys are read from `.env` (via python-dotenv) and stay in backend memory only; they never go into `data/`, logs, errors, the frontend or any endpoint
- Backend runs on **port 8001** (NOT 8000 - user had another app on 8000), bound to 127.0.0.1

**`providers/`** - provider layer (stage 2); every model call goes through it
- `base.py`:
  - `Delta(text)`, `Usage(input_tokens, output_tokens, cost, raw)`, `ProviderError(message)`: the stream events
  - `Provider` protocol: `stream(model, messages, system, *, timeout)` is an async generator yielding Delta fragments, at most one Usage, and a ProviderError (then stops); it never raises for provider or network failures
  - `safe_error_message(exc)`: short text such as "HTTP 429 ...", "Timeout", "Connection error"; never headers, URLs or bodies
  - `short_api_error(obj)`: keeps only an error code/type from an in-stream error object
  - `iter_sse_events(response)`: parses SSE into `(event, data)` pairs; skips comments (`: OPENROUTER PROCESSING`)
  - `collect(provider, model, messages, system, timeout, on_delta)`: drains a stream into `(text, usage, error)` inside `aclosing`; the timeout covers the whole call; `on_delta` gets every fragment as it arrives; cancellation propagates and closes the connection
- `openai_compat.py` `OpenAICompatProvider(base_url, api_key, send_include_usage=...)`: one class for all OpenAI-format APIs (OpenRouter, OpenAI, Google's OpenAI endpoint, xAI, DeepSeek, Z.ai, Moonshot); reads `delta.content` only; a mid-stream `error` becomes a ProviderError
- `anthropic.py` `AnthropicProvider`: Messages API; `ANTHROPIC_VERSION` header; system messages lifted to the top-level `system`; reads `text_delta` only; usage from `message_start` and `message_delta`
- `registry.py`:
  - `get_provider(member, key_mode=None)` -> `(provider or None, model id, error or None)`. openrouter mode: OpenRouter key and the OpenRouter id for every member. direct mode: the member's own vendor key and `direct_model_id()`. If the key is missing the error is `No API key for <provider>` and no call is made.
  - `providers_status()` -> `{key_mode, providers: [{provider, key_set}]}`; never values
- `__init__.py` re-exports `get_provider`, `providers_status`, `collect`, the event types and `safe_error_message`
- **No mixed mode**: one key mode applies to the whole council; a direct-mode member never falls back to OpenRouter

**`council.py`** - pipeline steps (members, results keyed by `member_id`); the live run is in `run.py`
- `query_member(member, messages, timeout=None, *, stage, emit)`: resolves the provider via `get_provider`, calls `collect` with `on_delta`; emits `member_delta` per fragment, then `member_complete` (with usage) or `member_error`; returns `(content or None, safe error or None)`
- `query_members_parallel(members, messages, *, stage, emit)`: one explicit child task per member, `asyncio.wait` (not gather); on cancel every child is cancelled and awaited before the cancellation propagates; unexpected exceptions become safe errors
- `count_successful(stage1)`, `build_history(messages)`: history is earlier user questions plus the final Stage 3 answers of **complete** exchanges only (no Stages 1-2; cancelled, failed and unanswered exchanges are left out)
- `stage1_collect_responses(query, members, *, history, emit)`: every member answers, with the history; entries `{member_id, content, error}`
- `build_stage2_plan(query, stage1, members, rng)`: no model calls; shuffles the successful answers (`rng` injectable for tests), labels them A, B, C, ...; returns `(rankers, label_to_member like {"A": "m2"}, messages)`. Only members that answered Stage 1 rank, in council order.
- `stage2_run_rankings(rankers, messages, *, emit)`: the ranking calls; each entry `{member_id, content, parsed_ranking, error}`; `parsed_ranking` holds bare letters
- `stage2_collect_rankings(...)`: plan + run in one call (skips under `MIN_ANSWERS_FOR_REVIEW` = 2 answers)
- `stage3_synthesize_final(query, stage1, stage2, members, chairman, *, history, emit)`: chairman synthesizes from successful responses + rankings, with the history first; result has `member_id: "chairman"`
- `parse_ranking_from_text()`: Extracts "FINAL RANKING:" section, handles both numbered lists and plain format
- `calculate_aggregate_rankings()`: Returns `[{member_id, avg_position, votes}]` sorted best first
- `generate_conversation_title()`: title model, 30 s timeout; falls back to "New Conversation"

**`run.py`** - one council run (stage 3)
- `CouncilRun(conversation_id, user_query, members, chairman, *, history, generate_title)`: the whole pipeline runs in ONE asyncio task (`_main`), created with `asyncio.create_task` **outside** the response's anyio scope. A client disconnect does not cancel it directly.
- **Single writer**: `_finalize` saves exactly one assistant message (`storage.add_assistant_message`) with status `complete`, `cancelled` or `error`, then sends the terminal event. A cancelled run sends none (the client is gone).
- `_emit` is the only sink: it queues the event for the client (`events`, `None` = end of stream) and folds `member_*` events into the partial state, so a cancelled run saves the text that already arrived (`_entry` marks unfinished entries `error: "Cancelled"`).
- `start()` starts the task (once) and registers it in `ACTIVE_RUNS` (strong refs by conversation id). `stop()` cancels it (idempotent; no-op after finalizing). `wait_closed()` waits until the message is saved and the stream ended.
- `RunStreamResponse` (a `StreamingResponse`): `__call__` starts the run, sends, and in `finally` calls `stop()` and then `wait_closed()` under `anyio.move_on_after(CLOSE_TIMEOUT, shield=True)` (10 s). **Why this shape:** Stop is detected through Starlette 0.50's task-group disconnect branch, which relies on ASGI spec 2.3. If an uvicorn upgrade reports spec 2.4, Stop detection may break: re-test Stop after any uvicorn upgrade.
- A new question in a conversation with a running run stops that run first and waits up to `CLOSE_TIMEOUT`.
- Title: generated in its own task while the conversation title is still `DEFAULT_TITLE`; `title_complete` is emitted and the title is written in `_finalize` before the message is saved.
- Stage 2 is skipped under 2 successful answers (`stage2_complete` with `metadata.skipped: true`; no `stage2_start`).

**`storage.py`**
- JSON-based conversation storage in `data/conversations/`
- Each conversation: `{id, created_at, title, messages[]}`
- `_lock` (RLock) wraps every read-modify-write (calls come from worker threads via `asyncio.to_thread`)
- `_write_json`: temp file in the same directory, then `os.replace`, retried 3 times on PermissionError (Windows antivirus/indexer)
- `add_user_message` runs when the request arrives, so the question is saved before the answer
- Assistant messages, keys in stored order: `role, status ("complete"|"cancelled"|"error"), error, council, stage1, stage2, stage2_skipped, stage3, label_to_member, aggregate_rankings` (`build_assistant_message`)
- `council` is the snapshot used for that message: `{members, chairman}`. Metadata is persisted, so it is visible after a page refresh.
- `with_missing_answers(messages, run_active)`: used by GET conversation; a question with no saved answer (backend stopped) gets a crash placeholder (status error). The file is not changed. The last question is left alone while its run is active.

**`main.py`**
- FastAPI app with CORS enabled only for http://localhost:5173
- GET `/api/providers/status`: `{key_mode, providers: [{provider, key_set}]}`; reports whether a key is set, never the value
- Streaming endpoint only: POST `/api/conversations/{id}/message/stream` (SSE, returns a `RunStreamResponse`). The old non-streaming endpoint was removed.
- SSE frames: `data: {json}\n\n`. Event `type` values, in order:
  - `stage1_start` (`metadata.council`)
  - `member_delta` (`stage`, `member_id`, `text`), `member_complete` (`stage`, `member_id`, `usage` {input_tokens, output_tokens, cost}), `member_error` (`stage`, `member_id`, `message`); `stage` 1, 2 or 3; chairman `member_id` is `chairman`
  - `stage1_complete` (`data`, `metadata.council`)
  - `stage2_start` (`metadata.label_to_member`)
  - `stage2_complete` (`data`, `metadata` {`label_to_member`, `aggregate_rankings`, `skipped`})
  - `stage3_start`, `stage3_complete` (`data`)
  - `title_complete` (`data.title`)
  - `complete` (`status`) or `error` (`message`): terminal events; none after a cancel
- Storage calls run via `asyncio.to_thread` so file I/O does not block the event loop

### Frontend Structure (`frontend/src/`)

**`App.jsx`**
- `fetchedConversation` is the stored conversation; `liveConv` is the one being streamed (`displayed` picks one). `streamIdRef` makes sure events never land in another conversation.
- Optimistic pair on send: the user message and an empty streaming assistant message; a request that fails before any event drops the pair
- `member_delta` events are batched in `pendingDeltas` and flushed with `requestAnimationFrame` (100 ms `setTimeout` fallback, as rAF does not run in hidden tabs); other events flush the batch first to keep order
- Stop: `AbortController.abort()`, then a local `local_cancel` event; the conversation list is reloaded 2 s later (the backend saves asynchronously)
- A stream that closes without a terminal event becomes an `error` ("Connection closed unexpectedly")
- `isLoading` disables the input until the stream ends (including the wait for the title); Stop replaces Send while streaming
- Handles old-format conversations via `council.js`

**`liveReducer.js`**
- Pure `applyEvent(conv, event)`: returns a new conversation, never mutates. The last message is the streaming assistant message.
- Live entries have `status` waiting / writing / done / error / cancelled; saved entries get one from `withStatus` (`error === "Cancelled"` -> cancelled)

**`council.js`**
- `resolveMember(council, memberId)`: finds a member (or the chairman) in the message's `council` snapshot
- `describeEntry(entry, council)`: normalizes a stage entry to `{label, model, content, error}`; falls back to the legacy shape
- `STATUS_TITLES`: tooltips of the status dots

**`api.js`**
- `API_BASE` is `http://127.0.0.1:8001` (must match `backend/main.py`)
- `sendMessageStream(id, content, onEvent, {signal})`: parses the SSE stream; resolves `complete | error | aborted | eof`; network or HTTP failures reject

**`components/ChatInterface.jsx`**
- Multiline textarea (3 rows, resizable), always visible; Enter to send, Shift+Enter for new line; Stop button while streaming
- Stages 1-2 collapse once stage 3 is done; each message has a show/hide toggle
- User messages wrapped in markdown-content class for padding

**`components/StatusDot.jsx`**
- Colored dot per member and status (small CSS in `StatusDot.css`)

**`components/Stage1.jsx`**
- Tab view of individual model responses, a status dot per tab; text streams in live
- ReactMarkdown rendering with markdown-content wrapper

**`components/Stage2.jsx`**
- **Critical Feature**: Tab view showing RAW evaluation text from each model
- De-anonymization happens CLIENT-SIDE for display via `label_to_member` and `council.js` (models receive anonymous labels)
- Shows "Extracted Ranking" below each evaluation so users can validate parsing
- Aggregate rankings shown with average position and vote count
- Explanatory text clarifies that boldface model names are for readability only

**`components/Stage3.jsx`**
- Final synthesized answer from chairman
- Green-tinted background (#f0fff0) to highlight conclusion

**Styling (`*.css`)**
- Light mode theme (not dark mode)
- Primary color: #4a90e2 (blue)
- Global markdown styling in `index.css` with `.markdown-content` class
- 12px padding on all markdown content to prevent cluttered appearance

## Key Design Decisions

### Stage 2 Prompt Format
The Stage 2 prompt is very specific to ensure parseable output:
```
1. Evaluate each response individually first
2. Provide "FINAL RANKING:" header
3. Numbered list format: "1. Response C", "2. Response A", etc.
4. No additional text after ranking section
```

This strict format allows reliable parsing while still getting thoughtful evaluations.

### De-anonymization Strategy
- Models receive: "Response A", "Response B", etc. (only successful Stage 1 answers get labels, in shuffled order)
- Backend creates mapping of bare letters to member ids: `{"A": "m2", "B": "m5"}`
- Frontend resolves the member through the message's `council` snapshot and displays its label in **bold** for readability
- Users see explanation that original evaluation used anonymous labels
- This prevents bias while maintaining transparency

### Error Handling Philosophy
- Continue with successful responses if some models fail (graceful degradation)
- Never fail the entire request due to single model failure
- Log errors (type names only) but don't expose to user unless all models fail
- Cancelled runs are saved with what arrived (status `cancelled`)

### UI/UX Transparency
- All raw outputs are inspectable via tabs
- Parsed rankings shown below raw text for validation
- Users can verify system's interpretation of model outputs
- This builds trust and allows debugging of edge cases

## Important Implementation Details

### Relative Imports
All backend modules use relative imports (e.g., `from .config import ...`) not absolute imports. This is critical for Python's module system to work correctly when running as `python -m backend.main`.

### Port Configuration
- Backend: 127.0.0.1:8001 (changed from 8000 to avoid conflict)
- Frontend: 5173 (Vite default); the only allowed CORS origin
- Update `backend/main.py`, `frontend/src/api.js` and `start.sh` together if changing

### Markdown Rendering
All ReactMarkdown components must be wrapped in `<div className="markdown-content">` for proper spacing. This class is defined globally in `index.css`.

### Model Configuration
Council members and chairman are hardcoded in `backend/config.py`. The chairman can be the same model as a council member. The current chairman is `anthropic/claude-opus-5.5`. Members are OpenRouter ids; direct mode maps them to vendor ids via `DIRECT_MODEL_IDS` (until stage 4).

### Keys and Environment Setup
- Keys live in `.env` at the repo root (git-ignored; `.env.*` is ignored except `.env.example`). Never commit `.env`.
- `.env.example` lists every variable: `KEY_MODE`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`, `DEEPSEEK_API_KEY`, `ZAI_API_KEY`, `MOONSHOT_API_KEY`.
- To set up: add the variables you need to the existing `.env`. Do not overwrite `.env` with `.env.example`.
- `KEY_MODE` selects one mode for the whole council. Direct mode needs a key for every vendor in the council; a missing one makes that member fail with `No API key for <provider>`.
- Agents never read `.env*` (hook).

## Common Gotchas

1. **Module Import Errors**: Always run backend as `python -m backend.main` from project root, not from backend directory
2. **CORS Issues**: Frontend must match allowed origins in `main.py` CORS middleware
3. **Ranking Parse Failures**: If models don't follow format, fallback regex extracts any "Response X" patterns in order
4. **Old Conversations**: Conversations saved before stage 1 lack `council` and `label_to_member`; `council.js` falls back to the legacy shape. Messages without `status` count as complete.
5. **Direct-mode model ids**: Not all vendor ids match the OpenRouter id suffix; add an override to `DIRECT_MODEL_IDS` when a call fails with a model-not-found error
6. **Hooks**: `.claude/settings.json` calls Python 3.13 by its full path because `python` is not on PATH. The `tests_gate` hook calls `uv`, which is only on PATH after the Claude app restarts.
7. **Stop and uvicorn**: see the `RunStreamResponse` note in `run.py`; a uvicorn upgrade needs a Stop check
8. **Stop and billing**: Stop does not stop billing for every provider, and the usage of cancelled calls is not recorded yet (stage 4)

## Future Enhancement Ideas

- Configurable council/chairman via UI instead of config file
- Export conversations to markdown/PDF
- Model performance analytics over time
- Custom ranking criteria (not just accuracy/insight)
- Support for reasoning models (o1, etc.) with special handling

## Testing Notes

Tests live in `tests/` (110 tests). Run `uv run pytest -q` from the repo root. Tests use mocks only (mock streams, `httpx.MockTransport` for adapters, no network); never add tests that call real providers.

## Data Flow Summary

```
User Query (saved at once)
    ↓
CouncilRun (one task; cancel on Stop or disconnect; saves once)
    ↓
Stage 1: Parallel streamed queries (with history) → member_delta / member_complete / member_error
    ↓
Stage 2: Shuffle + label → parallel streamed ranking queries (skipped under 2 answers)
    ↓
Aggregate Rankings Calculation → [sorted by avg position]
    ↓
Stage 3: Chairman synthesis (streamed, with history and full context)
    ↓
Title (if still default) → saved assistant message (complete | cancelled | error)
    ↓
SSE events: stage_* and member_* events, then complete | error
    ↓
Frontend: live reducer + batched deltas, status dots, collapse
```

The entire flow is async/parallel where possible to minimize latency.
