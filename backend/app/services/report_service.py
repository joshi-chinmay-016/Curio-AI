"""
Service layer for learning session reports, versioning, evaluations, and PDF exports.
"""
from datetime import datetime, timezone
import math
import re
from typing import Optional, Tuple
from uuid import UUID
from sqlalchemy.orm import Session as SQLAlchemySession

from backend.app.ai.engine import CurioEngine
from backend.app.ai.schemas import (
    LearningReport,
    SessionEvaluation,
    SessionEvidence,
    TurnEvaluation,
)
from backend.app.ai.session_evidence import SessionEvidenceBuilder
from backend.app.models.report import SessionReport
from backend.app.models.report_version import SessionReportVersion
from backend.app.models.report_evidence_snapshot import ReportEvidenceSnapshot
from backend.app.models.session import Session
from backend.app.repositories.report_repository import ReportRepository
from backend.app.repositories.report_version_repository import ReportVersionRepository
from backend.app.repositories.report_evidence_snapshot_repository import ReportEvidenceSnapshotRepository
from backend.app.repositories.session_repository import SessionRepository
from backend.app.schemas.report import (
    SessionReportHistoryListResponse,
    SessionReportResponse,
    SessionReportVersionResponse,
    UserReportItem,
    UserReportListResponse,
)
from backend.app.services.pdf_service import generate_gap_report_pdf


class ReportService:
    def __init__(
        self,
        ai_engine: Optional[CurioEngine] = None,
        session_repo: Optional[SessionRepository] = None,
        report_repo: Optional[ReportRepository] = None,
        version_repo: Optional[ReportVersionRepository] = None,
        evidence_snapshot_repo: Optional[ReportEvidenceSnapshotRepository] = None,
    ):
        self.session_repo = session_repo or SessionRepository()
        self.report_repo = report_repo or ReportRepository()
        self.version_repo = version_repo or ReportVersionRepository()
        self.evidence_snapshot_repo = evidence_snapshot_repo or ReportEvidenceSnapshotRepository()
        self.ai_engine = ai_engine or CurioEngine()
        self.evidence_builder = SessionEvidenceBuilder()

    def get_report(
        self, db: SQLAlchemySession, session_id: UUID, user_id: Optional[UUID] = None
    ) -> Optional[SessionReportResponse]:
        """Retrieve latest/current report for a session with ownership verification."""
        session_topic = None
        if user_id:
            session = self.session_repo.get_by_id_and_user(db, session_id, user_id)
            if not session:
                return None
            session_topic = session.topic
        else:
            session = self.session_repo.get(db, session_id)
            if session:
                session_topic = session.topic

        db_report = self.report_repo.get_by_session_id(db, session_id)
        if db_report:
            resp = SessionReportResponse.model_validate(db_report)
            resp.session_topic = session_topic
            return resp
        return None

    def get_report_version(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        version_number: int,
        user_id: Optional[UUID] = None,
    ) -> Optional[SessionReportVersionResponse]:
        """Retrieve a specific historical report version for an owned session."""
        if user_id:
            session = self.session_repo.get_by_id_and_user(db, session_id, user_id)
            if not session:
                return None
        db_version = self.version_repo.get_by_version_number(db, session_id, version_number)
        if db_version:
            return SessionReportVersionResponse.model_validate(db_version)
        return None

    def get_report_history(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        user_id: Optional[UUID] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Optional[SessionReportHistoryListResponse]:
        """Retrieve paginated report history for an owned session ordered newest first."""
        if user_id:
            session = self.session_repo.get_by_id_and_user(db, session_id, user_id)
            if not session:
                return None

        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        items, total = self.version_repo.list_versions_paginated(
            db, session_id, page=page, page_size=page_size
        )
        pages = math.ceil(total / page_size) if total > 0 else 0

        return SessionReportHistoryListResponse(
            items=[SessionReportVersionResponse.model_validate(v) for v in items],
            total=total,
            page=page,
            page_size=page_size,
            pages=pages,
        )

    def list_user_reports(
        self,
        db: SQLAlchemySession,
        user_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> UserReportListResponse:
        """
        Retrieves all Gap Reports for the authenticated user across their sessions.
        Uses joined loading to prevent N+1 queries.
        """
        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        items_with_session, total = self.report_repo.list_by_user_paginated(
            db, user_id=user_id, page=page, page_size=page_size
        )
        pages = math.ceil(total / page_size) if total > 0 else 0

        user_report_items: list[UserReportItem] = []
        for rep, sess in items_with_session:
            high_gaps = rep.high_priority_learning_gaps or []
            med_gaps = rep.medium_priority_learning_gaps or []
            low_gaps = rep.low_priority_learning_gaps or []
            total_gaps = len(high_gaps) + len(med_gaps) + len(low_gaps)
            total_misc = len(rep.misconceptions_detected or [])

            user_report_items.append(
                UserReportItem(
                    id=str(rep.session_id),
                    session_id=rep.session_id,
                    title=f"Gap Report: {sess.topic}",
                    topic=sess.topic,
                    version_number=rep.version_number,
                    understanding_score=rep.understanding_score,
                    mastery_level=rep.mastery_level,
                    gaps_count=total_gaps,
                    misconceptions_count=total_misc,
                    status=sess.status,
                    created_at=rep.created_at,
                )
            )

        return UserReportListResponse(
            items=user_report_items,
            total=total,
            page=page,
            page_size=page_size,
            pages=pages,
        )

    def generate_report_pdf(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        user_id: UUID,
    ) -> Tuple[bytes, str]:
        """
        Generates PDF bytes for an owned session's existing Gap Report without regenerating it.
        Returns (pdf_bytes, filename).
        """
        record = self.report_repo.get_by_session_and_user(db, session_id, user_id)
        if not record:
            return b"", ""

        db_report, db_session = record

        # Safe slug filename
        topic_slug = re.sub(r"[^a-zA-Z0-9_-]", "-", db_session.topic.lower()).strip("-")
        if not topic_slug:
            topic_slug = "concept"
        date_str = db_report.created_at.strftime("%Y%m%d") if db_report.created_at else datetime.now().strftime("%Y%m%d")
        filename = f"curio-gap-report-{topic_slug}-{date_str}.pdf"

        report_dict = {
            "session_id": str(db_report.session_id),
            "version_number": db_report.version_number,
            "understanding_score": db_report.understanding_score,
            "mastery_level": db_report.mastery_level,
            "strengths": db_report.strengths or [],
            "high_priority_learning_gaps": db_report.high_priority_learning_gaps or [],
            "medium_priority_learning_gaps": db_report.medium_priority_learning_gaps or [],
            "low_priority_learning_gaps": db_report.low_priority_learning_gaps or [],
            "misconceptions_detected": db_report.misconceptions_detected or [],
            "concepts_mastered": db_report.concepts_mastered or [],
            "personalized_roadmap": db_report.personalized_roadmap or [],
            "recommended_exercises": db_report.recommended_exercises or [],
            "concept_assessments": db_report.concept_assessments or [],
            "created_at": db_report.created_at,
        }

        # Render PDF (pure CPU operation outside database locks)
        pdf_bytes = generate_gap_report_pdf(
            report_dict=report_dict,
            topic_name=db_session.topic,
            session_id=str(db_session.id),
        )

        return pdf_bytes, filename

    def _build_report_data(
        self,
        db: SQLAlchemySession,
        db_session: Session,
        user_id: Optional[UUID],
    ) -> tuple[dict, SessionEvidence]:
        """
        Assembles evidence and runs CurioEngine to produce structured report data.
        Returns a tuple of (report_data dict, SessionEvidence object).
        """
        history_msgs = db_session.messages or []
        evaluations = []
        for m in history_msgs:
            if m.sender.upper() == "USER" and getattr(m, "evaluation", None):
                db_ev = m.evaluation
                evaluations.append(
                    TurnEvaluation(
                        correctness=db_ev.correctness,
                        clarity=db_ev.clarity,
                        completeness=db_ev.completeness,
                        depth=db_ev.depth,
                        relevance=db_ev.relevance,
                        stuck_probability=db_ev.stuck_probability,
                        misconceptions=db_ev.misconceptions or [],
                        missing_concepts=db_ev.missing_concepts or [],
                        undefined_terms=db_ev.undefined_terms or [],
                        mastered_concepts=db_ev.mastered_concepts or [],
                        knowledge_gap=db_ev.knowledge_gap,
                        recommended_strategy=db_ev.recommended_strategy,
                        recommended_difficulty=db_ev.recommended_difficulty,
                    )
                )

        active_concept = db_session.state.active_concept if db_session.state else ""
        diff_hist = [db_session.state.difficulty] if db_session.state else [1]
        evidence = self.evidence_builder.build_from_history(
            session_id=str(db_session.id),
            topic=db_session.topic,
            messages=history_msgs,
            evaluations=evaluations,
            difficulty_history=diff_hist,
            active_concept=active_concept,
            db=db,
            user_id=user_id,
        )

        session_evaluation: SessionEvaluation = self.ai_engine.evaluate_session(evidence)
        learning_report: LearningReport = self.ai_engine.generate_report(evidence, evaluation=session_evaluation)

        roadmap_dump = [
            item.model_dump() if hasattr(item, "model_dump") else item
            for item in learning_report.recommended_next_steps
        ]
        concept_assessments_dump = [
            ca.model_dump() if hasattr(ca, "model_dump") else ca
            for ca in learning_report.concept_assessments
        ]

        mastery_val = (
            learning_report.mastery_level.value
            if hasattr(learning_report.mastery_level, "value")
            else str(learning_report.mastery_level)
        )

        gaps = learning_report.knowledge_gaps
        high_gaps = gaps[:3]
        med_gaps = gaps[3:6]
        low_gaps = gaps[6:]

        concepts_mastered = [
            ca.concept
            for ca in learning_report.concept_assessments
            if ca.mastery_level in ["PROFICIENT", "MASTERY"]
        ]
        if not concepts_mastered and learning_report.understanding_score >= 70:
            concepts_mastered = [db_session.topic]

        report_data = {
            "understanding_score": learning_report.understanding_score,
            "mastery_level": mastery_val,
            "strengths": learning_report.strengths,
            "high_priority_learning_gaps": high_gaps,
            "medium_priority_learning_gaps": med_gaps,
            "low_priority_learning_gaps": low_gaps,
            "misconceptions_detected": learning_report.misconceptions,
            "concepts_mastered": concepts_mastered,
            "teacher_interventions_required": learning_report.teacher_interventions_required,
            "difficulty_achieved": learning_report.difficulty_achieved,
            "personalized_roadmap": roadmap_dump,
            "recommended_exercises": [
                item.get("title", "") for item in roadmap_dump if isinstance(item, dict)
            ],
            "evidence_confidence": learning_report.evidence_confidence,
            "concept_assessments": concept_assessments_dump,
            "resolved_gaps": learning_report.resolved_gaps,
            "unresolved_gaps": learning_report.unresolved_gaps,
            "resolved_misconceptions": learning_report.resolved_misconceptions,
            "unresolved_misconceptions": learning_report.unresolved_misconceptions,
            "session_evaluation": (
                session_evaluation.model_dump()
                if hasattr(session_evaluation, "model_dump")
                else {}
            ),
        }

        return report_data, evidence

    def compile_report(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        force_recompute: bool = False,
        user_id: Optional[UUID] = None,
    ) -> Optional[SessionReportResponse]:
        """
        Compiles the learning report for a session:
        - If already compiled and not force_recompute, returns existing report (idempotent).
        - Otherwise, builds structured evidence, calls CurioEngine, allocates next version,
          persists immutable SessionReportVersion, updates SessionReport cache, and marks session COMPLETED
          in a single atomic transaction.
        """
        if user_id:
            session = self.session_repo.get_by_id_and_user(db, session_id, user_id)
            if not session:
                return None

        # 1. Idempotent check
        if not force_recompute:
            existing = self.report_repo.get_by_session_id(db, session_id)
            if existing:
                resp = SessionReportResponse.model_validate(existing)
                session = self.session_repo.get(db, session_id)
                if session:
                    resp.session_topic = session.topic
                return resp

        # 2. Acquire lock on parent session for atomic version allocation
        locked_session = (
            db.query(Session)
            .filter(Session.id == session_id)
            .with_for_update()
            .first()
        )
        if not locked_session:
            return None

        # Re-check idempotency under lock in case another transaction just committed
        if not force_recompute:
            existing = self.report_repo.get_by_session_id(db, session_id)
            if existing:
                resp = SessionReportResponse.model_validate(existing)
                resp.session_topic = locked_session.topic
                return resp

        # 3. Determine next version number
        max_version = self.version_repo.get_max_version_number(db, session_id)
        next_version = (max_version or 0) + 1

        try:
            # 4. Build evidence (used for both snapshot and AI generation)
            report_data, evidence = self._build_report_data(db, locked_session, user_id)

            # 5. Create version object first (to get ID)
            version_obj = SessionReportVersion(
                session_id=session_id,
                version_number=next_version,
                **report_data,
            )
            self.version_repo.create_version(db, version_obj, commit=False)
            # Flush to get version ID
            db.flush()

            # 6. Create evidence snapshot with version reference
            evidence_json = evidence.model_dump(mode="json")
            snapshot = ReportEvidenceSnapshot(
                report_version_id=version_obj.id,
                schema_version=1,
                evidence_json=evidence_json,
            )
            self.evidence_snapshot_repo.create(db, snapshot, commit=False)

            # 7. Update current/latest SessionReport cache
            db_report = SessionReport(
                session_id=session_id,
                version_number=next_version,
                **report_data,
            )
            persisted_report = self.report_repo.create_or_update(
                db, db_report, commit=False
            )

            # 8. Complete session
            locked_session.status = "COMPLETED"
            if not locked_session.ended_at:
                locked_session.ended_at = datetime.now(timezone.utc)

            # 9. Single atomic commit
            db.commit()
            db.refresh(persisted_report)
            resp = SessionReportResponse.model_validate(persisted_report)
            resp.session_topic = locked_session.topic
            return resp
        except Exception:
            db.rollback()
            raise

    def regenerate_report(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        user_id: Optional[UUID] = None,
    ) -> Optional[SessionReportResponse]:
        """
        Explicitly triggers regeneration of a report, creating an immutable version N+1.
        Validates interaction history exists before generating.
        """
        if user_id:
            session = self.session_repo.get_by_id_and_user(db, session_id, user_id)
            if not session:
                return None

        # Lock session for update
        locked_session = (
            db.query(Session)
            .filter(Session.id == session_id)
            .with_for_update()
            .first()
        )
        if not locked_session:
            return None

        # Validate minimum interaction
        user_msgs = [m for m in (locked_session.messages or []) if m.sender.upper() == "USER"]
        if not user_msgs:
            raise ValueError("Cannot generate report: No learner interaction recorded in session.")

        max_version = self.version_repo.get_max_version_number(db, session_id)
        next_version = (max_version or 0) + 1

        try:
            # 5. Build report data
            report_data, evidence = self._build_report_data(db, locked_session, user_id)

            # 6. Append immutable SessionReportVersion row
            version_obj = SessionReportVersion(
                session_id=session_id,
                version_number=next_version,
                **report_data,
            )
            self.version_repo.create_version(db, version_obj, commit=False)
            # Flush to get version ID
            db.flush()

            # 7. Create evidence snapshot with version reference
            evidence_json = evidence.model_dump(mode="json")
            snapshot = ReportEvidenceSnapshot(
                report_version_id=version_obj.id,
                schema_version=1,
                evidence_json=evidence_json,
            )
            self.evidence_snapshot_repo.create(db, snapshot, commit=False)

            # 8. Update SessionReport latest cache
            db_report = SessionReport(
                session_id=session_id,
                version_number=next_version,
                **report_data,
            )
            persisted_report = self.report_repo.create_or_update(
                db, db_report, commit=False
            )

            # 9. Complete session if not already completed
            locked_session.status = "COMPLETED"
            if not locked_session.ended_at:
                locked_session.ended_at = datetime.now(timezone.utc)

            # 10. Single atomic commit
            db.commit()
            db.refresh(persisted_report)
            resp = SessionReportResponse.model_validate(persisted_report)
            resp.session_topic = locked_session.topic
            return resp
        except Exception:
            db.rollback()
            raise
