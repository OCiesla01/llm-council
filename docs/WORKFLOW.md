# LLM Council fork - working rules

Personal, local, single-user fork of karpathy/llm-council with: two key modes (OpenRouter / direct), council and chairman chosen in the UI, personas, token streaming, cost counter (USD/PLN).
- Full spec (Polish): `docs/DESIGN.pl.md` (PDF: `docs/DESIGN.pl.pdf`). It is the source of truth; when code and spec disagree, ask the user.
- Current state: `docs/STATUS.md` - read it at the start of every session.

## Language
- Talk to the user in Polish.
- Code, comments, commit messages and new docs in English.

## Rules
- **One stage = one commit.** A stage is done only when its "done when" criterion in STATUS.md is met and tests pass.
- Work on the current stage only. Out of scope for v1 (spec, "Poza zakresem v1") stays out.
- Run the backend from the repo root: `uv run python -m backend.main`. When ports change, update `backend/main.py` and `frontend/src/api.js` together.
- Unit tests are required for: ranking parsing, average position, token-to-cost conversion. Providers are tested with a mock stream - never with real API calls.
- **No real API calls by agents.** Real keys cost money; live checks against providers are done by the user. A hook blocks shell commands to provider hosts.
- Keys only in `.env` and backend memory. Never in `data/`, logs, error messages, the frontend, or any endpoint. Agents never read `.env*` (hook).
- Backend listens on 127.0.0.1; CORS only http://localhost:5173. `data/` and `.env` stay git-ignored.
- One failing council member never stops the others.
