"""
Backend-managed Text-to-Speech streaming services with free Indian gender-matched voices.

Providers:
- EdgeIndianTTSService (default, free): Microsoft Neural Indian voices separated by persona gender
  and language (en-IN, hi, kn, ta, te, etc.) with zero character credit limits.
- SarvamTTSService (optional): Sarvam AI bulbul:v2 native Indian voices when SARVAM_API_KEY is set.
- ElevenLabsTTSService (optional): Streaming ElevenLabs TTS with plan/tier fallback.
- CurioTTSRouterService: Runtime-configurable router returning the active provider with safe
  automatic fallback so Audio Mode never silently breaks when paid credits run out.
"""
import base64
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

# Free Microsoft Neural Indian voices mapped cleanly by language and persona gender:
# - STUDENT (Leo): Brisk, upbeat young Indian male student pace (+16% rate, +5Hz pitch)
# - TEACHER (Ms. Clara): Warm, calm expressive Indian lady teacher (+8% rate, +2Hz pitch)
# - PROFESSOR (Prof. Sterling): Firm, crisp strict senior Indian male examiner (+6% rate, -11Hz pitch)
# Tuple format: (primary_voice, fallback_voice, default_rate, default_pitch)
EDGE_INDIAN_VOICE_MATRIX: Dict[str, Dict[str, Tuple[str, str, str, str]]] = {
    "en": {
        "STUDENT": ("en-IN-PrabhatNeural", "en-IN-PrabhatNeural", "+16%", "+5Hz"),
        "TEACHER": ("en-IN-NeerjaExpressiveNeural", "en-IN-NeerjaNeural", "+8%", "+2Hz"),
        "PROFESSOR": ("en-IN-PrabhatNeural", "en-IN-PrabhatNeural", "+6%", "-11Hz"),
    },
    "hi": {
        "STUDENT": ("hi-IN-MadhurNeural", "hi-IN-MadhurNeural", "+14%", "+5Hz"),
        "TEACHER": ("hi-IN-SwaraNeural", "hi-IN-SwaraNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("hi-IN-MadhurNeural", "hi-IN-MadhurNeural", "+4%", "-11Hz"),
    },
    "kn": {
        "STUDENT": ("kn-IN-GaganNeural", "kn-IN-GaganNeural", "+14%", "+5Hz"),
        "TEACHER": ("kn-IN-SapnaNeural", "kn-IN-SapnaNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("kn-IN-GaganNeural", "kn-IN-GaganNeural", "+4%", "-11Hz"),
    },
    "ta": {
        "STUDENT": ("ta-IN-ValluvarNeural", "ta-IN-ValluvarNeural", "+14%", "+5Hz"),
        "TEACHER": ("ta-IN-PallaviNeural", "ta-IN-PallaviNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("ta-IN-ValluvarNeural", "ta-IN-ValluvarNeural", "+4%", "-11Hz"),
    },
    "te": {
        "STUDENT": ("te-IN-MohanNeural", "te-IN-MohanNeural", "+14%", "+5Hz"),
        "TEACHER": ("te-IN-ShrutiNeural", "te-IN-ShrutiNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("te-IN-MohanNeural", "te-IN-MohanNeural", "+4%", "-11Hz"),
    },
    "ml": {
        "STUDENT": ("ml-IN-MidhunNeural", "ml-IN-MidhunNeural", "+14%", "+5Hz"),
        "TEACHER": ("ml-IN-SobhanaNeural", "ml-IN-SobhanaNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("ml-IN-MidhunNeural", "ml-IN-MidhunNeural", "+4%", "-11Hz"),
    },
    "mr": {
        "STUDENT": ("mr-IN-ManoharNeural", "mr-IN-ManoharNeural", "+14%", "+5Hz"),
        "TEACHER": ("mr-IN-AarohiNeural", "mr-IN-AarohiNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("mr-IN-ManoharNeural", "mr-IN-ManoharNeural", "+4%", "-11Hz"),
    },
    "bn": {
        "STUDENT": ("bn-IN-BashkarNeural", "bn-IN-BashkarNeural", "+14%", "+5Hz"),
        "TEACHER": ("bn-IN-TanishaaNeural", "bn-IN-TanishaaNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("bn-IN-BashkarNeural", "bn-IN-BashkarNeural", "+4%", "-11Hz"),
    },
    "gu": {
        "STUDENT": ("gu-IN-NiranjanNeural", "gu-IN-NiranjanNeural", "+14%", "+5Hz"),
        "TEACHER": ("gu-IN-DhwaniNeural", "gu-IN-DhwaniNeural", "+7%", "+2Hz"),
        "PROFESSOR": ("gu-IN-NiranjanNeural", "gu-IN-NiranjanNeural", "+4%", "-11Hz"),
    },
}

SARVAM_LANG_MAP: Dict[str, str] = {
    "en": "en-IN",
    "hi": "hi-IN",
    "kn": "kn-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "bn": "bn-IN",
    "gu": "gu-IN",
    "pa": "pa-IN",
}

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
        clean_text = _normalize_spoken_text(text)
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
                "speed": 1.02,
            }
        elif persona == "PROFESSOR":
            voice_settings = {
                "stability": 0.58,
                "similarity_boost": 0.82,
                "style": 0.18,
                "speed": 1.0,
            }
        else:
            voice_settings = {
                "stability": min(0.38, settings.ELEVENLABS_VOICE_STABILITY),
                "similarity_boost": settings.ELEVENLABS_VOICE_SIMILARITY_BOOST,
                "style": max(0.32, settings.ELEVENLABS_VOICE_STYLE),
                "speed": 1.08,
            }
        if speed is not None:
            voice_settings["speed"] = float(speed)
        elif settings.ELEVENLABS_VOICE_SPEED != 1.0:
            voice_settings["speed"] = float(settings.ELEVENLABS_VOICE_SPEED)

        clean_text = _normalize_spoken_text(clean_text)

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


def _normalize_spoken_text(text: str) -> str:
    """Replace formal written punctuation (em-dashes, colons) with natural spoken commas."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"\s*[—–]\s*", ", ", cleaned)
    cleaned = re.sub(r":\s+", ", ", cleaned)
    return cleaned.strip()


def resp_status_safe(err_body: str) -> str:
    return (err_body or "")[:160]


class GroqOrpheusTTSService:
    """
    Expressive, conversational human TTS backed by Groq (`canopylabs/orpheus-v1-english`).
    Supports gender-matched English voices (`troy` male peer, `hannah` female teacher,
    `daniel` authoritative male interviewer) using vocal direction cues.
    """

    ENDPOINT = "https://api.groq.com/openai/v1/audio/speech"

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self._api_key = api_key if api_key is not None else getattr(settings, "GROQ_API_KEY", "")
        self._model = model or getattr(settings, "GROQ_ORPHEUS_MODEL", "canopylabs/orpheus-v1-english")
        self._terms_blocked = False

    @staticmethod
    def resolve_voice(character: str) -> Tuple[str, str]:
        persona = (character or "STUDENT").strip().upper()
        if persona == "TEACHER":
            return "hannah", "[warmly]"
        if persona == "PROFESSOR":
            return "daniel", "[firmly]"
        return "troy", "[cheerful]"

    async def prepare_stream(
        self,
        text: str,
        character: str = "STUDENT",
        language: str = "en-IN",
        model_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        clean_text = _normalize_spoken_text(text)
        if not clean_text:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="TTS text must not be empty.")
        if not self._api_key:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="GROQ_API_KEY not configured.")
        if self._terms_blocked:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Groq Orpheus terms not yet accepted on console.groq.com.",
            )

        lang_code = ElevenLabsTTSService.normalize_language_code(language)
        if lang_code != "en":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Groq Orpheus English model does not natively speak '{lang_code}'.",
            )

        voice, tag = self.resolve_voice(character)
        # Apply subtle vocal direction cue only when text does not already start with a bracket tag
        prompt_input = clean_text if clean_text.startswith("[") else f"{tag} {clean_text}"

        start_time = time.perf_counter()
        async with httpx.AsyncClient(timeout=18.0) as client:
            resp = await client.post(
                self.ENDPOINT,
                headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
                json={
                    "model": self._model,
                    "voice": voice,
                    "input": prompt_input[:1000],
                    "response_format": "wav",
                },
            )
        if resp.status_code >= 400:
            err_lower = (resp.text or "").lower()
            if "model_terms_required" in err_lower:
                self._terms_blocked = True
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Groq Orpheus TTS error (HTTP {resp.status_code}).",
            )

        audio_bytes = resp.content
        if not audio_bytes:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Groq Orpheus returned empty audio.")
        ttfb_ms = int((time.perf_counter() - start_time) * 1000)

        async def _single_iter() -> AsyncIterator[bytes]:
            yield audio_bytes

        headers = {
            "X-TTS-Provider": "groq-orpheus",
            "X-TTS-Voice-Id": voice,
            "X-TTS-Model-Id": self._model,
            "X-TTS-Language": lang_code,
            "X-TTS-Media-Type": "audio/wav",
            "X-TTS-Latency-Ms": str(ttfb_ms),
            "Cache-Control": "no-store",
        }
        return _single_iter(), headers


class EdgeIndianTTSService:
    """
    Free, unlimited Indian neural TTS powered by edge-tts.
    Selects gender-appropriate calm Indian voices per role across en-IN, hi, kn, ta, te, etc.
    """

    @staticmethod
    def resolve_voice_profile(character: str, language: str, speed: Optional[float] = None) -> Tuple[str, str, str, str, str]:
        lang_code = ElevenLabsTTSService.normalize_language_code(language)
        persona = (character or "STUDENT").strip().upper()
        if persona not in ("STUDENT", "TEACHER", "PROFESSOR"):
            persona = "STUDENT"

        lang_bucket = EDGE_INDIAN_VOICE_MATRIX.get(lang_code, EDGE_INDIAN_VOICE_MATRIX["en"])
        primary_voice, fallback_voice, base_rate, pitch = lang_bucket[persona]

        if speed is not None:
            pct = int(round((float(speed) - 1.0) * 100))
            rate = f"{pct:+d}%"
        else:
            rate = base_rate

        return primary_voice, fallback_voice, rate, pitch, lang_code

    async def prepare_stream(
        self,
        text: str,
        character: str = "STUDENT",
        language: str = "en-IN",
        model_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        clean_text = _normalize_spoken_text(text)
        if not clean_text:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TTS text must not be empty.",
            )

        primary_voice, fallback_voice, rate, pitch, lang_code = self.resolve_voice_profile(
            character=character,
            language=language,
            speed=speed,
        )

        start_time = time.perf_counter()
        used_voice = primary_voice
        first_chunk: Optional[bytes] = None
        active_stream: Optional[AsyncIterator[dict]] = None

        try:
            import edge_tts

            async def _open_and_prime(voice_name: str) -> Tuple[AsyncIterator[dict], bytes]:
                comm = edge_tts.Communicate(
                    text=clean_text,
                    voice=voice_name,
                    rate=rate,
                    pitch=pitch,
                )
                aiter = comm.stream()
                while True:
                    chunk = await aiter.__anext__()
                    if chunk.get("type") == "audio" and chunk.get("data"):
                        return aiter, bytes(chunk["data"])

            try:
                active_stream, first_chunk = await _open_and_prime(primary_voice)
            except Exception as primary_err:
                if fallback_voice != primary_voice:
                    logger.warning(
                        "Primary Edge Indian voice '%s' unavailable (%s); falling back to '%s'.",
                        primary_voice,
                        str(primary_err),
                        fallback_voice,
                    )
                    used_voice = fallback_voice
                    active_stream, first_chunk = await _open_and_prime(fallback_voice)
                else:
                    raise

            ttfb_ms = int((time.perf_counter() - start_time) * 1000)

            async def _chunk_generator() -> AsyncIterator[bytes]:
                if first_chunk:
                    yield first_chunk
                if active_stream is not None:
                    async for chunk in active_stream:
                        if chunk.get("type") == "audio" and chunk.get("data"):
                            yield bytes(chunk["data"])

            meta_headers = {
                "X-TTS-Provider": "edge-tts",
                "X-TTS-Voice-Id": used_voice,
                "X-TTS-Model-Id": "azure-neural-indian-free",
                "X-TTS-Language": lang_code,
                "X-TTS-Latency-Ms": str(ttfb_ms),
                "Cache-Control": "no-store",
            }
            logger.info(
                "Edge Indian TTS stream ready: voice=%s, lang=%s, ttfb=%dms, chars=%d",
                used_voice,
                lang_code,
                ttfb_ms,
                len(clean_text),
            )
            return _chunk_generator(), meta_headers

        except HTTPException:
            raise
        except Exception as e:
            logger.error("Edge Indian TTS failed: %s", str(e))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Free Indian neural TTS stream is temporarily unavailable.",
            )

    def get_status(self) -> TTSStatusResponse:
        return TTSStatusResponse(
            configured=True,
            provider="edge-tts",
            default_model_id="azure-neural-indian-free",
            configured_voice_id=EDGE_INDIAN_VOICE_MATRIX["en"]["STUDENT"][0],
            fallback_voices={
                persona: vals[0] for persona, vals in EDGE_INDIAN_VOICE_MATRIX["en"].items()
            },
            supported_languages=["en-IN", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu"],
            voice_plan_warning=None,
        )


class SarvamTTSService:
    """
    Optional native Indian TTS backed by Sarvam AI (bulbul:v2) with gender-matched speakers.
    """

    ENDPOINT = "https://api.sarvam.ai/text-to-speech"

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self._api_key = api_key if api_key is not None else getattr(settings, "SARVAM_API_KEY", "")
        self._model = model or getattr(settings, "SARVAM_TTS_MODEL", "bulbul:v2")

    @staticmethod
    def resolve_speaker(character: str) -> str:
        persona = (character or "STUDENT").strip().upper()
        if persona == "TEACHER":
            return getattr(settings, "SARVAM_SPEAKER_TEACHER", "anushka") or "anushka"
        if persona == "PROFESSOR":
            return getattr(settings, "SARVAM_SPEAKER_PROFESSOR", "abhilash") or "abhilash"
        return getattr(settings, "SARVAM_SPEAKER_STUDENT", "karun") or "karun"

    async def prepare_stream(
        self,
        text: str,
        character: str = "STUDENT",
        language: str = "en-IN",
        model_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        clean_text = (text or "").strip()
        if not clean_text:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="TTS text must not be empty.")
        if not self._api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Sarvam AI TTS key is not configured.",
            )

        lang_code = ElevenLabsTTSService.normalize_language_code(language)
        sarvam_lang = SARVAM_LANG_MAP.get(lang_code, "en-IN")
        speaker = self.resolve_speaker(character)
        model_name = model_id or self._model or "bulbul:v2"

        payload = {
            "inputs": [clean_text[:500]],
            "target_language_code": sarvam_lang,
            "speaker": speaker,
            "model": model_name,
            "pace": float(speed) if speed is not None else (0.95 if character.upper() == "PROFESSOR" else 1.0),
            "enable_preprocessing": True,
        }

        start_time = time.perf_counter()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                self.ENDPOINT,
                headers={"api-subscription-key": self._api_key, "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Sarvam TTS error (HTTP {resp.status_code}).",
            )

        audios = (resp.json() or {}).get("audios") or []
        if not audios:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Sarvam TTS returned no audio.")
        audio_bytes = base64.b64decode(audios[0])
        ttfb_ms = int((time.perf_counter() - start_time) * 1000)

        async def _single_iter() -> AsyncIterator[bytes]:
            yield audio_bytes

        headers = {
            "X-TTS-Provider": "sarvam",
            "X-TTS-Voice-Id": speaker,
            "X-TTS-Model-Id": model_name,
            "X-TTS-Language": lang_code,
            "X-TTS-Latency-Ms": str(ttfb_ms),
            "Cache-Control": "no-store",
        }
        return _single_iter(), headers


class CurioTTSRouterService:
    """
    Unified Curio TTS router honoring configured TTS_PROVIDER (`auto` prioritizes expressive
    human providers Groq Orpheus / ElevenLabs before Edge Indian Neural, or explicit provider).
    """

    def __init__(self):
        self._edge = EdgeIndianTTSService()
        self._elevenlabs = ElevenLabsTTSService()
        self._sarvam = SarvamTTSService()
        self._orpheus = GroqOrpheusTTSService()
        self._provider_name = (getattr(settings, "TTS_PROVIDER", "auto") or "auto").strip().lower()
        self._fallback_name = (getattr(settings, "TTS_FALLBACK_PROVIDER", "edge") or "edge").strip().lower()

    def _refresh_router_env(self) -> None:
        self._elevenlabs._refresh_env_overrides()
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
            if "TTS_PROVIDER" in merged and merged["TTS_PROVIDER"]:
                self._provider_name = merged["TTS_PROVIDER"].lower()
            if "TTS_FALLBACK_PROVIDER" in merged:
                self._fallback_name = merged["TTS_FALLBACK_PROVIDER"].lower()
            if "SARVAM_API_KEY" in merged:
                self._sarvam._api_key = merged["SARVAM_API_KEY"]
            if "GROQ_API_KEY" in merged and merged["GROQ_API_KEY"]:
                self._orpheus._api_key = merged["GROQ_API_KEY"]
        except Exception:
            pass

    def _build_provider_order(self, primary: str, lang_code: str) -> list[str]:
        if primary == "auto":
            if lang_code == "en":
                return ["orpheus", "elevenlabs", "edge"]
            return ["sarvam", "elevenlabs", "edge"]
        order = [primary]
        if self._fallback_name and self._fallback_name not in order:
            order.append(self._fallback_name)
        return order

    def _provider_ready(self, name: str, lang_code: str) -> bool:
        if name == "orpheus":
            return bool(self._orpheus._api_key) and not self._orpheus._terms_blocked and lang_code == "en"
        if name == "elevenlabs":
            return bool(self._elevenlabs._api_key)
        if name == "sarvam":
            return bool(self._sarvam._api_key)
        return name == "edge"

    async def _invoke_provider(
        self,
        name: str,
        text: str,
        character: str,
        language: str,
        model_id: Optional[str],
        speed: Optional[float],
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        if name == "orpheus":
            return await self._orpheus.prepare_stream(text, character, language, model_id, speed)
        if name == "elevenlabs":
            return await self._elevenlabs.prepare_stream(text, character, language, model_id, speed)
        if name == "sarvam":
            return await self._sarvam.prepare_stream(text, character, language, model_id, speed)
        return await self._edge.prepare_stream(text, character, language, model_id, speed)

    async def prepare_stream(
        self,
        text: str,
        character: str = "STUDENT",
        language: str = "en-IN",
        model_id: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Tuple[AsyncIterator[bytes], Dict[str, str]]:
        self._refresh_router_env()
        lang_code = ElevenLabsTTSService.normalize_language_code(language)
        order = self._build_provider_order(self._provider_name, lang_code)
        last_err: Optional[HTTPException] = None
        fallback_note: Optional[str] = None

        for idx, prov in enumerate(order):
            if self._provider_name == "auto" and not self._provider_ready(prov, lang_code):
                continue
            try:
                chunks, headers = await self._invoke_provider(
                    prov, text, character, language, model_id, speed
                )
                if fallback_note and "X-TTS-Warning" not in headers:
                    headers["X-TTS-Warning"] = fallback_note
                return chunks, headers
            except HTTPException as err:
                if err.status_code == status.HTTP_400_BAD_REQUEST:
                    raise
                last_err = err
                if idx < len(order) - 1:
                    logger.warning(
                        "TTS provider '%s' unavailable (%s); trying next provider.",
                        prov,
                        err.detail,
                    )
                    fallback_note = f"Fallback used after '{prov}' unavailable."
                    continue
                raise

        if last_err:
            raise last_err
        return await self._edge.prepare_stream(text, character, language, model_id, speed)

    def get_status(self) -> TTSStatusResponse:
        self._refresh_router_env()
        if self._provider_name == "orpheus" or (
            self._provider_name == "auto" and self._provider_ready("orpheus", "en")
        ):
            return TTSStatusResponse(
                configured=True,
                provider="groq-orpheus",
                default_model_id=self._orpheus._model,
                configured_voice_id="troy",
                fallback_voices={"STUDENT": "troy", "TEACHER": "hannah", "PROFESSOR": "daniel"},
                supported_languages=["en-IN"],
            )
        if self._provider_name == "elevenlabs" or (
            self._provider_name == "auto" and bool(self._elevenlabs._api_key)
        ):
            return self._elevenlabs.get_status()
        if self._provider_name == "sarvam":
            return TTSStatusResponse(
                configured=bool(self._sarvam._api_key),
                provider="sarvam",
                default_model_id=self._sarvam._model,
                configured_voice_id=self._sarvam.resolve_speaker("STUDENT"),
                fallback_voices={
                    "STUDENT": self._sarvam.resolve_speaker("STUDENT"),
                    "TEACHER": self._sarvam.resolve_speaker("TEACHER"),
                    "PROFESSOR": self._sarvam.resolve_speaker("PROFESSOR"),
                },
                supported_languages=["en-IN", "hi", "kn", "ta", "te", "ml", "mr", "bn", "gu"],
            )
        return self._edge.get_status()


_tts_service_instance: Optional[CurioTTSRouterService] = None
_tts_lock = threading.Lock()


def get_tts_service() -> CurioTTSRouterService:
    global _tts_service_instance
    if _tts_service_instance is None:
        with _tts_lock:
            if _tts_service_instance is None:
                _tts_service_instance = CurioTTSRouterService()
    return _tts_service_instance
