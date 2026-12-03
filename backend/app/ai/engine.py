"""
Public Curio AI Engine interface.
This is the ONLY interface that the backend service layer should interact with.
LangGraph workflows, state graphs, nodes, prompts, and providers are encapsulated internally.
"""
import logging
from typing import Any, Optional

from backend.app.ai.graph import build_curio_graph
from backend.app.ai.providers.base import BaseAIProvider
from backend.app.ai.providers.mock_provider import MockLLMProvider
from backend.app.ai.schemas import (
    AIContext,
    AIResponse,
    AIResult,
    LearningDecision,
    Mode,
    StateUpdates,
    Strategy,
    TurnEvaluation,
)

logger = logging.getLogger("curio.ai.engine")


class CurioEngine:
    """
    CurioEngine processes an incoming AIContext and returns an AIResult.

    Architecture boundary:
        AIContext (Input) -> CurioEngine.process() -> AIResult (Output)
    """

    def __init__(self, provider: Optional[BaseAIProvider] = None, graph: Any = None):
        self.provider = provider or MockLLMProvider()
        self._graph = graph or build_curio_graph(self.provider)

    def process(self, context: AIContext) -> AIResult:
        """
        Process a single turn of learning interaction.

        Args:
            context: Strongly-typed AIContext constructed by the backend service.

        Returns:
            AIResult containing evaluation, decision, response, and recommended state updates.
        """
        logger.info(
            "Processing AI turn for session %s (mode=%s, topic=%s)",
            context.session_id,
            context.current_mode,
            context.topic,
        )

        # 1. Prepare initial graph state
        initial_state = {
            "context": context,
            "provider": self.provider,
        }

        # 2. Invoke internal LangGraph workflow
        final_state = self._graph.invoke(initial_state)

        # 3. Extract components
        evaluation: TurnEvaluation = final_state.get("evaluation")
        decision: LearningDecision = final_state.get("decision")
        response: AIResponse = final_state.get("response")
        state_updates: Optional[StateUpdates] = final_state.get("state_updates")

        # 3b. Record LLM provider observability metadata on response
        if response is not None:
            meta = dict(response.metadata or {})
            provider_used = getattr(
                self.provider,
                "last_provider_used",
                getattr(self.provider, "provider_name", type(self.provider).__name__),
            )
            fallback_used = bool(getattr(self.provider, "last_fallback_used", False))
            meta["llm_provider_used"] = provider_used
            meta["llm_fallback_used"] = fallback_used
            if fallback_used and getattr(self.provider, "last_fallback_reason", None):
                meta["llm_fallback_reason"] = self.provider.last_fallback_reason
            response.metadata = meta
            logger.info(
                "AI turn completed for session %s via provider=%s (fallback=%s)",
                context.session_id,
                provider_used,
                fallback_used,
            )

        # 4. Fallback resolution if a node did not emit state_updates
        if state_updates is None:
            state_updates = StateUpdates(
                current_mode=decision.next_mode if decision else Mode.STUDENT,
                difficulty=decision.difficulty if decision else context.difficulty,
                confidence=decision.confidence if decision else context.current_state.understanding_confidence,
                active_concept=decision.active_concept if decision else context.active_concept,
                mastered_concepts=evaluation.mastered_concepts if evaluation else None,
                unresolved_misconceptions=evaluation.misconceptions if evaluation else None,
            )

        # 5. Construct and validate complete AIResult
        result = AIResult(
            evaluation=evaluation,
            decision=decision,
            response=response,
            state_updates=state_updates,
            session_evaluation=final_state.get("session_evaluation"),
            learning_report=final_state.get("learning_report"),
            turn_interpretation=final_state.get("interpretation"),
            learning_objective=final_state.get("learning_objective"),
            question_specification=final_state.get("question_specification"),
            concept_model=final_state.get("concept_model"),
            learner_model=final_state.get("learner_model"),
            learning_assessment=final_state.get("assessment"),
            topic_plan=final_state.get("topic_plan") or (state_updates.topic_plan if state_updates else None),
        )

        return result

    def evaluate_session(self, evidence: Any) -> Any:
        """
        Evaluate a complete learning session from structured SessionEvidence.
        """
        from backend.app.ai.session_evaluator import SessionEvaluator
        evaluator = SessionEvaluator(self.provider)
        return evaluator.evaluate_session(evidence)

    def generate_report(self, evidence: Any, evaluation: Optional[Any] = None) -> Any:
        """
        Generate a complete UI-agnostic LearningReport from structured SessionEvidence.
        """
        from backend.app.ai.session_evaluator import SessionEvaluator
        evaluator = SessionEvaluator(self.provider)
        return evaluator.generate_report(evidence, evaluation=evaluation)
