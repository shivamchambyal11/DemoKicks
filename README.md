# DemoKicks Support Agent

An AI customer-support assistant for a fictional online shoe store. It answers policy questions
from the store's own docs, checks order status, and handles cancel/refund requests with a
**human approval step** before anything changes.

**Demo video:** <YOUTUBE_LINK> · **Live demo:** <HF_SPACE_LINK> · **Code:** <GITHUB_LINK>

## What it does
- **FAQ / policy answers (RAG):** retrieval over the store's docs. Every answer must cite a
  source; if retrieval is weak or the answer has no valid citation, the bot hands off to a human.
- **Order status:** verified lookup (order number + email), deterministic replies, lockout after
  3 failed attempts.
- **Cancel / refund requests:** eligibility is decided by code (order status, return window,
  final-sale items), never by the LLM. Every request waits for store-owner approval
  (LangGraph `interrupt`).
- **Admin dashboard:** the store owner sees pending requests and approves or rejects them.

## Architecture
```
React widget ──► FastAPI ──► LangGraph agent
                              ├─ classify
                              ├─ order status        (deterministic)
                              ├─ cancel/refund ─► eligibility ─► interrupt (approval) ─► execute
                              └─ FAQ ─► guard (distance check ─► LLM ─► citation check ─► human handoff)
Admin page ──► FastAPI (/api/pending, /api/approve, separate admin key)
```

## Evaluation
End-to-end suite: `python evals/agent_eval.py` (39 cases).

| Category | Passed |
|---|---|
| Cancel / refund actions | 10/10 |
| Order status | 2/2 |
| Security (lockout, approval cannot be skipped) | 2/2 |
| Adversarial (prompt injection, wrong email, double cancel, ...) | 10/10 |
| FAQ answered with sources | 9/9 |
| FAQ off-topic / unanswerable handed to a human | 6/6 |
| **Total** | **39/39** |

**Read this number honestly:** the suite is small and hand-written by the author, so it catches
regressions and obvious failures but is not a production-accuracy claim. FAQ cases call a live
LLM, so results can vary slightly between runs. Several bugs were found and fixed by this suite
(for example, valid answers being discarded because the model wrote citations with unusual
bracket characters).

## Design decisions
- **The LLM never writes order facts and never decides eligibility.** Order replies and
  cancel/refund rules are plain code, so the bot cannot invent a tracking number or approve a
  refund on its own.
- **Hallucination guard:** distance check → LLM → citation check → human handoff.
- **Two keys:** the widget uses a public key; approvals require a separate admin key.
- **Questions vs requests:** "Can I cancel my order?" goes to the policy answer;
  "Please cancel my order" starts an action.

## Run locally
```bash
# 1. Python deps and vector index
pip install -r requirements.txt
python -m src.ingest

# 2. .env in the project root
#    GROQ_API_KEY=...   API_KEY=dev-key-123   ADMIN_KEY=choose-a-secret

# 3. Backend
uvicorn src.api.main:app --port 8000

# 4. Widget (new terminal). web/.env.local:
#    VITE_API_BASE=http://localhost:8000
#    VITE_API_KEY=dev-key-123
#    VITE_USE_MOCK=false
cd web && npm install && npm run dev
```
Widget: `http://localhost:5173` · Admin: `http://localhost:5173/admin.html`

Tests and eval: `python -m pytest -q` and `python evals/agent_eval.py`

## Limitations
- Orders come from a mock JSON file, not a real store. Shopify integration is the next step.
- Pending requests and chat state live in memory and reset on restart.
- Admin login is a single shared key, which is fine for a demo and not for production.
- The LLM runs on a free-tier API, so rate limits apply.