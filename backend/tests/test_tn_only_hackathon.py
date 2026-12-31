"""Focused tests verifying TN-exclusive upgrade + Tests A, C, D, E, G."""
import asyncio
import re
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.database import SessionLocal
from app.models import AdminUser, Question
from app.schemas import normalize_board
from app.services.answer_retrieval import (
    LABEL_AI_ASSISTED,
    LABEL_CROSS_CHECKED,
    LABEL_EDU_SOURCE,
    LABEL_OFFICIAL,
    LABEL_PENDING,
    LABEL_UNVERIFIED,
    normalize_verification_label,
    solve_grammar_transformation,
)
from app.services.auth import create_access_token
from app.services.evaluator import evaluate_question_answer
from app.services.tamil_encoding import fix_tamil_hyphenation

client = TestClient(app)
TAM_RE = re.compile(r"[\u0B80-\u0BFF]")


def _admin_headers() -> dict[str, str]:
    db = SessionLocal()
    adm = db.query(AdminUser).first()
    uid = adm.id if adm else 1
    sub = adm.username if adm else "admin"
    db.close()
    token = create_access_token(sub=sub, role="admin", user_id=uid)
    return {"Authorization": f"Bearer {token}"}


def test_cbse_rejected_across_board_validation():
    assert settings.ALLOWED_BOARDS == ("Tamil Nadu State Board",)
    with pytest.raises(ValueError):
        normalize_board("CBSE")
    r_reg = client.post(
        "/api/auth/student/register",
        json={
            "name": "Rejected CBSE Student",
            "email": "cbse_blocked@example.test",
            "password": "password123",
            "board": "CBSE",
            "standard": "10th",
            "medium": "English",
        },
    )
    assert r_reg.status_code in (400, 422)


def test_health_reports_tn_only():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["allowed_boards"] == ["Tamil Nadu State Board"]


def test_10th_both_mediums_include_all_five_subjects_and_tamil():
    for med in ("English", "Tamil"):
        r = client.get(f"/api/students/syllabus?board=Tamil%20Nadu%20State%20Board&standard=10th&medium={med}")
        assert r.status_code == 200
        subjects = {s["subject"]: s for s in r.json().get("subjects", [])}
        for req in ("Tamil", "English", "Mathematics", "Science", "Social Science"):
            assert req in subjects
            assert subjects[req]["question_count"] > 0
        assert "General" not in subjects


def test_six_canonical_answer_labels():
    assert LABEL_OFFICIAL == "Officially verified"
    assert LABEL_EDU_SOURCE == "Teacher/guide verified"
    assert LABEL_CROSS_CHECKED == "Multiple-source cross-checked"
    assert LABEL_AI_ASSISTED == "AI-generated suggested answer"
    assert LABEL_PENDING == "Pending verification"
    assert LABEL_UNVERIFIED == "Answer unavailable"
    assert normalize_verification_label("Verified Official") == LABEL_OFFICIAL
    assert normalize_verification_label("Teacher/guide reference answer") == LABEL_EDU_SOURCE
    assert normalize_verification_label("AI-Assisted") == LABEL_AI_ASSISTED
    assert normalize_verification_label("Unverified") == LABEL_UNVERIFIED


def test_a_2025_class_10_tamil_all_45_and_q38_q42_5marks_q43_q45_8marks():
    r = client.get(
        "/api/practice/previous-year?board=Tamil%20Nadu%20State%20Board&standard=10th&medium=English&subject=Tamil&exam_year=2025"
    )
    assert r.status_code == 200, r.text
    data = r.json()
    qs = data["questions"]
    by_qno = {str(q["question_number"]): q for q in qs}
    assert len(qs) == 45, f"Expected all 45 questions for 2025 10th Tamil, got {len(qs)}"
    for qno in ("38", "39", "40", "41", "42"):
        assert qno in by_qno, f"Missing Q{qno}!"
        assert by_qno[qno]["marks"] == 5, f"Q{qno} marks={by_qno[qno]['marks']} expected 5"
    for qno in ("43", "44", "45"):
        assert qno in by_qno, f"Missing Q{qno}!"
        assert by_qno[qno]["marks"] == 8, f"Q{qno} marks={by_qno[qno]['marks']} expected 8"
    assert len(by_qno["45"]["question_text"]) > 200


def test_c_english_word_formation_explain_to_explanation_scores_full():
    solved = solve_grammar_transformation(
        "The boy had to give a proper __________ for being late. (explain)"
    )
    assert solved is not None
    assert solved[0].lower() == "explanation"

    db = SessionLocal()
    q = db.query(Question).filter(Question.question_text.ilike("%boy had to give a proper%")).first()
    assert q is not None
    res = asyncio.run(evaluate_question_answer(db, q, "explanation"))
    db.close()
    assert res["is_correct"] is True
    assert res["marks_awarded"] == 1.0
    assert res["max_marks"] == 1.0
    assert res["correct_answer"].lower() == "explanation"
    assert res["verification_status"] != LABEL_UNVERIFIED


def test_d_marks_filter_4_5_7_8_return_real_questions():
    # Tamil 2025 has 5m & 8m
    for mk, expected_min in ((5, 5), (8, 3)):
        r = client.get(
            f"/api/practice/previous-year?board=Tamil%20Nadu%20State%20Board&standard=10th&medium=Tamil&subject=Tamil&exam_year=2025&marks={mk}"
        )
        assert r.status_code == 200
        assert len(r.json()["questions"]) >= expected_min

    # Science 2025 has 4m & 7m
    for mk, expected_min in ((4, 3), (7, 1)):
        r = client.get(
            f"/api/practice/previous-year?board=Tamil%20Nadu%20State%20Board&standard=10th&medium=English&subject=Science&exam_year=2025&marks={mk}"
        )
        assert r.status_code == 200
        assert len(r.json()["questions"]) >= expected_min

    # Honest empty for genuinely absent 10m in 2025 10th Tamil (reports available_marks)
    r10 = client.get(
        "/api/practice/previous-year?board=Tamil%20Nadu%20State%20Board&standard=10th&medium=Tamil&subject=Tamil&exam_year=2025&marks=10"
    )
    assert r10.status_code == 200
    assert r10.json()["questions"] == []
    assert 5 in r10.json()["available_marks"] and 8 in r10.json()["available_marks"]


def test_g_tamil_hyphenation_cleanup():
    assert fix_tamil_hyphenation("வா-டைக்-கா-லத்-தில்") == "வாடைக்காலத்தில்"
    assert fix_tamil_hyphenation("கொ-டுக்-கப்-பட்-டுள்ள-வற்-றுள்") == "கொடுக்கப்பட்டுள்ளவற்றுள்"
    assert fix_tamil_hyphenation("மக்-கள்") == "மக்கள்"
    assert fix_tamil_hyphenation("தமிழ்-தமிழ்") == "தமிழ்-தமிழ்"


def test_admin_quality_and_extraction_validation_endpoints():
    headers = _admin_headers()
    rq = client.get("/api/admin/quality-report", headers=headers)
    assert rq.status_code == 200
    assert rq.json()["tamil_mixed_in_english_count"] == 0

    rv = client.get("/api/admin/extraction-validation", headers=headers)
    assert rv.status_code == 200
    assert rv.json()["total_papers"] >= 10
    ta_2025 = [p for p in rv.json()["papers"] if p["pdf_id"] == 252]
    assert ta_2025 and ta_2025[0]["total_stored"] == 45
    assert ta_2025[0]["missing_question_numbers"] == []
