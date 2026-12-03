from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class TranscriptionResponse(BaseModel):
    """
    Schema for successful voice transcription response.
    """
    text: str = Field(..., description="Recognized speech transcript text")
    language: str = Field(..., description="Detected ISO language code (e.g., 'en')")
    duration_seconds: Optional[float] = Field(
        None,
        description="Audio duration in seconds (if reliably determinable)"
    )


class TTSSynthesizeRequest(BaseModel):
    """
    Schema for Text-to-Speech synthesis requests backed by ElevenLabs.
    """
    text: str = Field(..., min_length=1, max_length=4000, description="Text to convert to speech")
    character: str = Field(
        "STUDENT",
        description="Active persona ('STUDENT', 'TEACHER', or 'PROFESSOR')",
    )
    language: str = Field(
        "en-IN",
        description="Target session language code ('en-IN', 'en', 'hi', 'kn', 'ta', 'te')",
    )
    model_id: Optional[str] = Field(
        None,
        description="Optional override for ElevenLabs model ID",
    )
    speed: Optional[float] = Field(
        None,
        ge=0.7,
        le=1.2,
        description="Optional speech speed multiplier",
    )


class TTSStatusResponse(BaseModel):
    """Safe diagnostic status for backend-managed TTS configuration (never exposes secrets)."""
    configured: bool
    provider: str
    default_model_id: str
    configured_voice_id: str
    fallback_voices: Dict[str, str]
    supported_languages: List[str]
    voice_plan_warning: Optional[str] = None
