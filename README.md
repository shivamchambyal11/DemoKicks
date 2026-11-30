# DemoKicks Support Agent

AI customer-support assistant for an online shoe store. It answers policy questions from the
store's own docs, checks order status, and handles cancel/refund requests with a human approval step.

## What it does
- **FAQ / policy answers (RAG):** retrieval over store docs, answers must cite a source, otherwise it hands off to a human.
- **Order status:** verified lookup (order number + email), deterministic replies, lockout after 3 failed attempts.
- **Cancel / refund requests:** eligibility rules are code, not LLM. Every action waits for store-owner approval (LangGraph `interrupt`).
- **Admin page:** store owner sees pending requests and approves or rejects.

## Architecture
React widget -> FastAPI -> LangGraph agent (classify -> status | action -> approval -> execute | FAQ guard)

## Evaluation
End-to-end suite: `python evals/agent_eval.py`

| Category | Passed |
|---|---|
| actions / security / order status | <N>/<N> |
| FAQ answered with sources | <N>/<N> |
| FAQ handoff (off-topic / unanswerable) | <N>/<N> |

Honest note: this is a small, hand-written suite (<N> cases), so it catches regressions
but is not a production-accuracy claim.

## Design decisions
- The LLM never writes order facts or decides eligibility. Everything about orders is deterministic.
- Hallucination guard: distance check -> citation check -> human handoff.
- Widget key and admin key are separate; approvals need the admin key.

## Run locally
(backend, widget, admin commands here)