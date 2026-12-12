# Project status

## Current stage
Stage 3 - Token streaming

## Stages (from docs/DESIGN.pl.md, "Plan wdrożenia")
| # | Stage | Done when | Status |
|---|---|---|---|
| 0 | Fork and run: clone, `uv sync`, `npm install`, OpenRouter key in .env (user), update model ids in config.py, compare spec's file table with current master | A question goes through all 3 stages in the unchanged app (user checks live) | done |
| 1 | Core cleanup: members with ids instead of model keys; save label_to_member, aggregate_rankings and council; host 127.0.0.1; remove non-streaming endpoint | The same model can sit on the council twice; aggregate ranking visible after page refresh | done |
| 2 | Provider layer: Provider interface, OpenAICompatProvider, AnthropicProvider, registry, key_mode, /api/providers/status | The same council answers in openrouter mode and in direct mode (user checks live) | done |
| 3 | Token streaming: providers stream; member_delta/complete/error events; incremental rendering; Stop button | All stage-1 tabs write at once; Stop saves the partial result | todo |
| 4 | Costs: usage reading, pricing.py, data/models.json, usage records, USD/PLN switch, NBP rate on start + refresh button, CostBadge, /api/usage/summary | Message total matches the provider dashboard within rounding (user checks) | todo |
| 5 | Council in UI: settings.json, /api/settings, /api/models, Settings modal, light/dark theme, CouncilBar, presets | Council and chairman change without touching code | todo |
| 6 | Personas: personas in settings, system prompt in stage 1, tab labels, persona names in the chairman prompt | Two members on the same model with different personas give clearly different answers (user checks) | todo |

Stages 3 and 4 touch the same adapters; they may be combined if the user agrees.

## Open decisions
- Stage 3/4 follow-ups from stage 2:
  - `openai_compat.py`: the `[DONE]` break leaves `iter_sse_events` unclosed; wrap it in `aclosing`.
  - Add a cancellation test on a real adapter stream with `httpx.MockTransport`.
  - Z.ai usage in streaming is unverified (`include_usage` is off for zai).
  - The `tests_gate` hook calls `uv`, which is not on the Claude app's PATH until the app restarts.
- `npm audit` reports 18 vulnerabilities (1 critical) after npm install - fixing changes dependencies, needs user approval.
- On Windows PowerShell use `npm.cmd` if script execution is disabled.
- For stage 3 (streaming):
  - SSE stream that closes cleanly without a `complete` or `error` event leaves `isLoading` true in the frontend.
  - `App.jsx` mutates `lastMsg` in place.
  - `title_task` is not awaited when the generator fails with an error.
  - Lint error in `App.jsx`: a function is used before its declaration.
  - Unused imports in `Sidebar.jsx`.
  - `datetime.utcnow` is deprecated in `storage.py`.

## Decisions
- Google in direct mode: use Google's OpenAI-compatible endpoint via OpenAICompatProvider (user, 2026-12-11). Fall back to a separate adapter only if usage reporting or streaming turns out incomplete; ask the user first.
- Providers deepseek, zai and moonshot added for direct mode (user).
- `KEY_MODE` is read from `.env` until stage 5 (then `data/settings.json`).
- Direct model ids come from `DIRECT_MODEL_IDS` in `config.py` until stage 4 (then `data/models.json`).
- Hooks run with the full path to Python 3.13 (`python` is not on PATH).

## Done
- Agent setup and hooks
- Stage 0: fork and run
  - Upstream clone flattened into repo root; docs/ (spec, workflow, status) and .claude/ agent setup added
  - CLAUDE.md links the spec and the one-stage-one-commit rule
  - Council = 7 models: openai/gpt-6.2-sol, anthropic/claude-opus-5.5, google/gemini-4-neon, x-ai/grok-4.7, deepseek/deepseek-v4.1-flash-1017, z-ai/glm-5.4, moonshotai/kimi-k3.1-pro
  - Chairman anthropic/claude-opus-5.5; title model deepseek/deepseek-v4.1-flash-1017
  - .python-version 3.13 (uv-managed 3.10 failed to install)
  - Live check passed (user confirmed: all 3 stages)
- Stage 1: core cleanup
  - Council members with ids (`m1..mN`, duplicates allowed); chairman result uses member_id `chairman`
  - Spec field names: content, member_id, bare letters in label_to_member and parsed_ranking, avg_position, votes
  - council, label_to_member and aggregate_rankings persisted on the assistant message; visible after refresh
  - Non-streaming message endpoint removed; streaming endpoint only
  - Backend bound to 127.0.0.1; CORS only http://localhost:5173
  - Safe error messages (no keys, URLs or bodies in errors)
  - Storage I/O runs via asyncio.to_thread
  - SSE parser buffering fix in the frontend (events split across chunks)
  - pytest as dev dependency; 36 tests (ranking parsing, aggregate positions, pipeline with mocks)
  - Live check passed (user): same model twice works as separate members; aggregate ranking visible after refresh
- Stage 2: provider layer
  - `backend/providers/` package: Provider protocol, OpenAI-compatible and Anthropic streaming adapters, registry
  - 8 providers: openrouter, openai, anthropic, google, xai, deepseek, zai, moonshot
  - Registry: key_mode openrouter/direct, no mixed mode, per-provider keys
  - `GET /api/providers/status` (key set or not, never values); `.env.example`
  - `.gitignore` ignores `.env.*` except `.env.example`
  - `spend_guard` extended to deepseek, z.ai and moonshot hosts
  - Hook interpreter fixed: hooks were not running before
  - 75 tests (mock streams only)
  - Live check passed (user): the council answers in openrouter mode and in direct mode
