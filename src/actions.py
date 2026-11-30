"""Cancel / refund requests: deterministic eligibility rules, request building, audit log.

Same philosophy as tools.py: the LLM never decides who is eligible for what.
apply_approved() is the single place that will call Shopify later.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone

from src.config import ROOT_DIR
from src.tools import (  # a few private helpers are reused on purpose: one source of truth for policy
    SUPPORT_EMAIL,
    WARRANTY_MONTHS,
    _add_months,
    _fmt_date,
    _orders,
    _parse_date,
    return_deadline,
)

logger = logging.getLogger(__name__)

ACTIONS_LOG = ROOT_DIR / "data" / "actions.jsonl"

# --------------------------------------------------------------------------- #
# Intent detection
# Narrow on purpose: "Can I cancel my order?" is a policy question (RAG),
# "Please cancel my order" / "I want to cancel" is an action request.
# --------------------------------------------------------------------------- #
_ORDER = r"(?:order|package|parcel|shipment)"
_LEAD = r"(?:^|\bplease\s+|\bcan\s+you\s+|\bcould\s+you\s+|\bwould\s+you\s+)"
_WANT = r"\bi\s+(?:want|need|would\s+like)\s+"

CANCEL_RE = re.compile(
    rf"{_WANT}to\s+cancel\b"
    rf"|{_LEAD}cancel\s+(?:(?:my|the)\s+{_ORDER}|dk\d{{4}})\b",
    re.IGNORECASE,
)
REFUND_RE = re.compile(
    rf"{_WANT}(?:a\s+refund|my\s+money\s+back|to\s+return|to\s+get\s+a\s+refund)\b"
    rf"|{_LEAD}(?:refund|return)\s+(?:(?:my|the)\s+{_ORDER}|dk\d{{4}})\b",
    re.IGNORECASE,
)


_ASKING = re.compile(r"\b(?:please|can\s+you|could\s+you|would\s+you)\b", re.IGNORECASE)


def detect_action_intent(text: str) -> str | None:
    text = text.strip()
    if text.endswith("?") and not _ASKING.search(text):
        return None  # "What if I want to return my order...?" is a question, not a request
    if CANCEL_RE.search(text):
        return "cancel"
    if REFUND_RE.search(text):
        return "refund"
    return None

# --------------------------------------------------------------------------- #
# Eligibility
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Eligibility:
    ok: bool
    message: str = ""  # customer-facing explanation when not ok


def refundable_items(order: dict) -> list[dict]:
    return [i for i in order.get("items", []) if not i.get("final_sale")]


def check_cancel(order: dict) -> Eligibility:
    status = str(order.get("status", "")).lower()
    if status == "processing":
        return Eligibility(True)
    messages = {
        "shipped": "This order has already shipped, so it can no longer be cancelled. "
                   "Once it arrives you can start a return if needed.",
        "delivered": "This order was already delivered, so it can't be cancelled. "
                     "If you'd like to send it back, tell me and I can check whether it's eligible for a refund.",
        "cancelled": "This order is already cancelled.",
        "return_received": "We've already received a return for this order, so there is nothing to cancel.",
    }
    return Eligibility(False, messages.get(status, f"I can't cancel this order automatically. Please email {SUPPORT_EMAIL}."))


def check_refund(order: dict, today: date) -> Eligibility:
    status = str(order.get("status", "")).lower()

    if status == "delivered":
        delivered = _parse_date(order.get("delivered_date"))
        if not delivered:
            return Eligibility(False, f"I can't verify the delivery date for this order. Please email {SUPPORT_EMAIL}.")
        deadline = return_deadline(delivered)
        if today > deadline:
            msg = f"The return window for this order closed on {_fmt_date(deadline)}."
            warranty_end = _add_months(delivered, WARRANTY_MONTHS)
            if today <= warranty_end:
                msg += (f" Manufacturing defects are still covered by our warranty until {_fmt_date(warranty_end)}. "
                        f"Email {SUPPORT_EMAIL} with photos of the issue.")
            return Eligibility(False, msg)
        if not refundable_items(order):
            return Eligibility(
                False,
                "All items in this order are Final Sale, so they can't be returned. "
                f"A manufacturing defect is still covered by our warranty: email {SUPPORT_EMAIL}.",
            )
        return Eligibility(True)

    if status == "processing":
        return Eligibility(False, "This order hasn't shipped yet, so there is nothing to refund. "
                                  "If you'd like, I can request a cancellation instead.")
    if status == "shipped":
        return Eligibility(False, "This order is still on its way. Once it arrives you can request a return and refund.")
    if status == "cancelled":
        if order.get("refund_status") == "refunded":
            return Eligibility(False, "This order was cancelled and has already been refunded.")
        return Eligibility(False, f"This order is cancelled. If you were charged, please email {SUPPORT_EMAIL}.")
    if status == "return_received":
        if order.get("refund_status") == "approved":
            return Eligibility(False, "Your refund for this order has already been approved.")
        return Eligibility(False, "We are still inspecting your return. This takes up to 2 business days.")
    return Eligibility(False, f"I can't process this automatically. Please email {SUPPORT_EMAIL}.")


# --------------------------------------------------------------------------- #
# Request, side effect, audit log
# --------------------------------------------------------------------------- #
def build_request(intent: str, order: dict) -> dict:
    """What the store owner sees on the approval screen. No email address in here."""
    items = order.get("items", []) if intent == "cancel" else refundable_items(order)
    return {
        "action": intent,
        "order_id": order["order_id"],
        "customer": order.get("customer_name", ""),
        "items": [f"{i.get('name', 'Item')} ({i.get('size', '?')}) x{i.get('quantity', 1)}" for i in items],
    }


def apply_approved(request: dict) -> None:
    """Mock 'write to the store'. In-memory only (resets on restart); the audit log is what persists.
    Later this function calls the Shopify API instead."""
    order = _orders().get(str(request["order_id"]).upper())
    if not order:
        return
    if request["action"] == "cancel":
        order["status"] = "cancelled"
    elif request["action"] == "refund":
        order["refund_status"] = "approved"


def log_action(request: dict, approved: bool, thread_id: str | None = None) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "thread_id": thread_id,
        "order_id": request["order_id"],
        "action": request["action"],
        "approved": approved,
    }
    ACTIONS_LOG.parent.mkdir(parents=True, exist_ok=True)
    with ACTIONS_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    logger.info("Action %s on %s: %s", request["action"], request["order_id"], "approved" if approved else "rejected")