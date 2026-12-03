"""
Comprehensive tests for OllamaLLMProvider, FallbackLLMProvider, and CurioEngine parity.

Covers:
1. Primary provider success (no fallback invoked, observability metadata recorded).
2. Primary rate limit (429), timeout, and 5xx outages -> clean fallback to Ollama.
3. Non-retryable failures (401 auth error, 400 invalid input, application bugs) -> NO fallback.
4. Ollama unavailable (ConnectError) and missing model (404) graceful error handling.
5. Ollama structured JSON parsing with <think> removal and markdown fence stripping.
6. CurioEngine end-to-end learning-state consistency when running on Ollama fallback.
7. Messages API HTTP graceful error response when all LLM providers fail.
"""
import json
import uuid
from unittest.mock import MagicMock, patch
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.ai.engine import CurioEngine
from backend.app.ai.providers.errors import (
    AllLLMProvidersFailedError,
    NonRetryableLLMError,
    RetryableLLMError,
)
from backend.app.ai.providers.factory import create_llm_provider
from backend.app.ai.providers.fallback_provider import FallbackLLMProvider
from backend.app.ai.providers.groq_provider import GroqLLMProvider
from backend.app.ai.providers.ollama_provider import OllamaLLMProvider
from backend.app.ai.schemas import (
    AIContext,
    AIResponse,
    AIResult,
    ChatMessage,
    ConversationContext,
    InputType,
    LearningContext,
    LearningDecision,
    Mode,
    Role,
    SessionInfo,
    SessionState,
    SourceMode,
    StateUpdates,
    Strategy,
    TurnEvaluation,
)
from backend.app.api.deps import get_current_active_user
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.models.user import User


def _make_context(topic: str = "Binary Search") -> AIContext:
    return AIContext(
        session=SessionInfo(
            session_id="test_ollama_session",
            topic=topic,
            source_mode=SourceMode.GENERAL,
        ),
        current_state=SessionState(
            session_id="test_ollama_session",
            current_mode=Mode.STUDENT,
            current_difficulty=1,
            understanding_confidence=0.4,
            active_concept="Core Definition",
            consecutive_failures=0,
            consecutive_successes=0,
        ),
        conversation=ConversationContext(
            recent_messages=[
                ChatMessage(
                    role=Role.USER,
                    content="Binary search divides a sorted array in half each step to locate a target value.",
                    input_type=InputType.TEXT,
                )
            ],
            message_count=1,
        ),
        learning_context=LearningContext(
            mastered_concepts=[],
            unresolved_misconceptions=[],
            recent_evaluations=[],
        ),
    )


def _valid_eval_dict() -> dict:
    return {
        "correctness": 0.85,
        "clarity": 0.85,
        "completeness": 0.75,
        "depth": 0.7,
        "relevance": 1.0,
        "stuck_probability": 0.05,
        "misconceptions": [],
        "missing_concepts": ["time complexity"],
        "undefined_terms": [],
        "mastered_concepts": ["divide and conquer"],
        "knowledge_gap": None,
        "recommended_strategy": "PROBE_WHY",
        "recommended_difficulty": 2,
    }


# =============================================================================
# 1. Primary Success & Controlled Fallback Behavior
# =============================================================================

@patch("groq.Groq")
def test_primary_success_does_not_invoke_fallback(mock_groq_cls):
    mock_client = MagicMock()
    mock_groq_cls.return_value = mock_client
    mock_client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content="How do we compute the middle index safely?"))]
    )

    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    fallback = MagicMock(spec=OllamaLLMProvider)
    fallback.provider_name = "ollama"

    provider = FallbackLLMProvider(primary=primary, fallback=fallback)
    res = provider.generate_text("Ask about midpoint calculation")

    assert res == "How do we compute the middle index safely?"
    assert provider.last_provider_used == "groq"
    assert provider.last_fallback_used is False
    assert provider.primary_success_count == 1
    assert provider.fallback_success_count == 0
    fallback.generate_text.assert_not_called()


@patch("groq.Groq")
@patch("httpx.Client")
def test_rate_limit_429_triggers_ollama_fallback(mock_httpx_cls, mock_groq_cls):
    # Groq raises a 429 rate-limit style error
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq

    class RateLimitError(Exception):
        status_code = 429

    mock_groq.chat.completions.create.side_effect = RateLimitError("Too many requests")

    # Ollama HTTP mock returns valid structured TurnEvaluation
    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": f"<think>evaluating turn</think>\n```json\n{json.dumps(_valid_eval_dict())}\n```"
        }
    }
    mock_http_client.post.return_value = mock_resp

    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)
    provider = FallbackLLMProvider(primary=primary, fallback=ollama)

    eval_out = provider.generate_structured("Evaluate user answer", TurnEvaluation)

    assert isinstance(eval_out, TurnEvaluation)
    assert eval_out.correctness == 0.85
    assert eval_out.recommended_strategy == Strategy.PROBE_WHY
    assert provider.last_provider_used == "ollama:qwen3:4b"
    assert provider.last_fallback_used is True
    assert "rate_limit" in (provider.last_fallback_reason or "")
    assert provider.fallback_success_count == 1


@patch("groq.Groq")
@patch("httpx.Client")
def test_timeout_triggers_ollama_fallback(mock_httpx_cls, mock_groq_cls):
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq

    class APITimeoutError(TimeoutError):
        pass

    mock_groq.chat.completions.create.side_effect = APITimeoutError("Request timed out")

    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": "<think>short thought</think>Wait, what happens if the array has duplicate elements?"
        }
    }
    mock_http_client.post.return_value = mock_resp

    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)
    provider = FallbackLLMProvider(primary=primary, fallback=ollama)

    txt = provider.generate_text("Ask a student question")

    assert txt == "Wait, what happens if the array has duplicate elements?"
    assert provider.last_provider_used == "ollama:qwen3:4b"
    assert provider.last_fallback_used is True
    assert "timeout" in (provider.last_fallback_reason or "")


# =============================================================================
# 2. Non-Retryable Failures MUST NOT Trigger Fallback
# =============================================================================

@patch("groq.Groq")
def test_auth_failure_does_not_fallback_to_ollama(mock_groq_cls):
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq

    class AuthenticationError(Exception):
        status_code = 401

    mock_groq.chat.completions.create.side_effect = AuthenticationError("Invalid API key gsk_secret_123")

    primary = GroqLLMProvider(api_key="gsk_secret_123", raise_on_error=True)
    fallback = MagicMock(spec=OllamaLLMProvider)
    provider = FallbackLLMProvider(primary=primary, fallback=fallback)

    with pytest.raises(NonRetryableLLMError) as exc_info:
        provider.generate_text("Test prompt")

    assert exc_info.value.category == "auth_error"
    assert "gsk_secret_123" not in str(exc_info.value)
    fallback.generate_text.assert_not_called()


@patch("groq.Groq")
def test_invalid_input_400_does_not_fallback(mock_groq_cls):
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq

    class BadRequestError(Exception):
        status_code = 400

    mock_groq.chat.completions.create.side_effect = BadRequestError("Prompt exceeds context length")

    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    fallback = MagicMock(spec=OllamaLLMProvider)
    provider = FallbackLLMProvider(primary=primary, fallback=fallback)

    with pytest.raises(NonRetryableLLMError) as exc_info:
        provider.generate_text("Test prompt")

    assert exc_info.value.category == "invalid_input"
    fallback.generate_text.assert_not_called()


def test_empty_prompt_rejected_without_fallback():
    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    fallback = MagicMock(spec=OllamaLLMProvider)
    provider = FallbackLLMProvider(primary=primary, fallback=fallback)

    with pytest.raises(NonRetryableLLMError):
        provider.generate_text("   ")

    fallback.generate_text.assert_not_called()


# =============================================================================
# 3. Ollama Unavailable, Missing Model, and Schema Retry
# =============================================================================

@patch("groq.Groq")
@patch("httpx.Client")
def test_ollama_unavailable_raises_graceful_error(mock_httpx_cls, mock_groq_cls):
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq
    mock_groq.chat.completions.create.side_effect = ConnectionError("Groq network unreachable")

    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client
    mock_http_client.post.side_effect = httpx.ConnectError("Connection refused")

    primary = GroqLLMProvider(api_key="gsk_dummy_key", raise_on_error=True)
    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)
    provider = FallbackLLMProvider(primary=primary, fallback=ollama)

    with pytest.raises(AllLLMProvidersFailedError) as exc_info:
        provider.generate_structured("Evaluate answer", TurnEvaluation)

    assert exc_info.value.status_code == 502
    assert "unavailable" in exc_info.value.message.lower()


@patch("httpx.Client")
def test_ollama_missing_model_404_raises_clear_error(mock_httpx_cls):
    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client
    mock_resp = MagicMock()
    mock_resp.status_code = 404
    mock_resp.text = "model 'qwen3:4b' not found"
    mock_http_client.post.return_value = mock_resp

    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)

    with pytest.raises(NonRetryableLLMError) as exc_info:
        ollama.generate_text("Hello student")

    assert exc_info.value.category == "model_not_found"
    assert "ollama pull qwen3:4b" in str(exc_info.value)


@patch("httpx.Client")
def test_ollama_schema_400_retries_with_generic_json_format(mock_httpx_cls):
    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client

    resp_400 = MagicMock(status_code=400, text="unsupported schema keyword")
    resp_200 = MagicMock(
        status_code=200,
        json=lambda: {"message": {"content": json.dumps(_valid_eval_dict())}},
    )
    mock_http_client.post.side_effect = [resp_400, resp_200]

    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)
    res = ollama.generate_structured("Evaluate answer", TurnEvaluation)

    assert isinstance(res, TurnEvaluation)
    assert res.correctness == 0.85
    assert mock_http_client.post.call_count == 2
    second_payload = mock_http_client.post.call_args_list[1][1]["json"]
    assert second_payload["format"] == "json"


# =============================================================================
# 4. CurioEngine Pedagogical Parity Under Ollama Fallback
# =============================================================================

@patch("groq.Groq")
@patch("httpx.Client")
def test_curio_engine_preserves_state_and_invariants_on_ollama_fallback(mock_httpx_cls, mock_groq_cls):
    mock_groq = MagicMock()
    mock_groq_cls.return_value = mock_groq

    class RateLimitError(Exception):
        status_code = 429

    mock_groq.chat.completions.create.side_effect = RateLimitError("Rate limit reached")

    mock_http_client = MagicMock()
    mock_httpx_cls.return_value.__enter__.return_value = mock_http_client

    def fake_ollama_post(url, json=None, **kwargs):
        messages = json.get("messages", [])
        sys_msg = (messages[0].get("content", "") if messages else "").lower()
        user_msg = (messages[1].get("content", "") if len(messages) > 1 else "").lower()

        if "conceptmodel" in sys_msg or "concept model" in user_msg:
            payload = {
                "topic": "Binary Search",
                "concepts": [
                    {
                        "id": "core_definition",
                        "name": "Core Definition",
                        "definition": "Halves search space each step.",
                        "prerequisites": [],
                        "difficulty_level": 1,
                    },
                    {
                        "id": "time_complexity",
                        "name": "Time Complexity",
                        "definition": "Runs in O(log n) time.",
                        "prerequisites": ["core_definition"],
                        "difficulty_level": 2,
                    },
                ],
                "relationships": [
                    {
                        "source_concept_id": "core_definition",
                        "target_concept_id": "time_complexity",
                        "relation_type": "PREREQUISITE_OF",
                    }
                ],
            }
            return MagicMock(status_code=200, json=lambda: {"message": {"content": __import__("json").dumps(payload)}})

        if "turninterpretation" in sys_msg or "turn interpreter" in user_msg:
            payload = {
                "intent": "ANSWER_ATTEMPT",
                "is_answer_attempt": True,
                "is_question": False,
                "is_help_request": False,
                "referenced_concept": "core_definition",
                "target": "core_definition",
                "answer_evidence": "divides sorted array in half",
                "requested_action": None,
                "confidence": 0.9,
            }
            return MagicMock(status_code=200, json=lambda: {"message": {"content": __import__("json").dumps(payload)}})

        if "candidatelist" in sys_msg or "candidate" in user_msg:
            payload = {
                "candidates": [
                    {
                        "candidate_id": "c1",
                        "question_text": "Why does halving the search space each step give logarithmic time complexity?",
                        "rationale": "Probes time complexity",
                    },
                    {
                        "candidate_id": "c2",
                        "question_text": "How does checking the midpoint allow us to discard half of the elements?",
                        "rationale": "Probes mechanism",
                    },
                    {
                        "candidate_id": "c3",
                        "question_text": "What happens if the array is not sorted before we check the middle element?",
                        "rationale": "Edge condition",
                    },
                ]
            }
            return MagicMock(status_code=200, json=lambda: {"message": {"content": __import__("json").dumps(payload)}})

        if "turnevaluation" in sys_msg or "evaluate" in user_msg:
            return MagicMock(
                status_code=200,
                json=lambda: {"message": {"content": __import__("json").dumps(_valid_eval_dict())}},
            )

        return MagicMock(
            status_code=200,
            json=lambda: {"message": {"content": "How does halving the array guarantee we don't miss the target?"}},
        )

    mock_http_client.post.side_effect = fake_ollama_post

    primary = GroqLLMProvider(api_key="gsk_test", raise_on_error=True)
    ollama = OllamaLLMProvider(base_url="http://localhost:11434", model="qwen3:4b", max_retries=0)
    provider = FallbackLLMProvider(primary=primary, fallback=ollama)
    engine = CurioEngine(provider=provider)

    result: AIResult = engine.process(_make_context())

    assert isinstance(result, AIResult)
    assert isinstance(result.evaluation, TurnEvaluation)
    assert isinstance(result.decision, LearningDecision)
    assert isinstance(result.response, AIResponse)
    assert isinstance(result.state_updates, StateUpdates)
    assert result.response.content.count("?") == 1
    assert result.response.metadata.get("llm_provider_used") == "ollama:qwen3:4b"
    assert result.response.metadata.get("llm_fallback_used") is True


# =============================================================================
# 5. Factory & FastAPI Graceful Error Handling
# =============================================================================

def test_factory_builds_fallback_stack():
    provider = create_llm_provider(
        primary_name="groq",
        fallback_name="ollama",
        fallback_enabled=True,
    )
    assert isinstance(provider, FallbackLLMProvider)
    assert isinstance(provider.primary, GroqLLMProvider)
    assert isinstance(provider.fallback, OllamaLLMProvider)
    assert provider.primary.raise_on_error is True


def test_messages_endpoint_returns_graceful_502_when_all_providers_fail():
    mock_user = User(id=uuid.uuid4(), email="test@curio.ai", is_active=True)
    mock_db = MagicMock()
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_db] = lambda: mock_db

    try:
        with patch("backend.app.api.v1.messages.chat_service.send_message") as mock_send:
            mock_send.side_effect = AllLLMProvidersFailedError(
                message="Both primary AI provider ('groq') and local fallback ('ollama') are unavailable."
            )
            client = TestClient(app)
            resp = client.post(
                f"/api/v1/sessions/{uuid.uuid4()}/messages",
                json={"content": "Binary search splits an array", "input_type": "TEXT"},
            )
            assert resp.status_code == 502
            assert "unavailable" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()
