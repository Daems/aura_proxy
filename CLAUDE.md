# CLAUDE.md — aura_proxy

AI assistant guidance for the **aura_proxy** repository. Read this before making any changes.

---

## Project Overview

**aura_proxy** is a FastAPI-based proxy service that sits in front of OpenAI's chat API and enforces per-session _integrity scoring_. Each session starts with 100 integrity points; every request degrades integrity by a random amount. Once integrity hits 0 the session is permanently blocked (status `COLLAPSED`).

Deployed on **Render.com** (free tier).

---

## Repository Layout

```
aura_proxy/
├── main.py                # Entire application — FastAPI app, models, state, routes
├── test_main.py           # Pytest suite (12 tests, no live OpenAI calls)
├── requirements.txt       # Pinned production dependencies
├── requirements-dev.txt   # Test-only dependencies (pytest, httpx)
├── start.sh               # Uvicorn startup script used by Render
├── render.yaml            # Render deployment configuration
├── .gitignore             # Python / venv / IDE ignores
└── README.md              # One-line project description
```

There are **no sub-packages, no migrations, and no database**.

---

## Tech Stack

| Layer | Choice | Version |
|---|---|---|
| Language | Python | 3.x |
| Web framework | FastAPI | 0.115.0 |
| ASGI server | Uvicorn (standard) | 0.30.6 |
| Validation | Pydantic v2 | 2.9.2 |
| LLM client | openai | 1.57.4 |

---

## Architecture

### State management

Session state is stored **in-memory** in the module-level dict `SESSIONS: Dict[str, AuraState]`. There is no database or cache backend. State is lost on every process restart.

### Session lifecycle

```
New request with unknown session_id
        │
        ▼
  AuraState created  ── integrity=100.0, status="STABLE"
        │
        ▼ (each request)
  integrity -= random.uniform(1, 4)
        │
        ├── integrity > 0  → status stays "STABLE", response returned
        │
        └── integrity <= 0 → status = "COLLAPSED"
                              future requests get HTTP 403
```

### Request flow (`POST /v1/guard/chat`)

1. Look up or create `AuraState` for `session_id`.
2. Return `HTTP 403` immediately if `status == "COLLAPSED"`.
3. Apply random stress (1–4 points) via `state.degrade()`.
4. Forward `messages` to OpenAI (`client.chat.completions.create`).
5. Return `ChatResponse` with the LLM content plus current `integrity` and `status`.

---

## API Reference

### `POST /v1/guard/chat`

**Request body (`ChatRequest`):**

```json
{
  "session_id": "user-abc-123",
  "model": "gpt-4o-mini",
  "messages": [
    {"role": "user", "content": "Hello"}
  ]
}
```

- `session_id` — caller-supplied string; determines which `AuraState` is used.
- `model` — OpenAI model name; defaults to `gpt-4o-mini`.
- `messages` — standard OpenAI chat message array.

**Response body (`ChatResponse`):**

```json
{
  "id": "<uuid4>",
  "content": "<LLM reply>",
  "integrity": 83.4,
  "status": "STABLE"
}
```

- `integrity` — remaining integrity (0.0–100.0).
- `status` — `"STABLE"` or `"COLLAPSED"`.

**Error responses:**

| Code | Condition |
|---|---|
| 403 | Session is in `COLLAPSED` state |
| 5xx | OpenAI API error (bubbles up unhandled) |

### `GET /health`

Returns `{"ok": true}` — used as a liveness probe by Render.

---

## Running Locally

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Set the required environment variable
export OPENAI_API_KEY="sk-..."

# 4. Start the server
bash start.sh
# or directly:
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

The interactive API docs are available at `http://localhost:8000/docs` (Swagger UI) and `http://localhost:8000/redoc`.

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `OPENAI_API_KEY` | Yes | OpenAI API key used by the proxy |
| `PORT` | No | Server port; defaults to `8000` (set by Render automatically) |

Never commit real API keys. The `.gitignore` already excludes `.env` files.

---

## Deployment (Render)

The `render.yaml` declares a single web service:

- **Build:** `pip install -r requirements.txt`
- **Start:** `bash start.sh` (runs Uvicorn, reads `$PORT` from the environment)
- `OPENAI_API_KEY` must be set manually in the Render dashboard (marked `sync: false` so it is never stored in the YAML).

---

## Code Conventions

### Naming

- `PascalCase` — classes (`AuraState`, `ChatRequest`, `ChatResponse`, `ChatMessage`)
- `snake_case` — functions and variables (`guard_chat`, `session_id`, `degrade`)
- `UPPER_SNAKE_CASE` — module-level singletons / state (`SESSIONS`, `client`)
- Status strings are plain uppercase literals: `"STABLE"`, `"COLLAPSED"`

### Style

- **Type hints** on all function signatures and class fields (Pydantic enforces this on models).
- **No docstrings** currently; avoid adding them unless you are documenting a genuinely complex function.
- Section comments use `# ====== Section Name ======` (match existing style).
- Imports ordered: stdlib → third-party (no `isort` enforced, but follow the existing order).

### Pydantic models

All request/response bodies are Pydantic v2 `BaseModel` subclasses. When serialising a model for an external API call use `.model_dump()` (not the deprecated `.dict()`).

### Error handling

Errors from the OpenAI client are not caught — they propagate as 500 errors. If you add error handling, raise `fastapi.HTTPException` with an appropriate status code rather than returning error payloads inside a 200.

---

## Testing

Tests live in `test_main.py` and cover all critical behaviours.

**Running the tests:**

```bash
# Install test-only deps (once)
pip install -r requirements-dev.txt

# Run the full suite
pytest test_main.py -v
```

**What is tested:**

| Test | What it checks |
|---|---|
| `test_health` | `GET /health` returns `{"ok": true}` |
| `test_chat_creates_session_and_returns_response` | Happy-path response shape |
| `test_chat_custom_model_forwarded` | Custom model name reaches OpenAI client |
| `test_chat_default_model_is_gpt4o_mini` | Default model is `gpt-4o-mini` |
| `test_chat_integrity_decreases_each_request` | Integrity degrades on every call |
| `test_chat_collapsed_session_returns_403` | Pre-collapsed session → 403 |
| `test_chat_session_eventually_collapses` | Session with low integrity eventually returns 403 |
| `test_independent_sessions_have_independent_integrity` | Sessions are isolated |
| `test_aura_state_*` (4 tests) | `AuraState` unit behaviour |

**Conventions:**
- Mock `client.chat.completions.create` to avoid live OpenAI calls.
- Each test clears `SESSIONS` via the `clear_sessions` autouse fixture.
- Dev dependencies go in `requirements-dev.txt`; do not add them to `requirements.txt`.

---

## Key Constraints and Gotchas

1. **In-memory state only.** Restarting the server clears all sessions. This is intentional for the current design; do not add a database unless the requirement is explicitly stated.
2. **No authentication.** Any caller can supply any `session_id`. Do not add auth logic without a clear requirement.
3. **Stress is random.** `random.uniform(1, 4)` is applied _before_ the OpenAI call succeeds. A session can collapse even if the downstream request fails.
4. **Single file.** The entire application lives in `main.py`. Keep new code there unless the file grows substantially — do not create packages or sub-modules prematurely.
5. **Pinned dependencies.** Update versions deliberately and test locally before committing.
6. **No async OpenAI client.** The `openai.OpenAI` client is synchronous. The route handler is declared `async def` but blocks on the OpenAI call. For high concurrency, this would need switching to `openai.AsyncOpenAI`.
