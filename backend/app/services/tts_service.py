"""
Backend-managed ElevenLabs Text-to-Speech streaming service.

Security & Reliability guarantees:
- API key stays strictly in backend configuration; never exposed to client, logs, or error bodies.
- Streams audio chunks directly to the browser to minimize Time To First Audio (TTFA).
- Automatically selects optimal ElevenLabs model per language (e.g., eleven_v3 for Kannada/Telugu).
- Validates configured voice IDs and gracefully falls back to accessible account voices if a Voice
  Library ID requires a higher tier (e.g. HTTP 402 paid_plan_required), caching unavailable IDs
  to avoid repeated latency penalties.
"""
import logging
import re
import threading
import time
from pathlib import Path
from typing import AsyncIterator, Dict, Optional, Set, Tuple
import httpx
from fastapi import HTTPException, status

from backend.app.core.config import settings
from backend.app.schemas.voice import TTSStatusResponse

logger = logging.getLogger("curio.voice.tts")

# Built-in ElevenLabs voices accessible across all account tiers, mapped by Curio persona.
DEFAULT_PERSONA_VOICES: Dict[str, str] = {
    "STUDENT": "iP95p4xoKVk53GoZ742B",    # Chris - Charming, Conversational
    "TEACHER": "Xb7hH8MSUJpSbSDYk0k2",    # Alice - Clear, Engaging Educator
    "PROFESSOR": "onwK4e9ZLuTAKqWW03F9",  # Daniel - Steady, Formal Broadcaster
}

# Language code normalization -> ElevenLabs ISO-639-1 language_code
ELEVENLABS_LANGUAGE_MAP: Dict[str, str] = {
    "en": "en",
    "en-in": "en",
    "en-us": "en",
    "en-gb": "en",
    "hi": "hi",
    "hi-in": "hi",
    "ta": "ta",
    "ta-in": "ta",
    "kn": "kn",
    "kn-in": "kn",
    "te": "te",
    "te-in": "te",
}

# Models that support Indic & Dravidian languages (kn, te, ml, mr, bn, gu, pa, etc.)
V3_MULTILINGUAL_LANGUAGES = {"kn", "te", "ml", "mr", "bn", "gu", "pa", "ur", "or", "ne"}


class ElevenLabsTTSService:
    """Async streaming ElevenLabs TTS client with persona & language routing."""

    BASE_URL = "https://api.elevenlabs.io/v1"

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_voice_id: Optional[str] = None,
        default_model_id: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self._explicit_api_key = api_key is not None
        self._explicit_voice_id = default_voice_id is not None
        self._api_key = api_key if api_key is not None else settings.ELEVENLABS_API_KEY
        self._default_voice_id = (
            default_voice_id if default_voice_id is not None else settings.ELEVENLABS_VOICE_ID
        )
        self._teacher_voice_id = getattr(settings, "ELEVENLABS_TEACHER_VOICE_ID", "")
        self._professor_voice_id = getattr(settings, "ELEVENLABS_PROFESSOR_VOICE_ID", "")
        self._default_model_id = (
            default_model_id if default_model_id is not None else settings.ELEVENLABS_MODEL_ID
        )
        self._timeout = timeout_seconds or settings.ELEVENLABS_TTS_TIMEOUT_SECONDS
        self._unavailable_voice_ids: Set[str] = set()
        self._voice_plan_warning: Optional[str] = None
        self._lock = threading.Lock()

    def _refresh_env_overrides(self) -> None:
        """
        Pick up runtime .env edits to ElevenLabs voice/key without requiring full process restart.
        No-op when explicit test values were injected in constructor.
        """
        if self._explicit_api_key and self._explicit_voice_id:
            return
        try:
            from dotenv import dotenv_values
            env_candidates = [
                Path(__file__).resolve().parent.parent.parent / ".env",
                Path(__file__).resolve().parent.parent.parent.parent / ".env",
            ]
            merged: Dict[str, str] = {}
            for p in env_candidates:
                if p.exists():
                    for k, v in dotenv_values(p).items():
                        if isinstance(v, str):
                            merged[k] = v.strip()

            with self._lock:
                if not self._explicit_api_key:
                    new_key = merged.get("ELEVENLABS_API_KEY")
                    if new_key:
                        self._api_key = new_key
                if not self._explicit_voice_id:
                    new_vid = merged.get("ELEVENLABS_VOICE_ID")
                    if new_vid is not None and new_vid != self._default_voice_id:
                        self._default_voice_id = new_vid
                        self._unavailable_voice_ids.clear()
                        self._voice_plan_warning = None
                    new_tv = merged.get("ELEVENLABS_TEACHER_VOICE_ID")
                    if new_tv is not None and new_tv != self._teacher_voice_id:
                        self._teacher_voice_id = new_tv
                        self._unavailable_voice_ids.clear()
                    new_pv = merged.get("ELEVENLABS_PROFESSOR_VOICE_ID")
                    if new_pv is not None and new_pv != self._professor_voice_id:
                        self._professor_voice_id = new_pv
                        self._unavailable_voice_ids.clear()
        except Exception:
            pass

    def _sanitize(self, msg: str) -> str:
        if self._api_key and self._api_key in msg:
            msg = msg.replace(self._api_key, "[REDACTED]")
        return re.sub(r"sk_[A-Za-z0-9_]+", "[REDACTED]", msg)

    @staticmethod
    def normalize_language_code(language: Optional[str]) -> str:
        raw = (language or "en").strip().lower()
        if not raw or raw in ("auto", "detect", "any"):
            return "en"
        if raw in ELEVENLABS_LANGUAGE_MAP:
            return ELEVENLABS_LANGUAGE_MAP[raw]
        base = raw.split("-")[0]
        if base in ELEVENLABS_LANGUAGE_MAP:
            return ELEVENLABS_LANGUAGE_MAP[base]
        if len(base) == 2 and base.isalpha():
            return base
        return "en"

    def resolve_model_id(
        self,
        language_code: str,
        requested_model: Optional[str] = None,
    ) -> str:
        """
        Choose ElevenLabs model compatible with the requested language.
        Note: eleven_flash_v2_5 supports en, hi, ta; eleven_v3 adds kn and te.
        """
        base_model = (requested_model or self._default_model_id or "eleven_flash_v2_5").strip()
        if language_code in V3_MULTILINGUAL_LANGUAGES and base_model in (
            "eleven_flash_v2_5",
            "eleven_turbo_v2_5",
            "eleven_multilingual_v2",
            "eleven_flash_v2",
            "eleven_turbo_v2",
        ):
            return "eleven_v3"
        return base_model

    def resolve_voice_id(self, character: Optional[str] = "STUDENT") -> str:
        """
        Resolve voice ID for the persona.
        Prioritizes persona-specific env override or ELEVENLABS_VOICE_ID unless cached as unavailable
        on the current account tier, in which case falls back to built-in persona voice.
        """
        self._refresh_env_overrides()
        persona = (character or "STUDENT").strip().upper()
        if persona not in DEFAULT_PERSONA_VOICES:
            persona = "STUDENT"

        candidates = []
        if persona == "TEACHER":
            if self._teacher_voice_id:
                candidates.append(self._teacher_voice_id.strip())
            if self._explicit_voice_id and self._default_voice_id and self._default_voice_id.strip():
                candidates.append(self._default_voice_id.strip())
        elif persona == "PROFESSOR":
            if self._professor_voice_id:
                candidates.append(self._professor_voice_id.strip())
            if self._default_voice_id and self._default_voice_id.strip():
                candidates.append(self._default_voice_id.strip())
        else:
            if self._default_voice_id and self._default_voice_id.strip():
                candidates.append(self._default_voice_id.strip())

        fallback_vid = DEFAULT_PERSONA_VOICES[persona]
        candidates.append(fallback_vid)

        with self._lock:
            for vid in candidates:
                if vid and vid not in self._unavailable_voice_ids:
                    return vid
        return fallback_vid

    def _mark_voice_unavailable(self, voice_id: str, reason: str) -> None:
        with self._lock:
            self._unavailable_voice_ids.add(voice_id)
            self._voice_plan_warning = reason

    def get_status(self) -> TTSStatusResponse:
        self._refresh_env_overrides()
        return TTSStatusResponse(
            configured=bool(self._api_key),
            provider="elevenlabs",
            default_model_id=self._default_model_id or "eleven_flash_v2_5",
            configured_voice_id=self._default_voice_id or "",
            fallback_voices=DEFAULT_PERSONA_VOICES,
            supported_languages=["en-IN", "hi", "kn", "ta", "te"],
            voice_plan_warning=self._voice_plan_warning,
        )

    async def prepare_stream(
        self,
        text: str,
        character: str = "STUDENT",
        language: str = "en-IN",
        model_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        """
        Validate request, initiate streaming connection with ElevenLabs, and return
        (async audio chunk iterator, response metadata headers).
        """
        clean_text = (text or "").strip()
        if not clean_text:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TTS text must not be empty.",
            )

        if not self._api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ElevenLabs TTS is not configured on this server.",
            )

        lang_code = self.normalize_language_code(language)
        resolved_model = self.resolve_model_id(lang_code, model_id)
        persona = (character or "STUDENT").strip().upper()
        if persona not in DEFAULT_PERSONA_VOICES:
            persona = "STUDENT"

        voice_id = self.resolve_voice_id(persona)
        fallback_voice_id = DEFAULT_PERSONA_VOICES[persona]
        # Persona-tuned expressive ElevenLabs prosody for conversational realism
        if persona == "TEACHER":
            voice_settings: Dict[str, float] = {
                "stability": max(0.45, settings.ELEVENLABS_VOICE_STABILITY),
                "similarity_boost": max(0.80, settings.ELEVENLABS_VOICE_SIMILARITY_BOOST),
                "style": 0.25,
            }
        elif persona == "PROFESSOR":
            voice_settings = {
                "stability": 0.58,
                "similarity_boost": 0.82,
                "style": 0.18,
            }
        else:
            voice_settings = {
                "stability": min(0.42, settings.ELEVENLABS_VOICE_STABILITY),
                "similarity_boost": settings.ELEVENLABS_VOICE_SIMILARITY_BOOST,
                "style": max(0.28, settings.ELEVENLABS_VOICE_STYLE),
            }
        if speed is not None:
            voice_settings["speed"] = float(speed)
        elif settings.ELEVENLABS_VOICE_SPEED != 1.0:
            voice_settings["speed"] = float(settings.ELEVENLABS_VOICE_SPEED)

        payload: Dict[str, object] = {
            "text": clean_text,
            "model_id": resolved_model,
            "language_code": lang_code,
            "voice_settings": voice_settings,
        }
        params = {
            "output_format": settings.ELEVENLABS_TTS_OUTPUT_FORMAT,
        }
        headers = {
            "xi-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }

        start_time = time.perf_counter()

        async def _open_and_stream(target_vid: str) -> Tuple[httpx.AsyncClient, httpx.Response]:
            client = httpx.AsyncClient(timeout=self._timeout)
            url = f"{self.BASE_URL}/text-to-speech/{target_vid}/stream"
            req = client.build_request("POST", url, headers=headers, params=params, json=payload)
            resp = await client.send(req, stream=True)
            return client, resp

        used_voice_id = voice_id
        client: Optional[httpx.AsyncClient] = None
        resp: Optional[httpx.Response] = None

        try:
            client, resp = await _open_and_stream(voice_id)

            # If configured Voice Library ID is blocked on current tier or missing, switch to built-in voice cleanly
            if resp.status_code in (400, 402, 404) and voice_id != fallback_voice_id:
                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                await resp.aclose()
                await client.aclose()
                client = None
                resp = None

                lower_err = err_body.lower()
                if (
                    "paid_plan_required" in lower_err
                    or "free_users_not_allowed" in lower_err
                    or "voice_not_found" in lower_err
                    or "payment_required" in lower_err
                ):
                    reason = (
                        f"Configured voice '{voice_id}' is unavailable on the current ElevenLabs plan; "
                        f"using built-in persona voice '{fallback_voice_id}'."
                    )
                    logger.warning(reason)
                    self._mark_voice_unavailable(voice_id, reason)
                    used_voice_id = fallback_voice_id
                    client, resp = await _open_and_stream(used_voice_id)
                else:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"ElevenLabs rejected TTS request ({resp_status_safe(err_body)}).",
                    )

            if resp is None:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Failed to open ElevenLabs TTS stream.",
                )

            if resp.status_code == 401:
                await resp.aclose()
                await client.aclose()
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="ElevenLabs authentication failed. Check server ELEVENLABS_API_KEY.",
                )

            if resp.status_code == 429:
                await resp.aclose()
                await client.aclose()
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="ElevenLabs rate or quota limit reached.",
                )

            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                await resp.aclose()
                await client.aclose()
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"ElevenLabs TTS upstream error (HTTP {resp.status_code}): {self._sanitize(err_body[:180])}",
                )

            ttfb_ms = int((time.perf_counter() - start_time) * 1000)

            async def _chunk_generator() -> AsyncIterator[bytes]:
                assert client is not None and resp is not None
                try:
                    async for chunk in resp.aiter_bytes(chunk_size=4096):
                        if chunk:
                            yield chunk
                finally:
                    await resp.aclose()
                    await client.aclose()

            meta_headers = {
                "X-TTS-Provider": "elevenlabs",
                "X-TTS-Voice-Id": used_voice_id,
                "X-TTS-Model-Id": resolved_model,
                "X-TTS-Language": lang_code,
                "X-TTS-Latency-Ms": str(ttfb_ms),
                "Cache-Control": "no-store",
            }
            if used_voice_id != voice_id and self._voice_plan_warning:
                meta_headers["X-TTS-Warning"] = self._voice_plan_warning[:240]
            logger.info(
                "ElevenLabs TTS stream started: voice=%s, model=%s, lang=%s, ttfb=%dms, chars=%d",
                used_voice_id,
                resolved_model,
                lang_code,
                ttfb_ms,
                len(clean_text),
            )
            return _chunk_generator(), meta_headers

        except HTTPException:
            raise
        except httpx.TimeoutException as e:
            if resp:
                await resp.aclose()
            if client:
                await client.aclose()
            logger.warning("ElevenLabs TTS stream timed out: %s", self._sanitize(str(e)))
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="ElevenLabs TTS service timed out.",
            )
        except Exception as e:
            if resp:
                await resp.aclose()
            if client:
                await client.aclose()
            logger.error("ElevenLabs TTS stream failed: %s", self._sanitize(str(e)))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="ElevenLabs TTS service is currently unavailable.",
            )


def resp_status_safe(err_body: str) -> str:
    return (err_body or "")[:160]


_tts_service_instance: Optional[ElevenLabsTTSService] = None
_tts_lock = threading.Lock()


def get_tts_service() -> ElevenLabsTTSService:
    global _tts_service_instance
    if _tts_service_instance is None:
        with _tts_lock:
            if _tts_service_instance is None:
                _tts_service_instance = ElevenLabsTTSService()
    return _tts_service_instance
