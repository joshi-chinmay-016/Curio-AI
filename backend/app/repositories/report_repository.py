"""
Repository for SessionReport persistence.
"""
from typing import List, Optional, Tuple
from uuid import UUID
from sqlalchemy.orm import Session as SQLAlchemySession
from backend.app.models.report import SessionReport
from backend.app.models.session import Session


class ReportRepository:
    def get_by_session_id(self, db: SQLAlchemySession, session_id: UUID) -> Optional[SessionReport]:
        return db.query(SessionReport).filter(SessionReport.session_id == session_id).first()

    def create_or_update(self, db: SQLAlchemySession, report: SessionReport, commit: bool = True) -> SessionReport:
        merged = db.merge(report)
        if commit:
            db.commit()
            db.refresh(merged)
        return merged

    def delete(self, db: SQLAlchemySession, session_id: UUID) -> bool:
        report = self.get_by_session_id(db, session_id)
        if report:
            db.delete(report)
            db.commit()
            return True
        return False

    def list_by_user_paginated(
        self,
        db: SQLAlchemySession,
        user_id: UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Tuple[SessionReport, Session]], int]:
        """
        Retrieves all SessionReport records for sessions owned by user_id, ordered newest first.
        Joins Session eagerly to avoid N+1 queries when fetching session topic and metadata.
        Returns ((report, session) tuples, total_count).
        """
        page = max(1, page)
        page_size = min(max(1, page_size), 100)

        query = (
            db.query(SessionReport, Session)
            .join(Session, SessionReport.session_id == Session.id)
            .filter(Session.user_id == user_id)
        )

        total = query.count()
        items = (
            query.order_by(SessionReport.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def get_by_session_and_user(
        self,
        db: SQLAlchemySession,
        session_id: UUID,
        user_id: UUID,
    ) -> Optional[Tuple[SessionReport, Session]]:
        """
        Retrieves a report and its parent session with strict ownership check.
        """
        return (
            db.query(SessionReport, Session)
            .join(Session, SessionReport.session_id == Session.id)
            .filter(SessionReport.session_id == session_id, Session.user_id == user_id)
            .first()
        )
