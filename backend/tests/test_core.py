import atexit
import io
import os
import tempfile
import uuid
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

# Isolate tests onto a temporary SQLite database (NEVER mutate live smart_learning.db!)
_TMP_DIR = tempfile.TemporaryDirectory(prefix="smartlearn_test_")
_TMP_DB_PATH = Path(_TMP_DIR.name) / "test_smart_learning.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_DB_PATH.as_posix()}"
os.environ["AUTO_FETCH_ON_STARTUP"] = "false"

import app.database as app_db  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Chapter, ExternalResource, ImportJob, PDFDocument, Question  # noqa: E402
from app.schemas import normalize_board, normalize_medium, normalize_standard  # noqa: E402
from app.services.auth import ensure_default_admin  # noqa: E402
from app.services.external_research import (  # noqa: E402
    _detect_magic_kind,
    _is_ip_blocked,
    _strip_js_comments,
    _subject_matches,
    is_non_academic_resource,
    safe_extract_pdfs_from_zip,
    validate_safe_external_url,
)
from app.services.pdf_parser import (  # noqa: E402
    _is_legacy_font_line,
    _marks_from_section_header,
    extract_subject_pages,
    parse_questions_from_pages,
)

# Force test engine/session binding onto isolated temp SQLite DB
test_engine = create_engine(
    f"sqlite:///{_TMP_DB_PATH.as_posix()}",
    connect_args={"check_same_thread": False},
)


@event.listens_for(test_engine, "connect")
def _fk_on(dbapi_connection, _connection_record):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
_orig_app_engine = app_db.engine
app_db.engine = test_engine
app_db.SessionLocal = TestingSessionLocal

Base.metadata.create_all(bind=test_engine)
with TestingSessionLocal() as _init_db:
    ensure_default_admin(_init_db)


def _override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = _override_get_db
client = TestClient(app)


# =====================================================================
# PHASE 10A — UNIT TESTS
# =====================================================================

def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["allowed_standards"] == ["10th", "11th", "12th"]
    assert "CBSE" in data["allowed_boards"]
    assert "Tamil Nadu State Board" in data["allowed_boards"]
    assert data["allowed_mediums"] == ["English", "Tamil"]
    assert "Hindi" not in data["allowed_mediums"]


def test_normalizers():
    assert normalize_standard("10") == "10th"
    assert normalize_standard("12TH") == "12th"
    with pytest.raises(ValueError):
        normalize_standard("9th")

    assert normalize_board("samacheer kalvi") == "Tamil Nadu State Board"
    assert normalize_board("CBSE") == "CBSE"
    with pytest.raises(ValueError):
        normalize_board("IB")

    assert normalize_medium("ta") == "Tamil"
    assert normalize_medium("English") == "English"
    with pytest.raises(ValueError):
        normalize_medium("hi")
    with pytest.raises(ValueError):
        normalize_medium("French")


def test_ssrf_and_url_validation():
    # Blocked schemes, localhost, private IPs, metadata IPs, non-allowlisted domains
    for bad in [
        "file:///etc/passwd",
        "ftp://ncert.nic.in/a.pdf",
        "http://localhost:8001/api/health",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://210.212.62.107:8080/tntbc",
        "https://evil.example.com/physics.pdf",
        "https://textbookcorp.in/users/login",
    ]:
        with pytest.raises(ValueError):
            validate_safe_external_url(bad, require_allowlist=True)

    assert _is_ip_blocked("127.0.0.1") is True
    assert _is_ip_blocked("10.0.0.5") is True
    assert _is_ip_blocked("169.254.169.254") is True
    assert _is_ip_blocked("64:ff9b::7f00:1") is True  # NAT64-wrapped loopback MUST be blocked!
    assert _is_ip_blocked("64:ff9b::a9fe:a9fe") is True  # NAT64-wrapped metadata MUST be blocked!
    assert _is_ip_blocked("64:ff9b::306:6713") is False  # NAT64-wrapped public AWS IP (3.6.103.19) allowed
    assert _is_ip_blocked("8.8.8.8") is False


def test_non_academic_and_subject_filtering():
    assert is_non_academic_resource("Tender notice for textbook printing", "https://example.com/t.pdf") is True
    assert is_non_academic_resource("Price list", "https://textbookcorp.tn.gov.in/assets/pdf/final 09.01.23.pdf") is True
    assert is_non_academic_resource("Error page", "https://cbseacademic.nic.in/error.pdf") is True
    assert is_non_academic_resource("Class 12 Physics Vol I", "https://d21mc000xink7q.cloudfront.net/12th_Physics_Vol-1.pdf") is False

    assert _subject_matches("PHYSICS.zip", "Physics") is True
    assert _subject_matches("Physical_Education.pdf", "Physics") is False
    assert _subject_matches("Physical_Activity_Trainer.pdf", "Physics") is False
    assert _subject_matches("106_Data_Science.pdf", "Science") is False
    assert _subject_matches("37_Home_Science.pdf", "Science") is False
    assert _subject_matches("Science-SQP.pdf", "Science") is True


def test_magic_bytes_and_js_comment_stripping():
    assert _detect_magic_kind(b"%PDF-1.7\n...") == "pdf"
    assert _detect_magic_kind(b"PK\x03\x04\x14\x00") == "zip"
    assert _detect_magic_kind(b"<!DOCTYPE html>") == "unknown"

    js = """
    // if (x) { "leep6.pdf" }
    var u = "https://ncert.nic.in/textbook/pdf/leph101.pdf";
    """
    cleaned = _strip_js_comments(js)
    assert "leep6.pdf" not in cleaned
    assert "https://ncert.nic.in/textbook/pdf/leph101.pdf" in cleaned


def test_safe_zip_extraction_blocks_zip_slip_and_bad_magic():
    with tempfile.TemporaryDirectory() as td:
        zp = Path(td) / "bundle.zip"
        out = Path(td) / "out"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("../evil.pdf", b"%PDF-1.5 bad traversal")
            zf.writestr("Physics_fake.pdf", b"<html>not a pdf</html>")
            zf.writestr("Physics_2025.pdf", b"%PDF-1.5 real content " + b"0" * 100)
            zf.writestr("Chemistry_2025.pdf", b"%PDF-1.5 chem content " + b"0" * 100)
        extracted = safe_extract_pdfs_from_zip(zp, out, subject_filter="Physics")
        assert [p.name for p in extracted] == ["Physics_2025.pdf"]


def test_pdf_parser_handles_bare_table_qno_unicode_dash_and_rejects_prose():
    sample_pages = [
        (
            1,
            """General Instructions:
1. All questions would be compulsory.
2. Section A would have 16 MCQs carrying 1 mark each.
Section – A
Q. No
Question
Marks
1
What is the SI unit of electric field?
A. N/C
B. J/C
C. V·m
D. C/N
1
2
Assertion (A): Charge is quantized.
Reason (R): Electric charge occurs in integral multiples of e.
A. Both A and R are true
B. Both A and R are true, R not explanation
C. A true, R false
D. A false, R true
1
Section – B
3
Define Gauss's law in electrostatics.
2
""",
        )
    ]
    assert _marks_from_section_header("2. Section A would have 16 MCQs") is None
    assert _marks_from_section_header("05 Marks") is None
    assert _marks_from_section_header("Section – A") == ("MCQ", 1)
    assert _marks_from_section_header("[SECTION – B]") == ("2_mark", 2)

    qs = parse_questions_from_pages(sample_pages, default_topic="Electrostatics")
    assert len(qs) == 3
    assert qs[0].question_type == "MCQ"
    assert qs[0].marks == 1
    assert qs[0].options and len(qs[0].options) == 4
    assert qs[1].question_type == "MCQ"
    assert "Assertion (A)" in qs[1].question_text
    assert qs[2].question_type == "2_mark"
    assert qs[2].marks == 2


def test_tn_combined_booklet_subject_splitting_and_legacy_filter():
    pages = [
        (1, "PART - I\nTAMIL / TAMIL\nTime Allowed : 3.00 Hours\n1. Tamil question"),
        (2, "PART - III\nC¯Ø¤¯À / PHYSICS\nTime Allowed : 3.00 Hours\n!9017Physics!\n1. q1 ©ØÖ® q2\nTwo identical conducting balls\n(a) zero\n(b) less"),
        (3, "PART - III\n÷Áv°¯À/CHEMISTRY\nTime Allowed : 3.00 Hours\n!9022Chemistry!\n1. Chemistry question"),
    ]
    split, was_split = extract_subject_pages(pages, "Physics")
    assert was_split is True
    assert [p[0] for p in split] == [2]
    assert _is_legacy_font_line("q1 ©ØÖ® q2 BQ¯ ÷|º ªßÞmh") is True
    assert _is_legacy_font_line("Two identical conducting balls having positive charges") is False


def test_pdf_question_segmentation_does_not_merge_prose():
    sample_pages = [
        (
            1,
            """Important Points
Momentum is the product of mass and velocity (p = mv).
It is a vector quantity.

1.1 Momentum and Velocity

MCQ
1. What is the SI unit of momentum?
A) kg m/s
B) kg/m
C) m/s^2
D) Newton
Answer: A

One-Mark Questions
2. Calculate the velocity of a body with mass 5 kg and momentum 2.5 kg m/s.
Answer: 0.5 m/s
""",
        )
    ]
    qs = parse_questions_from_pages(sample_pages, default_topic="Laws of Motion")
    assert len(qs) == 2
    assert qs[0].question_type == "MCQ"
    assert qs[0].correct_answer == "A"
    assert qs[1].question_number == "2"
    assert qs[1].correct_answer == "0.5 m/s"
    assert qs[1].is_math is True


# =====================================================================
# PHASE 10B & 10D — INTEGRATION, AUTH, QUARANTINE & CROSS-BOARD TESTS
# =====================================================================

def test_reject_non_10_11_12_student():
    res = client.post(
        "/api/students",
        json={"name": "Test Student", "board": "CBSE", "standard": "9th"},
    )
    assert res.status_code == 422


def test_admin_auth_bypass_closed_and_role_separation():
    # Unauthenticated request MUST be rejected (no bypass!)
    unauth = client.get("/api/admin/stats")
    assert unauth.status_code == 401

    email = f"stu_{uuid.uuid4().hex[:8]}@test.edu"
    reg = client.post(
        "/api/auth/student/register",
        json={
            "name": "Priya Nair",
            "email": email,
            "password": "Password123",
            "board": "CBSE",
            "standard": "12th",
            "medium": "English",
        },
    )
    assert reg.status_code == 200
    stu_token = reg.json()["access_token"]

    # Student token blocked from admin endpoints
    forbidden = client.get("/api/admin/stats", headers={"Authorization": f"Bearer {stu_token}"})
    assert forbidden.status_code == 403

    # Admin login succeeds
    adm = client.post("/api/auth/admin/login", json={"username": "admin", "password": "Admin@123"})
    assert adm.status_code == 200
    adm_token = adm.json()["access_token"]
    ok = client.get("/api/admin/stats", headers={"Authorization": f"Bearer {adm_token}"})
    assert ok.status_code == 200


def test_quarantined_pdf_excluded_and_dynamic_syllabus_no_hardcoded_subjects():
    with TestingSessionLocal() as db:
        # Empty board/std must return empty subjects (NO hardcoded base_order array!)
        empty_res = client.get("/api/students/syllabus?board=Tamil+Nadu+State+Board&standard=11th&medium=English")
        assert empty_res.status_code == 200
        assert empty_res.json()["subjects"] == []
        assert empty_res.json()["is_dynamic"] is True

        # Insert a Quarantined PDF with a question -> must NOT appear in syllabus/practice/mock tests
        q_pdf = PDFDocument(
            filename="price_list.pdf",
            stored_path="/tmp/price_list.pdf",
            board="Tamil Nadu State Board",
            standard="10th",
            medium="English",
            subject="General",
            chapter_number=1,
            chapter_name="Bogus Price List",
            status="Quarantined",
            validation_status="rejected",
        )
        db.add(q_pdf)
        db.flush()
        ch = Chapter(
            pdf_id=q_pdf.id,
            board="Tamil Nadu State Board",
            standard="10th",
            medium="English",
            subject="General",
            chapter_number=1,
            chapter_name="Bogus Price List",
        )
        db.add(ch)
        db.flush()
        db.add(
            Question(
                pdf_id=q_pdf.id,
                chapter_id=ch.id,
                board="Tamil Nadu State Board",
                standard="10th",
                medium="English",
                subject="General",
                chapter_number=1,
                chapter_name="Bogus Price List",
                question_type="1_mark",
                question_category="textbook",
                marks=1,
                question_text="Rs 120 textbook price?",
                correct_answer="120",
            )
        )
        db.commit()

    syl = client.get("/api/students/syllabus?board=Tamil+Nadu+State+Board&standard=10th&medium=English")
    assert syl.status_code == 200
    assert syl.json()["subjects"] == []


def test_mock_test_start_returns_202_when_missing_then_starts_when_imported():
    # Mock the background coroutine so unit test stays fast and offline
    async def _noop_fetch(*args, **kwargs):
        return None

    with patch("app.services.resource_importer.run_resource_fetch_job", new=_noop_fetch):
        res = client.post(
            "/api/mock-tests/start",
            json={
                "board": "Tamil Nadu State Board",
                "standard": "12th",
                "medium": "English",
                "subject": "Physics",
                "test_mode": "full_syllabus",
                "num_questions": 5,
                "duration_minutes": 15,
            },
        )
    assert res.status_code == 202
    data = res.json()
    assert "job_id" in data
    assert data["poll_url"] == f"/api/resources/jobs/{data['job_id']}"

    # Verify job polling endpoint works
    job_res = client.get(data["poll_url"])
    assert job_res.status_code == 200
    assert job_res.json()["id"] == data["job_id"]

    # Insert verified TN 12th Physics question AND a CBSE 12th Physics question to confirm strict separation
    with TestingSessionLocal() as db:
        tn_pdf = PDFDocument(
            filename="HSE2_2026_Q.pdf",
            stored_path="/tmp/hse2.pdf",
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            material_category="previous_year",
            source_domain="tnegadge.s3.ap-south-1.amazonaws.com",
            source_classification="official",
            subject="Physics",
            chapter_number=1,
            chapter_name="TN 12th Physics March 2026",
            status="Completed",
            validation_status="verified",
        )
        cbse_pdf = PDFDocument(
            filename="CBSE_Physics_2025.pdf",
            stored_path="/tmp/cbse_phy.pdf",
            board="CBSE",
            standard="12th",
            medium="English",
            material_category="sample_paper",
            source_domain="cbseacademic.nic.in",
            source_classification="official",
            subject="Physics",
            chapter_number=1,
            chapter_name="CBSE 12th Physics SQP",
            status="Completed",
            validation_status="verified",
        )
        db.add_all([tn_pdf, cbse_pdf])
        db.flush()

        tn_ch = Chapter(pdf_id=tn_pdf.id, board="Tamil Nadu State Board", standard="12th", medium="English", subject="Physics", chapter_number=1, chapter_name="TN Physics 2026")
        cb_ch = Chapter(pdf_id=cbse_pdf.id, board="CBSE", standard="12th", medium="English", subject="Physics", chapter_number=1, chapter_name="CBSE Physics SQP")
        db.add_all([tn_ch, cb_ch])
        db.flush()

        db.add(Question(pdf_id=tn_pdf.id, chapter_id=tn_ch.id, board="Tamil Nadu State Board", standard="12th", medium="English", subject="Physics", chapter_number=1, chapter_name="TN Physics 2026", question_type="MCQ", question_category="previous_year", exam_year="2026", marks=1, question_text="Two identical conducting balls having positive charges q1 and q2...", options={"A": "zero", "B": "less", "C": "more", "D": "same"}, correct_answer="C"))
        db.add(Question(pdf_id=cbse_pdf.id, chapter_id=cb_ch.id, board="CBSE", standard="12th", medium="English", subject="Physics", chapter_number=1, chapter_name="CBSE Physics SQP", question_type="MCQ", question_category="sample_paper", exam_year="2025-26", marks=1, question_text="CBSE ONLY uniform electric field question", options={"A": "1", "B": "2", "C": "3", "D": "4"}, correct_answer="A"))
        db.commit()

    # Now TN 12th Physics starts immediately with ONLY TN questions (never mixes CBSE!)
    start_res = client.post(
        "/api/mock-tests/start",
        json={
            "board": "Tamil Nadu State Board",
            "standard": "12th",
            "medium": "English",
            "subject": "Physics",
            "test_mode": "full_syllabus",
            "num_questions": 5,
            "duration_minutes": 15,
        },
    )
    assert start_res.status_code == 200
    questions = start_res.json()["questions"]
    assert len(questions) == 1
    assert questions[0]["board"] == "Tamil Nadu State Board"
    assert questions[0]["question_category"] == "previous_year"
    assert "CBSE ONLY" not in questions[0]["question_text"]

    # PYQ vs Sample Paper separation
    pyq_tn = client.get("/api/practice/previous-year?board=Tamil+Nadu+State+Board&standard=12th&medium=English&subject=Physics&question_category=previous_year")
    assert pyq_tn.status_code == 200
    assert len(pyq_tn.json()["questions"]) == 1

    pyq_cbse = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Physics&question_category=previous_year")
    assert pyq_cbse.status_code == 200
    assert len(pyq_cbse.json()["questions"]) == 0  # SQP must NOT appear as PYQ!

    sqp_cbse = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Physics&question_category=sample_paper")
    assert sqp_cbse.status_code == 200
    assert len(sqp_cbse.json()["questions"]) == 1


def test_resource_status_endpoint():
    res = client.get("/api/resources/status?board=Tamil+Nadu+State+Board&standard=12th&medium=English&subject=Physics")
    assert res.status_code == 200
    data = res.json()
    assert data["pyq_paper_count"] == 1
    assert data["question_counts"]["previous_year"] == 1
    assert data["question_counts"]["sample_paper"] == 0
    assert "tnegadge.s3.ap-south-1.amazonaws.com" in data["official_sources"]


def test_student_results_ownership_enforcement():
    e1 = f"owner1_{uuid.uuid4().hex[:6]}@test.edu"
    e2 = f"owner2_{uuid.uuid4().hex[:6]}@test.edu"
    r1 = client.post("/api/auth/student/register", json={"name": "Stu One", "email": e1, "password": "Password123", "board": "CBSE", "standard": "12th", "medium": "English"})
    r2 = client.post("/api/auth/student/register", json={"name": "Stu Two", "email": e2, "password": "Password123", "board": "CBSE", "standard": "12th", "medium": "English"})
    id1 = r1.json()["student"]["id"]
    tok2 = r2.json()["access_token"]
    # Authenticated wrong student -> 403
    denied = client.get(f"/api/students/{id1}/results", headers={"Authorization": f"Bearer {tok2}"})
    assert denied.status_code == 403
    # Unauthenticated caller attempting to read/start on behalf of password-protected student -> 401
    assert client.get(f"/api/students/{id1}/results").status_code == 401
    assert client.get(f"/api/mock-tests/history?student_id={id1}").status_code == 401
    spoof_start = client.post(
        "/api/mock-tests/start",
        json={
            "student_id": id1,
            "board": "Tamil Nadu State Board",
            "standard": "12th",
            "medium": "English",
            "subject": "Physics",
            "test_mode": "full_syllabus",
            "num_questions": 1,
            "duration_minutes": 10,
        },
    )
    assert spoof_start.status_code == 401


def test_admin_upload_rejects_bad_pdf_magic_bytes():
    login = client.post("/api/auth/admin/login", json={"username": "admin", "password": os.environ.get("ADMIN_DEFAULT_PASSWORD", "Admin@123")})
    assert login.status_code == 200
    tok = login.json()["access_token"]
    res = client.post(
        "/api/admin/upload-pdf",
        headers={"Authorization": f"Bearer {tok}"},
        data={
            "board": "CBSE",
            "standard": "12th",
            "medium": "English",
            "subject": "Physics",
            "chapter_number": "1",
            "chapter_name": "Fake PDF Test",
        },
        files={"file": ("not_a_pdf.pdf", b"<html>fake html payload</html>", "application/pdf")},
    )
    assert res.status_code == 400
    assert "header" in res.json()["detail"].lower()


def test_practice_official_paper_links_medium_isolation():
    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="CBSE",
            standard="12th",
            medium="Hindi",
            subject="Physics",
            title="CBSE 12th Physics Hindi SQP",
            source_domain="cbseacademic.nic.in",
            source_url="https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/Physics-SQP_hi.pdf",
            material_category="sample_paper",
            resource_type="pdf",
            validation_status="discovered",
        ))
        db.commit()
    res_en = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Physics&question_category=sample_paper")
    assert res_en.status_code == 200
    urls_en = [x["source_url"] for x in res_en.json()["official_paper_links"]]
    assert not any("Physics-SQP_hi.pdf" in u for u in urls_en)
    res_hi = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=Hindi&subject=Physics&question_category=sample_paper")
    assert res_hi.status_code == 400
    assert "english" in res_hi.json()["detail"].lower() and "tamil" in res_hi.json()["detail"].lower()


def test_decimal_units_not_prose_and_part_iii_marks_and_hindi_headers():
    from app.services.pdf_parser import _extract_inline_options, _is_prose_heading, _match_question_start

    # Decimal physics measurements & bare table pKb values must NOT terminate a section or start fake Qs
    assert _is_prose_heading("0.1 H") is False
    assert _is_prose_heading("3.9 MeV") is False
    assert _is_prose_heading("0.1 J") is False
    assert _is_prose_heading("1.2 Electric Field") is True
    assert _match_question_start("0.1 H") is None
    assert _match_question_start("3.9 MeV") is None
    assert _match_question_start("11.13") is None
    assert _match_question_start("9.81") is None
    assert _match_question_start("Example 1.1 Calculate force") == ("Ex 1.1", "Calculate force")
    assert _match_question_start("Example 1.1") == ("Ex 1.1", "")
    assert _match_question_start("Example 1.3 FIGURE 1.4") is None
    assert _match_question_start("Example 1.4 Reprint 2026-27") is None
    assert _match_question_start("Example 1.1 each other normally") is None

    # TN DGE Part III instruction line must NOT override Part III (3_mark) to 2_mark
    assert _marks_from_section_header("PART - III") == ("3_mark", 3)
    assert _marks_from_section_header("Answer any six questions. Question No. 33 is compulsory.") is None

    # CBSE Hindi section headers & Devanagari MCQ option parsing
    assert _marks_from_section_header("खंड. - 'क’") == ("MCQ", 1)
    assert _marks_from_section_header("खंड - ‘ख’") == ("2_mark", 2)
    assert _marks_from_section_header("खंड - ‘ग’") == ("3_mark", 3)
    assert _marks_from_section_header("खंड - ‘घ’") == ("5_mark", 5)
    assert _extract_inline_options("क. विकल्प एक") == {"A": "विकल्प एक"}
    assert _extract_inline_options("ख. विकल्प दो") == {"B": "विकल्प दो"}
    assert _extract_inline_options("ग. विकल्प तीन") == {"C": "विकल्प तीन"}
    assert _extract_inline_options("घ. विकल्प चार") == {"D": "विकल्प चार"}
    # Optional space before ')' in English options
    assert _extract_inline_options("A)1 B) √3 C ) √3 (D) not defined") == {"A": "1", "B": "√3", "C": "√3", "D": "not defined"}


def test_bilingual_tn_dge_footer_strip_and_legacy_p_clean():
    pages = [
        (
            1,
            "PART - I\n9.\n7\n(A) 23 MeV\n(B) 46 MeV\n(C) 5.6 MeV\n(D) 3.9 MeV\n"
            "The mass of a 7Li nucleus is 0.042 u less than the sum of its nucleons. Binding energy is :\n"
            "(a)\n23 MeV\n(b)\n46 MeV\n(c)\n5.6 MeV\n(d)\n3.9 MeV\n"
            "PART - II\n17. State Joule's law of heating. 6x2=12 7\n"
            "20. If the focal length is 150 cm, what is the power of a lens ? 3 9017 M\n",
        )
    ]
    qs = parse_questions_from_pages(pages, default_topic="Physics", is_bilingual=True)
    by_num = {q.question_number: q for q in qs}
    assert "9" in by_num
    assert by_num["9"].question_type == "MCQ"
    assert set(by_num["9"].options.keys()) == {"A", "B", "C", "D"}
    assert "6x2=12" not in by_num["17"].question_text
    assert "9017 M" not in by_num["20"].question_text
    assert _is_legacy_font_line("PõsP.") is True


def test_word_boundary_non_academic_filter():
    # Legitimate academic titles MUST NOT be falsely rejected
    for valid_title in (
        "Properties of Matter",
        "Inertia and Newton Laws",
        "Artificial Intelligence",
        "English Articles and Grammar",
        "Audit and Financial Statements",
        "Unique Factorization Techniques",
        "Government Budget and the Economy",
        "Price Elasticity of Demand",
    ):
        assert is_non_academic_resource(valid_title, "https://ncert.nic.in/textbook/pdf/ch1.pdf") is False, valid_title

    # Genuine non-academic / procurement / price-list docs MUST be rejected
    for bad_title in (
        "RTI Act Disclosure 2025",
        "Tender Notice for Printing",
        "Rare Books Price List",
        "Annual Audit Report 2024",
        "To Buy Textbooks Click Here ---",
        "Book Fair Catalogue",
        "Authorized Retailer List",
    ):
        assert is_non_academic_resource(bad_title, "https://example.gov.in/doc.pdf") is True, bad_title


def test_infer_medium_does_not_mislabel_hindi_subject():
    from app.services.external_research import _infer_medium_from_entry

    assert _infer_medium_from_entry("Hindi Course-A", "https://cbseacademic.nic.in/web_material/CurriculumMain26/Sec/Hindi_A_Sec_2025-26.pdf", "English") == "English"
    assert _infer_medium_from_entry("Science SQP", "https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Science-SQP_hi.pdf", "English") == "Hindi"
    assert _infer_medium_from_entry("Physics [Tamil Medium]", "https://d21mc000xink7q.cloudfront.net/12th_phy_tm.pdf", "English") == "Tamil"
    assert _infer_medium_from_entry("Hindi and Science Notes [Hindi]", "https://ncert.nic.in/textbook/pdf/lhsc101.pdf", "English") == "Hindi"


def test_cross_medium_freshness_and_status_isolation():
    from datetime import datetime, timezone
    from app.services.resource_importer import is_selection_fresh

    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            subject="Physics",
            title="TN 12th Physics English Fresh Row",
            source_domain="d21mc000xink7q.cloudfront.net",
            source_url="https://d21mc000xink7q.cloudfront.net/12th_phy_en_fresh_test.pdf",
            material_category="textbook",
            resource_type="pdf",
            last_checked_at=datetime.now(timezone.utc),
            validation_status="discovered",
        ))
        db.commit()

        en_fresh, _ = is_selection_fresh(db, "Tamil Nadu State Board", "12th", "English", "Physics")
        ta_fresh, _ = is_selection_fresh(db, "Tamil Nadu State Board", "12th", "Tamil", "Physics")
        assert en_fresh is True
        assert ta_fresh is False

    res_ta = client.get("/api/resources/status?board=Tamil+Nadu+State+Board&standard=12th&medium=Tamil&subject=Physics")
    assert res_ta.status_code == 200
    assert res_ta.json()["is_fresh"] is False
    assert res_ta.json()["discovered_external_count"] == 0


def test_resources_search_excludes_rejected_and_non_academic():
    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="Tamil Nadu State Board",
            standard="10th",
            medium="English",
            subject="General",
            title="General - Rare Books Price List",
            source_domain="textbookcorp.tn.gov.in",
            source_url="https://textbookcorp.tn.gov.in/assets/pdf/final 09.01.23.pdf",
            material_category="textbook",
            resource_type="pdf",
            validation_status="rejected",
        ))
        db.add(ExternalResource(
            board="Tamil Nadu State Board",
            standard="10th",
            medium="English",
            subject="General",
            title="Tender Notice for Books",
            source_domain="textbookcorp.tn.gov.in",
            source_url="https://textbookcorp.tn.gov.in/assets/pdf/tender_notice_2025.pdf",
            material_category="textbook",
            resource_type="pdf",
            validation_status="discovered",
        ))
        db.commit()

    res = client.get("/api/resources/search?board=Tamil+Nadu+State+Board&standard=10th")
    assert res.status_code == 200
    urls = [x["source_url"] for x in res.json()]
    assert not any("final 09.01.23.pdf" in u for u in urls)
    assert not any("tender_notice_2025.pdf" in u for u in urls)


def test_practice_previous_year_category_validation_and_link_filtering():
    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="CBSE",
            standard="12th",
            medium="English",
            subject="Chemistry",
            title="CBSE 12th Chemistry Official PYQ 2024",
            source_domain="www.cbse.gov.in",
            source_url="https://www.cbse.gov.in/cbsenew/question-paper/2024/XII/chem_2024.pdf",
            material_category="previous_year",
            resource_type="pdf",
            validation_status="discovered",
        ))
        db.add(ExternalResource(
            board="CBSE",
            standard="12th",
            medium="English",
            subject="Chemistry",
            title="CBSE 12th Chemistry Official SQP 2025-26",
            source_domain="cbseacademic.nic.in",
            source_url="https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/Chemistry-SQP.pdf",
            material_category="sample_paper",
            resource_type="pdf",
            validation_status="discovered",
        ))
        db.commit()

    # Invalid/coerced category MUST return 400 (never silently coerce 'textbook' -> 'previous_year')
    bad = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Chemistry&question_category=textbook")
    assert bad.status_code == 400

    pyq_res = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Chemistry&question_category=previous_year")
    assert pyq_res.status_code == 200
    pyq_cats = {x["material_category"] for x in pyq_res.json()["official_paper_links"]}
    assert pyq_cats == {"previous_year"}

    sqp_res = client.get("/api/practice/previous-year?board=CBSE&standard=12th&medium=English&subject=Chemistry&question_category=sample_paper")
    assert sqp_res.status_code == 200
    sqp_cats = {x["material_category"] for x in sqp_res.json()["official_paper_links"]}
    assert sqp_cats == {"sample_paper"}


def test_uploads_rejects_spoofed_png_magic_bytes():
    res = client.post(
        "/api/uploads/handwritten-answer",
        files=[("files", ("spoof.png", b"<html>not a real png</html>", "image/png"))],
    )
    assert res.status_code == 400
    assert "magic bytes" in res.json()["detail"].lower()


def test_answer_resolver_refuses_textbook_verified_from_sample_paper():
    from app.models import TextbookChunk

    with TestingSessionLocal() as db:
        sqp_pdf = PDFDocument(
            filename="FakeSQP_Resolver.pdf",
            stored_path="/tmp/fake_sqp_resolver.pdf",
            board="CBSE",
            standard="11th",
            medium="English",
            material_category="sample_paper",
            subject="Biology",
            chapter_number=1,
            chapter_name="CBSE 11th Biology SQP",
            status="Completed",
            validation_status="verified",
        )
        db.add(sqp_pdf)
        db.flush()
        ch = Chapter(
            pdf_id=sqp_pdf.id,
            board="CBSE",
            standard="11th",
            medium="English",
            subject="Biology",
            chapter_number=1,
            chapter_name="CBSE 11th Biology SQP",
        )
        db.add(ch)
        db.flush()
        db.add(TextbookChunk(
            pdf_id=sqp_pdf.id,
            chapter_id=ch.id,
            board="CBSE",
            standard="11th",
            medium="English",
            subject="Biology",
            chapter_number=1,
            chunk_index=0,
            topic="Cells",
            content="Mitochondria is known as the powerhouse of the cell and produces ATP energy for cellular processes.",
        ))
        q = Question(
            pdf_id=sqp_pdf.id,
            chapter_id=ch.id,
            board="CBSE",
            standard="11th",
            medium="English",
            subject="Biology",
            chapter_number=1,
            chapter_name="CBSE 11th Biology SQP",
            question_type="MCQ",
            question_category="sample_paper",
            marks=1,
            question_text="Which organelle is known as the powerhouse of the cell?",
            options={"A": "Ribosome", "B": "Mitochondria", "C": "Golgi body", "D": "Lysosome"},
            correct_answer="",
            verification_status="Unverified",
            answer_source="unavailable",
        )
        db.add(q)
        db.commit()
        qid = q.id

    sol = client.get(f"/api/practice/question/{qid}/solution")
    assert sol.status_code == 200
    data = sol.json()
    assert data["verification_status"] in ("Unverified", "AI-Assisted")
    assert data["verification_status"] != "Verified Official"
    if data["verification_status"] == "Unverified":
        assert data["correct_answer"] in ("", "Answer not verified yet.")
        assert data["answer_source"].lower() == "unavailable"
    else:
        assert data["correct_answer"] == "B"

    with TestingSessionLocal() as db:
        refreshed = db.query(Question).filter(Question.id == qid).first()
        assert refreshed.verification_status in ("Unverified", "AI-Assisted")
        if refreshed.verification_status == "Unverified":
            assert refreshed.correct_answer == ""
        else:
            assert refreshed.correct_answer == "B"


def test_admin_stats_excludes_quarantined_chapters_and_chunks():
    from app.models import TextbookChunk

    with TestingSessionLocal() as db:
        q_pdf = db.query(PDFDocument).filter(PDFDocument.status == "Quarantined").first()
        assert q_pdf is not None
        q_ch = db.query(Chapter).filter(Chapter.pdf_id == q_pdf.id).first()
        db.add(TextbookChunk(
            pdf_id=q_pdf.id,
            chapter_id=q_ch.id,
            board=q_pdf.board,
            standard=q_pdf.standard,
            medium=q_pdf.medium,
            subject=q_pdf.subject,
            chapter_number=1,
            chunk_index=0,
            topic="Bogus",
            content="Quarantined price list Rs 500 chunk.",
        ))
        db.commit()
        expected_chapters = (
            db.query(Chapter)
            .join(PDFDocument, Chapter.pdf_id == PDFDocument.id)
            .filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected")
            .count()
        )
        expected_chunks = (
            db.query(TextbookChunk)
            .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
            .filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected")
            .count()
        )
        all_chapters = db.query(Chapter).count()
        all_chunks = db.query(TextbookChunk).count()
        assert all_chapters > expected_chapters
        assert all_chunks > expected_chunks

    adm = client.post("/api/auth/admin/login", json={"username": "admin", "password": os.environ.get("ADMIN_DEFAULT_PASSWORD", "Admin@123")})
    tok = adm.json()["access_token"]
    stats = client.get("/api/admin/stats", headers={"Authorization": f"Bearer {tok}"})
    assert stats.status_code == 200
    data = stats.json()
    assert data["total_chapters"] == expected_chapters
    assert data["total_chunks"] == expected_chunks


def test_admin_upload_rejects_invalid_material_category():
    adm = client.post("/api/auth/admin/login", json={"username": "admin", "password": os.environ.get("ADMIN_DEFAULT_PASSWORD", "Admin@123")})
    tok = adm.json()["access_token"]
    res = client.post(
        "/api/admin/upload-pdf",
        headers={"Authorization": f"Bearer {tok}"},
        data={
            "board": "CBSE",
            "standard": "12th",
            "medium": "English",
            "subject": "Physics",
            "material_category": "bogus_category",
            "chapter_number": "1",
            "chapter_name": "Bad Cat Test",
        },
        files={"file": ("valid.pdf", b"%PDF-1.4\n%test", "application/pdf")},
    )
    assert res.status_code == 400
    assert "material_category" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_adapters_medium_filtering_live_codes_and_ms_pairing():
    from types import SimpleNamespace
    from app.services.external_research import (
        CBSEAcademicAdapter,
        CBSEMainPYQAdapter,
        NCERTAdapter,
        TNPYQAdapter,
        TNTextbooksAdapter,
    )

    def _resp(url: str, text: str = "", json_data=None, status_code: int = 200):
        return SimpleNamespace(
            status_code=status_code,
            text=text,
            json=lambda: json_data,
        ), url

    # 1. NCERTAdapter: uses live codes (including exemplar 'ep'), strips JS comments, rejects Tamil
    ncert_html = """
    <script>
      // leph99.pdf commented out!
      var books = ["leph101.pdf", "leep101.pdf", "lhph101.pdf"];
    </script>
    """
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_resp(NCERTAdapter.TEXTBOOK_URL, text=ncert_html))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        adapter = NCERTAdapter()
        en_items, _ = await adapter.discover(None, "12th", "English", "Physics", "all", "2025-26")
        en_urls = [x["source_url"] for x in en_items]
        assert any("leph101.pdf" in u for u in en_urls)
        assert any("leep101.pdf" in u for u in en_urls)
        assert not any("leph99.pdf" in u for u in en_urls)
        assert not any("lhph101.pdf" in u for u in en_urls)

        ta_items, _ = await adapter.discover(None, "12th", "Tamil", "Physics", "all", "2025-26")
        assert ta_items == []

    # 2. TNTextbooksAdapter: filters Hindi medium accurately and does NOT relabel Hindi as English
    tn_json = {
        "result": [
            {"class_id": "12", "subject": "Physics", "medium_name": "English", "book_path": "https://d21mc000xink7q.cloudfront.net/12_phy_en.pdf"},
            {"class_id": "12", "subject": "Physics", "medium_name": "Tamil", "book_path": "https://d21mc000xink7q.cloudfront.net/12_phy_tm.pdf"},
            {"class_id": "12", "subject": "Physics", "medium_name": "Hindi", "book_path": "https://d21mc000xink7q.cloudfront.net/12_phy_hi.pdf"},
        ]
    }
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_resp(TNTextbooksAdapter.API_URL, json_data=tn_json))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        tn_items, _ = await TNTextbooksAdapter().discover(None, "12th", "Hindi", "Physics", "textbook", "2025-26")
        assert len(tn_items) == 1
        assert tn_items[0]["medium"] == "Hindi"
        assert tn_items[0]["source_url"].endswith("12_phy_hi.pdf")

    # 3. TNPYQAdapter: must NOT falsely stamp Tamil or Hindi when booklet has no explicit marker
    tn_pyq_html = '<a href="https://tnegadge.s3.ap-south-1.amazonaws.com/notification/questbank/HSE2_2026_Q.pdf">HSE II 2026 Question Booklet</a>'
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_resp(TNPYQAdapter.PAGE_URL, text=tn_pyq_html))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        ta_pyqs, _ = await TNPYQAdapter().discover(None, "12th", "Tamil", "Physics", "previous_year", "2025-26")
        hi_pyqs, _ = await TNPYQAdapter().discover(None, "12th", "Hindi", "Physics", "previous_year", "2025-26")
        en_pyqs, _ = await TNPYQAdapter().discover(None, "12th", "English", "Physics", "previous_year", "2025-26")
        assert ta_pyqs == []
        assert hi_pyqs == []
        assert len(en_pyqs) == 1 and en_pyqs[0]["medium"] == "English"

    # 4. CBSEAcademicAdapter: filters medium even when subject == "ALL"
    cbse_sqp_html = """
    <a href="web_material/SQP/ClassXII_2025_26/Physics-SQP.pdf">Physics SQP</a>
    <a href="web_material/SQP/ClassXII_2025_26/Physics-SQP_hi.pdf">Physics Hindi Medium</a>
    """
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_resp("https://cbseacademic.nic.in/SQP_CLASSXII_2025-26.html", text=cbse_sqp_html))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        en_sqp, _ = await CBSEAcademicAdapter().discover(None, "12th", "English", "ALL", "sample_paper", "2025-26")
        hi_sqp, _ = await CBSEAcademicAdapter().discover(None, "12th", "Hindi", "ALL", "sample_paper", "2025-26")
        assert all("_hi.pdf" not in x["source_url"] for x in en_sqp)
        assert len(hi_sqp) >= 1 and all("_hi.pdf" in x["source_url"] for x in hi_sqp)

    # 5. CBSEMainPYQAdapter: pairs MS_URL marking schemes by year + subject
    qp_html = '<a href="question-paper/2025/XII/Physics_2025.pdf">Class XII Physics 2025</a>'
    ms_html = '<a href="marking-scheme/2025/XII/Physics_MS_2025.pdf">Class XII Physics 2025 MS</a>'

    async def _fake_cbse_get(_client, url, **_kw):
        if "marking-scheme" in url:
            return _resp(url, text=ms_html)
        return _resp(url, text=qp_html)

    with (
        patch("app.services.external_research._safe_get_with_redirects", side_effect=_fake_cbse_get),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        pyqs, _ = await CBSEMainPYQAdapter().discover(None, "12th", "English", "Physics", "previous_year", "2025-26")
        assert len(pyqs) == 1
        assert pyqs[0]["marking_scheme_url"] == "https://www.cbse.gov.in/cbsenew/marking-scheme/2025/XII/Physics_MS_2025.pdf"


def test_multi_chapter_distribution_across_toc_chapters():
    import fitz
    from app.models import TextbookChunk
    from app.services.resource_importer import process_pdf_into_db

    with tempfile.TemporaryDirectory() as td:
        pdf_path = Path(td) / "multi_ch_textbook.pdf"
        doc = fitz.open()
        pages_text = [
            "Unit 1 Electrostatics\nElectric charge is a conserved fundamental property of matter studied in electrostatics.\nShort Answer\n1. Define electric charge?\nAnswer: Property of matter experiencing electric force.",
            "Unit 1 Electrostatics Continued\nCoulomb's law gives the electrostatic force between two stationary point charges separated by distance r.\nShort Answer\n2. State Coulomb's law?\nAnswer: Force is proportional to product of charges and inversely proportional to r squared.",
            "Unit 2 Current Electricity\nElectric current is the rate of flow of electric charge through a conductor cross-section.\nShort Answer\n3. Define electric current?\nAnswer: I = Q / t measured in ampere.",
            "Unit 2 Current Electricity Continued\nOhm's law states that potential difference across a metallic conductor is directly proportional to current at constant temperature.\nShort Answer\n4. State Ohm's law?\nAnswer: V = IR.",
        ]
        for txt in pages_text:
            page = doc.new_page()
            page.insert_text((72, 72), txt)
        doc.set_toc([
            [1, "Unit 1 Electrostatics", 1],
            [1, "Unit 2 Current Electricity", 3],
        ])
        doc.save(str(pdf_path))
        doc.close()

        with TestingSessionLocal() as db:
            pdf_doc = PDFDocument(
                filename="multi_ch_textbook.pdf",
                stored_path=str(pdf_path),
                board="CBSE",
                standard="12th",
                medium="English",
                material_category="textbook",
                subject="Physics",
                chapter_number=1,
                chapter_name="Multi Chapter Test",
                status="Pending",
            )
            db.add(pdf_doc)
            db.commit()
            db.refresh(pdf_doc)

            q_cnt, ch_cnt, chk_cnt = process_pdf_into_db(pdf_doc, pdf_path, db, extract_toc=True)
            assert ch_cnt == 2
            assert chk_cnt >= 2
            assert q_cnt >= 2

            chunk_ch_nums = {r[0] for r in db.query(TextbookChunk.chapter_number).filter(TextbookChunk.pdf_id == pdf_doc.id).all()}
            q_ch_nums = {r[0] for r in db.query(Question.chapter_number).filter(Question.pdf_id == pdf_doc.id).all()}
            assert chunk_ch_nums == {1, 2}, f"Chunks should span chapters 1 and 2, got {chunk_ch_nums}"
            assert q_ch_nums == {1, 2}, f"Questions should span chapters 1 and 2, got {q_ch_nums}"


def test_resources_search_filters_before_limit():
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="CBSE",
            standard="12th",
            medium="English",
            subject="Home Science",
            title="CBSE 12th HomeScience Old Row",
            source_domain="cbseacademic.nic.in",
            source_url="https://cbseacademic.nic.in/web_material/SQP/ClassXII_2024_25/HomeScience-Old-Test.pdf",
            material_category="sample_paper",
            resource_type="pdf",
            last_checked_at=now - timedelta(days=30),
            validation_status="discovered",
        ))
        for i in range(25):
            db.add(ExternalResource(
                board="CBSE",
                standard="12th",
                medium="English",
                subject="General",
                title=f"Newer Filler Resource {i}",
                source_domain="cbseacademic.nic.in",
                source_url=f"https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/Filler_{i}.pdf",
                material_category="sample_paper",
                resource_type="pdf",
                last_checked_at=now,
                validation_status="discovered",
            ))
        db.commit()

    res = client.get("/api/resources/search?q=HomeScience-Old-Test&limit=5")
    assert res.status_code == 200
    assert any("HomeScience-Old-Test.pdf" in x["source_url"] for x in res.json())


def test_resources_rate_limiter_and_no_event_loop_job_failure():
    from app.routers import resources as resources_router
    from app.services.resource_importer import enqueue_resource_fetch_job

    # Reset limiter state for deterministic check
    resources_router._IP_REQUEST_LOG.clear()
    resources_router._KEY_LAST_HIT.clear()

    payload = {
        "board": "CBSE",
        "standard": "12th",
        "medium": "English",
        "subject": "Physics",
        "category": "sample_paper",
    }
    with patch("app.routers.resources.discover_official_resources", new=AsyncMock(return_value={"resources": [], "warnings": []})):
        r1 = client.post("/api/resources/discover", json=payload)
        r2 = client.post("/api/resources/discover", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 429

    # Calling enqueue_resource_fetch_job outside an active event loop must mark job Failed (not Pending)
    with TestingSessionLocal() as db:
        job, is_new = enqueue_resource_fetch_job(
            db=db,
            board="CBSE",
            standard="12th",
            medium="Tamil",
            subject="Physics",
        )
        assert is_new is True
        assert job.status == "Failed"
        assert "event loop" in (job.error_message or "").lower()


def test_legacy_backfill_fixes_hindi_medium_and_rejects_fragments():
    from app.database import _run_legacy_backfill

    with test_engine.begin() as conn:
        conn.execute(
            app_db.text(
                "INSERT INTO external_resources (board, standard, medium, academic_year, subject, title, source_domain, source_url, source_classification, material_category, resource_type, validation_status) "
                "VALUES ('CBSE', '12th', 'English', '2025-26', 'Chemistry', 'Chemistry Hindi Medium', 'cbseacademic.nic.in', "
                "'https://cbseacademic.nic.in/web_material/SQP/ClassXII_2025_26/BackfillTestChem-SQP_hi.pdf', 'official', 'sample_paper', 'pdf', 'discovered')"
            )
        )
        conn.execute(
            app_db.text(
                "INSERT INTO external_resources (board, standard, medium, academic_year, subject, title, source_domain, source_url, source_classification, material_category, resource_type, validation_status) "
                "VALUES ('CBSE', '10th', 'English', '2025-26', 'General', 'Hindi Course-A', 'cbseacademic.nic.in', "
                "'https://cbseacademic.nic.in/web_material/CurriculumMain26/Sec/BackfillHindi_A_Sec_2025-26.pdf', 'official', 'syllabus', 'pdf', 'discovered')"
            )
        )
        conn.execute(
            app_db.text(
                "INSERT INTO external_resources (board, standard, medium, academic_year, subject, title, source_domain, source_url, source_classification, material_category, resource_type, validation_status) "
                "VALUES ('CBSE', '10th', 'English', '2025-26', 'Mathematics', 'Senior Secondary Curriculum (XI-XII)', 'cbseacademic.nic.in', "
                "'https://cbseacademic.nic.in/curriculum_2026.html#collapse_bf_test', 'official', 'syllabus', 'pdf', 'discovered')"
            )
        )
        _run_legacy_backfill(conn)

        med_hi = conn.execute(app_db.text("SELECT medium FROM external_resources WHERE source_url LIKE '%BackfillTestChem-SQP_hi.pdf'")).fetchone()[0]
        med_subj = conn.execute(app_db.text("SELECT medium FROM external_resources WHERE source_url LIKE '%BackfillHindi_A_Sec_2025-26.pdf'")).fetchone()[0]
        vs_frag = conn.execute(app_db.text("SELECT validation_status FROM external_resources WHERE source_url LIKE '%#collapse_bf_test'")).fetchone()[0]
        assert med_hi == "Hindi"
        assert med_subj == "English"
        assert vs_frag == "rejected"


# =====================================================================
# PHASE 3 & 4 REGRESSION TESTS (PREPFLOW-INSPIRED UPGRADE)
# =====================================================================

def test_normalize_subject_and_strict_exclusions():
    from app.schemas import normalize_subject
    from app.services.external_research import _infer_subject

    assert normalize_subject("chemistry") == "Chemistry"
    assert normalize_subject("maths") == "Mathematics"
    assert normalize_subject("math") == "Mathematics"
    assert normalize_subject("bio-chemistry") == "Bio-Chemistry"
    assert normalize_subject("biochemistry") == "Bio-Chemistry"
    assert normalize_subject("home science") == "Home Science"
    assert normalize_subject("data science") == "Data Science"
    assert normalize_subject("library information science") == "Library Information Science"
    assert normalize_subject("political science") == "Political Science"
    assert normalize_subject("computer science") == "Computer Science"
    assert normalize_subject("social science") == "Social Science"
    assert normalize_subject("physical education") == "Physical Education"
    assert normalize_subject("all") == "ALL"
    assert normalize_subject("quantum optics") == "Quantum Optics"

    # Strict exclusions preventing substring bugs
    assert _subject_matches("12th_Bio-Chemistry_EM_Text.pdf", "Chemistry") is False
    assert _subject_matches("11th_Biochemistry_EM.pdf", "Chemistry") is False
    assert _subject_matches("Physics_Marking_Scheme_2025.pdf", "Chemistry") is False
    assert _subject_matches("Marking Scheme 2026", "Chemistry") is False
    assert _subject_matches("12th_Chemistry_Vol-1_EM_Text.pdf", "Chemistry") is True

    assert _subject_matches("Physics_2025.pdf", "Computer Science") is False
    assert _subject_matches("Physics Paper Type A", "Physics") is True
    assert _subject_matches("Physical Education 2025", "Physics") is False
    assert _subject_matches("Economics_2025.pdf", "Computer Science") is False
    assert _subject_matches("Computer_Science_2025.pdf", "Computer Science") is True
    assert _subject_matches("CS_2025.pdf", "Computer Science") is True

    assert _subject_matches("Second Year HSE Booklet", "Economics") is False
    assert _subject_matches("Secondary Curriculum", "Economics") is False
    assert _subject_matches("Economics_XII.pdf", "Economics") is True

    assert _subject_matches("368_Data_Science.pdf", "Science") is False
    assert _subject_matches("69_Home_Science.pdf", "Science") is False
    assert _subject_matches("360_Library_Information_Science.pdf", "Science") is False
    assert _subject_matches("LibraryInformationScience.pdf", "Science") is False
    assert _subject_matches("Political_Science.zip", "Science") is False
    assert _subject_matches("Computer_Science.pdf", "Science") is False
    assert _subject_matches("Social_Science.pdf", "Science") is False
    assert _infer_subject("368_Data_Science.pdf", "General") == "Data Science"
    assert _infer_subject("69_Home_Science.pdf", "General") == "Home Science"
    assert _infer_subject("360_Library_Information_Science.pdf", "General") == "Library Information Science"
    assert _infer_subject("12th_Bio-Chemistry_EM_Text.pdf", "General") == "Bio-Chemistry"
    assert _infer_subject("Political_Science.zip", "General") == "Political Science"


@pytest.mark.asyncio
async def test_tnegadge_hyphen_domain_and_allsubject_tn_pyq_recovery():
    from types import SimpleNamespace
    from app.services.external_research import ALLOWED_OFFICIAL_DOMAINS, TNPYQAdapter

    assert "tnegadge.s3-ap-south-1.amazonaws.com" in ALLOWED_OFFICIAL_DOMAINS

    html = """
    <a href="https://tnegadge.s3.amazonaws.com/notification/questbank/2200420242.pdf">2024 - MARCH - HR.SEC. SECOND YEAR ALL SUBJECT QUESTION PAPER</a>
    <a href="https://tnegadge.s3.amazonaws.com/notification/questbank/1200420241.pdf">2024-MAR : HR.SEC.FIRST YEAR ALLSUBJECT QUESTION PAPER</a>
    <a href="https://tnegadge.s3-ap-south-1.amazonaws.com/notification/questbank/2025_MAR_11_QUESTION_PAPER.pdf">HSE I 2025 ALL SUBJECT</a>
    """
    resp = SimpleNamespace(status_code=200, text=html)
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=(resp, TNPYQAdapter.PAGE_URL))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        items_12, _ = await TNPYQAdapter().discover(None, "12th", "English", "Chemistry", "previous_year", "2026-27")
        items_11, _ = await TNPYQAdapter().discover(None, "11th", "English", "Physics", "previous_year", "2026-27")
    # 1200420241.pdf is HSE I (11th), NOT 12th! 2200420242.pdf is HSE II (12th)!
    assert any("2200420242.pdf" in x["source_url"] and x["is_combined_booklet"] for x in items_12)
    assert not any("1200420241.pdf" in x["source_url"] for x in items_12)
    assert any("1200420241.pdf" in x["source_url"] and x["is_combined_booklet"] for x in items_11)
    assert any("2025_MAR_11_QUESTION_PAPER.pdf" in x["source_url"] and x["is_combined_booklet"] for x in items_11)


@pytest.mark.asyncio
async def test_dns_retry_inside_loop_and_ssrf_never_retried():
    from types import SimpleNamespace
    from app.services.external_research import TransientDNSError, _safe_get_with_redirects

    # 1. Transient DNS failure succeeds on retry 2
    calls = {"dns": 0}

    async def _flaky_dns(url, require_allowlist=True):
        calls["dns"] += 1
        if calls["dns"] == 1:
            raise TransientDNSError("temporary getaddrinfo failed")
        return url

    class _FakeClient:
        async def get(self, url, headers=None):
            return SimpleNamespace(status_code=200, headers={}, text="ok")

    with (
        patch("app.services.external_research.validate_safe_external_url_async", side_effect=_flaky_dns),
        patch("app.services.external_research.asyncio.sleep", new=AsyncMock()),
    ):
        resp, _ = await _safe_get_with_redirects(_FakeClient(), "https://ncert.nic.in/textbook.php", retries=3)
    assert resp.status_code == 200
    assert calls["dns"] == 2

    # 2. SSRF/blocked IP error is NOT retried
    ssrf_calls = {"n": 0}

    async def _blocked_ip(url, require_allowlist=True):
        ssrf_calls["n"] += 1
        raise ValueError("SSRF guard blocked non-public IP 127.0.0.1")

    with patch("app.services.external_research.validate_safe_external_url_async", side_effect=_blocked_ip):
        with pytest.raises(ValueError, match="SSRF guard"):
            await _safe_get_with_redirects(_FakeClient(), "https://ncert.nic.in/textbook.php", retries=3)
    assert ssrf_calls["n"] == 1


@pytest.mark.asyncio
async def test_cbse_pyq_comptt_tier_ms_pairing_and_curriculum_2027_and_ncert_js_ranges():
    from types import SimpleNamespace
    from app.services.external_research import CBSEAcademicAdapter, CBSEMainPYQAdapter, NCERTAdapter

    def _r(url, text):
        return SimpleNamespace(status_code=200, text=text), url

    # 1. CBSEMainPYQAdapter: COMPTT never pairs with Main MS; Basic never pairs with Standard MS
    qp_html = """
    <a href="question-paper/2025/X/Maths_Basic_2025.pdf">Class X Mathematics Basic 2025</a>
    <a href="question-paper/2025/X/Maths_Standard_2025.pdf">Class X Mathematics Standard 2025</a>
    <a href="question-paper/2025/X/Maths_COMPTT_2025.pdf">Class X Mathematics COMPTT 2025</a>
    """
    ms_html = """
    <a href="marking-scheme/2025/X/Maths_Standard_MS_2025.pdf">Class X Mathematics Standard MS 2025</a>
    """

    async def _mock_cbse(_c, url, **_kw):
        return _r(url, ms_html if "marking-scheme" in url else qp_html)

    with (
        patch("app.services.external_research._safe_get_with_redirects", side_effect=_mock_cbse),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        items, _ = await CBSEMainPYQAdapter().discover(None, "10th", "English", "Mathematics", "previous_year", "2026-27")
    by_leaf = {Path(x["source_url"]).name: x["marking_scheme_url"] for x in items}
    assert by_leaf["Maths_Standard_2025.pdf"].endswith("Maths_Standard_MS_2025.pdf")
    assert by_leaf["Maths_Basic_2025.pdf"] is None
    assert by_leaf["Maths_COMPTT_2025.pdf"] is None

    # 2. CBSEAcademicAdapter: curriculum_2027 (/SecPart1/ vs /SecPart2/) & Class IX excluded from 10th
    curr_html = """
    <a href="web_material/CurriculumMain27/SecPart1/Maths_SecIX_2026-27.pdf">Class IX Maths</a>
    <a href="web_material/CurriculumMain27/SecPart1/Maths_SecX_2026-27.pdf">Class X Maths</a>
    <a href="web_material/CurriculumMain27/SecPart2/Maths_SrSec_2026-27.pdf">Class XI-XII Maths</a>
    """
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_r("https://cbseacademic.nic.in/curriculum_2027.html", curr_html))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        c10, _ = await CBSEAcademicAdapter().discover(None, "10th", "English", "Mathematics", "syllabus", "2026-27")
        c12, _ = await CBSEAcademicAdapter().discover(None, "12th", "English", "Mathematics", "syllabus", "2026-27")
    u10 = [x["source_url"] for x in c10]
    u12 = [x["source_url"] for x in c12]
    assert any("Maths_SecX_2026-27.pdf" in u for u in u10)
    assert not any("SecIX" in u for u in u10)
    assert not any("SecPart2" in u for u in u10)
    assert any("SecPart2" in u for u in u12)
    assert not any("SecPart1" in u for u in u12)

    # 3. NCERTAdapter: parses JS declarations `jemh1=0-14`, `lech1=0-5`, `lech2=0-5`, `leep5` (Chem), `leep2` (Maths), `lhep4` (Hindi Chem)!
    js_html = "<script>var jemh1=0-14; var lech1=0-5; var lech2=0-5; var leep2=0-16; var leep4=0-19; var leep5=0-18; var lhep4=0-17;</script>"
    with (
        patch("app.services.external_research._safe_get_with_redirects", new=AsyncMock(return_value=_r(NCERTAdapter.TEXTBOOK_URL, js_html))),
        patch("app.services.external_research.validate_safe_external_url", side_effect=lambda u, require_allowlist=True: u),
    ):
        chem12, _ = await NCERTAdapter().discover(None, "12th", "English", "Chemistry", "all", "2026-27")
        math12, _ = await NCERTAdapter().discover(None, "12th", "English", "Mathematics", "all", "2026-27")
        chem12_hi, _ = await NCERTAdapter().discover(None, "12th", "Hindi", "Chemistry", "all", "2026-27")
    cu = [x["source_url"] for x in chem12]
    mu = [x["source_url"] for x in math12]
    chu = [x["source_url"] for x in chem12_hi]
    assert any("lech101.pdf" in u for u in cu)
    assert any("lech201.pdf" in u for u in cu)
    assert any("leep501.pdf" in u for u in cu)
    assert not any("leep201.pdf" in u for u in cu)
    assert not any("leep401.pdf" in u for u in cu)
    assert any("leep201.pdf" in u for u in mu)
    assert any("lhep401.pdf" in u for u in chu)


@pytest.mark.asyncio
async def test_source_unavailable_vs_no_results_and_cached_fallback():
    from app.models import AgentRunEvent
    from app.services.resource_importer import run_resource_fetch_job

    with TestingSessionLocal() as db:
        j_dns = ImportJob(board="Tamil Nadu State Board", standard="12th", medium="English", subject="History", category="all", status="Pending", result_summary={})
        j_empty = ImportJob(board="Tamil Nadu State Board", standard="12th", medium="English", subject="Geography", category="all", status="Pending", result_summary={})
        db.add_all([j_dns, j_empty])
        db.commit()
        jid_dns, jid_empty = j_dns.id, j_empty.id

    dns_disc = {
        "resources": [],
        "warnings": ["TN SCERT API unreachable: [Errno 11001] getaddrinfo failed"],
        "queried_sources": ["emis3.tnschools.gov.in"],
        "adapter_health": [{"adapter": "tn_scert_textbooks", "domain": "emis3.tnschools.gov.in", "status": "dns_error", "error_kind": "dns_error", "count": 0, "latency_ms": 10, "message": "getaddrinfo failed"}],
    }
    ok_empty_disc = {
        "resources": [],
        "warnings": [],
        "queried_sources": ["emis3.tnschools.gov.in"],
        "adapter_health": [{"adapter": "tn_scert_textbooks", "domain": "emis3.tnschools.gov.in", "status": "empty", "error_kind": "empty", "count": 0, "latency_ms": 50, "message": "0 matches"}],
    }

    with patch("app.services.resource_importer.discover_official_resources", new=AsyncMock(return_value=dns_disc)):
        await run_resource_fetch_job(jid_dns, "Tamil Nadu State Board", "12th", "English", "History")
    with patch("app.services.resource_importer.discover_official_resources", new=AsyncMock(return_value=ok_empty_disc)):
        await run_resource_fetch_job(jid_empty, "Tamil Nadu State Board", "12th", "English", "Geography")

    with TestingSessionLocal() as db:
        rd = db.query(ImportJob).filter(ImportJob.id == jid_dns).first()
        re_ = db.query(ImportJob).filter(ImportJob.id == jid_empty).first()
        assert rd.status == "SourceUnavailable"
        assert "emis3.tnschools.gov.in" in (rd.result_summary or {}).get("failed_domains", [])
        assert "completed" not in rd.current_step.lower()
        assert re_.status == "NoResults"
        assert db.query(AgentRunEvent).filter(AgentRunEvent.job_id == jid_dns).count() >= 3

    # Verify /trace endpoint returns real events
    tr = client.get(f"/api/resources/jobs/{jid_dns}/trace")
    assert tr.status_code == 200
    assert tr.json()["event_count"] >= 3


@pytest.mark.asyncio
async def test_multi_agent_context_tool_registry_supervisor_and_verifier():
    import asyncio
    from pydantic import Field
    from app.ai.context import ExecutionContext
    from app.ai.supervisor import AGENT_ROLES, Supervisor
    from app.ai.tool_registry import StrictToolArgs, ToolRegistry, ToolSpec
    from app.ai.verifier import deterministic_shuffle_options, verify_generated_mcqs
    from app.models import AgentRunEvent

    assert len(AGENT_ROLES) == 9

    # 1. ToolRegistry forbids LLM/caller scope injection
    class SafeArgs(StrictToolArgs):
        query: str = Field(..., min_length=1)

    class BadArgs(StrictToolArgs):
        student_id: int

    reg = ToolRegistry()
    with pytest.raises(ValueError, match="server-scoped"):
        reg.register(ToolSpec(name="bad", description="bad", args_model=BadArgs, read_only=True, timeout_s=5.0, handler=lambda a, c: {}))

    reg.register(ToolSpec(name="lookup", description="ok", args_model=SafeArgs, read_only=True, timeout_s=5.0, handler=lambda a, c: {"q": a.query, "board": c.board}))
    reg.register(ToolSpec(name="mutator", description="w", args_model=SafeArgs, read_only=False, timeout_s=5.0, handler=lambda a, c: {}))

    ctx = ExecutionContext(student_id=42, role="student", board="CBSE", standard="12th", medium="English")
    inj = await reg.execute("lookup", {"query": "ohm", "student_id": 999}, ctx)
    assert inj["success"] is False and inj["error"]["code"] == "scope_injection_blocked"
    ro = await reg.execute("mutator", {"query": "ohm"}, ctx, require_read_only=True)
    assert ro["success"] is False and ro["error"]["code"] == "forbidden_write"
    ok = await reg.execute("lookup", {"query": "ohm"}, ctx, require_read_only=True)
    assert ok["success"] is True and ok["data"]["board"] == "CBSE"

    # 2. Supervisor synchronous delegation-slot reservation bounds concurrent tasks
    sup = Supervisor(max_rounds=4, max_delegations=2, max_runs_per_agent=2, session_factory=TestingSessionLocal)

    async def _slow_task(_ctx, _db):
        await asyncio.sleep(0.05)
        return {"status": "ok", "message": "done"}

    outs = await asyncio.gather(
        sup.delegate("research_agent", ctx, _slow_task),
        sup.delegate("syllabus_analysis_agent", ctx, _slow_task),
        sup.delegate("paper_extraction_agent", ctx, _slow_task),
    )
    assert sum(1 for o in outs if not o.get("skipped")) == 2
    assert sum(1 for o in outs if o.get("skipped")) == 1
    assert sup.finalize(ctx) == 3

    # 3. Verifier deterministic shuffling, hidden key, 1 schema-repair retry & fail-closed
    opts = {"A": "1 m/s", "B": "2 m/s", "C": "3 m/s", "D": "4 m/s"}
    shuf1, k1 = deterministic_shuffle_options("Speed?", opts, "B", seed_salt="s1")
    shuf2, k2 = deterministic_shuffle_options("Speed?", opts, "B", seed_salt="s1")
    assert shuf1 == shuf2 and k1 == k2
    assert shuf1[k1] == "2 m/s"
    assert set(shuf1.keys()) == {"A", "B", "C", "D"}

    candidates = [
        {"question_text": f"Q{i}?", "options": {"A": "1", "B": "2", "C": "3", "D": "4"}, "correct_answer": "B"}
        for i in range(3)
    ]
    # Offline fail-closed (no caller, no keys)
    with patch("app.ai.verifier.has_llm_credentials", return_value=False):
        off_res = await verify_generated_mcqs(candidates)
    assert off_res["passed"] is False and off_res["reason"] == "verifier_unavailable_fail_closed"

    # Compute expected shuffled keys and ensure verifier prompt hides original keys
    expected_keys = [
        deterministic_shuffle_options(c["question_text"], c["options"], c["correct_answer"], seed_salt=f"t|{i}")[1]
        for i, c in enumerate(candidates)
    ]
    attempt_state = {"n": 0}

    async def _fake_verifier(_sys, user_prompt, temperature=0.0):
        assert temperature == 0.0
        assert "correct_answer" not in user_prompt
        attempt_state["n"] += 1
        if attempt_state["n"] == 1:
            return {"bad_schema": True}  # triggers 1 repair retry
        return {"answers": [{"question_index": i, "chosen_key": expected_keys[i], "confidence": 0.9} for i in range(3)]}

    ok_res = await verify_generated_mcqs(candidates, min_questions=3, seed_salt="t", llm_caller=_fake_verifier)
    assert ok_res["passed"] is True and len(ok_res["verified"]) == 3 and attempt_state["n"] == 2

    # Below MIN_QUESTIONS=3 fails closed
    low_res = await verify_generated_mcqs(candidates[:2], min_questions=3, seed_salt="t", llm_caller=_fake_verifier)
    assert low_res["passed"] is False and low_res["verified"] == []


def test_private_ai_question_pool_isolation_and_stale_job_recovery():
    from app.models import Student
    from app.services.resource_importer import recover_stale_import_jobs

    with TestingSessionLocal() as db:
        owner = db.query(Student).first()
        assert owner is not None
        pdf = db.query(PDFDocument).filter(PDFDocument.board == "Tamil Nadu State Board", PDFDocument.subject == "Physics", PDFDocument.status == "Completed").first()
        ch = db.query(Chapter).filter(Chapter.pdf_id == pdf.id).first()
        priv_q = Question(
            pdf_id=pdf.id,
            chapter_id=ch.id,
            board=pdf.board,
            standard=pdf.standard,
            medium=pdf.medium,
            subject=pdf.subject,
            chapter_number=ch.chapter_number,
            chapter_name=ch.chapter_name,
            question_type="MCQ",
            question_category="ai_generated",
            marks=1,
            question_text="PRIVATE_STUDENT_ONLY_LEAK_GUARD_Q",
            options={"A": "1", "B": "2", "C": "3", "D": "4"},
            correct_answer="A",
            generated_for_student_id=owner.id,
        )
        stale_job = ImportJob(
            board="CBSE", standard="12th", medium="English", subject="Physics",
            category="all", status="Discovering", progress_percent=10, current_step="Running...", result_summary={},
        )
        db.add_all([priv_q, stale_job])
        db.commit()
        stale_id = stale_job.id

        recovered = recover_stale_import_jobs(db)
        assert recovered >= 1
        db.refresh(stale_job)
        assert stale_job.status == "Failed"
        assert "Server restarted during job" in stale_job.current_step

    mt = client.post(
        "/api/mock-tests/start",
        json={"board": "Tamil Nadu State Board", "standard": "12th", "medium": "English", "subject": "physics", "test_mode": "full_syllabus", "num_questions": 20, "duration_minutes": 15},
    )
    assert mt.status_code == 200
    assert all("PRIVATE_STUDENT_ONLY_LEAK_GUARD_Q" not in q["question_text"] for q in mt.json()["questions"])

    # AI status & admin sources/health auth checks
    ai_st = client.get("/api/ai/status")
    assert ai_st.status_code == 200
    assert ai_st.json()["role_count"] == 9
    assert "api_key" not in str(ai_st.json()).lower()
    assert client.get("/api/admin/sources/health").status_code == 401


@pytest.mark.asyncio
async def test_cached_external_resources_fallback_and_source_unavailable_cooldown():
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from app.services.resource_importer import run_resource_fetch_job

    # 1. Seed a cached official PDF URL for TN 11th English Biology
    cached_url = "https://d21mc000xink7q.cloudfront.net/scert/textbook/syllabuspdf/11th_Biology_EM_Text_CacheTest.pdf"
    with TestingSessionLocal() as db:
        db.add(ExternalResource(
            board="Tamil Nadu State Board",
            standard="11th",
            medium="English",
            academic_year="2026-27",
            subject="Biology",
            title="TN SCERT 11th Biology Cached Fallback Test",
            source_domain="d21mc000xink7q.cloudfront.net",
            source_url=cached_url,
            source_classification="official",
            material_category="textbook",
            resource_type="pdf",
            validation_status="discovered",
        ))
        j = ImportJob(
            board="Tamil Nadu State Board", standard="11th", medium="English",
            subject="Biology", category="all", status="Pending", result_summary={},
        )
        db.add(j)
        db.commit()
        jid = j.id

    dns_fail = {
        "resources": [],
        "warnings": ["emis3 unreachable: getaddrinfo failed"],
        "queried_sources": ["emis3.tnschools.gov.in"],
        "adapter_health": [{"adapter": "tn_scert_textbooks", "domain": "emis3.tnschools.gov.in", "status": "dns_error", "error_kind": "dns_error", "count": 0, "latency_ms": 5, "message": "getaddrinfo failed"}],
    }
    captured_urls = []

    async def _fake_dl(url, dest_dir, etag=None, last_modified=None, max_bytes=None):
        captured_urls.append(url)
        raise RuntimeError("offline_unit_test_stop")

    with (
        patch("app.services.resource_importer.discover_official_resources", new=AsyncMock(return_value=dns_fail)),
        patch("app.services.resource_importer.download_resource_to_file", side_effect=_fake_dl),
    ):
        await run_resource_fetch_job(jid, "Tamil Nadu State Board", "11th", "English", "Biology")

    assert captured_urls == [cached_url]
    with TestingSessionLocal() as db:
        done_j = db.query(ImportJob).filter(ImportJob.id == jid).first()
        assert (done_j.result_summary or {}).get("used_cached_fallback") is True
        assert (done_j.result_summary or {}).get("cached_candidates_available") == 1

    # 2. SourceUnavailable returns HTTP 503 with retryable=True within 15s, NOT a 10-min lockout!
    with TestingSessionLocal() as db:
        old_unavail = ImportJob(
            board="Tamil Nadu State Board", standard="11th", medium="English",
            subject="Economics", category="all", status="SourceUnavailable",
            current_step="Official source unavailable (dns_error)",
            error_message="getaddrinfo failed",
            result_summary={"error_kind": "dns_error", "failed_domains": ["emis3.tnschools.gov.in"], "queried_sources": ["emis3.tnschools.gov.in"]},
            created_at=datetime.now(timezone.utc) - timedelta(seconds=60),
        )
        db.add(old_unavail)
        db.commit()

    # Older than 15s -> NOT locked out! Returns 202 and queues a fresh job!
    async def _noop_fetch(*args, **kwargs):
        return None

    with patch("app.services.resource_importer.run_resource_fetch_job", new=_noop_fetch):
        r_retry = client.post(
            "/api/mock-tests/start",
            json={"board": "Tamil Nadu State Board", "standard": "11th", "medium": "English", "subject": "economics", "test_mode": "full_syllabus", "num_questions": 5, "duration_minutes": 15},
        )
    assert r_retry.status_code == 202

    # Freshly SourceUnavailable (<15s) -> returns structured 503 with error='source_unavailable'
    with TestingSessionLocal() as db:
        db.query(ImportJob).filter(ImportJob.subject == "Economics").delete()
        fresh_unavail = ImportJob(
            board="Tamil Nadu State Board", standard="11th", medium="English",
            subject="Economics", category="all", status="SourceUnavailable",
            current_step="Official source unavailable (emis3.tnschools.gov.in — dns_error).",
            error_message="getaddrinfo failed",
            result_summary={"error_kind": "dns_error", "failed_domains": ["emis3.tnschools.gov.in"], "queried_sources": ["emis3.tnschools.gov.in"]},
            created_at=datetime.now(timezone.utc),
        )
        db.add(fresh_unavail)
        db.commit()

    r_503 = client.post(
        "/api/mock-tests/start",
        json={"board": "Tamil Nadu State Board", "standard": "11th", "medium": "English", "subject": "economics", "test_mode": "full_syllabus", "num_questions": 5, "duration_minutes": 15},
    )
    assert r_503.status_code == 503
    detail = r_503.json()["detail"]
    assert detail["error"] == "source_unavailable"
    assert detail["retryable"] is True
    assert "emis3.tnschools.gov.in" in detail["failed_domains"]


@pytest.mark.asyncio
async def test_review_fixes_banner_upsert_rounds_and_redirect_dns_retry():
    from types import SimpleNamespace
    from app.ai.supervisor import SupervisorBudget
    from app.services.external_research import TransientDNSError, _validate_url_with_dns_retry
    from app.services.pdf_parser import _SUBJECT_HEADER_ALIASES, _line_matches_subject_banner
    from app.services.resource_importer import upsert_discovered_resource

    # 1. TN DGE 2026 HSE I Physics cover page with !9117IstYearPhysics! barcode and line 15+ slash header
    hse1_cover = "\n".join([f"Header line {i}" for i in range(1, 16)] + [
        "PART - III",
        "C¯Ø¤¯À / PHYSICS",
        "( Tamil & English Version )",
        "!9117IstYearPhysics!",
    ])
    assert _line_matches_subject_banner(hse1_cover, _SUBJECT_HEADER_ALIASES["physics"]) is True
    assert _line_matches_subject_banner("!9117IstYearPhysics!\nSome text", _SUBJECT_HEADER_ALIASES["physics"]) is True

    # 2. upsert_discovered_resource MUST NOT overwrite Physics row into Chemistry on shared combined-booklet URL
    with TestingSessionLocal() as db:
        phy_pdf = PDFDocument(
            filename="HSE2_Shared_Test.pdf",
            stored_path="/tmp/hse2_shared_test.pdf",
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            subject="Physics",
            chapter_number=1,
            chapter_name="HSE2 Physics",
            material_category="previous_year",
            source_url="https://tnegadge.s3.ap-south-1.amazonaws.com/notification/questbank/HSE2_Shared_Test.pdf",
            status="Completed",
            validation_status="verified",
        )
        db.add(phy_pdf)
        db.flush()
        ext = ExternalResource(
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            academic_year="2026-27",
            exam_year="2026",
            subject="Physics",
            title="TN DGE 12th Combined Question Booklet (2026) - Physics Section",
            source_domain="tnegadge.s3.ap-south-1.amazonaws.com",
            source_url="https://tnegadge.s3.ap-south-1.amazonaws.com/notification/questbank/HSE2_Shared_Test.pdf",
            material_category="previous_year",
            resource_type="pdf",
            validation_status="verified",
            imported_pdf_id=phy_pdf.id,
        )
        db.add(ext)
        db.commit()

        upsert_discovered_resource(db, {
            "board": "Tamil Nadu State Board",
            "standard": "12th",
            "medium": "English",
            "academic_year": "2026-27",
            "exam_year": "2026",
            "subject": "Chemistry",
            "title": "TN DGE 12th Combined Question Booklet (2026) - Chemistry Section",
            "source_domain": "tnegadge.s3.ap-south-1.amazonaws.com",
            "source_url": "https://tnegadge.s3.ap-south-1.amazonaws.com/notification/questbank/HSE2_Shared_Test.pdf",
            "material_category": "previous_year",
            "resource_type": "pdf",
        })
        db.commit()
        db.refresh(ext)
        assert ext.subject == "Physics"
        assert "Physics Section" in ext.title
        assert ext.imported_pdf_id == phy_pdf.id

    # 3. SupervisorBudget enforces max_rounds
    budget = SupervisorBudget(max_rounds=2, max_delegations=5)
    assert budget.try_advance_round()[0] is True
    assert budget.try_advance_round()[0] is True
    assert budget.try_advance_round()[0] is False

    # 4. _validate_url_with_dns_retry retries transient DNS but fails immediately on SSRF block
    dns_calls = {"n": 0}

    async def _flaky(u, require_allowlist=True):
        dns_calls["n"] += 1
        if dns_calls["n"] == 1:
            raise TransientDNSError("transient")
        return u

    with (
        patch("app.services.external_research.validate_safe_external_url_async", side_effect=_flaky),
        patch("app.services.external_research.asyncio.sleep", new=AsyncMock()),
    ):
        assert await _validate_url_with_dns_retry("https://ncert.nic.in/textbook.php") == "https://ncert.nic.in/textbook.php"
    assert dns_calls["n"] == 2

    ssrf_calls = {"n": 0}

    async def _ssrf(u, require_allowlist=True):
        ssrf_calls["n"] += 1
        raise ValueError("SSRF guard blocked non-public IP")

    with patch("app.services.external_research.validate_safe_external_url_async", side_effect=_ssrf):
        with pytest.raises(ValueError, match="SSRF guard"):
            await _validate_url_with_dns_retry("https://ncert.nic.in/textbook.php")
    assert ssrf_calls["n"] == 1


@atexit.register
def _dispose_test_engine():
    for eng in (test_engine, _orig_app_engine):
        try:
            eng.dispose()
        except Exception:
            pass


# =====================================================================
# LEARNOVA AI REGRESSION TESTS
# =====================================================================

def test_learnova_hindi_rejected_and_groups_endpoint():
    reg = client.post(
        "/api/auth/student/register",
        json={
            "name": "Hindi Blocked",
            "email": "hindiblock@example.com",
            "password": "password123",
            "board": "CBSE",
            "standard": "12th",
            "medium": "Hindi",
        },
    )
    assert reg.status_code == 422

    grp = client.get("/api/auth/groups?board=Tamil+Nadu+State+Board&standard=12th")
    assert grp.status_code == 200
    assert len(grp.json()["groups"]) >= 4


def test_learnova_bug_d_paper_sections_excluded_from_chapters_and_textbooks():
    from app.config import settings
    with TestingSessionLocal() as db:
        tb_pdf = PDFDocument(
            filename="12th_Physics_Vol-1.pdf",
            stored_path=str(Path(settings.textbooks_root) / "tn_phy_v1.pdf"),
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            academic_year="2026-27",
            subject="Physics",
            chapter_number=1,
            chapter_name="12th Physics Vol-1",
            volume="Vol-1",
            material_category="textbook",
            status="Completed",
            validation_status="verified",
        )
        pyq_pdf = PDFDocument(
            filename="2025_MAR_12_QUESTION_PAPER.pdf",
            stored_path=str(Path(settings.textbooks_root) / "tn_2025_pyq.pdf"),
            board="Tamil Nadu State Board",
            standard="12th",
            medium="English",
            academic_year="2025-26",
            exam_year="2025",
            subject="Physics",
            chapter_number=1,
            chapter_name="TN DGE 12th Combined Question Booklet (2025) - Physics Section",
            material_category="previous_year",
            status="Completed",
            validation_status="verified",
        )
        db.add_all([tb_pdf, pyq_pdf])
        db.flush()
        db.add(Chapter(
            pdf_id=tb_pdf.id, board="Tamil Nadu State Board", standard="12th", medium="English",
            subject="Physics", chapter_number=1, chapter_name="Electrostatics", doc_kind="textbook_chapter", volume="Vol-1", pdf_page=9,
        ))
        db.add(Chapter(
            pdf_id=pyq_pdf.id, board="Tamil Nadu State Board", standard="12th", medium="English",
            subject="Physics", chapter_number=2, chapter_name="TN DGE 12th Combined Question Booklet (2025) - Physics Section", doc_kind="paper_section",
        ))
        db.commit()

    syl = client.get("/api/students/syllabus?board=Tamil+Nadu+State+Board&standard=12th&medium=English").json()
    phy = next(s for s in syl["subjects"] if s["subject"] == "Physics")
    ch_names = [c["chapter_name"] for c in phy["chapters"]]
    assert "Electrostatics" in ch_names
    assert not any("Combined Question Booklet" in n for n in ch_names)

    lib = client.get("/api/textbooks?board=Tamil+Nadu+State+Board&standard=12th&medium=English&subject=Physics").json()
    assert lib["total_books"] >= 1
    assert all(b["material_category"] in ("textbook", "syllabus") for b in lib["textbooks"])


def test_learnova_textbook_file_stream_range_and_traversal_block():
    from app.config import settings
    safe_dir = settings.textbook_dir_for("Tamil Nadu State Board", "12th")
    sample_pdf = safe_dir / "_learnova_stream_test.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    try:
        with TestingSessionLocal() as db:
            doc = PDFDocument(
                filename="_learnova_stream_test.pdf",
                stored_path=str(sample_pdf),
                board="Tamil Nadu State Board",
                standard="12th",
                medium="English",
                subject="Chemistry",
                chapter_number=1,
                chapter_name="Stream Test",
                material_category="textbook",
                status="Completed",
                validation_status="verified",
            )
            outside = PDFDocument(
                filename="outside.pdf",
                stored_path=r"C:\Windows\System32\drivers\etc\hosts",
                board="Tamil Nadu State Board",
                standard="12th",
                medium="English",
                subject="Chemistry",
                chapter_number=2,
                chapter_name="Traversal Attempt",
                material_category="textbook",
                status="Completed",
                validation_status="verified",
            )
            db.add_all([doc, outside])
            db.commit()
            ok_id, bad_id = doc.id, outside.id

        r_full = client.get(f"/api/textbooks/{ok_id}/file")
        assert r_full.status_code == 200
        assert r_full.content.startswith(b"%PDF-1.4")

        r_rng = client.get(f"/api/textbooks/{ok_id}/file", headers={"Range": "bytes=0-7"})
        assert r_rng.status_code == 206
        assert r_rng.content == b"%PDF-1.4"

        r_bad = client.get(f"/api/textbooks/{bad_id}/file")
        assert r_bad.status_code == 404
    finally:
        sample_pdf.unlink(missing_ok=True)


def test_learnova_profile_update_achievements_autosave_and_dup_submit():
    reg = client.post(
        "/api/auth/student/register",
        json={
            "name": "Learnova Tester",
            "email": "learnova_test_user@example.com",
            "password": "password123",
            "board": "Tamil Nadu State Board",
            "standard": "10th",
            "medium": "English",
        },
    )
    assert reg.status_code == 200
    tok = reg.json()["access_token"]
    stu_id = reg.json()["student"]["id"]
    hdr = {"Authorization": f"Bearer {tok}"}

    upd = client.put(
        "/api/auth/me",
        headers=hdr,
        json={"standard": "12th", "medium": "Tamil", "academic_group": "Bio-Maths"},
    )
    assert upd.status_code == 200
    assert upd.json()["student"]["standard"] == "12th"
    assert upd.json()["student"]["medium"] == "Tamil"
    assert upd.json()["student"]["academic_group"] == "Bio-Maths"

    # Seed one MCQ question & test start -> autosave -> submit -> dup submit 409 -> achievement
    with TestingSessionLocal() as db:
        pdf = PDFDocument(
            filename="ach_test.pdf", stored_path="x", board="Tamil Nadu State Board",
            standard="12th", medium="Tamil", subject="Physics", chapter_number=1,
            chapter_name="Ch1", material_category="textbook", status="Completed", validation_status="verified",
        )
        db.add(pdf)
        db.flush()
        ch = Chapter(pdf_id=pdf.id, board="Tamil Nadu State Board", standard="12th", medium="Tamil", subject="Physics", chapter_number=1, chapter_name="Electrostatics", doc_kind="textbook_chapter")
        db.add(ch)
        db.flush()
        q = Question(
            pdf_id=pdf.id, chapter_id=ch.id, board="Tamil Nadu State Board", standard="12th", medium="Tamil",
            subject="Physics", chapter_number=1, question_type="MCQ", question_category="textbook", marks=1,
            question_text="SI unit of electric charge is?", options={"A": "Coulomb", "B": "Volt", "C": "Ohm", "D": "Watt"},
            correct_answer="A", answer_source="pdf_answer_key", verification_status="Official Answer Key",
        )
        db.add(q)
        db.commit()
        qid = q.id

    start = client.post(
        "/api/mock-tests/start",
        headers=hdr,
        json={
            "student_id": stu_id,
            "board": "Tamil Nadu State Board",
            "standard": "12th",
            "medium": "Tamil",
            "subject": "Physics",
            "test_mode": "full_syllabus",
            "num_questions": 1,
            "duration_minutes": 10,
        },
    )
    assert start.status_code == 200
    mt_id = start.json()["mock_test_id"]
    assert start.json()["duration_seconds"] == 600
    assert start.json()["ends_at"] is not None

    auto = client.post(
        f"/api/mock-tests/{mt_id}/autosave",
        headers=hdr,
        json={"answers": [{"question_id": qid, "student_answer": "A", "answer_format": "text"}]},
    )
    assert auto.status_code == 200 and auto.json()["saved"] is True

    sub = client.post(
        f"/api/mock-tests/{mt_id}/submit",
        headers=hdr,
        json={"answers": [{"question_id": qid, "student_answer": "A", "answer_format": "text"}]},
    )
    assert sub.status_code == 200
    res_data = sub.json()
    assert res_data["percentage"] == 100.0
    codes = {a["code"] for a in res_data["earned_achievements"]}
    assert "perfect_score" in codes
    assert "first_mock_test" in codes

    dup = client.post(
        f"/api/mock-tests/{mt_id}/submit",
        headers=hdr,
        json={"answers": [{"question_id": qid, "student_answer": "A", "answer_format": "text"}]},
    )
    assert dup.status_code == 409

    prog = client.get("/api/students/progress", headers=hdr)
    assert prog.status_code == 200 and prog.json()["tests_completed"] == 1


def test_learnova_semantic_nlp_paraphrase_and_negation_evaluation():
    from app.services.evaluator import _rubric_fallback_evaluate

    q = Question(
        id=9991,
        question_type="2_mark",
        marks=2,
        question_text="What does inertia depend on?",
        correct_answer="Inertia depends on the mass of the body.",
        marking_scheme="Mass resists change in state of rest or motion.",
        keywords=["inertia", "mass"],
        explanation="Greater mass means greater resistance to change in motion.",
        is_math=False,
    )
    paraphrase = _rubric_fallback_evaluate(
        q, "An object with more mass is harder to change from its resting or moving state."
    )
    assert paraphrase["marks_awarded"] >= 1.5

    opposite = _rubric_fallback_evaluate(
        q, "Inertia does not depend on mass and is unrelated to weight."
    )
    assert opposite["marks_awarded"] <= 0.5


def test_learnova_uploads_accepts_pdf_and_admin_students_hides_password_hash():
    from app.config import settings
    up = client.post(
        "/api/uploads/handwritten-answer",
        files=[("files", ("answer_sheet.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf"))],
    )
    assert up.status_code == 200
    assert up.json()["images"][0]["mime_type"] == "application/pdf"
    assert up.json()["images"][0]["ocr_status"] in ("completed", "low_confidence", "unavailable")

    adm = client.post("/api/auth/admin/login", json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_DEFAULT_PASSWORD})
    assert adm.status_code == 200
    hdr = {"Authorization": f"Bearer {adm.json()['access_token']}"}
    stu_list = client.get("/api/admin/students", headers=hdr)
    assert stu_list.status_code == 200
    for s in stu_list.json()["students"]:
        assert "password_hash" not in s

    sys_h = client.get("/api/admin/system-health", headers=hdr)
    assert sys_h.status_code == 200
    assert sys_h.json()["brand"] == "Learnova AI"
    assert sys_h.json()["allowed_mediums"] == ["English", "Tamil"]
