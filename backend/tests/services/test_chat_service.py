from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4
import pytest

from backend.app.ai.engine import CurioEngine
from backend.app.ai.providers.groq_provider import GroqLLMProvider
from backend.app.ai.providers.mock_provider import MockLLMProvider
from backend.app.services.chat_service import ChatService
from backend.app.schemas.message import (
    MessageCreate,
    ChatTurnResponse,
    MessageResponse,
    TurnEvaluationResponse,
    LearningDecisionResponse,
)
from backend.app.schemas.common import (
    LearningMode,
    LearningStrategy,
    InputType as CommonInputType,
)
from backend.app.ai.schemas import (
    AIContext,
    AIResult,
    AIResponse,
    CurrentQuestion,
    InputType,
    LearningDecision,
    LearningObjective,
    Mode,
    ModeTransition,
    QuestionSpecification,
    StateUpdates,
    Strategy,
    TeacherIntervention,
    TurnEvaluation,
    TurnInterpretation,
)
from backend.app.ai.answer_intelligence.schemas import (
    AssessmentClassification,
    AssessmentIntent,
    AssessmentStatus,
    ClaimType,
    CompletenessLevel,
    CorrectnessLevel,
    EvidenceItem,
    EvidenceStatus,
    LearnerClaim,
    LearningAssessment,
    MisconceptionEvidence,
    RelevanceLevel,
)


def create_dummy_db_session(session_id, current_mode="STUDENT", current_qid=None):
    """Helper to mock a database Session and SessionState."""
    db_session = MagicMock()
    db_session.id = session_id
    db_session.topic = "Photosynthesis"
    db_session.source_type = "GENERAL"

    db_state = MagicMock()
    db_state.session_id = session_id
    db_state.current_mode = current_mode
    db_state.difficulty = 2
    db_state.confidence = 0.6
    db_state.active_concept = "Light Reaction"
    db_state.current_question_id = current_qid
    db_state.interrupted_question_id = None
    db_state.consecutive_strong_answers = 2
    db_state.consecutive_weak_answers = 0
    db_state.unresolved_misconceptions = ["misconception_solar"]
    db_state.mastered_concepts = ["chlorophyll_basics"]
    db_state.teacher_attempt_count = 0
    db_state.teacher_intervention = None

    db_session.state = db_state
    return db_session


def create_dummy_message(msg_id, session_id, sender, content):
    """Helper to mock a database Message."""
    msg = MagicMock()
    msg.id = msg_id
    msg.session_id = session_id
    msg.sender = sender
    msg.content = content
    msg.input_type = "TEXT"
    msg.created_at = datetime.now(timezone.utc)
    return msg


def create_mock_ai_result(
    next_mode=Mode.STUDENT,
    strategy=Strategy.PROBE_WHY,
    state_updates=None,
):
    """Helper to build a strongly-typed AIResult."""
    evaluation = TurnEvaluation(
        correctness=0.9,
        clarity=0.85,
        completeness=0.8,
        depth=0.7,
        relevance=1.0,
        stuck_probability=0.05,
        misconceptions=[],
        missing_concepts=[],
        undefined_terms=[],
        mastered_concepts=["light_photons"],
        knowledge_gap=None,
        recommended_strategy=Strategy.INCREASE_DIFFICULTY,
        recommended_difficulty=3,
    )

    decision = LearningDecision(
        next_mode=next_mode,
        strategy=strategy,
        difficulty=3,
        confidence=0.8,
        reason="Demonstrates solid understanding.",
        active_concept="Dark Reaction",
        should_offer_termination=False,
        should_restore_interrupted_question=False,
    )

    response = AIResponse(
        content="Excellent! Now how does the Calvin cycle use the ATP produced?",
        mode=next_mode,
        strategy=strategy,
        difficulty=3,
        confidence=0.8,
    )

    updates = state_updates or StateUpdates(
        confidence=0.8,
        difficulty=3,
        active_concept="Dark Reaction",
        consecutive_successes=3,
        consecutive_failures=0,
    )

    return AIResult(
        evaluation=evaluation,
        decision=decision,
        response=response,
        state_updates=updates,
    )


def test_send_message_invokes_curio_engine_with_canonical_context():
    """Verify CurioEngine.process(context) is invoked with canonical nested AIContext and persisted state."""
    session_id = uuid4()
    q_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    # Mock repositories
    db_session = create_dummy_db_session(session_id, current_mode="STUDENT", current_qid=q_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    prev_ai_q = create_dummy_message(q_id, session_id, "AI", "What absorbs the light in plant leaves?")
    service.message_repo.list_by_session = MagicMock(return_value=[prev_ai_q])

    user_msg_id = uuid4()
    mock_user_msg = create_dummy_message(user_msg_id, session_id, "USER", "Chlorophyll absorbs sunlight.")
    ai_msg_id = uuid4()
    mock_ai_msg = create_dummy_message(ai_msg_id, session_id, "AI", "Excellent! Now how does the Calvin cycle work?")

    service.message_repo.create_message = MagicMock(side_effect=[mock_user_msg, mock_ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    # Call send_message
    message_in = MessageCreate(content="Chlorophyll absorbs sunlight.", input_type=CommonInputType.TEXT)
    response = service.send_message(mock_db, session_id, message_in)

    # 1. Assert CurioEngine was invoked
    mock_engine.process.assert_called_once()
    context: AIContext = mock_engine.process.call_args[0][0]

    assert isinstance(context, AIContext)
    # Session info
    assert context.session.session_id == str(session_id)
    assert context.session.topic == "Photosynthesis"
    # State fields
    assert context.current_state.understanding_confidence == 0.6
    assert context.current_state.unresolved_misconceptions == ["misconception_solar"]
    assert context.current_state.consecutive_successes == 2
    assert context.current_state.consecutive_failures == 0
    assert context.current_state.active_concept == "Light Reaction"
    assert context.current_state.current_mode == Mode.STUDENT
    assert context.current_state.current_difficulty == 2

    # CurrentQuestion hydration
    assert isinstance(context.current_state.current_question, CurrentQuestion)
    assert context.current_state.current_question.id == str(q_id)
    assert context.current_state.current_question.content == "What absorbs the light in plant leaves?"
    assert context.current_state.current_question.concept == "Light Reaction"
    assert context.current_state.current_question.difficulty == 2

    # Learning context
    assert context.learning_context.mastered_concepts == ["chlorophyll_basics"]
    assert context.learning_context.unresolved_misconceptions == ["misconception_solar"]


def test_send_message_merges_partial_state_updates():
    """Verify that when StateUpdates has None for some fields, existing database state is preserved."""
    session_id = uuid4()
    mock_db = MagicMock()

    # State updates where difficulty, active_concept, and streaks are None
    partial_updates = StateUpdates(
        confidence=0.95,
        current_mode=Mode.TEACHER,
        difficulty=None,
        active_concept=None,
        mastered_concepts=["light_photons"],
        consecutive_successes=None,
        consecutive_failures=None,
    )
    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result(
        next_mode=Mode.TEACHER,
        strategy=Strategy.TEACH_GAP,
        state_updates=partial_updates,
    )

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
    db_session.state.difficulty = 4
    db_session.state.active_concept = "Calvin Cycle"
    db_session.state.confidence = 0.5

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "I don't understand.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Let me explain step by step.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="I don't understand.", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    # Verify what was passed to session_repo.update_state
    service.session_repo.update_state.assert_called_once()
    saved_state = service.session_repo.update_state.call_args[0][2]

    # Non-None fields from updates should be applied
    assert saved_state.confidence == 0.95
    assert saved_state.current_mode == LearningMode.TEACHER
    # None fields in updates should preserve existing DB values
    assert saved_state.difficulty == 4
    assert saved_state.active_concept == "Calvin Cycle"
    # Mastered concepts should include existing plus any new
    assert "chlorophyll_basics" in saved_state.mastered_concepts
    assert "light_photons" in saved_state.mastered_concepts


def test_send_message_explicit_enum_conversions():
    """Verify Mode and Strategy enums are converted to LearningMode and LearningStrategy explicitly."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result(
        next_mode=Mode.TEACHER,
        strategy=Strategy.TEACH_GAP,
    )

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Help me understand.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Here is a breakdown.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Help me understand.", input_type=CommonInputType.TEXT)
    turn_response = service.send_message(mock_db, session_id, message_in)

    # API response checks
    assert isinstance(turn_response.decision.next_mode, LearningMode)
    assert turn_response.decision.next_mode == LearningMode.TEACHER

    assert isinstance(turn_response.decision.strategy, LearningStrategy)
    assert turn_response.decision.strategy == LearningStrategy.TEACH_GAP

    assert isinstance(turn_response.evaluation.recommended_strategy, LearningStrategy)
    assert turn_response.evaluation.recommended_strategy == LearningStrategy.INCREASE_DIFFICULTY


def test_send_message_preserves_api_response_format():
    """Verify ChatService returns an exact ChatTurnResponse with correct payload types."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Hello")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Welcome!")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Hello", input_type=CommonInputType.TEXT)
    res = service.send_message(mock_db, session_id, message_in)

    assert isinstance(res, ChatTurnResponse)
    assert isinstance(res.user_message, MessageResponse)
    assert isinstance(res.ai_message, MessageResponse)
    assert isinstance(res.evaluation, TurnEvaluationResponse)
    assert isinstance(res.decision, LearningDecisionResponse)

    assert res.user_message.message_id == user_msg.id
    assert res.user_message.content == "Hello"
    assert res.ai_message.message_id == ai_msg.id
    assert res.ai_message.content == "Welcome!"
    assert res.evaluation.correctness == 0.9


def test_send_message_safe_question_hydration_when_missing():
    """Verify that if current_question_id is None or unfound, current_question is None (no fake data)."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    # current_question_id is set to a UUID that does NOT exist in db_history
    unfound_qid = uuid4()
    db_session = create_dummy_db_session(session_id, current_qid=unfound_qid)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    # Empty message history
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "First answer.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "First question.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="First answer.", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    context: AIContext = mock_engine.process.call_args[0][0]
    assert context.current_state.current_question is None


def test_send_message_raises_when_session_not_found():
    """Verify ValueError is raised if the session does not exist."""
    session_id = uuid4()
    mock_db = MagicMock()

    service = ChatService(ai_engine=MagicMock())
    service.session_repo.get = MagicMock(return_value=None)

    message_in = MessageCreate(content="Hello", input_type=CommonInputType.TEXT)
    with pytest.raises(ValueError, match=f"Active session {session_id} not found."):
        service.send_message(mock_db, session_id, message_in)


def test_get_messages_mapping():
    """Verify get_messages cleanly maps database messages to MessageResponse."""
    session_id = uuid4()
    mock_db = MagicMock()

    service = ChatService(ai_engine=MagicMock())
    m1 = create_dummy_message(uuid4(), session_id, "USER", "Msg 1")
    m2 = create_dummy_message(uuid4(), session_id, "AI", "Msg 2")
    service.message_repo.list_by_session = MagicMock(return_value=[m1, m2])

    responses = service.get_messages(mock_db, session_id)
    assert len(responses) == 2
    assert responses[0].message_id == m1.id
    assert responses[0].sender == "USER"
    assert responses[1].message_id == m2.id
    assert responses[1].sender == "AI"


def test_question_hydration_uuid_vs_string_id_comparison():
    """Verify safe str(message.id) == str(target_id) comparison when types are mismatched (UUID vs str)."""
    session_id = uuid4()
    q_uuid = uuid4()
    int_uuid = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    # Session state has string representations of the UUIDs
    db_session = create_dummy_db_session(session_id)
    db_session.state.current_question_id = str(q_uuid)  # Target is string
    db_session.state.interrupted_question_id = str(int_uuid)  # Target is string

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    # Message objects in history have native UUID objects
    q_msg = create_dummy_message(q_uuid, session_id, "AI", "What is chlorophyll?")  # Message has UUID
    int_msg = create_dummy_message(int_uuid, session_id, "AI", "What is a chloroplast?")  # Message has UUID
    service.message_repo.list_by_session = MagicMock(return_value=[int_msg, q_msg])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Answer")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Follow up")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Answer", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    context: AIContext = mock_engine.process.call_args[0][0]
    assert context.current_state.current_question is not None
    assert context.current_state.current_question.id == str(q_uuid)
    assert context.current_state.current_question.content == "What is chlorophyll?"

    assert context.current_state.interrupted_question is not None
    assert context.current_state.interrupted_question.id == str(int_uuid)
    assert context.current_state.interrupted_question.content == "What is a chloroplast?"


def test_input_type_normalization_lowercase():
    """Verify lowercase 'text' and 'voice' strings are safely normalized to uppercase enums."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    # History contains lowercase input_type strings
    m1 = create_dummy_message(uuid4(), session_id, "USER", "Hello lowercase text")
    m1.input_type = "text"
    m2 = create_dummy_message(uuid4(), session_id, "AI", "Audio response")
    m2.input_type = "voice"
    service.message_repo.list_by_session = MagicMock(return_value=[m1, m2])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Hi")
    user_msg.input_type = "text"
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Bye")
    ai_msg.input_type = "text"
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Hi", input_type=CommonInputType.TEXT)
    turn_response = service.send_message(mock_db, session_id, message_in)

    # 1. AIContext ChatMessage normalization
    context: AIContext = mock_engine.process.call_args[0][0]
    assert context.conversation.recent_messages[0].input_type == InputType.TEXT
    assert context.conversation.recent_messages[1].input_type == InputType.VOICE

    # 2. API Response normalization
    assert turn_response.user_message.input_type == CommonInputType.TEXT
    assert turn_response.ai_message.input_type == CommonInputType.TEXT

    # 3. get_messages normalization
    retrieved = service.get_messages(mock_db, session_id)
    assert retrieved[0].input_type == CommonInputType.TEXT
    assert retrieved[1].input_type == CommonInputType.VOICE


def test_input_type_normalization_missing():
    """Verify None or missing input_type safely defaults to TEXT without raising exceptions."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    # Message with None and message without input_type attribute
    m1 = create_dummy_message(uuid4(), session_id, "USER", "None input type")
    m1.input_type = None

    m2 = MagicMock(spec=["id", "session_id", "sender", "content", "created_at"])
    m2.id = uuid4()
    m2.session_id = session_id
    m2.sender = "AI"
    m2.content = "Missing attribute"
    m2.created_at = datetime.now(timezone.utc)
    service.message_repo.list_by_session = MagicMock(return_value=[m1, m2])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Hi")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Bye")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Hi", input_type=CommonInputType.TEXT)
    turn_response = service.send_message(mock_db, session_id, message_in)

    context: AIContext = mock_engine.process.call_args[0][0]
    assert context.conversation.recent_messages[0].input_type == InputType.TEXT
    assert context.conversation.recent_messages[1].input_type == InputType.TEXT

    retrieved = service.get_messages(mock_db, session_id)
    assert retrieved[0].input_type == CommonInputType.TEXT
    assert retrieved[1].input_type == CommonInputType.TEXT


def test_question_hydration_missing_question_ids():
    """Verify that when question IDs are None, empty, or unfound, hydration safely yields None."""
    session_id = uuid4()
    mock_db = MagicMock()

    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)

    # 1. Both IDs are explicitly None
    db_session = create_dummy_db_session(session_id)
    db_session.state.current_question_id = None
    db_session.state.interrupted_question_id = None

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    m1 = create_dummy_message(uuid4(), session_id, "USER", "Msg")
    service.message_repo.list_by_session = MagicMock(return_value=[m1])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Hi")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Bye")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Hi", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    context: AIContext = mock_engine.process.call_args[0][0]
    assert context.current_state.current_question is None
    assert context.current_state.interrupted_question is None

    # 2. Both IDs point to messages not in history
    db_session.state.current_question_id = uuid4()
    db_session.state.interrupted_question_id = uuid4()

    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.send_message(mock_db, session_id, message_in)

    context2: AIContext = mock_engine.process.call_args[0][0]
    assert context2.current_state.current_question is None
    assert context2.current_state.interrupted_question is None


def test_chat_service_default_initialization_injects_groq_provider():
    """Verify ChatService() without arguments initializes CurioEngine with configured Groq + Ollama fallback stack."""
    from backend.app.ai.providers.fallback_provider import FallbackLLMProvider
    from backend.app.ai.providers.ollama_provider import OllamaLLMProvider

    service = ChatService()
    assert isinstance(service.ai_engine, CurioEngine)
    assert service.ai_engine.provider is service.ai_provider
    if isinstance(service.ai_provider, FallbackLLMProvider):
        assert isinstance(service.ai_provider.primary, GroqLLMProvider)
        assert isinstance(service.ai_provider.fallback, OllamaLLMProvider)
    else:
        assert isinstance(service.ai_provider, GroqLLMProvider)


def test_chat_service_explicit_engine_preserved():
    """Verify an explicitly injected CurioEngine is preserved and not overwritten."""
    mock_engine = MagicMock(spec=CurioEngine)
    service = ChatService(ai_engine=mock_engine)
    assert service.ai_engine is mock_engine


def test_chat_service_custom_provider_injection():
    """Verify that a custom BaseAIProvider injected into ChatService is passed to CurioEngine."""
    mock_provider = MockLLMProvider()
    service = ChatService(ai_provider=mock_provider)
    assert service.ai_provider is mock_provider
    assert service.ai_engine.provider is mock_provider


def test_legacy_orchestrator_not_present_or_invoked():
    """Verify that legacy AIOrchestrator attribute is removed and not invoked during execution."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)
    # Ensure legacy orchestrator attribute is removed from ChatService
    assert not hasattr(service, "orchestrator")

    # Ensure AIOrchestrator is not called anywhere during send_message
    with patch("backend.app.ai.orchestrator.AIOrchestrator") as mock_orchestrator:
        db_session = create_dummy_db_session(session_id)
        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])

        user_msg = create_dummy_message(uuid4(), session_id, "USER", "Hello")
        ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Welcome!")
        service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Hello", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        mock_orchestrator.assert_not_called()


def test_send_message_hydrates_teacher_state_into_aicontext():
    """Verify teacher_attempt_count and teacher_intervention are hydrated into AIContext."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result(next_mode=Mode.TEACHER)

    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id, current_mode="TEACHER")
    db_session.state.teacher_attempt_count = 2
    db_session.state.teacher_intervention = {
        "active": True,
        "gap": "Misunderstands chain rule",
        "attempt_count": 2,
        "verification_required": True,
    }

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "I don't understand the inner derivative.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Let's break down inner vs outer functions.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="I don't understand the inner derivative.", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    mock_engine.process.assert_called_once()
    context: AIContext = mock_engine.process.call_args[0][0]

    # Verify current_state hydration
    assert context.current_state.teacher_attempt_count == 2
    assert isinstance(context.current_state.teacher_intervention, TeacherIntervention)
    assert context.current_state.teacher_intervention.active is True
    assert context.current_state.teacher_intervention.gap == "Misunderstands chain rule"
    assert context.current_state.teacher_intervention.attempt_count == 2
    assert context.current_state.teacher_intervention.verification_required is True

    # Verify learning_context hydration
    assert isinstance(context.learning_context.teacher_intervention, TeacherIntervention)
    assert context.learning_context.teacher_intervention.gap == "Misunderstands chain rule"


def test_send_message_safe_handling_of_malformed_intervention_json():
    """Verify malformed intervention JSON in DB or updates falls back to None safely without raising."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()
    mock_engine.process.return_value = create_mock_ai_result(next_mode=Mode.TEACHER)

    service = ChatService(ai_engine=mock_engine)

    # 1. Non-dict, non-TeacherIntervention corrupted data in JSON field
    db_session = create_dummy_db_session(session_id, current_mode="TEACHER")
    db_session.state.teacher_attempt_count = "corrupted_attempt_string"
    db_session.state.teacher_intervention = "not_a_valid_dict_or_json"

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Help")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Sure")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Help", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    context: AIContext = mock_engine.process.call_args[0][0]
    # Attempt count safely defaults to 0
    assert context.current_state.teacher_attempt_count == 0
    # Malformed intervention safely falls back to None
    assert context.current_state.teacher_intervention is None
    assert context.learning_context.teacher_intervention is None

    # 2. Dict with invalid types that fail TeacherIntervention validation (e.g. attempt_count < 0)
    db_session.state.teacher_intervention = {"attempt_count": -99}
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.send_message(mock_db, session_id, message_in)

    context2: AIContext = mock_engine.process.call_args[0][0]
    assert context2.current_state.teacher_intervention is None
    assert context2.learning_context.teacher_intervention is None


def test_send_message_merges_and_persists_teacher_state_updates():
    """Verify Teacher Mode updates for attempt_count and intervention are persisted via session_repo."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()

    intervention = TeacherIntervention(
        active=True,
        gap="Product rule factor ordering",
        attempt_count=1,
        verification_required=True,
    )
    updates = StateUpdates(
        current_mode=Mode.TEACHER,
        difficulty=2,
        confidence=0.3,
        active_concept="Product Rule",
        teacher_attempt_count=1,
        teacher_intervention=intervention,
    )
    mock_engine.process.return_value = create_mock_ai_result(
        next_mode=Mode.TEACHER,
        strategy=Strategy.TEACH_GAP,
        state_updates=updates,
    )

    service = ChatService(ai_engine=mock_engine)
    db_session = create_dummy_db_session(session_id, current_mode="STUDENT")

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "I don't know.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Let's review the product rule.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="I don't know.", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    # Verify session_repo.update_state was called with persisted fields
    service.session_repo.update_state.assert_called_once()
    persisted_state = service.session_repo.update_state.call_args[0][2]

    assert persisted_state.teacher_attempt_count == 1
    assert isinstance(persisted_state.teacher_intervention, dict)
    assert persisted_state.teacher_intervention["active"] is True
    assert persisted_state.teacher_intervention["gap"] == "Product rule factor ordering"
    assert persisted_state.teacher_intervention["attempt_count"] == 1


def test_send_message_preserves_teacher_state_when_updates_none_in_teacher_mode():
    """Verify existing teacher_attempt_count and teacher_intervention are preserved when updates are None."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()

    # Engine returns Mode.TEACHER without explicit teacher_attempt_count or teacher_intervention in updates
    updates = StateUpdates(
        current_mode=Mode.TEACHER,
        difficulty=2,
        confidence=0.4,
        active_concept="Product Rule",
        teacher_attempt_count=None,
        teacher_intervention=None,
    )
    mock_engine.process.return_value = create_mock_ai_result(
        next_mode=Mode.TEACHER,
        strategy=Strategy.VERIFY_UNDERSTANDING,
        state_updates=updates,
    )

    service = ChatService(ai_engine=mock_engine)
    db_session = create_dummy_db_session(session_id, current_mode="TEACHER")
    db_session.state.teacher_attempt_count = 2
    db_session.state.teacher_intervention = {
        "active": True,
        "gap": "Product rule factor ordering",
        "attempt_count": 2,
        "verification_required": True,
    }

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Is it u'v + uv'?")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Almost! Check the signs.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Is it u'v + uv'?", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    service.session_repo.update_state.assert_called_once()
    persisted_state = service.session_repo.update_state.call_args[0][2]

    # Existing values preserved
    assert persisted_state.teacher_attempt_count == 2
    assert persisted_state.teacher_intervention == {
        "active": True,
        "gap": "Product rule factor ordering",
        "attempt_count": 2,
        "verification_required": True,
    }


def test_send_message_clears_teacher_state_on_mode_exit():
    """Verify teacher_attempt_count resets to 0 and teacher_intervention to None when exiting Teacher Mode."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()

    # Engine decides to restore interrupted question and switch back to STUDENT mode
    ai_result = create_mock_ai_result(
        next_mode=Mode.STUDENT,
        strategy=Strategy.RESTORE_INTERRUPTED_QUESTION,
    )
    ai_result.decision.should_restore_interrupted_question = True
    ai_result.state_updates.current_mode = Mode.STUDENT
    mock_engine.process.return_value = ai_result

    service = ChatService(ai_engine=mock_engine)
    db_session = create_dummy_db_session(session_id, current_mode="TEACHER")
    db_session.state.teacher_attempt_count = 3
    db_session.state.teacher_intervention = {
        "active": True,
        "gap": "Product rule factor ordering",
        "attempt_count": 3,
        "verification_required": False,
    }

    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[])

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Yes, now I understand!")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Great! Let's return to the original problem.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()

    message_in = MessageCreate(content="Yes, now I understand!", input_type=CommonInputType.TEXT)
    service.send_message(mock_db, session_id, message_in)

    service.session_repo.update_state.assert_called_once()
    persisted_state = service.session_repo.update_state.call_args[0][2]

    # Cleared on Teacher Mode exit
    assert persisted_state.teacher_attempt_count == 0
    assert persisted_state.teacher_intervention is None


def test_send_message_multi_turn_attempt_progression():
    """Verify progression of teacher_attempt_count across simulated multi-turn conversations."""
    session_id = uuid4()
    mock_db = MagicMock()
    mock_engine = MagicMock()
    service = ChatService(ai_engine=mock_engine)

    db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
    service.session_repo.get = MagicMock(return_value=db_session)
    service.message_repo.list_by_session = MagicMock(return_value=[])
    service.message_repo.create_evaluation = MagicMock()

    # --- Turn 1: Transition into TEACHER mode (attempt 1) ---
    res1 = create_mock_ai_result(next_mode=Mode.TEACHER, strategy=Strategy.TEACH_GAP)
    res1.state_updates = StateUpdates(
        current_mode=Mode.TEACHER,
        teacher_attempt_count=1,
        teacher_intervention=TeacherIntervention(active=True, gap="Limits basics", attempt_count=1),
    )
    mock_engine.process.return_value = res1

    service.session_repo.update_state = MagicMock()
    user_msg = create_dummy_message(uuid4(), session_id, "USER", "I don't know.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Let's review.")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])

    service.send_message(mock_db, session_id, MessageCreate(content="I don't know.", input_type=CommonInputType.TEXT))
    state_turn1 = service.session_repo.update_state.call_args[0][2]
    assert state_turn1.teacher_attempt_count == 1
    assert state_turn1.teacher_intervention["attempt_count"] == 1

    # Update db_session to simulate DB persistence between turns
    db_session.state.current_mode = "TEACHER"
    db_session.state.teacher_attempt_count = 1
    db_session.state.teacher_intervention = state_turn1.teacher_intervention

    # --- Turn 2: Second attempt in TEACHER mode (attempt 2) ---
    res2 = create_mock_ai_result(next_mode=Mode.TEACHER, strategy=Strategy.TEACH_GAP)
    res2.state_updates = StateUpdates(
        current_mode=Mode.TEACHER,
        teacher_attempt_count=2,
        teacher_intervention=TeacherIntervention(active=True, gap="Limits basics", attempt_count=2),
    )
    mock_engine.process.return_value = res2

    service.session_repo.update_state = MagicMock()
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])

    service.send_message(mock_db, session_id, MessageCreate(content="Still confused.", input_type=CommonInputType.TEXT))
    state_turn2 = service.session_repo.update_state.call_args[0][2]
    assert state_turn2.teacher_attempt_count == 2
    assert state_turn2.teacher_intervention["attempt_count"] == 2

    # Update db_session state
    db_session.state.teacher_attempt_count = 2
    db_session.state.teacher_intervention = state_turn2.teacher_intervention

    # --- Turn 3: Exit TEACHER mode (restoration) ---
    res3 = create_mock_ai_result(next_mode=Mode.STUDENT, strategy=Strategy.RESTORE_INTERRUPTED_QUESTION)
    res3.decision.should_restore_interrupted_question = True
    res3.state_updates = StateUpdates(current_mode=Mode.STUDENT)
    mock_engine.process.return_value = res3

    service.session_repo.update_state = MagicMock()
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])

    service.send_message(mock_db, session_id, MessageCreate(content="Oh, I see now!", input_type=CommonInputType.TEXT))
    state_turn3 = service.session_repo.update_state.call_args[0][2]
    assert state_turn3.teacher_attempt_count == 0
    assert state_turn3.teacher_intervention is None


def test_session_repository_persists_and_updates_teacher_mode_fields():
    """Verify SessionRepository persists teacher_attempt_count and teacher_intervention in create and update_state."""
    import backend.app.db.base  # Ensure all SQLAlchemy models are registered
    from backend.app.repositories.session_repository import SessionRepository
    from backend.app.schemas.session import SessionCreate, SessionStateBase
    from backend.app.schemas.common import SourceType
    from backend.app.models.session import SessionState

    repo = SessionRepository()
    mock_db = MagicMock()
    user_id = uuid4()
    session_id = uuid4()

    # 1. Test SessionRepository.create() initializes fields
    obj_in = SessionCreate(topic="Calculus", source_type=SourceType.GENERAL)
    def mock_flush():
        added_session = mock_db.add.call_args_list[0][0][0]
        added_session.id = session_id

    mock_db.flush.side_effect = mock_flush
    repo.create(mock_db, user_id, obj_in)

    added_state = mock_db.add.call_args_list[1][0][0]
    assert isinstance(added_state, SessionState)
    assert added_state.teacher_attempt_count == 0
    assert added_state.teacher_intervention is None

    # 2. Test SessionRepository.update_state() updates fields
    existing_state = SessionState(
        session_id=session_id,
        current_mode="STUDENT",
        difficulty=1,
        confidence=0.1,
        active_concept="Limits",
        teacher_attempt_count=0,
        teacher_intervention=None,
    )
    mock_db.query.return_value.filter.return_value.first.return_value = existing_state

    intervention_dict = {"active": True, "gap": "Power rule", "attempt_count": 2}
    state_in = SessionStateBase(
        current_mode=LearningMode.TEACHER,
        difficulty=2,
        confidence=0.5,
        active_concept="Power Rule",
        teacher_attempt_count=2,
        teacher_intervention=intervention_dict,
    )

    updated_state = repo.update_state(mock_db, session_id, state_in)
    assert updated_state.teacher_attempt_count == 2
    assert updated_state.teacher_intervention == intervention_dict


def test_send_message_hydrates_recent_evaluations_into_aicontext():
    """Verify that recent turn evaluations from the database are hydrated into AIContext.learning_context.recent_evaluations."""
    mock_engine = MagicMock(spec=CurioEngine)
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)
    mock_db = MagicMock()
    session_id = uuid4()
    msg_id = uuid4()

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    user_msg = create_dummy_message(msg_id, session_id, "USER", "Photosynthesis converts light into chemical energy.")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "What happens in the Calvin cycle?")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[user_msg])

    from backend.app.models.evaluation import TurnEvaluation as DBTurnEvaluation
    prev_eval = DBTurnEvaluation(
        message_id=uuid4(),
        correctness=0.85,
        clarity=0.9,
        completeness=0.8,
        depth=0.75,
        relevance=1.0,
        stuck_probability=0.1,
        misconceptions=["chlorophyll_is_red"],
        missing_concepts=["stroma"],
        undefined_terms=[],
        mastered_concepts=["light_harvesting"],
        knowledge_gap="Calvin cycle dark reaction details",
        recommended_strategy="teach_gap",
        recommended_difficulty=3,
    )
    service.message_repo.get_recent_evaluations_by_session = MagicMock(return_value=[prev_eval])

    service.send_message(mock_db, session_id, MessageCreate(content="Tell me about Calvin cycle.", input_type=CommonInputType.TEXT))

    service.message_repo.get_recent_evaluations_by_session.assert_called_once_with(mock_db, session_id, limit=10)

    assert mock_engine.process.called
    context: AIContext = mock_engine.process.call_args[0][0]
    assert len(context.learning_context.recent_evaluations) == 1
    hydrated_eval = context.learning_context.recent_evaluations[0]
    assert isinstance(hydrated_eval, TurnEvaluation)
    assert hydrated_eval.correctness == 0.85
    assert hydrated_eval.clarity == 0.9
    assert hydrated_eval.completeness == 0.8
    assert hydrated_eval.depth == 0.75
    assert hydrated_eval.relevance == 1.0
    assert hydrated_eval.stuck_probability == 0.1
    assert hydrated_eval.misconceptions == ["chlorophyll_is_red"]
    assert hydrated_eval.missing_concepts == ["stroma"]
    assert hydrated_eval.undefined_terms == []
    assert hydrated_eval.mastered_concepts == ["light_harvesting"]
    assert hydrated_eval.knowledge_gap == "Calvin cycle dark reaction details"
    assert hydrated_eval.recommended_strategy == Strategy.TEACH_GAP
    assert hydrated_eval.recommended_difficulty == 3


def test_send_message_recent_evaluations_chronological_order():
    """Verify that multiple evaluations are passed to AIContext in strict chronological order (oldest to newest)."""
    mock_engine = MagicMock(spec=CurioEngine)
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)
    mock_db = MagicMock()
    session_id = uuid4()

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "Answer turn 3")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "Question turn 3")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[user_msg])

    from backend.app.models.evaluation import TurnEvaluation as DBTurnEvaluation
    eval_turn_1 = DBTurnEvaluation(
        message_id=uuid4(),
        correctness=0.5,
        clarity=0.5,
        completeness=0.5,
        depth=0.5,
        relevance=1.0,
        stuck_probability=0.4,
        misconceptions=["turn_1_misc"],
        missing_concepts=[],
        undefined_terms=[],
        mastered_concepts=[],
        knowledge_gap="turn_1_gap",
        recommended_strategy="clarify_term",
        recommended_difficulty=1,
    )
    eval_turn_2 = DBTurnEvaluation(
        message_id=uuid4(),
        correctness=0.9,
        clarity=0.95,
        completeness=0.9,
        depth=0.85,
        relevance=1.0,
        stuck_probability=0.0,
        misconceptions=[],
        missing_concepts=[],
        undefined_terms=[],
        mastered_concepts=["turn_2_concept"],
        knowledge_gap=None,
        recommended_strategy="increase_difficulty",
        recommended_difficulty=2,
    )

    service.message_repo.get_recent_evaluations_by_session = MagicMock(return_value=[eval_turn_1, eval_turn_2])

    service.send_message(mock_db, session_id, MessageCreate(content="New message", input_type=CommonInputType.TEXT))

    context: AIContext = mock_engine.process.call_args[0][0]
    assert len(context.learning_context.recent_evaluations) == 2
    assert context.learning_context.recent_evaluations[0].knowledge_gap == "turn_1_gap"
    assert context.learning_context.recent_evaluations[0].recommended_strategy == Strategy.CLARIFY_TERM
    assert context.learning_context.recent_evaluations[1].mastered_concepts == ["turn_2_concept"]
    assert context.learning_context.recent_evaluations[1].recommended_strategy == Strategy.INCREASE_DIFFICULTY


def test_send_message_recent_evaluations_ten_limit():
    """Verify that ChatService requests up to a limit of 10 recent evaluations."""
    mock_engine = MagicMock(spec=CurioEngine)
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)
    mock_db = MagicMock()
    session_id = uuid4()

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "User turn 11")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "AI turn 11")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[user_msg])

    from backend.app.models.evaluation import TurnEvaluation as DBTurnEvaluation
    evals = [
        DBTurnEvaluation(
            message_id=uuid4(),
            correctness=0.7,
            clarity=0.7,
            completeness=0.7,
            depth=0.7,
            relevance=1.0,
            stuck_probability=0.1,
            misconceptions=[],
            missing_concepts=[],
            undefined_terms=[],
            mastered_concepts=[],
            knowledge_gap=f"gap_{i}",
            recommended_strategy="probe_why",
            recommended_difficulty=2,
        )
        for i in range(10)
    ]
    service.message_repo.get_recent_evaluations_by_session = MagicMock(return_value=evals)

    service.send_message(mock_db, session_id, MessageCreate(content="Turn 11 content", input_type=CommonInputType.TEXT))

    service.message_repo.get_recent_evaluations_by_session.assert_called_once_with(mock_db, session_id, limit=10)
    context: AIContext = mock_engine.process.call_args[0][0]
    assert len(context.learning_context.recent_evaluations) == 10


def test_send_message_handles_malformed_evaluation_data_gracefully():
    """Verify that malformed or out-of-bounds evaluation data is defensively sanitized without raising errors."""
    mock_engine = MagicMock(spec=CurioEngine)
    mock_engine.process.return_value = create_mock_ai_result()

    service = ChatService(ai_engine=mock_engine)
    mock_db = MagicMock()
    session_id = uuid4()

    db_session = create_dummy_db_session(session_id)
    service.session_repo.get = MagicMock(return_value=db_session)
    service.session_repo.update_state = MagicMock()

    user_msg = create_dummy_message(uuid4(), session_id, "USER", "User turn")
    ai_msg = create_dummy_message(uuid4(), session_id, "AI", "AI turn")
    service.message_repo.create_message = MagicMock(side_effect=[user_msg, ai_msg])
    service.message_repo.create_evaluation = MagicMock()
    service.message_repo.list_by_session = MagicMock(return_value=[user_msg])

    malformed_dict = {
        "correctness": 2.5,
        "clarity": -0.8,
        "completeness": None,
        "depth": "invalid_float",
        "relevance": None,
        "stuck_probability": 1.2,
        "misconceptions": "not_a_list",
        "missing_concepts": None,
        "undefined_terms": ["term_ok"],
        "mastered_concepts": ["concept_ok"],
        "knowledge_gap": None,
        "recommended_strategy": "TOTALLY_UNKNOWN_STRATEGY",
        "recommended_difficulty": 10,
    }

    completely_corrupt = "not an evaluation object at all"
    none_entry = None

    service.message_repo.get_recent_evaluations_by_session = MagicMock(
        return_value=[malformed_dict, completely_corrupt, none_entry]
    )

    service.send_message(mock_db, session_id, MessageCreate(content="Testing defensive parsing", input_type=CommonInputType.TEXT))

    context: AIContext = mock_engine.process.call_args[0][0]
    assert len(context.learning_context.recent_evaluations) == 1
    sanitized = context.learning_context.recent_evaluations[0]
    assert sanitized.correctness == 1.0
    assert sanitized.clarity == 0.0
    assert sanitized.completeness == 0.0
    assert sanitized.depth == 0.0
    assert sanitized.relevance == 1.0
    assert sanitized.stuck_probability == 1.0
    assert sanitized.misconceptions == []
    assert sanitized.missing_concepts == []
    assert sanitized.undefined_terms == ["term_ok"]
    assert sanitized.mastered_concepts == ["concept_ok"]
    assert sanitized.recommended_strategy == Strategy.PROBE_WHY
    assert sanitized.recommended_difficulty == 5


# =====================================================================
# PHASE 3 TASK 3.2: ChatService Learning State Round-Trip Tests
# =====================================================================

class TestPhase3Task32LearningStateRoundTrip:
    """
    Tests for Phase 3 Task 3.2: ChatService hydration and persistence of
    concept_mastery, misconception_counts, recent_strategy_history, mode_switch_history.
    """

    def test_ai_context_hydration_includes_all_four_fields(self):
        """
        A. AIContext hydration: DB SessionState populated
        -> ChatService
        -> AIContext contains all four fields
        """
        session_id = uuid4()
        mock_db = MagicMock()

        mock_engine = MagicMock()
        mock_engine.process.return_value = create_mock_ai_result()

        service = ChatService(ai_engine=mock_engine)

        # DB state with all four fields populated
        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        db_session.state.concept_mastery = {"photosynthesis": 0.8, "cellular_respiration": 0.6}
        db_session.state.misconception_counts = {"photosynthesis_wrong": 2, "atp_confusion": 1}
        db_session.state.recent_strategy_history = ["PROBE_WHY", "TEACH_GAP", "INCREASE_DIFFICULTY"]
        db_session.state.mode_switch_history = [
            {"from_mode": "STUDENT", "to_mode": "TEACHER", "reason": "stuck", "timestamp": "2026-01-01T00:00:00"},
            {"from_mode": "TEACHER", "to_mode": "STUDENT", "reason": "verified", "timestamp": "2026-01-01T00:05:00"},
        ]

        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Test answer"),
            create_dummy_message(uuid4(), session_id, "AI", "Test response"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Test answer", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        # Verify AIContext was built with all four fields
        mock_engine.process.assert_called_once()
        context: AIContext = mock_engine.process.call_args[0][0]

        assert context.current_state.concept_mastery == {"photosynthesis": 0.8, "cellular_respiration": 0.6}
        assert context.current_state.misconception_counts == {"photosynthesis_wrong": 2, "atp_confusion": 1}
        assert context.current_state.recent_strategy_history == ["PROBE_WHY", "TEACH_GAP", "INCREASE_DIFFICULTY"]
        assert len(context.current_state.mode_switch_history) == 2
        assert context.current_state.mode_switch_history[0].from_mode == Mode.STUDENT
        assert context.current_state.mode_switch_history[0].to_mode == Mode.TEACHER

    def test_state_updates_persistence_all_four_fields(self):
        """
        B. StateUpdates persistence: AI mock returns all four fields
        -> ChatService
        -> SessionState DB contains exact values
        """
        session_id = uuid4()
        mock_db = MagicMock()

        # StateUpdates with all four fields
        state_updates = StateUpdates(
            concept_mastery={"new_concept": 0.9, "existing_concept": 0.95},
            misconception_counts={"new_misconception": 3},
            recent_strategy_history=[Strategy.TEACH_GAP, Strategy.VERIFY_UNDERSTANDING],
            mode_switch_history=[
                ModeTransition(from_mode=Mode.STUDENT, to_mode=Mode.TEACHER, reason="entered teacher", timestamp="2026-01-01T00:10:00"),
            ],
        )

        ai_result = create_mock_ai_result(state_updates=state_updates)
        mock_engine = MagicMock()
        mock_engine.process.return_value = ai_result

        service = ChatService(ai_engine=mock_engine)

        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        # Pre-existing values
        db_session.state.concept_mastery = {"existing_concept": 0.7}
        db_session.state.misconception_counts = {"existing_misconception": 1}
        db_session.state.recent_strategy_history = ["PROBE_WHY"]
        db_session.state.mode_switch_history = []

        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Test"),
            create_dummy_message(uuid4(), session_id, "AI", "Response"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Test", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        # Verify persistence
        service.session_repo.update_state.assert_called_once()
        persisted_state = service.session_repo.update_state.call_args[0][2]

        # concept_mastery: replaced (not merged) - AI returns complete new state
        assert persisted_state.concept_mastery == {"new_concept": 0.9, "existing_concept": 0.95}
        # existing_concept from DB is replaced, not merged

        # misconception_counts: replaced
        assert persisted_state.misconception_counts == {"new_misconception": 3}

        # recent_strategy_history: replaced
        assert persisted_state.recent_strategy_history == ["TEACH_GAP", "VERIFY_UNDERSTANDING"]

        # mode_switch_history: replaced
        assert len(persisted_state.mode_switch_history) == 1
        assert persisted_state.mode_switch_history[0]["from_mode"] == "STUDENT"
        assert persisted_state.mode_switch_history[0]["to_mode"] == "TEACHER"

    def test_partial_state_updates_preserves_existing(self):
        """
        C. Partial StateUpdates: Some fields are None
        -> existing DB values remain unchanged
        """
        session_id = uuid4()
        mock_db = MagicMock()

        # Only concept_mastery provided, others None
        state_updates = StateUpdates(
            concept_mastery={"partial_update": 0.5},
            misconception_counts=None,
            recent_strategy_history=None,
            mode_switch_history=None,
        )

        ai_result = create_mock_ai_result(state_updates=state_updates)
        mock_engine = MagicMock()
        mock_engine.process.return_value = ai_result

        service = ChatService(ai_engine=mock_engine)

        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        db_session.state.concept_mastery = {"existing": 0.8}
        db_session.state.misconception_counts = {"old_misconception": 5}
        db_session.state.recent_strategy_history = ["PROBE_WHY", "PROBE_HOW"]
        db_session.state.mode_switch_history = [{"from_mode": "STUDENT", "to_mode": "TEACHER", "reason": "test", "timestamp": "2026-01-01"}]

        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Test"),
            create_dummy_message(uuid4(), session_id, "AI", "Response"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Test", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        service.session_repo.update_state.assert_called_once()
        persisted_state = service.session_repo.update_state.call_args[0][2]

        # concept_mastery: replaced (only partial_update provided)
        assert persisted_state.concept_mastery == {"partial_update": 0.5}
        # misconception_counts: preserved (not in updates)
        assert persisted_state.misconception_counts == {"old_misconception": 5}
        # recent_strategy_history: preserved
        assert persisted_state.recent_strategy_history == ["PROBE_WHY", "PROBE_HOW"]
        # mode_switch_history: preserved
        assert len(persisted_state.mode_switch_history) == 1
        assert persisted_state.mode_switch_history[0]["from_mode"] == "STUDENT"

    def test_explicit_empty_updates_persists_empty(self):
        """
        D. Explicit empty updates: AI returns {} or []
        -> DB is updated to the explicit empty value
        """
        session_id = uuid4()
        mock_db = MagicMock()

        # Explicit empty dict/list
        state_updates = StateUpdates(
            concept_mastery={},
            misconception_counts={},
            recent_strategy_history=[],
            mode_switch_history=[],
        )

        ai_result = create_mock_ai_result(state_updates=state_updates)
        mock_engine = MagicMock()
        mock_engine.process.return_value = ai_result

        service = ChatService(ai_engine=mock_engine)

        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        db_session.state.concept_mastery = {"should_be_cleared": 0.9}
        db_session.state.misconception_counts = {"should_be_cleared": 2}
        db_session.state.recent_strategy_history = ["PROBE_WHY"]
        db_session.state.mode_switch_history = [{"from_mode": "STUDENT", "to_mode": "TEACHER", "reason": "test", "timestamp": "2026-01-01"}]

        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Test"),
            create_dummy_message(uuid4(), session_id, "AI", "Response"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Test", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        service.session_repo.update_state.assert_called_once()
        persisted_state = service.session_repo.update_state.call_args[0][2]

        # Explicit empty should overwrite
        assert persisted_state.concept_mastery == {}
        assert persisted_state.misconception_counts == {}
        assert persisted_state.recent_strategy_history == []
        assert persisted_state.mode_switch_history == []

    def test_round_trip_persistence_and_hydration(self):
        """
        E. Round-trip: Persist StateUpdates
        -> start a new turn
        -> verify the same values are hydrated into AIContext
        """
        session_id = uuid4()
        mock_db = MagicMock()

        # First turn: AI returns updates
        state_updates_turn1 = StateUpdates(
            concept_mastery={"round_trip_concept": 0.75},
            misconception_counts={"round_trip_misconception": 1},
            recent_strategy_history=[Strategy.PROBE_WHY],
            mode_switch_history=[
                ModeTransition(from_mode=Mode.STUDENT, to_mode=Mode.TEACHER, reason="test", timestamp="2026-01-01T00:00:00"),
            ],
        )

        ai_result_turn1 = create_mock_ai_result(state_updates=state_updates_turn1)
        mock_engine = MagicMock()
        mock_engine.process.return_value = ai_result_turn1

        service = ChatService(ai_engine=mock_engine)

        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")

        service.session_repo.get = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Turn 1"),
            create_dummy_message(uuid4(), session_id, "AI", "Response 1"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        message_in = MessageCreate(content="Turn 1", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in)

        # Simulate DB persistence by updating the mock db_session state
        persisted_state = service.session_repo.update_state.call_args[0][2]
        db_session.state.concept_mastery = persisted_state.concept_mastery
        db_session.state.misconception_counts = persisted_state.misconception_counts
        db_session.state.recent_strategy_history = persisted_state.recent_strategy_history
        db_session.state.mode_switch_history = persisted_state.mode_switch_history

        # Second turn: AI returns no updates (None for all four)
        state_updates_turn2 = StateUpdates(
            concept_mastery=None,
            misconception_counts=None,
            recent_strategy_history=None,
            mode_switch_history=None,
        )

        ai_result_turn2 = create_mock_ai_result(state_updates=state_updates_turn2)
        mock_engine.process.return_value = ai_result_turn2

        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Turn 2"),
            create_dummy_message(uuid4(), session_id, "AI", "Response 2"),
        ])

        message_in2 = MessageCreate(content="Turn 2", input_type=CommonInputType.TEXT)
        service.send_message(mock_db, session_id, message_in2)

        # Verify AIContext in second turn has the persisted values
        mock_engine.process.assert_called()
        # Get the second call's context
        second_call_context = mock_engine.process.call_args_list[1][0][0]

        assert second_call_context.current_state.concept_mastery == {"round_trip_concept": 0.75}
        assert second_call_context.current_state.misconception_counts == {"round_trip_misconception": 1}
        assert second_call_context.current_state.recent_strategy_history == ["PROBE_WHY"]
        assert len(second_call_context.current_state.mode_switch_history) == 1
        assert second_call_context.current_state.mode_switch_history[0].from_mode == Mode.STUDENT
        assert second_call_context.current_state.mode_switch_history[0].to_mode == Mode.TEACHER


# =====================================================================
# PHASE 3 TASK 3.2: Ownership/IDOR Tests (verify existing behavior unchanged)
# =====================================================================

class TestPhase3Task32Ownership:
    """Verify Phase 2 ownership/IDOR behavior is unchanged."""

    def test_hydration_respects_user_ownership(self):
        """
        F. User/session ownership: Existing Phase 2 ownership behavior remains unchanged.
        ChatService.send_message with user_id should only access owned sessions.
        """
        session_id = uuid4()
        user_id = uuid4()
        other_user_id = uuid4()
        mock_db = MagicMock()

        mock_engine = MagicMock()
        mock_engine.process.return_value = create_mock_ai_result()

        service = ChatService(ai_engine=mock_engine)

        # Session owned by user_id
        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        db_session.state.concept_mastery = {"owned": 0.5}

        # get_by_id_and_user returns session for correct user
        service.session_repo.get_by_id_and_user = MagicMock(return_value=db_session)
        service.session_repo.update_state = MagicMock()
        service.message_repo.list_by_session = MagicMock(return_value=[])
        service.message_repo.create_message = MagicMock(side_effect=[
            create_dummy_message(uuid4(), session_id, "USER", "Test"),
            create_dummy_message(uuid4(), session_id, "AI", "Response"),
        ])
        service.message_repo.create_evaluation = MagicMock()

        # With correct user_id
        message_in = MessageCreate(content="Test", input_type=CommonInputType.TEXT)
        response = service.send_message(mock_db, session_id, message_in, user_id=user_id)
        assert response is not None
        service.session_repo.get_by_id_and_user.assert_called_with(mock_db, session_id, user_id)

        # With wrong user_id - should not find session
        service.session_repo.get_by_id_and_user = MagicMock(return_value=None)
        try:
            service.send_message(mock_db, session_id, message_in, user_id=other_user_id)
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "not found" in str(e).lower()

    def test_get_messages_respects_ownership(self):
        """Verify get_messages still enforces ownership."""
        session_id = uuid4()
        user_id = uuid4()
        mock_db = MagicMock()

        service = ChatService(ai_engine=MagicMock())

        # With correct user_id
        db_session = create_dummy_db_session(session_id, current_mode="STUDENT")
        service.session_repo.get_by_id_and_user = MagicMock(return_value=db_session)
        service.message_repo.list_by_session = MagicMock(return_value=[])
        messages = service.get_messages(mock_db, session_id, user_id=user_id)
        assert messages == []
        service.session_repo.get_by_id_and_user.assert_called_with(mock_db, session_id, user_id)

        # With wrong user_id
        service.session_repo.get_by_id_and_user = MagicMock(return_value=None)
        try:
            service.get_messages(mock_db, session_id, user_id=user_id)
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "not found" in str(e).lower()





