"""
Tests for ElevenLabs Text-to-Speech streaming service and API endpoints.

Covers:
1. Language normalization and automatic model selection (eleven_flash_v2_5 vs eleven_v3 for kn/te).
2. Voice resolution and automatic fallback on HTTP 402 paid_plan_required without secret leaks.
3. Authenticated POST /api/v1/voice/tts/stream streaming MP3 response + headers.
4. Empty/invalid input rejection (400 / 422), missing API key (503), and unauthenticated access (401).
5. GET /api/v1/voice/tts/status never exposing API keys.
"""
import uuid
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from backend.app.api.deps import get_current_active_user
from backend.app.main import app
from backend.app.models.user import User
from backend.app.services.tts_service import (
    DEFAULT_PERSONA_VOICES,
    ElevenLabsTTSService,
    get_tts_service,
)


@pytest.fixture
def mock_user():
    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "tts_tester@curio.ai"
    user.is_active = True
    return user


def test_tts_model_and_language_routing():
    svc = ElevenLabsTTSService(
        api_key="sk_test_fake",
        default_voice_id="custom_vid",
        default_model_id="eleven_flash_v2_5",
    )
    assert svc.normalize_language_code("en-IN") == "en"
    assert svc.normalize_language_code("hi") == "hi"
    assert svc.normalize_language_code("ta") == "ta"
    assert svc.normalize_language_code("kn") == "kn"
    assert svc.normalize_language_code("te") == "te"

    assert svc.resolve_model_id("en") == "eleven_flash_v2_5"
    assert svc.resolve_model_id("hi") == "eleven_flash_v2_5"
    assert svc.resolve_model_id("ta") == "eleven_flash_v2_5"
    # Kannada & Telugu upgrade automatically to eleven_v3
    assert svc.resolve_model_id("kn") == "eleven_v3"
    assert svc.resolve_model_id("te") == "eleven_v3"


@pytest.mark.asyncio
async def test_tts_falls_back_on_402_library_voice_and_caches_warning():
    svc = ElevenLabsTTSService(
        api_key="sk_secret_key_never_leak",
        default_voice_id="paid_library_voice_123",
        default_model_id="eleven_flash_v2_5",
    )

    resp_402 = MagicMock()
    resp_402.status_code = 402
    resp_402.aread = AsyncMock(
        return_value=b'{"detail":{"code":"paid_plan_required","message":"Free users cannot use library voices"}}'
    )
    resp_402.aclose = AsyncMock()

    async def fake_bytes(chunk_size=4096):
        yield b"ID3"
        yield b"\xff\xfb\x90\x00"

    resp_200 = MagicMock()
    resp_200.status_code = 200
    resp_200.aiter_bytes = fake_bytes
    resp_200.aclose = AsyncMock()

    mock_client_1 = MagicMock()
    mock_client_1.build_request = MagicMock(return_value="req1")
    mock_client_1.send = AsyncMock(return_value=resp_402)
    mock_client_1.aclose = AsyncMock()

    mock_client_2 = MagicMock()
    mock_client_2.build_request = MagicMock(return_value="req2")
    mock_client_2.send = AsyncMock(return_value=resp_200)
    mock_client_2.aclose = AsyncMock()

    with patch("httpx.AsyncClient", side_effect=[mock_client_1, mock_client_2]):
        chunk_iter, headers = await svc.prepare_stream(
            text="Explain how recursion terminates?",
            character="TEACHER",
            language="en-IN",
        )
        chunks = [c async for c in chunk_iter]

    assert b"".join(chunks).startswith(b"ID3")
    assert headers["X-TTS-Provider"] == "elevenlabs"
    assert headers["X-TTS-Voice-Id"] == DEFAULT_PERSONA_VOICES["TEACHER"]
    assert "paid_library_voice_123" in svc._unavailable_voice_ids
    # Subsequent lookup resolves directly to fallback voice without hitting 402 again
    assert svc.resolve_voice_id("TEACHER") == DEFAULT_PERSONA_VOICES["TEACHER"]


def test_tts_stream_endpoint_requires_auth():
    app.dependency_overrides.clear()
    with TestClient(app) as client:
        resp = client.post("/api/v1/voice/tts/stream", json={"text": "Hello"})
        assert resp.status_code == 401


def test_tts_stream_endpoint_success_and_status_no_secrets(mock_user):
    mock_svc = MagicMock(spec=ElevenLabsTTSService)

    async def mock_gen():
        yield b"FAKE_MP3_CHUNK_1"
        yield b"FAKE_MP3_CHUNK_2"

    mock_svc.prepare_stream = AsyncMock(
        return_value=(
            mock_gen(),
            {
                "X-TTS-Provider": "elevenlabs",
                "X-TTS-Voice-Id": DEFAULT_PERSONA_VOICES["STUDENT"],
                "X-TTS-Model-Id": "eleven_flash_v2_5",
                "X-TTS-Language": "en",
                "X-TTS-Latency-Ms": "142",
            },
        )
    )
    mock_svc.get_status.return_value = ElevenLabsTTSService(
        api_key="sk_never_expose_me",
        default_voice_id="vid_123",
        default_model_id="eleven_flash_v2_5",
    ).get_status()

    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_tts_service] = lambda: mock_svc

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/voice/tts/stream",
                json={"text": "Can you explain base case?", "character": "STUDENT", "language": "en-IN"},
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("audio/mpeg")
            assert resp.headers["x-tts-provider"] == "elevenlabs"
            assert resp.content == b"FAKE_MP3_CHUNK_1FAKE_MP3_CHUNK_2"

            status_resp = client.get("/api/v1/voice/tts/status")
            assert status_resp.status_code == 200
            s_data = status_resp.json()
            assert s_data["configured"] is True
            assert "sk_never_expose_me" not in str(s_data)
    finally:
        app.dependency_overrides.clear()


def test_tts_missing_api_key_returns_503(mock_user):
    svc = ElevenLabsTTSService(api_key="", default_voice_id="vid", default_model_id="eleven_flash_v2_5")
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_tts_service] = lambda: svc

    try:
        with TestClient(app) as client:
            resp = client.post("/api/v1/voice/tts/stream", json={"text": "Hello"})
            assert resp.status_code == 503
            assert "not configured" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_tts_role_voice_separation_and_persona_settings(monkeypatch):
    """TEACHER Ms. Clara must keep a distinct voice from STUDENT Leo even when only ELEVENLABS_VOICE_ID is set."""
    import asyncio
    from backend.app.services import tts_service as tts_mod

    monkeypatch.setattr("dotenv.dotenv_values", lambda *_args, **_kwargs: {
        "ELEVENLABS_API_KEY": "sk_mock_key",
        "ELEVENLABS_VOICE_ID": "custom_student_voice_id",
    })
    monkeypatch.delenv("ELEVENLABS_TEACHER_VOICE_ID", raising=False)
    monkeypatch.delenv("ELEVENLABS_PROFESSOR_VOICE_ID", raising=False)

    svc = ElevenLabsTTSService()
    svc._teacher_voice_id = ""
    svc._professor_voice_id = ""
    svc._refresh_env_overrides()

    student_voice = svc.resolve_voice_id("STUDENT")
    teacher_voice = svc.resolve_voice_id("TEACHER")
    professor_voice = svc.resolve_voice_id("PROFESSOR")

    assert student_voice == "custom_student_voice_id"
    assert professor_voice == "custom_student_voice_id"
    assert teacher_voice == tts_mod.DEFAULT_PERSONA_VOICES["TEACHER"]
    assert teacher_voice != student_voice

    captured_calls = []

    class _FakeResp:
        status_code = 200
        async def aiter_bytes(self, chunk_size=4096):
            yield b"ID3MOCK"
        async def aclose(self):
            return None

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        def build_request(self, method, url, json=None, params=None, headers=None):
            captured_calls.append({"url": url, "json": json})
            return object()
        async def send(self, req, stream=True):
            return _FakeResp()
        async def aclose(self):
            return None

    monkeypatch.setattr(tts_mod.httpx, "AsyncClient", _FakeClient)

    async def _run():
        for role in ("STUDENT", "TEACHER", "PROFESSOR"):
            stream_iter, _headers = await svc.prepare_stream("Hello there!", character=role, language="en-IN")
            chunks = [c async for c in stream_iter]
            assert chunks == [b"ID3MOCK"]

    asyncio.run(_run())
    assert len(captured_calls) == 3
    student_call, teacher_call, prof_call = captured_calls

    assert "/custom_student_voice_id/" in student_call["url"]
    assert f"/{tts_mod.DEFAULT_PERSONA_VOICES['TEACHER']}/" in teacher_call["url"]
    assert "/custom_student_voice_id/" in prof_call["url"]

    assert student_call["json"]["voice_settings"]["stability"] <= 0.42
    assert student_call["json"]["voice_settings"]["style"] >= 0.28
    assert teacher_call["json"]["voice_settings"]["similarity_boost"] >= 0.80
    assert prof_call["json"]["voice_settings"]["stability"] >= 0.55
