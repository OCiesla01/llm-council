# Project status

## Current stage
All stages done (v1 complete)

## Stages (from docs/DESIGN.pl.md, "Plan wdrożenia")
| # | Stage | Done when | Status |
|---|---|---|---|
| 0 | Fork and run: clone, `uv sync`, `npm install`, OpenRouter key in .env (user), update model ids in config.py, compare spec's file table with current master | A question goes through all 3 stages in the unchanged app (user checks live) | done |
| 1 | Core cleanup: members with ids instead of model keys; save label_to_member, aggregate_rankings and council; host 127.0.0.1; remove non-streaming endpoint | The same model can sit on the council twice; aggregate ranking visible after page refresh | done |
| 2 | Provider layer: Provider interface, OpenAICompatProvider, AnthropicProvider, registry, key_mode, /api/providers/status | The same council answers in openrouter mode and in direct mode (user checks live) | done |
| 3 | Token streaming: providers stream; member_delta/complete/error events; incremental rendering; Stop button | All stage-1 tabs write at once; Stop saves the partial result | done |
| 4 | Costs: usage reading, pricing.py, data/models.json, usage records, USD/PLN switch, NBP rate on start + refresh button, CostBadge, /api/usage/summary | Message total matches the provider dashboard within rounding (user checks) | done |
| 5 | Council in UI: settings.json, /api/settings, /api/models, Settings modal, light/dark theme, CouncilBar, presets | Council and chairman change without touching code | done |
| 6 | Personas: personas in settings, system prompt in stage 1, tab labels, persona names in the chairman prompt | Two members on the same model with different personas give clearly different answers (user checks) | done |
| 7 | UI polish (added by the user, not in the spec): narrow-window layout with collapsible sidebar; keyboard and focus (visible focus, Esc closes popovers, focus trap/return); load errors with Retry; accessible stage tabs; contrast; in-app confirm dialog; revert failed theme/currency PUT; typing while the title is generated; jump to latest; less cost-badge clutter; dates in the sidebar; IME Enter guard; reuse empty conversation after a 400; copy button for code blocks; conversation search; keyboard shortcuts; date grouping in the sidebar | Everything in the list works in the browser in light and dark theme and in a narrow window (user checks) | done |

Stages 3 and 4 touch the same adapters; they may be combined if the user agrees.

## Open decisions
- Stage 3 follow-ups (still open):
  - Stop does not stop billing for every provider (e.g. Google, per OpenRouter docs).
  - uvicorn: Stop detection relies on ASGI spec 2.3 (Starlette 0.50); re-test Stop after any uvicorn upgrade (spec 2.4 risk).
- Z.ai usage in streaming is unverified (`include_usage` is off for zai); its cost and tokens are not confirmed.
- `data/models.json` supports one flat price per model (no peak or long-context tiers).
- The `tests_gate` hook calls `uv`, which is not on the Claude app's PATH until the app restarts.
- On Windows PowerShell use `npm.cmd` if script execution is disabled.
- A new run may overlap a previous run that is still saving if it does not close within `CLOSE_TIMEOUT` (single user, accepted).

## Decisions
- Google in direct mode: use Google's OpenAI-compatible endpoint via OpenAICompatProvider (user, 2026-12-11). Fall back to a separate adapter only if usage reporting or streaming turns out incomplete; ask the user first.
- Providers deepseek, zai and moonshot added for direct mode (user).
- `answer_length` default `normal` (`off` | `normal` | `tight`); Stage 1 only, read once per run.
- Stage 2 evaluations are short (1-3 sentences); length and style are not rewarded; the FINAL RANKING format is unchanged.
- Chairman sees the letter-to-model mapping and the aggregate ranking when Stage 2 ran (anonymous labels stay for rankers).
- Personas are in English; four starters (Skeptic, Engineer, Marketer, User advocate) are seeded once (`personas_seeded`), editable and deletable.
- Deleting a persona that is used clears it in the presets and the active council (members keep no persona).
- The message snapshot stores the persona name and prompt, so a saved answer shows how it was generated.
- Conversations are created on the first send (no empty conversations saved). Changed in stage 7.
- Stage 7 scope chosen by the user (all must/should/nice items). Not in stage 7: export, model statistics, retry of a failed member (spec out of scope / v2).
- Token saving not done (possible later): reasoning effort per stage, history trimming, prompt caching (needs cached-token cost accounting first).
- `KEY_MODE` env var is only the first-run default of `settings.key_mode`; `data/settings.json` is the source of truth (stage 5).
- Direct model ids and prices come from `data/models.json` (git-ignored; seeded from `backend/models.default.json`, which has ids and prices).
- Hooks run with the full path to Python 3.13 (`python` is not on PATH).
- `data/settings.json` holds key mode, currency, theme, presets, default preset, personas (stage 6) and `exchange_rate`; unknown keys are kept.
- Display currency (USD/PLN) is in `data/settings.json`; the old localStorage value is migrated once.
- Missing usage is recorded as `unknown`; no cost is invented.
- Monthly total is shown in the top bar and in the Settings modal.
- Direct prices are in `data/models.json` AND the committed seed `backend/models.default.json` (official pages 2026-12-12; DeepSeek uses the off-peak price, peak is 2x).
- One global active council (not per conversation), loaded from the default preset. Direct-mode members without a key are greyed out and skipped; sending needs 2+ available members and an available chairman.
- `DELETE /api/conversations/{id}` added (spec endpoint).
- The title model stays in `config.py` (not in the UI).
- No hard member cap; the UI warns above 6.
- Preset ids are generated by the frontend; the backend checks they are unique.
- App name "Agora" in the UI only (title, headings, icon); the repo stays llm-council and internal keys (`council.*`) are unchanged.
- Desktop launcher via PowerShell and Edge app mode (`scripts/`); no new dependencies.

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
- Stage 3: token streaming
  - `CouncilRun` (`backend/run.py`): one task per question outside the request scope, cancelled on disconnect or Stop, saves exactly once (complete / cancelled / error)
  - Stop saves the partial result (status `cancelled`)
  - `member_delta`, `member_complete`, `member_error` events; live rendering with status dots and collapsible stages 1-2
  - Follow-up questions with conversation history (complete exchanges only); title generated while the title is default
  - Labels shuffled per run; stage 2 skipped under 2 answers (`stage2_skipped`)
  - Crash placeholder shown for a question whose answer was never saved
  - Storage: RLock around read-modify-write; atomic writes with retry on Windows
  - `aclosing` for SSE parsers; adapter cancellation test with a mock transport, no network
  - 110 tests (mocks only); `npm run build` and `npm run lint` pass
  - Live check passed (user): all stage-1 tabs stream at once; Stop saves the partial result; history, collapse and status dots work
- Stage 4: costs
  - Usage record per call: `{member_id, stage 1|2|3|"title", provider (actually called), model, input_tokens, output_tokens, cost_usd, cost_source provider|estimated|unknown}`; the title is its own stage
  - Saved on the assistant message (`usage`, `created_at`); terminal `complete` and `error` events carry the usage
  - `pricing.py`: API cost, then the `data/models.json` price (direct mode), then the OpenRouter catalog cache (24 h, prefetched at run start, finalize waits max 3 s, skipped on cancel), then unknown
  - `data/models.json` seeded from `backend/models.default.json`; `DIRECT_MODEL_IDS` removed from `config.py`
  - Minimal `data/settings.json` (`exchange_rate`; unknown keys kept)
  - NBP table A USD/PLN rate on startup and on refresh; last saved rate shown as stale on failure
  - `GET /api/exchange-rate`, `POST /api/exchange-rate/refresh`, `GET /api/usage/summary`
  - Cost badges per message and conversation (per-stage breakdown); top bar with USD/PLN switch, rate, refresh and month total
  - Title update failure no longer blocks saving the answer; tab buttons keyed by `member_id`
  - Test isolation (`tests/conftest.py`): temp data paths, real HTTP blocked
  - 174 tests (mocks only); `npm run build` and `npm run lint` pass
  - Live check passed (user): the message cost matches the OpenRouter dashboard; PLN conversion OK; exchange rate visible in the top bar
- Stage 5: council in UI
  - `data/settings.json`: key mode, presets, default preset, currency, theme, personas (stored as given), exchange rate; seeded at startup
  - `GET/PUT /api/settings`, `GET /api/models`, `POST /api/providers/check` (free list-models call per provider, only on click), `DELETE /api/conversations/{id}`
  - Council sent with each question (`council` in the stream body); validated before saving; the server assigns ids and labels; absent = default preset
  - Key mode snapshot per run (no mixed mode); conversation ids validated in one place (path traversal)
  - Global active council: CouncilBar (presets, member chips, chairman, save as preset), searchable model list with prices, unavailable members skipped, send guard
  - Settings modal: Council, Personas (placeholder), Keys; light/dark theme via CSS variables; currency in settings
  - New conversation reused an empty one (replaced in stage 7); app icon and title
  - 239 tests (mocks only); `npm run build` and `npm run lint` pass
  - Live check passed (user)
- Token saving (between stages 5 and 6)
  - `answer_length` setting (`off` | `normal` default | `tight`) in `data/settings.json`, validated in PUT; Stage 1 system instruction only; Settings modal Council tab control
  - Each run snapshots `answer_length`
  - Stage 2 evaluations in 1-3 sentences; length and style not rewarded
  - Chairman sees `Response <letter> (<label>)` and the aggregate ranking; answers in the question's language
  - 265 tests (mocks only); `npm run build` and `npm run lint` pass
  - Live check passed (user)
- Stage 6: personas
  - Personas in `data/settings.json`: `{id, name, system_prompt}`, max 30, unique ids; validated in PUT (400)
  - Four English starters seeded once at startup (`personas_seeded`); `GET /api/personas/defaults` for "Restore starters"
  - Persona per member (`persona_id`); unknown persona in a stream body -> 400 before saving; deleting a used persona clears it in presets and the active council
  - Stage 1 system = persona prompt + answer-length instruction; Stage 2 unchanged and anonymous; chairman sees persona names (note line)
  - Labels `<model> - <Persona>` with ` #N` on the full label; snapshot member keeps persona name and prompt
  - Settings > Personas tab (add, edit, delete, restore starters); persona select in the council bar; persona name and collapsed prompt in Stage 1
  - 308 tests (mocks only); `npm run build` and `npm run lint` pass
  - Live check passed (user): same model with two personas gives clearly different answers
- Stage 7: UI polish (added by the user)
  - Narrow window (below 760px): sidebar becomes a drawer opened with the menu button; `100dvh` layout
  - Dialogs: `useDialogFocus` (Escape, focus trap, focus return with fallback, dialog stack); in-app `ConfirmDialog` / `useConfirm` replaces `window.confirm`
  - Visible focus ring; accessible tabs (`TabBar`: tablist/tab/tabpanel, arrow keys) for stage and settings tabs
  - Contrast fixes: text and accent-button color variables, light and dark
  - Load errors with Retry (`LoadError`, `loadStatus.js`); failed theme or currency save reverts with a notice
  - Typing is possible once the answer is done, while the title loads (Send waits for the stream end)
  - Jump to latest: centered pill, shown more than 120 px above the bottom
  - Cost per member in tab tooltips; IME Enter guards
  - Copy button on code blocks (`Markdown.jsx`)
  - Sidebar search and date groups (Today, Yesterday, Earlier this week, Older)
  - Keyboard shortcuts: Alt+N, Ctrl+K, Esc (only without open dialogs)
  - Conversation saved only on the first message (draft until then; a rejected first send removes it)
  - Live check passed (user): "reszta działa"
- npm audit fix (after stage 7): 18 vulnerabilities fixed without breaking upgrades (vite 7.3.8, transitive patches); npm audit reports 0; live check passed (user)
- Agora: desktop launcher and rename (after stage 7)
  - `scripts/launch.ps1`: builds the frontend when stale, starts backend and UI hidden, opens Edge in app mode (profile `data/app-profile`), stops its servers when the window closes; logs in `data/logs`; mutex against a double start; falls back to the default browser
  - `scripts/stop.ps1` (stops only repo processes on 8001 and 5173), `scripts/make-icon.ps1` (icon.png to `agora-v2.ico`), `scripts/create-shortcut.ps1` (Desktop "Agora.lnk")
  - App renamed to Agora in the UI (title, headings, favicon `icon.png?v=2`); new icon
  - Live check passed (user)
- Follow-ups after Agora: message-order race fixed (answers saved after their own question via question id); new-conversation shortcut Alt+N; 312 tests; live check passed (user)
