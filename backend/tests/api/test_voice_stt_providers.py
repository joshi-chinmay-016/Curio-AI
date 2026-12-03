"""
Tests for configurable Voice STT providers (Whisper & ElevenLabs Scribe) and language hints.
"""
import io
import uuid
import wave
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from backend.app.api.deps import get_current_active_user
from backend.app.core.config import settings
from backend.app.main import app
from backend.app.models.user import User
from backend.app.services.voice_service import VoiceService, get_voice_service


def _dummy_wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


@pytest.fixture
def mock_user():
    u = MagicMock(spec=User)
    u.id = uuid.uuid4()
    u.email = "stt@curio.ai"
    u.is_active = True
    return u


def test_whisper_receives_normalized_language_hint(mock_user):
    mock_model = MagicMock()
    seg = MagicMock()
    seg.text = "Binary search works on sorted arrays."
    info = MagicMock()
    info.language = "en"
    mock_model.transcribe.return_value = ([seg], info)

    svc = VoiceService(model=mock_model)
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_voice_service] = lambda: svc

    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/v1/voice/transcribe",
                files={"file": ("speech.wav", _dummy_wav(), "audio/wav")},
                data={"language": "en-IN"},
            )
            assert resp.status_code == 200
            assert resp.json()["text"] == "Binary search works on sorted arrays."
            _, kwargs = mock_model.transcribe.call_args
            assert kwargs.get("language") == "en"
    finally:
        app.dependency_overrides.clear()


def test_elevenlabs_stt_provider_transcribes_with_language(mock_user):
    svc = VoiceService(stt_provider="elevenlabs", stt_fallback_provider="")
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_voice_service] = lambda: svc

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "text": "पुनरावृत्ति एक आधार स्थिति पर रुकती है।",
        "language_code": "hi",
    }

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    try:
        with patch.object(settings, "ELEVENLABS_API_KEY", "sk_test_key"):
            with patch("httpx.AsyncClient", return_value=mock_client):
                with TestClient(app) as client:
                    resp = client.post(
                        "/api/v1/voice/transcribe",
                        files={"file": ("hindi.wav", _dummy_wav(), "audio/wav")},
                        data={"language": "hi"},
                    )
                    assert resp.status_code == 200
                    data = resp.json()
                    assert data["language"] == "hi"
                    assert "पुनरावृत्ति" in data["text"]
    finally:
        app.dependency_overrides.clear()
