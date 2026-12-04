"""Pydantic request models."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    display_name: str = Field(max_length=100)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class TokenRequest(BaseModel):
    token: str = Field(min_length=20, max_length=600)


class NewConversationRequest(BaseModel):
    env: str = Field(max_length=20)
    db: str = Field(max_length=20)


class SkillInvocation(BaseModel):
    skill_id: int = 0
    params: Dict[str, Any] = Field(default_factory=dict)
    none: bool = False                                  # v7.6: "answer plainly" after a skill confirmation -- no skill matching at all


class AskRequest(BaseModel):
    conversation_id: int
    skill: Optional[SkillInvocation] = None                           # v7.3: run a skill / stack with these inputs
    question: str = Field(min_length=1, max_length=8000)
    env: Optional[str] = Field(default=None, max_length=20)        # target for THIS question (may differ from earlier ones)
    db: Optional[str] = Field(default=None, max_length=20)
    document_ids: List[int] = Field(default_factory=list, max_length=500)      # a zip upload is many ids; the real cap is per conversation
    context_conversation_ids: List[int] = Field(default_factory=list, max_length=5)
    answers_for: Optional[str] = Field(default=None, max_length=32)   # set_id of the clarification questions this message answers
    thinking: Optional[str] = Field(default=None, pattern=r"^(off|check|deep|on|thinking)$")   # v7.4: this question's Thinking mode (else the chat's, then the person's, then the office default)
    memory: Optional[str] = Field(default=None, pattern=r"^(off|use|learn|on)$")                 # v7.4: this question's Memory mode


class ModesRequest(BaseModel):
    """v7.4: set the modes of a chat or the person's defaults; a null leaves that family alone, clear removes the choice."""
    thinking: Optional[str] = Field(default=None, pattern=r"^(off|check|deep|on|thinking)$")
    memory: Optional[str] = Field(default=None, pattern=r"^(off|use|learn|on)$")
    clear: bool = False


class AnswerItem(BaseModel):
    id: str = Field(max_length=24)
    choice: List[str] = Field(default_factory=list, max_length=6)
    other: Optional[str] = Field(default=None, max_length=1000)


class AnswersRequest(BaseModel):
    answers: List[AnswerItem] = Field(default_factory=list, max_length=8)
    skipped: bool = False


class FeedbackRequest(BaseModel):
    message_id: int
    rating: int = Field(ge=-1, le=1)
    comment: Optional[str] = Field(default=None, max_length=2000)


class AdminStatusRequest(BaseModel):
    status: str = Field(pattern="^(APPROVED|REJECTED|PENDING)$")


class AdminRoleRequest(BaseModel):
    role: str = Field(pattern="^(ANALYST|ADMIN)$")


class PromoteRequest(BaseModel):
    message_id: int


class EvalRunRequest(BaseModel):
    env: str = Field(min_length=1, max_length=20)
    db: str = Field(min_length=1, max_length=20)
    case_ids: List[int] = Field(default_factory=list, max_length=200)
    max_cost_usd: Optional[float] = Field(default=None, ge=0, le=50)
    max_cases: Optional[int] = Field(default=None, ge=1, le=200)


class ReplayRequest(BaseModel):
    env: str = Field(min_length=1, max_length=20)
    db: str = Field(min_length=1, max_length=20)
    engines: List[str] = Field(default_factory=lambda: ["discovery", "intent", "critics"], max_length=5)
    days: int = Field(default=30, ge=1, le=365)
    limit: int = Field(default=200, ge=1, le=500)


class SkillCreateRequest(BaseModel):
    env: str = Field(min_length=1, max_length=20)
    db: str = Field(min_length=1, max_length=20)
    definition: Dict[str, Any]
    source_message_id: Optional[int] = None
    note: Optional[str] = Field(default=None, max_length=400)


class SkillUpdateRequest(BaseModel):
    definition: Dict[str, Any]
    note: Optional[str] = Field(default=None, max_length=400)


class SkillEditRequest(BaseModel):
    instruction: str = Field(min_length=2, max_length=2000)


class SkillDraftRequest(BaseModel):
    message_id: Optional[int] = None
    text: Optional[str] = Field(default=None, max_length=4000)
    name: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=600)
    include: Optional[List[int]] = Field(default=None, max_length=12)       # v7.3.1: earlier answers of the same conversation to learn from too


class SkillRefineRequest(BaseModel):
    """One refinement of a draft (v7.3.1): make a hard-coded value an input, drop a recipe, drop a decision, or just
    list the literals. Pure: the definition goes in, the validated definition comes out; nothing is stored."""
    definition: Dict[str, Any]
    action: str = Field(pattern=r"^(literals|make_input|drop_recipe|drop_decision|validate)$")
    literal: Optional[Dict[str, Any]] = None
    name: Optional[str] = Field(default=None, max_length=40)
    type: Optional[str] = Field(default=None, max_length=10)
    step: Optional[int] = None
    index: Optional[int] = None
    key: Optional[str] = Field(default=None, max_length=200)
    env: Optional[str] = Field(default=None, max_length=20)     # v7.6: with db, the recipes are checked against that target's SQL guard
    db: Optional[str] = Field(default=None, max_length=20)


class SkillPreviewRequest(BaseModel):
    """v7.6: compile a skill with these inputs and show the plan -- nothing runs."""
    params: Dict[str, Any] = Field(default_factory=dict)
    env: Optional[str] = Field(default=None, max_length=20)
    db: Optional[str] = Field(default=None, max_length=20)


class StackRequest(BaseModel):
    env: str = Field(min_length=1, max_length=20)
    db: str = Field(min_length=1, max_length=20)
    name: str = Field(default="", max_length=120)                 # checked by the create endpoint; the wiring preview needs no name
    description: Optional[str] = Field(default=None, max_length=600)
    items: List[Dict[str, Any]] = Field(min_length=1, max_length=6)
    params: List[Dict[str, Any]] = Field(default_factory=list, max_length=8)


class ScopeRequest(BaseModel):
    scope: str = Field(pattern="^(private|team|standard)$")


class ForkRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    env: Optional[str] = Field(default=None, max_length=20)
    db: Optional[str] = Field(default=None, max_length=20)


class ProposalAcceptRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)


class DisputeRequest(BaseModel):
    """v7.5: 'this finding is wrong' on one critique finding of an answer."""
    code: str = Field(..., max_length=60)
    text: str = Field("", max_length=400)
