# Project status

## Current stage
Stage 2 - Provider layer

## Stages (from docs/DESIGN.pl.md, "Plan wdrożenia")
| # | Stage | Done when | Status |
|---|---|---|---|
| 0 | Fork and run: clone, `uv sync`, `npm install`, OpenRouter key in .env (user), update model ids in config.py, compare spec's file table with current master | A question goes through all 3 stages in the unchanged app (user checks live) | done |
| 1 | Core cleanup: members with ids instead of model keys; save label_to_member, aggregate_rankings and council; host 127.0.0.1; remove non-streaming endpoint | The same model can sit on the council twice; aggregate ranking visible after page refresh | done |
| 2 | Provider layer: Provider interface, OpenAICompatProvider, AnthropicProvider, registry, key_mode, /api/providers/status | The same council answers in openrouter mode and in direct mode (user checks live) | todo |
| 3 | Token streaming: providers stream; member_delta/complete/error events; incremental rendering; Stop button | All stage-1 tabs write at once; Stop saves the partial result | todo |
| 4 | Costs: usage reading, pricing.py, data/models.json, usage records, USD/PLN switch, NBP rate on start + refresh button, CostBadge, /api/usage/summary | Message total matches the provider dashboard within rounding (user checks) | todo |
| 5 | Council in UI: settings.json, /api/settings, /api/models, Settings modal, light/dark theme, CouncilBar, presets | Council and chairman change without touching code | todo |
| 6 | Personas: personas in settings, system prompt in stage 1, tab labels, persona names in the chairman prompt | Two members on the same model with different personas give clearly different answers (user checks) | todo |

Stages 3 and 4 touch the same adapters; they may be combined if the user agrees.

## Open decisions
- Google in direct mode: OpenAI-compatible endpoint or a separate adapter (decide in stage 2 after reading Google's docs).
- `npm audit` reports 18 vulnerabilities (1 critical) after npm install - fixing changes dependencies, needs user approval.
- On Windows PowerShell use `npm.cmd` if script execution is disabled.
- For stage 3 (streaming):
  - SSE stream that closes cleanly without a `complete` or `error` event leaves `isLoading` true in the frontend.
  - `App.jsx` mutates `lastMsg` in place.
  - `title_task` is not awaited when the generator fails with an error.
  - Lint error in `App.jsx`: a function is used before its declaration.
  - Unused imports in `Sidebar.jsx`.
  - `datetime.utcnow` is deprecated in `storage.py`.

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
