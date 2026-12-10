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
- `TITLE_MODEL`: model used for conversation titles.
- Uses environment variable `OPENROUTER_API_KEY` from `.env`
- Backend runs on **port 8001** (NOT 8000 - user had another app on 8000), bound to 127.0.0.1

**`openrouter.py`**
- `query_model_with_error()`: Single async call, returns `(response, error)`
- `query_model()`: Wrapper that returns only the response (or None)
- `query_models_parallel()`: Parallel calls via `asyncio.gather()`; returns a list aligned with the input models as `(response, error)` tuples
- Errors come from `safe_error_message()` (e.g. "HTTP 429 ...", "Timeout"); never request headers, URLs or bodies
- Graceful degradation: a failed member gets an error entry, the others continue

**`council.py`** - The Core Logic (works on members, results keyed by `member_id`)
- `stage1_collect_responses()`: Parallel queries to all members; entries `{member_id, content, error}`
- `stage2_collect_rankings()`:
  - Only members that answered Stage 1 rank; successful answers get bare labels "A, B, C, etc."
  - Creates `label_to_member` mapping (e.g. `{"A": "m2"}`) for de-anonymization
  - Prompts models to evaluate and rank (with strict format requirements)
  - Returns tuple: (rankings_list, label_to_member_dict)
  - Each ranking is `{member_id, content, parsed_ranking, error}`; `parsed_ranking` holds bare letters
- `stage3_synthesize_final()`: Chairman synthesizes from successful responses + rankings; result has `member_id: "chairman"`
- `parse_ranking_from_text()`: Extracts "FINAL RANKING:" section, handles both numbered lists and plain format
- `calculate_aggregate_rankings()`: Returns `[{member_id, avg_position, votes}]` sorted best first

**`storage.py`**
- JSON-based conversation storage in `data/conversations/`
- Each conversation: `{id, created_at, title, messages[]}`
- Assistant messages contain: `{role, council, stage1, stage2, stage3, label_to_member, aggregate_rankings}`
- `council` is the snapshot used for that message: `{members, chairman}`. Metadata is persisted, so it is visible after a page refresh.

**`main.py`**
- FastAPI app with CORS enabled only for http://localhost:5173
- Streaming endpoint only: POST `/api/conversations/{id}/message/stream` (SSE). The old non-streaming POST `/api/conversations/{id}/message` was removed.
- Stage events carry metadata: `stage1_complete` has `council`; `stage2_complete` has `label_to_member` and `aggregate_rankings`
- Storage calls run via `asyncio.to_thread` so file I/O does not block the event loop

### Frontend Structure (`frontend/src/`)

**`App.jsx`**
- Main orchestration: manages conversations list and current conversation
- Handles message sending and metadata storage
- Metadata (`council`, `label_to_member`, `aggregate_rankings`) is stored on the assistant message, so it survives a page refresh
- Handles old-format conversations (entries with `model`/`response`/`ranking` and no `council`) via `council.js`

**`council.js`**
- `resolveMember(council, memberId)`: finds a member (or the chairman) in the message's `council` snapshot
- `describeEntry(entry, council)`: normalizes a stage entry to `{label, model, content, error}`; falls back to the legacy shape

**`api.js`**
- `API_BASE` is `http://127.0.0.1:8001` (must match `backend/main.py`)

**`components/ChatInterface.jsx`**
- Multiline textarea (3 rows, resizable)
- Enter to send, Shift+Enter for new line
- User messages wrapped in markdown-content class for padding

**`components/Stage1.jsx`**
- Tab view of individual model responses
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
- Models receive: "Response A", "Response B", etc. (only successful Stage 1 answers get labels)
- Backend creates mapping of bare letters to member ids: `{"A": "m2", "B": "m5"}`
- Frontend resolves the member through the message's `council` snapshot and displays its label in **bold** for readability
- Users see explanation that original evaluation used anonymous labels
- This prevents bias while maintaining transparency

### Error Handling Philosophy
- Continue with successful responses if some models fail (graceful degradation)
- Never fail the entire request due to single model failure
- Log errors but don't expose to user unless all models fail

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
Council members and chairman are hardcoded in `backend/config.py`. The chairman can be the same model as a council member. The current chairman is `anthropic/claude-opus-5.5`.

## Common Gotchas

1. **Module Import Errors**: Always run backend as `python -m backend.main` from project root, not from backend directory
2. **CORS Issues**: Frontend must match allowed origins in `main.py` CORS middleware
3. **Ranking Parse Failures**: If models don't follow format, fallback regex extracts any "Response X" patterns in order
4. **Old Conversations**: Conversations saved before stage 1 lack `council` and `label_to_member`; `council.js` falls back to the legacy shape

## Future Enhancement Ideas

- Configurable council/chairman via UI instead of config file
- Streaming responses instead of batch loading
- Export conversations to markdown/PDF
- Model performance analytics over time
- Custom ranking criteria (not just accuracy/insight)
- Support for reasoning models (o1, etc.) with special handling

## Testing Notes

Tests live in `tests/`. Run `uv run pytest -q` from the repo root. Tests use mocks only; never add tests that call real providers.

## Data Flow Summary

```
User Query
    ↓
Stage 1: Parallel queries → [individual responses]
    ↓
Stage 2: Anonymize → Parallel ranking queries → [evaluations + parsed rankings]
    ↓
Aggregate Rankings Calculation → [sorted by avg position]
    ↓
Stage 3: Chairman synthesis with full context
    ↓
Return (SSE events): stage1/2/3 results, with council, label_to_member and aggregate_rankings in metadata
    ↓
Frontend: Display with tabs + validation UI
```

The entire flow is async/parallel where possible to minimize latency.
