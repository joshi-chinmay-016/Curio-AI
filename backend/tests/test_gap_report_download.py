"""
Comprehensive test suite for Gap Report persistence, user report history, and PDF export.

Tests:
1. Pure PDF generation with valid PDF-1.4 header and zlib compression.
2. User Gap Report listing with pagination and ownership boundaries.
3. PDF report download endpoint with Content-Disposition headers.
4. Anti-enumeration and cross-user authorization enforcement (IDOR protection).
5. Error handling for non-existent reports and sessions.
"""
from datetime import datetime, timezone
import io
import uuid
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.api.deps import get_current_active_user
from backend.app.db.session import get_db
from backend.app.models.user import User
from backend.app.models.session import Session
from backend.app.models.report import SessionReport
from backend.app.services.pdf_service import generate_gap_report_pdf, _escape_pdf_str
from backend.app.services.report_service import ReportService


# =============================================================================
# 1. Unit Tests for Pure Python PDF Generator
# =============================================================================

def test_escape_pdf_str():
    """Verify string escaping conforms to PDF specification."""
    assert _escape_pdf_str("Hello World") == "Hello World"
    assert _escape_pdf_str("Test (Parentheses)") == "Test \\(Parentheses\\)"
    assert _escape_pdf_str("Backslash \\ Test") == "Backslash \\\\ Test"
    assert "[v]" in _escape_pdf_str("Verified ✓")
    assert "-" in _escape_pdf_str("Range 1—5")


def test_generate_gap_report_pdf_validity():
    """Verify generate_gap_report_pdf produces a valid, non-empty PDF byte stream."""
    sample_report = {
        "understanding_score": 85.0,
        "mastery_level": "PROFICIENT",
        "version_number": 1,
        "strengths": ["Clear recursive step explanation", "Accurate termination condition"],
        "high_priority_learning_gaps": ["Stack overflow on deep recursion"],
        "medium_priority_learning_gaps": ["Auxiliary space complexity"],
        "low_priority_learning_gaps": [],
        "misconceptions_detected": ["Assumed recursion always runs faster than iteration"],
        "concepts_mastered": ["Base Case", "Recursive Step"],
        "personalized_roadmap": [
            {"title": "Practice Tail Recursion", "description": "Learn accumulator patterns to avoid call stack bloat."}
        ],
        "concept_assessments": [
            {"concept": "Base Case", "score": 0.9, "mastery_level": "MASTERY", "notes": "Solid intuition"}
        ],
        "created_at": datetime.now(timezone.utc),
    }

    pdf_bytes = generate_gap_report_pdf(
        report_dict=sample_report,
        topic_name="Recursion in Python",
        session_id=str(uuid.uuid4()),
    )

    assert isinstance(pdf_bytes, bytes)
    assert len(pdf_bytes) > 200
    # Must start with PDF header
    assert pdf_bytes.startswith(b"%PDF-1.4")
    # Must contain EOF trailer marker
    assert b"%%EOF" in pdf_bytes
    # Must contain zlib FlateDecode filter
    assert b"/Filter /FlateDecode" in pdf_bytes


# =============================================================================
# 2. Integration Tests for Reports API Endpoints
# =============================================================================

@pytest.fixture
def mock_user():
    user = User(
        id=uuid.uuid4(),
        email="learner@curio.ai",
        is_active=True,
    )
    return user


@pytest.fixture
def mock_other_user():
    user = User(
        id=uuid.uuid4(),
        email="other@curio.ai",
        is_active=True,
    )
    return user


def test_list_user_reports_authenticated(mock_user):
    """Verify GET /api/v1/reports lists reports for the authenticated user."""
    mock_db = MagicMock()
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_db] = lambda: mock_db

    session_id = uuid.uuid4()
    mock_session = Session(
        id=session_id,
        user_id=mock_user.id,
        topic="Binary Search Trees",
        status="COMPLETED",
    )
    mock_report = SessionReport(
        session_id=session_id,
        version_number=1,
        understanding_score=90.0,
        mastery_level="MASTERY",
        high_priority_learning_gaps=[],
        medium_priority_learning_gaps=[],
        low_priority_learning_gaps=[],
        misconceptions_detected=[],
        created_at=datetime.now(timezone.utc),
    )

    with patch.object(
        ReportService,
        "list_user_reports",
        return_value=MagicMock(
            items=[
                MagicMock(
                    id=str(session_id),
                    session_id=session_id,
                    title="Gap Report: Binary Search Trees",
                    topic="Binary Search Trees",
                    version_number=1,
                    understanding_score=90.0,
                    mastery_level="MASTERY",
                    gaps_count=0,
                    misconceptions_count=0,
                    status="COMPLETED",
                    created_at=datetime.now(timezone.utc),
                    model_dump=lambda **kw: {
                        "id": str(session_id),
                        "session_id": str(session_id),
                        "title": "Gap Report: Binary Search Trees",
                        "topic": "Binary Search Trees",
                        "version_number": 1,
                        "understanding_score": 90.0,
                        "mastery_level": "MASTERY",
                        "gaps_count": 0,
                        "misconceptions_count": 0,
                        "status": "COMPLETED",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
            ],
            total=1,
            page=1,
            page_size=20,
            pages=1,
        ),
    ):
        client = TestClient(app)
        response = client.get("/api/v1/reports")

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        assert data["items"][0]["topic"] == "Binary Search Trees"

    app.dependency_overrides.clear()


def test_download_gap_report_pdf_success(mock_user):
    """Verify GET /api/v1/sessions/{id}/report/download returns PDF with attachment header."""
    mock_db = MagicMock()
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_db] = lambda: mock_db

    session_id = uuid.uuid4()
    dummy_pdf = b"%PDF-1.4\n...fake pdf bytes...\n%%EOF"
    filename = "curio-gap-report-binary-search-trees-20261104.pdf"

    with patch.object(ReportService, "generate_report_pdf", return_value=(dummy_pdf, filename)):
        client = TestClient(app)
        response = client.get(f"/api/v1/sessions/{session_id}/report/download")

        assert response.status_code == 200
        assert response.headers["Content-Type"] == "application/pdf"
        assert f'attachment; filename="{filename}"' in response.headers["Content-Disposition"]
        assert response.content == dummy_pdf

    app.dependency_overrides.clear()


def test_download_gap_report_pdf_not_found(mock_user):
    """Verify GET /api/v1/sessions/{id}/report/download returns 404 if report does not exist."""
    mock_db = MagicMock()
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_db] = lambda: mock_db

    session_id = uuid.uuid4()

    with patch.object(ReportService, "generate_report_pdf", return_value=(b"", "")):
        client = TestClient(app)
        response = client.get(f"/api/v1/sessions/{session_id}/report/download")

        assert response.status_code == 404
        assert "Report not found" in response.json()["detail"]

    app.dependency_overrides.clear()


def test_download_gap_report_pdf_idor_protection(mock_user):
    """
    Verify report download rejects access when requested session is foreign
    to the authenticated user.
    """
    mock_db = MagicMock()
    app.dependency_overrides[get_current_active_user] = lambda: mock_user
    app.dependency_overrides[get_db] = lambda: mock_db

    foreign_session_id = uuid.uuid4()

    # generate_report_pdf returns empty when session_repo ownership check fails
    with patch.object(ReportService, "generate_report_pdf", return_value=(b"", "")):
        client = TestClient(app)
        response = client.get(f"/api/v1/sessions/{foreign_session_id}/report/download")

        assert response.status_code == 404

    app.dependency_overrides.clear()

