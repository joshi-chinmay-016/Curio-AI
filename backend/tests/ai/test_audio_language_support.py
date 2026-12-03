"""
Tests for Stage 6: Session-Level Language Support (en-IN, hi, kn, ta, te)
and Bilingual Code-Switching across Curio AI prompts, schemas, services,
TTS/STT routing, and Alembic migrations.
"""
import importlib
import os
import pytest
from pydantic import ValidationError

from backend.app.ai.languages import (
    SUPPORTED_AUDIO_LANGUAGES,
    normalize_session_language,
    build_evaluator_language_instruction,
    build_response_language_instruction,
)
from backend.app.ai.schemas import AIContext, LearningDecision, Mode, Strategy
from backend.app.ai.prompts.evaluator_prompts import build_turn_evaluation_prompt
from backend.app.ai.prompts.student_prompts import (
    build_initial_question_prompt,
    build_student_question_prompt,
)
from backend.app.ai.prompts.candidate_prompts import build_candidate_generation_prompt
from backend.app.ai.prompts.teacher_prompts import build_teacher_prompt
from backend.app.ai.schemas import QuestionSpecification, LearningObjective, ObjectiveType
from backend.app.ai.engine import CurioEngine
from backend.app.ai.providers.mock_provider import MockLLMProvider
from backend.app.schemas.session import SessionCreate, SessionUpdate
from backend.app.schemas.message import MessageCreate
from backend.app.services.tts_service import ElevenLabsTTSService
from backend.app.services.voice_service import VoiceService


@pytest.mark.parametrize("lang_code", ["en-IN", "hi", "kn", "ta", "te"])
def test_supported_session_languages_accepted_in_schemas(lang_code):
    s = SessionCreate(topic="CAP Theorem", language=lang_code, code_switching=True)
    assert s.language == lang_code
    assert s.code_switching is True

    u = SessionUpdate(language=lang_code, code_switching=False)
    assert u.language == lang_code
    assert u.code_switching is False

    m = MessageCreate(content="test answer", language=lang_code, code_switching=True)
    assert m.language == lang_code
    assert m.code_switching is True


def test_language_alias_normalization_and_strict_rejection():
    assert normalize_session_language("en") == "en-IN"
    assert normalize_session_language("en_in") == "en-IN"
    assert normalize_session_language("hindi") == "hi"
    assert normalize_session_language("Kannada") == "kn"
    assert normalize_session_language("ta-IN") == "ta"
    assert normalize_session_language("telugu") == "te"
    assert normalize_session_language(None) == "en-IN"

    with pytest.raises(ValidationError):
        SessionCreate(topic="Databases", language="fr-FR")


@pytest.mark.parametrize(
    "lang_code,expected_script_hint",
    [
        ("hi", "हिन्दी"),
        ("kn", "ಕನ್ನಡ"),
        ("ta", "தமிழ்"),
        ("te", "తెలుగు"),
    ],
)
def test_prompts_inject_language_and_preserve_invariants(lang_code, expected_script_hint):
    ctx = AIContext(
        session_id="sess-lang-1",
        topic="TCP 3-Way Handshake",
        current_mode=Mode.STUDENT,
        difficulty=2,
        active_concept="SYN-ACK",
        language=lang_code,
        code_switching=True,
        history=[{"sender": "USER", "content": "Client send SYN and server give SYN ACK back ok"}],
    )

    eval_prompt = build_turn_evaluation_prompt(ctx)
    assert "GRAMMAR FAIRNESS POLICY" in eval_prompt
    assert "NEVER treat grammatical errors" in eval_prompt
    assert lang_code in eval_prompt
    assert "code-switching" in eval_prompt.lower()

    decision = LearningDecision(
        next_mode=Mode.STUDENT,
        strategy=Strategy.PROBE_HOW,
        difficulty=2,
        confidence=0.6,
        reason="Probe mechanism",
        active_concept="SYN-ACK",
    )
    student_prompt = build_student_question_prompt(ctx, decision)
    assert expected_script_hint in student_prompt
    assert "HARD ONE-QUESTION RULE" in student_prompt

    teacher_prompt = build_teacher_prompt(ctx, gap="SYN sequence acknowledgment")
    assert expected_script_hint in teacher_prompt
    assert "Explain ONLY the gap" in teacher_prompt

    init_prompt = build_initial_question_prompt("TCP", difficulty=1, language=lang_code, code_switching=True)
    assert expected_script_hint in init_prompt
    assert "HARD ONE-QUESTION RULE" in init_prompt

    spec = QuestionSpecification(
        target_concept="SYN-ACK",
        learning_objective=LearningObjective(
            objective_type=ObjectiveType.UNDERSTAND_MECHANISM,
            target_concept="SYN-ACK",
            reason="Understand packet flow",
        ),
        difficulty=2,
        reason="Probe how SYN-ACK works",
        evidence_expected="Explanation of sequence number increment",
        generation_constraints=["One question mark only"],
    )
    cand_prompt = build_candidate_generation_prompt(spec, context=ctx)
    assert expected_script_hint in cand_prompt
    assert "TABULA RASA" in cand_prompt


def test_en_in_default_response_instruction_stays_clean():
    assert build_response_language_instruction("en-IN", code_switching=False) == ""
    cs_hint = build_response_language_instruction("en-IN", code_switching=True)
    assert "Code-Switching" in cs_hint

    eval_hint = build_evaluator_language_instruction("en-IN", code_switching=False)
    assert "NEVER treat grammatical errors" in eval_hint


@pytest.mark.parametrize("lang_code", ["en-IN", "hi", "kn", "ta", "te"])
def test_curio_engine_processes_session_language_without_regression(lang_code):
    engine = CurioEngine(provider=MockLLMProvider())
    ctx = AIContext(
        session_id=f"sess-{lang_code}",
        topic="Recursion",
        current_mode=Mode.STUDENT,
        difficulty=1,
        active_concept="Base Case",
        language=lang_code,
        code_switching=(lang_code != "en-IN"),
        history=[
            {
                "sender": "AI",
                "content": "Can you explain how recursion stops?",
            },
            {
                "sender": "USER",
                "content": "Function call itself again until base condition stop it from infinite loop.",
            },
        ],
    )
    result = engine.process(ctx)
    assert result.response.content.strip()
    assert result.evaluation.correctness >= 0.0
    assert result.decision is not None


def test_tts_and_stt_language_routing():
    tts = ElevenLabsTTSService(api_key="test-key", default_voice_id="voice123", default_model_id="eleven_flash_v2_5")
    assert tts.normalize_language_code("en-IN") == "en"
    assert tts.resolve_model_id("en") == "eleven_flash_v2_5"
    assert tts.normalize_language_code("hi") == "hi"
    assert tts.resolve_model_id("hi") == "eleven_flash_v2_5"
    assert tts.normalize_language_code("ta") == "ta"
    assert tts.resolve_model_id("ta") == "eleven_flash_v2_5"
    # Kannada & Telugu require eleven_v3
    assert tts.normalize_language_code("kn") == "kn"
    assert tts.resolve_model_id("kn") == "eleven_v3"
    assert tts.normalize_language_code("te") == "te"
    assert tts.resolve_model_id("te") == "eleven_v3"

    assert VoiceService._normalize_iso_lang("en-IN") == "en"
    assert VoiceService._normalize_iso_lang("hi") == "hi"
    assert VoiceService._normalize_iso_lang("kn") == "kn"
    assert VoiceService._normalize_iso_lang("ta") == "ta"
    assert VoiceService._normalize_iso_lang("te") == "te"


def test_alembic_single_head_includes_language_migration():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["a9b8c7d6e5f4"]

    mig = importlib.import_module(
        "backend.alembic.versions.a9b8c7d6e5f4_add_language_support_to_session_states"
    )
    assert mig.revision == "a9b8c7d6e5f4"
    assert mig.down_revision == "f1a2b3c4d5e6"
    assert callable(mig.upgrade)
    assert callable(mig.downgrade)
