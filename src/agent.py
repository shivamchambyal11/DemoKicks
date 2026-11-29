"""LangGraph agent: order status + cancel/refund requests with human approval.

Facts and eligibility are deterministic (tools.py / actions.py). The LLM is only used for
FAQ/policy questions (RAG) and never touches orders.

CLI:  python -m src.agent
"""
from __future__ import annotations

import logging
import sys
from dataclasses import asdict, dataclass, field
from datetime import date
from functools import lru_cache
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src.actions import (
    apply_approved,
    build_request,
    check_cancel,
    check_refund,
    detect_action_intent,
    log_action,
)
from src.config import settings, setup_logging
from src.tools import (
    ASK_EMAIL,
    ASK_ORDER_ID,
    LOCKED,
    NOT_FOUND,
    SUPPORT_EMAIL,
    OrderFlow,
    ToolError,
    _mask,
    extract_email,
    extract_order_id,
    handle_order_message,
    lookup_order,
)

logger = logging.getLogger(__name__)

WAITING = "I've sent your {action} request for order {order_id} to our team for review. I'll update you here once it's decided."
APPROVED = {
    "cancel": "Your cancellation was approved. Order {order_id} is now cancelled.",
    "refund": "Your refund request for order {order_id} was approved by our team.",
}
REJECTED = (
    "Our team reviewed your {action} request for order {order_id} and couldn't approve it. "
    f"Please email {SUPPORT_EMAIL} and a human agent will help you."
)
DB_DOWN = f"Sorry, I can't look up orders right now. Please email {SUPPORT_EMAIL}."


class AgentState(TypedDict, total=False):
    message: str          # latest customer message
    flow: dict            # OrderFlow as a dict (order id / email / failed attempts)
    intent: str | None    # "cancel" | "refund" while an action is in progress
    request: dict | None  # the proposed action waiting for approval
    decision: dict | None
    reply: str
    route: str
    next_step: str
    handled: bool
    sources: list[str]
    needs_human: bool
    reason: str | None


def _flow(state: AgentState) -> OrderFlow:
    return OrderFlow(**(state.get("flow") or {}))


# --------------------------------------------------------------------------- #
# Nodes
# --------------------------------------------------------------------------- #
_NO_FAQ = {"sources": [], "needs_human": False, "reason": None}  # reset every turn


def classify(state: AgentState) -> dict:
    text = state["message"].strip()
    detected = detect_action_intent(text)
    if detected:
        return {**_NO_FAQ, "route": "action", "intent": detected, "request": None, "decision": None}
    if state.get("intent") and (extract_order_id(text) or extract_email(text)):
        return {**_NO_FAQ, "route": "action"}  # customer is answering our "order number / email?" question
    return {**_NO_FAQ, "route": "status", "intent": None, "request": None, "decision": None}

def status_node(state: AgentState) -> dict:
    try:
        res = handle_order_message(state["message"], _flow(state), today=date.today())
    except ToolError as exc:
        logger.error("%s", exc)
        return {"handled": True, "reply": DB_DOWN}
    return {"handled": res.handled, "flow": asdict(res.flow), "reply": res.text}


def collect(state: AgentState) -> dict:
    """Verify the customer (order id + email), then check eligibility."""
    text, intent, flow = state["message"], state["intent"], _flow(state)

    if flow.failed >= settings.max_failed_lookups:
        return {"reply": LOCKED, "intent": None, "next_step": "end"}

    order_id = extract_order_id(text) or flow.order_id
    email = extract_email(text) or flow.email
    if not order_id:
        return {"reply": ASK_ORDER_ID, "flow": asdict(OrderFlow(email=email, failed=flow.failed)), "next_step": "end"}
    if not email:
        return {"reply": ASK_EMAIL, "flow": asdict(OrderFlow(order_id=order_id, failed=flow.failed)), "next_step": "end"}

    try:
        order = lookup_order(order_id, email)
    except ToolError as exc:
        logger.error("%s", exc)
        return {"reply": DB_DOWN, "intent": None, "next_step": "end"}

    if order is None:
        failed = flow.failed + 1
        left = settings.max_failed_lookups - failed
        logger.info("Action lookup failed: %s / %s (failure %d)", order_id, _mask(email), failed)
        if left <= 0:
            return {"reply": LOCKED, "intent": None, "flow": asdict(OrderFlow(failed=failed)), "next_step": "end"}
        plural = "attempt" if left == 1 else "attempts"
        return {"reply": f"{NOT_FOUND} ({left} {plural} left.)", "flow": asdict(OrderFlow(failed=failed)), "next_step": "end"}

    verdict = check_cancel(order) if intent == "cancel" else check_refund(order, date.today())
    clean_flow = asdict(OrderFlow(failed=flow.failed))
    if not verdict.ok:
        return {"reply": verdict.message, "intent": None, "flow": clean_flow, "next_step": "end"}
    return {"request": build_request(intent, order), "flow": clean_flow, "next_step": "approval"}


def approval(state: AgentState) -> dict:
    """Pauses the graph. Resumes with Command(resume={"approve": True/False})."""
    decision = interrupt({"type": "approval_request", **state["request"]})
    return {"decision": decision if isinstance(decision, dict) else {"approve": bool(decision)}}


def execute(state: AgentState, config: RunnableConfig) -> dict:
    req = state["request"]
    approved = bool((state.get("decision") or {}).get("approve"))
    thread_id = (config.get("configurable") or {}).get("thread_id")
    log_action(req, approved, thread_id)
    if approved:
        apply_approved(req)
        reply = APPROVED[req["action"]].format(order_id=req["order_id"])
    else:
        word = "cancellation" if req["action"] == "cancel" else "refund"
        reply = REJECTED.format(action=word, order_id=req["order_id"])
    return {"reply": reply, "intent": None, "request": None, "decision": None}


def fallback(state: AgentState) -> dict:
    """FAQ / policy questions: guarded RAG (distance check, citations, human handoff)."""
    from src import guard  # lazy import: loads the embedding model only when needed

    try:
        r = guard.respond(state["message"])
    except (RuntimeError, ValueError) as exc:  # e.g. the vector index is empty
        logger.error("Guarded FAQ answer failed: %s", exc)
        return {"reply": guard.ERROR_MESSAGE, "sources": [], "needs_human": True, "reason": "error"}

    sources: list[str] = []
    for p in r.sources:  # widget shows plain strings; dedupe, keep order
        label = p.section or p.source
        if label not in sources:
            sources.append(label)
    return {"reply": r.text, "sources": sources, "needs_human": r.needs_human, "reason": r.reason}


# --------------------------------------------------------------------------- #
# Graph
# --------------------------------------------------------------------------- #
def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("classify", classify)
    g.add_node("status", status_node)
    g.add_node("collect", collect)
    g.add_node("approval", approval)
    g.add_node("execute", execute)
    g.add_node("fallback", fallback)

    g.add_edge(START, "classify")
    g.add_conditional_edges("classify", lambda s: s["route"], {"status": "status", "action": "collect"})
    g.add_conditional_edges("status", lambda s: "end" if s["handled"] else "fallback", {"end": END, "fallback": "fallback"})
    g.add_conditional_edges("collect", lambda s: s["next_step"], {"approval": "approval", "end": END})
    g.add_edge("approval", "execute")
    g.add_edge("execute", END)
    g.add_edge("fallback", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


@lru_cache(maxsize=1)
def get_graph():
    return build_graph()


# --------------------------------------------------------------------------- #
# Public API (this is what FastAPI will call)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TurnResult:
    reply: str
    status: str                  # "done" | "pending_approval"
    pending: dict | None = None  # what the store owner has to approve
    sources: list[str] = field(default_factory=list)
    needs_human: bool = False
    reason: str | None = None


def _done(out: dict) -> TurnResult:
    return TurnResult(out["reply"], "done", None, out.get("sources", []), bool(out.get("needs_human")), out.get("reason"))

def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _pending(thread_id: str) -> dict | None:
    snap = get_graph().get_state(_config(thread_id))
    return snap.values.get("request") if snap.next else None


def _waiting(req: dict) -> TurnResult:
    return TurnResult(WAITING.format(action=req["action"], order_id=req["order_id"]), "pending_approval", req)


def chat_turn(thread_id: str, message: str) -> TurnResult:
    req = _pending(thread_id)
    if req:  # still waiting for the store owner: don't start a new run on this thread
        return _waiting(req)
    out = get_graph().invoke({"message": message}, _config(thread_id))
    req = _pending(thread_id)
    if req:
        return _waiting(req)
    return _done(out)


def decide(thread_id: str, approve: bool) -> TurnResult:
    if not _pending(thread_id):
        raise ValueError("Nothing is waiting for approval on this thread.")
    out = get_graph().invoke(Command(resume={"approve": approve}), _config(thread_id))
    return _done(out)


# --------------------------------------------------------------------------- #
# CLI: you play both the customer and the store owner
# --------------------------------------------------------------------------- #
def main() -> int:
    setup_logging()
    thread = "cli"
    print("DemoKicks agent. Empty line to quit.")
    try:
        while text := input("\nYou: ").strip():
            res = chat_turn(thread, text)
            print(f"\nBot: {res.reply}")
            if res.status == "pending_approval":
                print(f"\n[STORE OWNER] approval needed: {res.pending}")
                ok = input("[STORE OWNER] approve? (y/n): ").strip().lower() == "y"
                print(f"\nBot: {decide(thread, ok).reply}")
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())