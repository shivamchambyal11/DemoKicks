from typing import Optional

from pydantic import BaseModel, Field

from src.config import settings


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=settings.guard_max_question_chars)
    session_id: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


class ApproveRequest(BaseModel):
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    approve: bool


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    status: str = "done"  # "done" | "pending_approval"
    sources: list[str] = []
    route: str = "agent"
    needs_human: bool = False
    reason: Optional[str] = None