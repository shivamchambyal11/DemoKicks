import logging
import os
import secrets
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from src.agent import chat_turn, decide
from src.config import setup_logging

from .schemas import ApproveRequest, ChatRequest, ChatResponse

load_dotenv()
setup_logging()
logger = logging.getLogger(__name__)

API_KEY = os.getenv("API_KEY", "")
ADMIN_KEY = os.getenv("ADMIN_KEY", "")

app = FastAPI(title="Support Agent API")

# Local dev only: any localhost / 127.0.0.1 port. In production the widget is served by
# FastAPI itself (same origin), so no CORS is needed there.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory (restart pe reset). Baad mein DB mein jayega.
PENDING: dict[str, dict] = {}   # session_id -> request waiting for the store owner
DECIDED: dict[str, str] = {}    # session_id -> final reply the customer has not seen yet


def _valid(given: str, expected: str) -> bool:
    return bool(expected) and secrets.compare_digest(given, expected)


def check_key(x_api_key: str = Header(default="")):
    if not _valid(x_api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key")


def check_admin(x_admin_key: str = Header(default="")):
    if not _valid(x_admin_key, ADMIN_KEY):
        raise HTTPException(status_code=401, detail="Invalid admin key")


@app.get("/health")
def health():
    return {"status": "ok"}


router = APIRouter(prefix="/api")


# ---------------- customer (widget) ----------------
@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(check_key)])
def chat(req: ChatRequest):
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Empty message")
    session_id = req.session_id or uuid.uuid4().hex
    try:
        res = chat_turn(session_id, message)
    except Exception:
        logger.exception("Agent failed")
        raise HTTPException(status_code=500, detail="Agent error")
    if res.status == "pending_approval":
        PENDING[session_id] = res.pending
    # pending ka detail customer ko nahi bhejte, wo sirf admin ke liye hai
    return ChatResponse(
        session_id=session_id,
        reply=res.reply,
        status=res.status,
        sources=res.sources,
        needs_human=res.needs_human,
        reason=res.reason,
    )


@router.get("/status/{session_id}", dependencies=[Depends(check_key)])
def status(session_id: str):
    """Widget isko poll karta hai jab tak approval pending hai."""
    if session_id in PENDING:
        return {"status": "pending_approval"}
    if session_id in DECIDED:
        return {"status": "done", "reply": DECIDED.pop(session_id)}
    return {"status": "idle"}


# ---------------- store owner (admin) ----------------
@router.get("/pending", dependencies=[Depends(check_admin)])
def pending():
    return [{"session_id": s, **r} for s, r in PENDING.items()]


@router.post("/approve", response_model=ChatResponse, dependencies=[Depends(check_admin)])
def approve(req: ApproveRequest):
    try:
        res = decide(req.session_id, req.approve)
    except ValueError:
        raise HTTPException(status_code=404, detail="Nothing pending for this session")
    PENDING.pop(req.session_id, None)
    DECIDED[req.session_id] = res.reply
    return ChatResponse(session_id=req.session_id, reply=res.reply, status=res.status)


app.include_router(router)

# Serve the built widget (web/dist) at "/" and the admin page at /admin.html.
# This mount must stay LAST, otherwise it would shadow the routes above.
DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="web")
else:
    logger.warning("web/dist not found: run `npm run build` in web/ to serve the widget from FastAPI")