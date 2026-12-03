from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID
from pydantic import BaseModel, Field, field_validator
from backend.app.schemas.common import LearningMode, SessionStatus, SourceType
from backend.app.ai.languages import DEFAULT_SESSION_LANGUAGE, normalize_session_language

class SessionStateBase(BaseModel):
    current_mode: LearningMode = LearningMode.STUDENT
    difficulty: int = 1
    confidence: float = 0.0
    active_concept: str = "Core Definition"
    current_question_id: Optional[UUID] = None
    interrupted_question_id: Optional[UUID] = None
    consecutive_strong_answers: int = 0
    consecutive_weak_answers: int = 0
    unresolved_misconceptions: List[str] = []
    mastered_concepts: List[str] = []
    concept_mastery: Dict[str, float] = {}
    misconception_counts: Dict[str, int] = {}
    recent_strategy_history: List[str] = []
    mode_switch_history: List[dict] = []
    teacher_attempt_count: int = 0
    teacher_intervention: Optional[Dict[str, Any]] = None
    concept_model: Optional[Dict[str, Any]] = None
    language: str = DEFAULT_SESSION_LANGUAGE
    code_switching: bool = False

class SessionStateResponse(SessionStateBase):
    session_id: UUID

    class Config:
        from_attributes = True

class SessionCreate(BaseModel):
    topic: str
    source_type: SourceType = SourceType.GENERAL
    document_id: Optional[UUID] = None
    language: str = DEFAULT_SESSION_LANGUAGE
    code_switching: bool = False

    @field_validator("language", mode="before")
    @classmethod
    def validate_language(cls, v: Any) -> str:
        return normalize_session_language(v, strict=True)

class SessionUpdate(BaseModel):
    topic: Optional[str] = None
    status: Optional[SessionStatus] = None
    source_type: Optional[SourceType] = None
    document_id: Optional[UUID] = None
    language: Optional[str] = None
    code_switching: Optional[bool] = None

    @field_validator("language", mode="before")
    @classmethod
    def validate_optional_language(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        return normalize_session_language(v, strict=True)

class SessionResponse(BaseModel):
    id: UUID
    user_id: UUID
    topic: str
    source_type: SourceType
    document_id: Optional[UUID]
    status: SessionStatus
    created_at: datetime
    last_active_at: datetime
    ended_at: Optional[datetime]
    state: Optional[SessionStateResponse] = None

    class Config:
        from_attributes = True

class SessionSummaryResponse(BaseModel):
    session_id: UUID
    topic: str
    status: SessionStatus
    current_mode: LearningMode
    difficulty: int
    confidence: float
    created_at: datetime
    last_active_at: datetime

    class Config:
        from_attributes = True


class SessionListResponse(BaseModel):
    items: List[SessionSummaryResponse]
    total: int
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int
