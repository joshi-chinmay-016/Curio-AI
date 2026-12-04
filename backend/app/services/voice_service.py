"""
Voice transcription service supporting faster-whisper (local) and configurable
ElevenLabs Scribe (/v1/speech-to-text) with controlled fallback.

Provides:
- Lazy, thread-safe Whisper model initialization (never loaded at import time)
- Configurable STT provider (`whisper` default, or `elevenlabs`)
- Memory and CPU resource throttling via concurrency semaphore and bounded CPU threads
- Process-level singleton caching to avoid redundant model loads in the same worker process
- Robust audio format and decodability validation via PyAV container probing
- Maximum upload size and audio duration enforcement
- Secure temporary file handling with guaranteed cleanup on success and failure
- Zero logging of sensitive audio bytes, API keys, or raw transcripts
"""

import asyncio
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, Optional, Tuple, Any

import av
import httpx
from fastapi import HTTPException, UploadFile, status

from backend.app.core.config import settings
from backend.app.schemas.voice import TranscriptionResponse

logger = logging.getLogger("curio_voice")

# Process-level model cache to prevent reloading large Whisper model weights across service instances
_GLOBAL_WHISPER_MODELS: Dict[Tuple[str, str, str], Any] = {}
_GLOBAL_MODEL_LOCK = threading.Lock()


class VoiceService:
    def __init__(
        self,
        model: Optional[Any] = None,
        model_size: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        max_upload_size: Optional[int] = None,
        max_duration_seconds: Optional[float] = None,
        concurrent_limit: Optional[int] = None,
        stt_provider: Optional[str] = None,
        stt_fallback_provider: Optional[str] = None,
    ):
        """
        Initialize VoiceService.

        If a model is injected (e.g. for testing), Whisper with that model is used directly.
        Otherwise, model loading is deferred until the first transcription request.
        """
        self._model = model
        self._model_injected = model is not None
        self._model_size = model_size or settings.VOICE_WHISPER_MODEL
        self._device = device or settings.VOICE_DEVICE
        self._compute_type = compute_type or settings.VOICE_COMPUTE_TYPE
        self._max_upload_size = max_upload_size or settings.VOICE_MAX_UPLOAD_SIZE
        self._max_duration_seconds = max_duration_seconds or settings.VOICE_MAX_AUDIO_DURATION_SECONDS
        self._stt_provider = (
            "whisper"
            if self._model_injected
            else (stt_provider or getattr(settings, "VOICE_STT_PROVIDER", "whisper")).strip().lower()
        )
        self._stt_fallback = (
            ""
            if self._model_injected
            else (stt_fallback_provider or getattr(settings, "VOICE_STT_FALLBACK_PROVIDER", "")).strip().lower()
        )

        self._model_lock = threading.Lock()
        limit = concurrent_limit or settings.VOICE_CONCURRENT_REQUEST_LIMIT
        self._concurrency_semaphore = threading.Semaphore(limit)

    def _get_model(self) -> Any:
        """
        Thread-safe lazy initialization of faster-whisper WhisperModel.
        Uses process-level singleton caching and bounded CPU thread allocation.
        """
        if self._model is not None:
            return self._model

        model_key = (self._model_size, self._device, self._compute_type)

        with _GLOBAL_MODEL_LOCK:
            if model_key in _GLOBAL_WHISPER_MODELS:
                self._model = _GLOBAL_WHISPER_MODELS[model_key]
                return self._model

            try:
                from faster_whisper import WhisperModel

                cpu_threads = min(2, os.cpu_count() or 2)
                logger.info(
                    "Initializing WhisperModel (model=%s, device=%s, compute_type=%s, cpu_threads=%d)",
                    self._model_size,
                    self._device,
                    self._compute_type,
                    cpu_threads,
                )
                start_time = time.time()
                loaded_model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                    cpu_threads=cpu_threads,
                )
                logger.info("WhisperModel successfully initialized in %.2fs", time.time() - start_time)
                _GLOBAL_WHISPER_MODELS[model_key] = loaded_model
                self._model = loaded_model
                return self._model
            except Exception as e:
                logger.error("Failed to load WhisperModel: %s", str(e))
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Voice transcription model failed to initialize.",
                )

    def probe_and_validate_audio(self, file_path: str) -> float:
        """
        Inspect the audio container using PyAV to ensure:
        1. Container is valid and readable (not corrupted or disguised non-audio file)
        2. At least one valid audio stream is present
        3. Duration does not exceed maximum duration limit
        """
        try:
            container = av.open(file_path)
        except Exception as e:
            logger.warning("Audio decoding validation failed: %s", str(e))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Malformed or unsupported audio format.",
            )

        try:
            audio_streams = container.streams.audio
            if not audio_streams:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No audio streams found in uploaded file.",
                )

            duration_sec = 0.0
            if container.duration is not None:
                duration_sec = float(container.duration) / 1000000.0
            elif audio_streams[0].duration is not None and audio_streams[0].time_base is not None:
                duration_sec = float(audio_streams[0].duration * audio_streams[0].time_base)

            if duration_sec > self._max_duration_seconds:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Audio duration ({duration_sec:.1f}s) exceeds the maximum allowed limit of {self._max_duration_seconds}s.",
                )

            return duration_sec
        finally:
            container.close()

    @staticmethod
    def _normalize_iso_lang(language: Optional[str]) -> Optional[str]:
        if not language or not language.strip():
            return None
        cleaned = language.strip().lower()
        if cleaned in ("auto", "detect", "any"):
            return None
        return cleaned.split("-")[0]

    def _transcribe_with_whisper(
        self, file_path: str, whisper_lang: Optional[str]
    ) -> Tuple[str, str]:
        acquired = self._concurrency_semaphore.acquire(blocking=True, timeout=10.0)
        if not acquired:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Transcription service is busy. Please try again shortly.",
            )
        try:
            model = self._get_model()
            transcribe_kwargs: dict[str, Any] = {
                "beam_size": 1,
                "vad_filter": True,
                "condition_on_previous_text": False,
                "without_timestamps": True,
            }
            if whisper_lang:
                transcribe_kwargs["language"] = whisper_lang

            segments, info = model.transcribe(file_path, **transcribe_kwargs)
            text_parts = [segment.text for segment in segments]
            transcript = "".join(text_parts).strip()
            # Short or quiet utterances (e.g. "can you repeat that") can be stripped by Silero vad_filter;
            # retry once without vad_filter before returning an empty string.
            if not transcript:
                fallback_kwargs = {**transcribe_kwargs, "vad_filter": False}
                segments_retry, info_retry = model.transcribe(file_path, **fallback_kwargs)
                transcript = "".join(seg.text for seg in segments_retry).strip()
                if transcript:
                    info = info_retry
            detected_language = getattr(info, "language", None) or whisper_lang or "en"
            return transcript, detected_language
        except HTTPException:
            raise
        except Exception as infer_err:
            logger.error("Whisper inference execution failed: %s", str(infer_err))
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Voice transcription processing failed.",
            )
        finally:
            self._concurrency_semaphore.release()

    async def _transcribe_with_elevenlabs(
        self,
        file_path: str,
        filename: str,
        content_type: str,
        lang_code: Optional[str],
    ) -> Tuple[str, str]:
        api_key = getattr(settings, "ELEVENLABS_API_KEY", "")
        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ElevenLabs STT API key is not configured.",
            )

        stt_model = getattr(settings, "ELEVENLABS_STT_MODEL_ID", "scribe_v1")
        data_fields: dict[str, str] = {"model_id": stt_model}
        if lang_code:
            data_fields["language_code"] = lang_code

        mime = content_type or "audio/webm"
        try:
            with open(file_path, "rb") as audio_fp:
                audio_bytes = audio_fp.read()

            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(
                    "https://api.elevenlabs.io/v1/speech-to-text",
                    headers={"xi-api-key": api_key},
                    data=data_fields,
                    files={"file": (filename, audio_bytes, mime)},
                )

            if resp.status_code >= 400:
                sanitized = re.sub(r"sk_[A-Za-z0-9_]+", "[REDACTED]", resp.text[:200])
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"ElevenLabs STT error (HTTP {resp.status_code}): {sanitized}",
                )

            payload = resp.json()
            text = (payload.get("text") or "").strip()
            detected = (payload.get("language_code") or lang_code or "en").strip()
            return text, detected
        except HTTPException:
            raise
        except Exception as e:
            sanitized = re.sub(r"sk_[A-Za-z0-9_]+", "[REDACTED]", str(e))
            logger.error("ElevenLabs STT request failed: %s", sanitized)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="ElevenLabs speech-to-text failed.",
            )

    async def transcribe_upload(
        self,
        upload_file: UploadFile,
        language: Optional[str] = None,
    ) -> TranscriptionResponse:
        """
        Process an uploaded audio file and return the transcription result.
        Routes to configured STT provider (`whisper` or `elevenlabs`) with optional fallback.
        """
        content_type = (upload_file.content_type or "").lower().split(";")[0].strip()
        if content_type and content_type not in settings.VOICE_ALLOWED_MIME_TYPES:
            logger.warning("Unusual audio MIME type received: %s. Probing actual container.", content_type)

        original_filename = upload_file.filename or "recording.webm"
        suffix = Path(original_filename).suffix.lower() or ".webm"

        temp_fd, temp_path = tempfile.mkstemp(prefix="curio_voice_", suffix=suffix)
        total_bytes = 0

        try:
            with os.fdopen(temp_fd, "wb") as f:
                while True:
                    chunk = await upload_file.read(settings.UPLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > self._max_upload_size:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"Audio file size exceeds the limit of {self._max_upload_size // (1024 * 1024)}MB.",
                        )
                    f.write(chunk)

            if total_bytes == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Audio file is empty (0 bytes).",
                )

            duration_sec = self.probe_and_validate_audio(temp_path)
            norm_lang = self._normalize_iso_lang(language)

            start_infer = time.time()

            async def _run_provider(prov_name: str) -> Tuple[str, str]:
                if prov_name == "elevenlabs":
                    return await self._transcribe_with_elevenlabs(
                        temp_path, original_filename, content_type, norm_lang
                    )
                return await asyncio.to_thread(self._transcribe_with_whisper, temp_path, norm_lang)

            try:
                transcript, detected_language = await _run_provider(self._stt_provider)
            except HTTPException as primary_err:
                if (
                    self._stt_fallback
                    and self._stt_fallback != self._stt_provider
                    and primary_err.status_code >= 500
                    and (self._stt_fallback != "elevenlabs" or bool(getattr(settings, "ELEVENLABS_API_KEY", "")))
                ):
                    logger.warning(
                        "Primary STT '%s' failed (%s); falling back to '%s'.",
                        self._stt_provider,
                        primary_err.detail,
                        self._stt_fallback,
                    )
                    transcript, detected_language = await _run_provider(self._stt_fallback)
                else:
                    raise

            latency = time.time() - start_infer
            logger.info(
                "Voice transcription completed: provider=%s, duration=%.2fs, size=%d bytes, language=%s, infer_time=%.2fs",
                self._stt_provider,
                duration_sec,
                total_bytes,
                detected_language,
                latency,
            )

            return TranscriptionResponse(
                text=transcript,
                language=detected_language,
                duration_seconds=round(duration_sec, 2) if duration_sec > 0 else None,
            )

        finally:
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
            except Exception as cleanup_err:
                logger.warning("Failed to clean up temp voice file %s: %s", temp_path, str(cleanup_err))


_voice_service_instance: Optional[VoiceService] = None
_instance_lock = threading.Lock()


def get_voice_service() -> VoiceService:
    global _voice_service_instance
    if _voice_service_instance is None:
        with _instance_lock:
            if _voice_service_instance is None:
                _voice_service_instance = VoiceService()
    return _voice_service_instance
