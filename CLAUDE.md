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
- `COUNCIL_MEMBERS` / `CHAIRMAN`: seed the first-run default preset only. The active council comes from `data/settings.json` (presets) and the request body.
- `build_members()`: `{id, provider, model, label}` for the stage 1 helpers. Ids are `m1..mN`; the same model may appear more than once (duplicates allowed). Labels are the model name after the last "/", with ` #2`, ` #3` suffixes for repeats.
- `make_member_labels(models, persona_names)`: a member with a persona is labelled `<short model> - <Persona>`; the ` #N` suffix goes on the full label, so the same model with two personas needs none.
- `build_council(members, chairman, personas)`: the council snapshot of one message from validated specs `{provider, model, persona_id}`; the server assigns ids `m1..mN` and labels (the client never sends ids). Each member gets `persona` = `{name, system_prompt}` copied from the persona at send time, or null (the snapshot keeps it after the persona changes or is deleted). The chairman has no persona and its result uses member_id `"chairman"`.
- `TITLE_MODEL`: dict `{provider, model, label}` used for conversation titles (provider deepseek)
- `KEY_MODE` env var: only the first-run default of `settings.key_mode` (`openrouter` or `direct`; invalid values fall back to openrouter with a warning). After that `data/settings.json` is the source of truth.
- `PROVIDERS`: table of 8 providers `{env, base_url, send_include_usage}`: `openrouter`, `openai`, `anthropic`, `google`, `xai`, `deepseek`, `zai`, `moonshot`. `env` is the variable holding the key; `anthropic` has no base URL (native Messages API). `send_include_usage` is off for openrouter (always reports usage) and zai (support unverified).
- `get_api_key(provider)`: key from the environment, or None if unset/empty
- Member `provider` is the vendor derived from the OpenRouter prefix (`OPENROUTER_PREFIX_TO_PROVIDER`, e.g. `x-ai` -> `xai`, `z-ai` -> `zai`, `moonshotai` -> `moonshot`); member `model` is always the OpenRouter id
- `direct_model_id()` (delegates to `direct_models.py`): model id for the vendor's own API, from `data/models.json` by OpenRouter id; otherwise the part after "/". Overrides live in `data/models.json`, not in code (e.g. `anthropic/claude-opus-5.5` -> `claude-opus-5-5`). Unverified ids are confirmed by the user's live check.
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
- `stage1_collect_responses(query, members, *, history, emit, key_mode, answer_length)`: every member answers, with the history; entries `{member_id, content, error}`. `answer_length` goes through `stage1_system_prompt()` to the `system` param of `query_members_parallel` / `query_member` (`collect` gets it). Only Stage 1 calls get a system instruction; `off` sends none. Unknown values use `normal`.
- `get_answer_length()` (`settings.py`) is read once per run by `CouncilRun` (`answer_length` snapshot, like `key_mode`), so a change applies from the next question.
- `build_stage2_plan(query, stage1, members, rng)`: no model calls; shuffles the successful answers (`rng` injectable for tests), labels them A, B, C, ...; returns `(rankers, label_to_member like {"A": "m2"}, messages)`. Only members that answered Stage 1 rank, in council order.
- `stage2_run_rankings(rankers, messages, *, emit)`: the ranking calls; each entry `{member_id, content, parsed_ranking, error}`; `parsed_ranking` holds bare letters
- `stage2_collect_rankings(...)`: plan + run in one call (skips under `MIN_ANSWERS_FOR_REVIEW` = 2 answers)
- `stage1_member_system(member, answer_length)`: a member's Stage 1 system instruction = its persona's `system_prompt` + `"\n\n"` + the answer-length instruction (either alone; None when neither). Personas affect Stage 1 only.
- `stage2_run_rankings` prompt: each evaluation is 1-3 sentences (strength, flaw, factual error) and must not reward length or style; the `FINAL RANKING:` format is unchanged. Rankers see only anonymous labels.
- `stage3_synthesize_final(query, stage1, stage2, members, chairman, *, history, emit, label_to_member=None, aggregate_rankings=None)`: chairman synthesizes from successful responses + rankings, with the history first; result has `member_id: "chairman"`. When any member has a persona, `CHAIRMAN_PERSONA_NOTE` is added to the prompt (labels carry persona names). When the Stage 2 mapping covers the successful answers, answers are listed as `Response <letter> (<label>)` and an aggregate ranking block is added (computed if not passed); otherwise the `Model: ... Response: ...` format. The prompt asks for a direct answer in the question's language.
- `parse_ranking_from_text()`: Extracts "FINAL RANKING:" section, handles both numbered lists and plain format
- `calculate_aggregate_rankings()`: Returns `[{member_id, avg_position, votes}]` sorted best first
- `generate_conversation_title()`: title model, 30 s timeout; falls back to "New Conversation"

**`run.py`** - one council run (stage 3)
- `CouncilRun(conversation_id, user_query, members, chairman, *, history, generate_title, question_id)`: the whole pipeline runs in ONE asyncio task (`_main`), created with `asyncio.create_task` **outside** the response's anyio scope. A client disconnect does not cancel it directly.
- **Single writer**: `_finalize` saves exactly one assistant message (`storage.add_assistant_message`) with status `complete`, `cancelled` or `error`, then sends the terminal event. A cancelled run sends none (the client is gone).
- `_emit` is the only sink: it queues the event for the client (`events`, `None` = end of stream) and folds `member_*` events into the partial state, so a cancelled run saves the text that already arrived (`_entry` marks unfinished entries `error: "Cancelled"`).
- `start()` starts the task (once) and registers it in `ACTIVE_RUNS` (strong refs by conversation id). `stop()` cancels it (idempotent; no-op after finalizing). `wait_closed()` waits until the message is saved and the stream ended.
- `RunStreamResponse` (a `StreamingResponse`): `__call__` starts the run, sends, and in `finally` calls `stop()` and then `wait_closed()` under `anyio.move_on_after(CLOSE_TIMEOUT, shield=True)` (10 s). **Why this shape:** Stop is detected through Starlette 0.50's task-group disconnect branch, which relies on ASGI spec 2.3. If an uvicorn upgrade reports spec 2.4, Stop detection may break: re-test Stop after any uvicorn upgrade.
- A new question in a conversation with a running run stops that run first and waits up to `CLOSE_TIMEOUT`.
- `key_mode` is snapshotted at construction (`settings.get_key_mode()`) and passed to every call, so one run never mixes key modes even if the setting changes while it runs. `answer_length` is snapshotted the same way. `council` on the message is `{members, chairman}` from `build_council()`.
- Title: generated in its own task while the conversation title is still `DEFAULT_TITLE`; `title_complete` is emitted, and `_finalize` writes the title in its own try so a failure never blocks saving the answer.
- Usage: `_usage_records()` gives one record per call made (stages 1-3 and the title); a call still in flight at Stop gets an `unknown` record. `_finalize` prices records without cost (`_estimate_costs`), then saves; the terminal `complete` and `error` events carry the saved `usage`.
- Stage 2 is skipped under 2 successful answers (`stage2_complete` with `metadata.skipped: true`; no `stage2_start`).

**`storage.py`**
- JSON-based conversation storage in `data/conversations/`
- Each conversation: `{id, created_at, title, messages[]}`
- `_lock` (RLock) wraps every read-modify-write (calls come from worker threads via `asyncio.to_thread`)
- `_write_json`: temp file in the same directory, then `os.replace`, retried 3 times on PermissionError (Windows antivirus/indexer)
- `add_user_message(conversation_id, content, message_id=None)` runs when the request arrives, so the question is saved before the answer. User messages carry `id` (uuid hex; keys `role, content, id`).
- `add_assistant_message(conversation_id, message, question_id=None)` inserts the answer right after its own question (before any newer question), never duplicates an answer, and appends when there is no or an unknown `question_id` (old conversations). `CouncilRun` takes `question_id` from the endpoint. This fixes the message-order race (user1, user2, assistant1, assistant2).
- Assistant messages, keys in stored order: `role, status ("complete"|"cancelled"|"error"), error, council, stage1, stage2, stage2_skipped, stage3, label_to_member, aggregate_rankings, usage, created_at` (`build_assistant_message`)
- `council` is the snapshot used for that message: `{members, chairman}`. Metadata is persisted, so it is visible after a page refresh.
- `usage`: usage records of every call made for the message, including the title call; `created_at`: timezone-aware local ISO time of the save
- `with_missing_answers(messages, run_active)`: used by GET conversation; a question with no saved answer (backend stopped) gets a crash placeholder (status error). The file is not changed. The last question is left alone while its run is active.
- `usage_summary(month)`: sums `cost_usd` of known costs in one local month across all conversations, plus call and unknown-call counts. A message counts in its `created_at` month (conversation `created_at` for older messages).

**`pricing.py`** - cost of calls (stage 4)
- Usage record per call: `{member_id, stage (1|2|3|"title"), provider (actually called), model (id sent), input_tokens, output_tokens, cost_usd, cost_source}`. `cost_source` is `provider` (cost reported by the API), `estimated` (tokens x price) or `unknown` (tokens and cost null). Built by `usage_record()`; a cancelled or failed call without usage is `unknown`.
- Price priority in `price_call()`: 1) API-reported cost; 2) tokens x `data/models.json` price, direct mode only; 3) tokens x OpenRouter catalog price of the OpenRouter id; 4) unknown. Nothing is rounded.
- OpenRouter catalog: public `/api/v1/models` (no key), cached in `data/openrouter_models.json` for 24 h. `prefetch_catalog()` starts at run start only when a price may be needed (OpenRouter mode, or a direct member without a price). Saving waits at most `CATALOG_WAIT` (3 s); a cancelled run does not wait. A failed fetch is not retried for 5 min and never raises.
- `reprice()` fills records that have tokens but no cost, at save time.

**`direct_models.py`** - `data/models.json`: `{prices_updated, models[{provider, id, openrouter_id, name, input_usd_per_mtok, output_usd_per_mtok}]}`
- Created on startup as a copy of the committed seed `backend/models.default.json`, which has ids and researched prices (official pages, 2026-12-12); the user's edits go in the git-ignored data file
- Prices are USD per million tokens, one flat price per model (no peak or long-context tiers). `null` means no price, so the call falls back to the catalog or is unknown
- Re-read when the file's mtime or size changes; an invalid file falls back to the seed with a warning

**`settings.py`** / **`exchange_rate.py`**
- `data/settings.json`: `{key_mode, currency, theme, presets[{id, name, members[{provider, model, persona_id}], chairman{provider, model}}], default_preset_id, personas, answer_length, exchange_rate}`. Preset ids are unique (generated by the frontend); a council needs at least 2 members (`MIN_MEMBERS`) and has no upper cap (the UI warns above 6). `personas`: `[{id, name, system_prompt}]`, at most 30, ids unique; `id` matches `[a-z0-9_-]{1,40}`, `name` 1-40 characters, `system_prompt` 1-4000 (trimmed; invalid -> 400). Four English starters (Skeptic, Engineer, Marketer, User advocate) are added once at startup, tracked by `personas_seeded` (not writable through PUT); later deletions are not undone. `GET /api/personas/defaults` serves the starters for "Restore starters". A PUT that deletes a persona also clears it in presets (`persona_id` -> null; the unknown-ref cleanup also runs on load). A persona has no effect on the chairman. `theme`: `light`, `dark` or null (system). `currency`: `USD` or `PLN` (display only; stored amounts stay USD). `answer_length`: `off`, `normal` (default) or `tight`; selects the Stage 1 system instruction (see Token saving). Validated in PUT (400 otherwise); `get_answer_length()` returns `normal` for an invalid stored value.
- `ensure_settings()` runs at startup: missing keys get defaults (the first-run preset comes from `config.py`); existing values, `exchange_rate` and unknown keys are kept. An unreadable file is never overwritten.
- `get_settings()` replaces invalid known keys with defaults (one warning per file version); `get_key_mode()` is a cached file read; `default_council()` returns the default preset's members and chairman.
- `apply_user_settings()` validates a PUT: invalid values raise `SettingsError` and nothing is saved; an unreadable file raises `SettingsFileError`. `update_settings()` merges top-level keys and keeps unknown keys.
- USD/PLN: NBP table A (`api.nbp.pl`, no key), fetched in the background at startup and on refresh; the last rate is saved in settings. A failed refresh keeps the saved rate with `stale: true` and a short error; never raises.

**`main.py`**
- FastAPI app with CORS enabled only for http://localhost:5173
- GET `/api/providers/status`: `{key_mode, providers: [{provider, key_set}]}`; reports whether a key is set, never the value
- GET `/api/exchange-rate` and POST `/api/exchange-rate/refresh`: NBP rate `{base, quote, rate, effective_date, fetched_at, stale, source, error?}`
- GET `/api/usage/summary`: `{month, cost_usd, calls, unknown_calls, estimated}` for the current local month
- Startup (lifespan): `data/settings.json` gets missing keys (`ensure_settings`); `data/models.json` is created from the seed if missing; the NBP rate and, in direct mode, the catalog cache are fetched in the background (startup does not wait)
- Streaming endpoint only: POST `/api/conversations/{id}/message/stream` (SSE, returns a `RunStreamResponse`). The old non-streaming endpoint was removed. Body: `{content, council?}`; `council` = `{members[{provider, model, persona_id?}], chairman{provider, model}}`, validated (400) before the question is saved or a running run is stopped; absent = the default preset.
- GET `/api/settings`; PUT `/api/settings` (partial update; only writable keys are taken, so `exchange_rate`, `personas_seeded` and unknown keys are ignored; invalid values -> 400 with `detail`; an unreadable settings file -> 500 and is never overwritten).
- GET `/api/personas/defaults`: `{personas}` the four starters (not saved; for "Restore starters").
- Stream body with an unknown `persona_id` -> 400 before the question is saved (`check_persona_refs`); the persona is resolved once per run in `resolve_council()`.
- GET `/api/models` (`model_list.py`): `{key_mode, models[{id, name, provider, direct_id, input_usd_per_mtok, output_usd_per_mtok, available, reason}]}` for the current key mode. Direct mode: the `data/models.json` entries, available iff the vendor key is set. OpenRouter mode: the catalog, available iff the OpenRouter key is set; with no catalog, a fallback list with unknown prices.
- POST `/api/providers/check` (`providers/check.py`): one free list-models GET per provider, only when the user clicks; `{results[{provider, key_set, ok, message}]}`; never the key. OpenRouter uses `/key`. Check paths for the other vendors were confirmed by the user's live check.
- DELETE `/api/conversations/{id}`: 404 if missing. Conversation ids are validated in one place (`storage.is_valid_id`: plain file-name characters only) for every endpoint that takes one, which blocks path traversal. A late save to a deleted conversation is a no-op.
- SSE frames: `data: {json}\n\n`. Event `type` values, in order:
  - `stage1_start` (`metadata.council`)
  - `member_delta` (`stage`, `member_id`, `text`), `member_complete` (`stage`, `member_id`, `usage` = the usage record), `member_error` (`stage`, `member_id`, `message`, `usage` or null); `stage` 1, 2 or 3; chairman `member_id` is `chairman`
  - `stage1_complete` (`data`, `metadata.council`)
  - `stage2_start` (`metadata.label_to_member`)
  - `stage2_complete` (`data`, `metadata` {`label_to_member`, `aggregate_rankings`, `skipped`})
  - `stage3_start`, `stage3_complete` (`data`)
  - `title_complete` (`data.title`, `usage` record or null)
  - `complete` (`status`, `usage` = saved list) or `error` (`message`, `usage`): terminal events; none after a cancel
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

**Costs (stage 4)**
- `costs.js`: `sum()`, `format()`, `describeSum()`, `conversationUsage()`; `CurrencyContext` gives `{currency, rate}` to the badges. All stored amounts are USD; PLN = USD x rate, display only
- Display rules: amounts under 0.01 show 4 decimals, others 2; `~` = contains estimated costs; `≥` = some calls have unknown cost (partial total); `?` = no call has a known cost. Tooltips explain the marks
- `components/CostBadge.jsx` (one total) and `MessageCost.jsx` (message total, per-stage breakdown for Stage 1, 2, 3 and Title, tokens); conversation totals use `conversationUsage()`
- `components/TopBar.jsx`: USD/PLN toggle (currency is saved in settings; PLN falls back to USD with a note when there is no rate), the NBP rate with its date (always shown), refresh button (`POST /api/exchange-rate/refresh`), "This month" total from `/api/usage/summary` (also in the Settings modal)

**Council UI (stage 5)**
- `councilState.js`: pure helpers. The active council is one global state (not per conversation), loaded from the default preset at startup. Members carry a local `uid`; the request body (`councilBody()`) has none. `availability()`: before the model list loads everything counts as available; an unknown id is unavailable in direct mode only.
- Unavailable members (no key) are greyed out and skipped when sending. Sending is blocked with fewer than 2 available members or an unavailable chairman (`blockReason`); more than 6 members shows a warning.
- `components/CouncilBar.jsx`: preset select, member chips (model and persona), chairman chip, `+` to add, and save as preset (new name or overwrite). Edits change the active council only; the preset changes when saved.
- `components/ModelList.jsx`: searchable list from `GET /api/models` (name, provider, price per 1M tokens in the display currency), at most 80 rows shown.
- `components/CouncilBar.jsx` member popover: a Persona select (none or a persona; the chairman has no persona). Chips show the persona name.
- `components/SettingsModal.jsx`: tabs Council (presets and the Answer length control: off / normal / tight, applies from the next question), Personas, Keys (provider status and the check button); also key mode, currency, theme and the month total.
- `components/PersonasTab.jsx`: list, add, edit, delete, Restore starters (adds the missing starter ids). Add/edit validates the stage 6 limits in the browser too; the id is generated from the name (`personaIdFromName`). Deleting a persona used by a preset asks for confirmation, clears it in those presets and in the active council (`pruneCouncilPersonas`).
- `components/Stage1.jsx`: shows the persona name next to the model label and a collapsed "Persona" block with the prompt.
- Theme: CSS variables in `index.css` (`:root` light, `[data-theme='dark']` dark); `settings.theme` null follows the system. `localStorage` `council.theme` mirrors the value so the script in `index.html` sets `data-theme` before first paint.
- Currency comes from settings. The old localStorage `council.currency` is migrated once on load, then removed.
- App icon: `frontend/public/icon.png` (user-made; `rel=icon` and `apple-touch-icon` in `index.html` use `?v=2` for cache busting). Title and UI name: "Agora" (the repo, folder and internal keys such as `council.*` stay as they are).

**UI polish (stage 7)**
- Narrow window: below 760px (`NARROW_QUERY` `(max-width: 759px)` in `App.jsx`) the sidebar is a drawer opened with ☰; the drawer closes when the window gets wide. Layout heights use `100dvh`.
- `useDialogFocus.js`: Escape closes the innermost open dialog, Tab is trapped inside it, focus returns to the opener (or a fallback when the opener is gone). A dialog stack; `isDialogOpen()` tells the shortcuts to stay quiet. `useMediaQuery()` lives here too.
- `useConfirm.jsx` + `components/ConfirmDialog.jsx`: in-app confirm dialog; replaces `window.confirm`.
- `components/TabBar.jsx` + `useTabIds.js`: `tablist`/`tab`/`tabpanel` roles with arrow-key movement, used by the stage tabs and the Settings tabs.
- Contrast: `--text-dim` / `--text-faint` for secondary text, `--accent-text` for blue text, `--accent-solid` / `--accent-solid-hover` for fills with white text, `--focus-outline` for the visible focus ring (light and dark).
- `loadStatus.js` (`ModelsStatusContext`) + `components/LoadError.jsx`: load errors show a Retry button.
- A failed theme or currency save reverts the optimistic value and shows a TopBar notice (`showNotice`).
- The input is editable once the answer is done; Send waits for the stream end, so typing works while the title loads.
- Jump to latest: a centered pill in `ChatInterface.jsx`, shown when more than `JUMP_THRESHOLD` (120 px) above the bottom; updated on scroll and by a ResizeObserver; always visible when away from the bottom.
- Tab tooltips show the cost per member (`costs.js`).
- IME guards: Enter does not send while `isComposing` or keyCode 229.
- `components/Markdown.jsx`: code blocks get a copy button (`code-copy`, shows Copied / Copy failed).
- Sidebar (`conversationGroups.js`): search, and date groups (Today, Yesterday, Earlier this week, Older). Naive `created_at` (no Z or offset) is parsed as UTC.
- Shortcuts (`shortcuts.js`, handled in `App.jsx`): Alt+N new conversation, Ctrl+K focus the input, Esc stops the running answer (focus in the chat, no dialog open).
- Draft conversation: "New conversation" opens a local draft (`DRAFT_CONV`, `draftOpen`); nothing is saved until the first send. The conversation is created on the first send; Stop during the create aborts it. A 400 or 422 on the first send deletes the new conversation and restores the draft text.

**Styling (`*.css`)**
- Light and dark themes via CSS variables in `index.css` (see Council UI)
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

### Token saving
- Why: Stage 1 answers are billed about 3 times (answer, evaluation input, chairman input) and Stage 2 evaluations about 2 times, so verbosity multiplies cost.
- Stage 1: a short plain system instruction (`answer_length`: `normal` = direct, matched length, no preamble or closing summary, full sentences, question's language; `tight` adds about 200 words). Setting in `data/settings.json`, default `normal`; `off` sends none.
- Stage 2: evaluations in 1-3 sentences; length and style are not rewarded. The FINAL RANKING format is unchanged.
- Stage 3: the chairman sees the letter-to-model mapping and the aggregate ranking instead of anonymous model blocks only.
- Deliberately not a caveman-style skill pack: a short plain instruction gives the saving without making the answers harder to read.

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
The council and chairman are chosen in the UI and saved as presets in `data/settings.json`; the first-run default preset comes from `config.py` (`COUNCIL_MEMBERS`, `CHAIRMAN`, currently `anthropic/claude-opus-5.5`). The chairman can be the same model as a member. The title model stays in `config.py`. Members are OpenRouter ids; direct mode maps them to vendor ids and prices via `data/models.json` (seeded from `backend/models.default.json`).

### Keys and Environment Setup
- Keys live in `.env` at the repo root (git-ignored; `.env.*` is ignored except `.env.example`). Never commit `.env`.
- `.env.example` lists every variable: `KEY_MODE` (only the first-run default), `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`, `DEEPSEEK_API_KEY`, `ZAI_API_KEY`, `MOONSHOT_API_KEY`.
- To set up: add the variables you need to the existing `.env`. Do not overwrite `.env` with `.env.example`.
- The key mode in settings selects one mode for the whole council; each run snapshots it. Direct mode needs a key for every vendor in the council; a missing one makes that member fail with `No API key for <provider>`.
- Agents never read `.env*` (hook).

### Desktop launcher (`scripts/`)
- `launch.ps1`: builds the frontend when it is stale (`npm run build`, `npm ci` if node_modules is missing); starts the backend (`uv run python -m backend.main`) and the UI (`vite preview` on localhost:5173, strict port) hidden; waits up to 45 s for both; opens Microsoft Edge with `--app` and its own profile `data/app-profile`; when the window closes, stops the servers it started. If they are already running it only opens a window. A named mutex stops a double start. If Edge is missing it opens the default browser and tells the user to run `stop.ps1`. Logs in `data/logs` (`launcher.log`, `backend.log`, `frontend.log`, `build.log`).
- The UI must stay on `http://localhost:5173` (not 127.0.0.1): the backend's CORS allows only that origin.
- `stop.ps1`: stops the processes listening on 8001 and 5173 that belong to this repo; other programs on those ports are left alone.
- `make-icon.ps1`: builds `scripts/agora-v2.ico` (16-256 px, System.Drawing) from `frontend/public/icon.png`. The file name is bumped when the icon changes, to bust the Windows icon cache.
- `create-shortcut.ps1`: creates `Agora.lnk` on the Desktop (overwrites it); it runs `launch.ps1` with Windows PowerShell, `-WindowStyle Hidden`.

## Common Gotchas

1. **Module Import Errors**: Always run backend as `python -m backend.main` from project root, not from backend directory
2. **CORS Issues**: Frontend must match allowed origins in `main.py` CORS middleware
3. **Ranking Parse Failures**: If models don't follow format, fallback regex extracts any "Response X" patterns in order
4. **Old Conversations**: Conversations saved before stage 1 lack `council` and `label_to_member`; `council.js` falls back to the legacy shape. Messages without `status` count as complete.
5. **Direct-mode model ids**: Not all vendor ids match the OpenRouter id suffix; set the `id` in `data/models.json` when a call fails with a model-not-found error (the committed seed is not the place for it)
6. **Hooks**: `.claude/settings.json` calls Python 3.13 by its full path because `python` is not on PATH. The `tests_gate` hook calls `uv`, which is only on PATH after the Claude app restarts.
7. **Stop and uvicorn**: see the `RunStreamResponse` note in `run.py`; a uvicorn upgrade needs a Stop check
8. **Stop and billing**: Stop does not stop billing for every provider. A cancelled call is recorded with `unknown` usage (its tokens may still have been billed)
9. **Missing prices**: in direct mode a model without a `data/models.json` price falls back to the catalog, then to unknown. The committed seed has prices for the current council; a model with a `null` price in `data/models.json` has none

## Future Enhancement Ideas

- Export conversations to markdown/PDF
- Model performance analytics over time
- Custom ranking criteria (not just accuracy/insight)
- Support for reasoning models (o1, etc.) with special handling

## Testing Notes

Tests live in `tests/` (312 tests). Run `uv run pytest -q` from the repo root. Tests use mocks only (mock streams, `httpx.MockTransport` for adapters, no network); never add tests that call real providers.
- `tests/conftest.py` (autouse): data paths (conversations, settings, models, catalog cache) point at `tmp_path`, `KEY_MODE` is forced to openrouter, and every real httpx transport raises. The pricing and NBP modules take a `_transport` for mocks.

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
Title (if still default) → usage records priced (pricing.py) → saved assistant message (complete | cancelled | error)
    ↓
SSE events: stage_* and member_* events, then complete | error
    ↓
Frontend: live reducer + batched deltas, status dots, collapse
```

The entire flow is async/parallel where possible to minimize latency.
