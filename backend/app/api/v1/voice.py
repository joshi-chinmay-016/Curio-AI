"""
Voice transcription & ElevenLabs Text-to-Speech router.

Provides:
- POST /api/v1/voice/transcribe: Authenticated Whisper speech-to-text endpoint.
- POST /api/v1/voice/tts/stream: Authenticated ElevenLabs streaming TTS endpoint.
- GET  /api/v1/voice/tts/status: Safe backend TTS status metadata (no secrets).
"""

from typing import Optional
from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.responses import StreamingResponse

from backend.app.api.deps import get_current_active_user
from backend.app.models.user import User
from backend.app.schemas.voice import (
    TranscriptionResponse,
    TTSStatusResponse,
    TTSSynthesizeRequest,
)
from backend.app.services.tts_service import ElevenLabsTTSService, get_tts_service
from backend.app.services.voice_service import VoiceService, get_voice_service

router = APIRouter()


@router.post(
    "/transcribe",
    response_model=TranscriptionResponse,
    status_code=status.HTTP_200_OK,
    summary="Transcribe spoken audio question",
    description=(
        "Accepts a recorded audio file (e.g. WebM, Opus, WAV, MP3, OGG, M4A), "
        "validates its integrity and decodability, and transcribes the speech into text "
        "using Whisper."
    ),
)
async def transcribe_audio(
    file: UploadFile = File(..., description="Audio recording file (multipart/form-data)"),
    language: Optional[str] = Form(None, description="Optional target ISO language code (e.g. 'en', 'hi', 'kn', 'ta', 'te')"),
    current_user: User = Depends(get_current_active_user),
    voice_service: VoiceService = Depends(get_voice_service),
) -> TranscriptionResponse:
    """
    Transcribe uploaded audio file for authenticated users.
    """
    return await voice_service.transcribe_upload(file, language=language)


@router.post(
    "/tts/stream",
    status_code=status.HTTP_200_OK,
    summary="Stream ElevenLabs Text-to-Speech audio",
    description=(
        "Generates natural spoken audio from text using backend-managed ElevenLabs credentials "
        "and streams audio/mpeg chunks to the client."
    ),
)
async def synthesize_speech_stream(
    req: TTSSynthesizeRequest,
    current_user: User = Depends(get_current_active_user),
    tts_service: ElevenLabsTTSService = Depends(get_tts_service),
) -> StreamingResponse:
    chunk_iter, headers = await tts_service.prepare_stream(
        text=req.text,
        character=req.character,
        language=req.language,
        model_id=req.model_id,
        speed=req.speed,
    )
    return StreamingResponse(
        chunk_iter,
        media_type=headers.get("X-TTS-Media-Type", "audio/mpeg"),
        headers=headers,
    )


@router.get(
    "/tts/status",
    response_model=TTSStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Check TTS service availability and supported languages",
)
def get_tts_status(
    current_user: User = Depends(get_current_active_user),
    tts_service: ElevenLabsTTSService = Depends(get_tts_service),
) -> TTSStatusResponse:
    return tts_service.get_status()
