from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base
from app.config import settings

db_url = settings.effective_database_url
connect_args = {}
if db_url.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    db_url,
    connect_args=connect_args,
    pool_pre_ping=True,
)


if db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_sqlite_migrations():
    """Safely add new columns & indexes on existing SQLite DBs without deleting valid records."""
    if not db_url.startswith("sqlite"):
        return

    column_migrations = [
        ("students", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("students", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("students", "password_hash", "VARCHAR(255)"),
        ("students", "academic_group", "VARCHAR(120)"),
        ("students", "academic_year", "VARCHAR(20) DEFAULT '2026-27'"),
        ("pdf_documents", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("pdf_documents", "volume", "VARCHAR(30) DEFAULT 'Single'"),
        ("pdf_documents", "academic_group", "VARCHAR(120)"),
        ("pdf_documents", "archived", "BOOLEAN DEFAULT 0"),
        ("pdf_documents", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("pdf_documents", "academic_year", "VARCHAR(20) DEFAULT '2025-26'"),
        ("pdf_documents", "exam_year", "VARCHAR(20)"),
        ("pdf_documents", "edition", "VARCHAR(80) DEFAULT 'Standard Edition'"),
        ("pdf_documents", "source_origin", "VARCHAR(255) DEFAULT 'Admin Upload'"),
        ("pdf_documents", "source_url", "VARCHAR(600)"),
        ("pdf_documents", "source_domain", "VARCHAR(120)"),
        ("pdf_documents", "source_classification", "VARCHAR(40) DEFAULT 'admin_upload'"),
        ("pdf_documents", "material_category", "VARCHAR(40) DEFAULT 'textbook'"),
        ("pdf_documents", "file_hash", "VARCHAR(64)"),
        ("pdf_documents", "etag", "VARCHAR(255)"),
        ("pdf_documents", "last_modified", "VARCHAR(255)"),
        ("pdf_documents", "last_checked_at", "DATETIME"),
        ("pdf_documents", "download_timestamp", "DATETIME"),
        ("pdf_documents", "extraction_timestamp", "DATETIME"),
        ("pdf_documents", "validation_status", "VARCHAR(30) DEFAULT 'verified'"),
        ("pdf_documents", "review_reason", "TEXT DEFAULT ''"),
        ("pdf_documents", "processing_error", "TEXT DEFAULT ''"),
        ("pdf_documents", "ocr_used", "BOOLEAN DEFAULT 0"),
        ("chapters", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("chapters", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("chapters", "academic_year", "VARCHAR(20) DEFAULT '2025-26'"),
        ("chapters", "doc_kind", "VARCHAR(40) DEFAULT 'textbook_chapter'"),
        ("chapters", "unit_name", "VARCHAR(255)"),
        ("chapters", "volume", "VARCHAR(30)"),
        ("chapters", "pdf_page", "INTEGER"),
        ("chapters", "import_status", "VARCHAR(30) DEFAULT 'imported'"),
        ("chapters", "verification_status", "VARCHAR(40) DEFAULT 'verified'"),
        ("textbook_chunks", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("textbook_chunks", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("questions", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("questions", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("questions", "academic_year", "VARCHAR(20) DEFAULT '2025-26'"),
        ("questions", "chapter_name", "VARCHAR(255) DEFAULT ''"),
        ("questions", "question_number", "VARCHAR(30) DEFAULT ''"),
        ("questions", "page_number", "INTEGER DEFAULT 1"),
        ("questions", "is_math", "BOOLEAN DEFAULT 0"),
        ("questions", "question_category", "VARCHAR(30) DEFAULT 'textbook'"),
        ("questions", "difficulty", "VARCHAR(20) DEFAULT 'medium'"),
        ("questions", "exam_year", "VARCHAR(20)"),
        ("questions", "answer_source", "VARCHAR(255) DEFAULT 'pdf_answer_key'"),
        ("questions", "answer_source_url", "VARCHAR(600)"),
        ("questions", "verification_status", "VARCHAR(40) DEFAULT 'Unverified'"),
        ("questions", "answer_classification", "VARCHAR(50) DEFAULT 'Unverified'"),
        ("questions", "answer_source_type", "VARCHAR(40) DEFAULT 'unavailable'"),
        ("questions", "extraction_confidence", "FLOAT DEFAULT 0.0"),
        ("questions", "encoding_status", "VARCHAR(40) DEFAULT 'valid'"),
        ("questions", "extraction_issues", "TEXT DEFAULT ''"),
        ("questions", "original_question_text", "TEXT DEFAULT ''"),
        ("questions", "answer_source_name", "VARCHAR(160) DEFAULT ''"),
        ("questions", "last_checked_at", "DATETIME"),
        ("question_answers", "answer_source_name", "VARCHAR(160) DEFAULT ''"),
        ("question_answers", "textbook_name", "VARCHAR(255) DEFAULT ''"),
        ("question_answers", "source_chapter_name", "VARCHAR(255) DEFAULT ''"),
        ("question_answers", "source_chapter_number", "INTEGER"),
        ("question_answers", "source_page", "INTEGER"),
        ("question_answers", "source_excerpt", "TEXT DEFAULT ''"),
        ("question_answers", "last_checked_at", "DATETIME"),
        ("questions", "evaluation_status", "VARCHAR(30) DEFAULT 'auto'"),
        ("questions", "generated_for_student_id", "INTEGER"),
        ("external_resources", "exam_year", "VARCHAR(20)"),
        ("external_resources", "source_classification", "VARCHAR(40) DEFAULT 'official'"),
        ("external_resources", "material_category", "VARCHAR(40) DEFAULT 'textbook'"),
        ("external_resources", "etag", "VARCHAR(255)"),
        ("external_resources", "last_modified", "VARCHAR(255)"),
        ("external_resources", "last_checked_at", "DATETIME"),
        ("external_resources", "download_timestamp", "DATETIME"),
        ("external_resources", "validation_status", "VARCHAR(30) DEFAULT 'discovered'"),
        ("external_resources", "review_reason", "TEXT DEFAULT ''"),
        ("external_resources", "file_hash", "VARCHAR(64)"),
        ("external_resources", "marking_scheme_url", "VARCHAR(600)"),
        ("import_jobs", "progress_percent", "INTEGER DEFAULT 0"),
        ("import_jobs", "current_step", "VARCHAR(255) DEFAULT 'Pending'"),
        ("import_jobs", "result_summary", "JSON DEFAULT '{}'"),
        ("import_jobs", "updated_at", "DATETIME"),
        ("mock_tests", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("mock_tests", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("mock_tests", "academic_year", "VARCHAR(20) DEFAULT '2025-26'"),
        ("mock_tests", "exam_mode", "VARCHAR(30) DEFAULT 'custom'"),
        ("mock_tests", "duration_seconds", "INTEGER"),
        ("mock_tests", "ends_at", "DATETIME"),
        ("mock_tests", "exam_scope", "VARCHAR(30) DEFAULT 'full_syllabus'"),
        ("mock_tests", "selected_chapters", "JSON DEFAULT '[]'"),
        ("mock_tests", "auto_saved_draft", "JSON DEFAULT '{}'"),
        ("mock_tests", "auto_saved_at", "DATETIME"),
        ("uploaded_answer_images", "page_number", "INTEGER DEFAULT 1"),
        ("uploaded_answer_images", "ocr_status", "VARCHAR(30) DEFAULT 'pending'"),
        ("uploaded_answer_images", "ocr_confidence", "FLOAT"),
        ("student_responses", "answer_format", "VARCHAR(30) DEFAULT 'text'"),
        ("student_responses", "extracted_handwriting_text", "TEXT DEFAULT ''"),
        ("student_responses", "image_paths", "JSON DEFAULT '[]'"),
        ("student_responses", "answer_source_snapshot", "VARCHAR(120) DEFAULT ''"),
        ("student_responses", "answer_source_url_snapshot", "VARCHAR(600) DEFAULT ''"),
        ("student_responses", "verification_status_snapshot", "VARCHAR(40) DEFAULT 'Unverified'"),
        ("student_responses", "extraction_confidence_snapshot", "FLOAT DEFAULT 0.0"),
        ("mock_test_results", "board", "VARCHAR(50) DEFAULT 'Tamil Nadu State Board'"),
        ("mock_test_results", "medium", "VARCHAR(30) DEFAULT 'English'"),
        ("mock_test_results", "chapter_breakdown", "JSON DEFAULT '{}'"),
        ("mock_test_results", "time_taken_seconds", "INTEGER DEFAULT 0"),
    ]

    with engine.begin() as conn:
        for table_name, col_name, col_def in column_migrations:
            rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if not rows:
                continue
            existing_cols = {row[1] for row in rows}
            if col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))

        # Add safe unique index for ExternalResource only if existing rows have no duplicates
        dups = conn.execute(
            text(
                "SELECT board, standard, source_url, COUNT(*) c FROM external_resources "
                "GROUP BY board, standard, source_url HAVING c > 1 LIMIT 1"
            )
        ).fetchone()
        if dups is None:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_external_resources_scope "
                    "ON external_resources (board, standard, source_url)"
                )
            )
        else:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_external_resources_scope "
                    "ON external_resources (board, standard, source_url)"
                )
            )

        # Add safe index for Chapter lookups / uniqueness when safe
        ch_dups = conn.execute(
            text(
                "SELECT pdf_id, chapter_number, COUNT(*) c FROM chapters "
                "GROUP BY pdf_id, chapter_number HAVING c > 1 LIMIT 1"
            )
        ).fetchone()
        if ch_dups is None:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_chapters_pdf_number "
                    "ON chapters (pdf_id, chapter_number)"
                )
            )

        _run_legacy_backfill(conn)


def ensure_postgres_migrations(target_engine=None):
    """Safely widen narrow VARCHAR columns on existing PostgreSQL DBs without deleting data."""
    eng = target_engine or engine
    if not str(eng.url).startswith("postgresql"):
        return

    widenings = [
        ("questions", "answer_source", 255),
    ]
    with eng.begin() as conn:
        for table_name, col_name, target_len in widenings:
            row = conn.execute(
                text(
                    "SELECT character_maximum_length "
                    "FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = :t AND column_name = :c"
                ),
                {"t": table_name, "c": col_name},
            ).fetchone()
            if row and row[0] is not None and int(row[0]) < target_len:
                conn.execute(
                    text(
                        f"ALTER TABLE {table_name} "
                        f"ALTER COLUMN {col_name} TYPE VARCHAR({target_len})"
                    )
                )


def _run_legacy_backfill(conn):
    """
    Idempotent one-time-safe hygiene & reclassification backfill for legacy rows:
    - Reclassify external_resources material_category based on URL/title.
    - Fix /SrSec/ under 10th -> 12th and /Sec/ (excluding SecPart2) under 11th/12th -> 10th (or reject on unique conflict).
    - Fix ext#252 (HomeScience-SQP.pdf -> Home Science, sample_paper).
    - Flag ext#263..#265 and non-academic textbookcorp/IP/login/price-list entries as rejected.
    - Backfill ExternalResource.imported_pdf_id matching PDFDocument.source_url or clean filename.
    - Fix pdf#4 (Maths_Sec_2025-26.pdf) -> syllabus.
    - Fix import_jobs#11 stale questions_extracted count to match actual pdf#28 count.
    Never deletes students, valid PDFs, pdf#2, mock tests, or results.
    """
    import json
    import re
    from pathlib import Path
    from urllib.parse import urlparse

    ext_table = conn.execute(text("PRAGMA table_info(external_resources)")).fetchall()
    if not ext_table:
        return

    rows = conn.execute(
        text(
            "SELECT id, board, standard, medium, subject, title, source_url, material_category, "
            "validation_status, imported_pdf_id FROM external_resources"
        )
    ).fetchall()

    def _is_non_acad_legacy(title: str, url: str) -> bool:
        comb = f"{title or ''} {url or ''}".lower()
        return any(
            bad in comb
            for bad in (
                "final 09.01.23",
                "final%2009.01.23",
                "textbookcorp.in/users",
                "textbookcorp.in/students/add",
                "textbookcorp.in/schools/add",
                "textbookcorp.in/text_admin",
                "210.212.62.107",
                "error.pdf",
                "textbook_sales",
                "விலை பட்டியல்",
                "அரிய நூல் - விற்பனை",
                "உள்நுழை",
                "to buy textbooks",
            )
        )

    def _is_fragment_or_sales_link(title: str, url: str) -> bool:
        u_l = (url or "").strip().lower()
        t_l = (title or "").strip().lower()
        if "#collapse" in u_l:
            return True
        if u_l.rstrip("/") == "https://www.textbookcorp.in" or "to buy textbooks" in t_l:
            return True
        return False

    def _is_explicit_hindi_medium(title: str, url: str) -> bool:
        comb_l = f"{title or ''} {url or ''}".lower()
        has_hi = bool(re.search(r"(?:[_\-]hi(?:\.pdf|\.zip|$)|/hi/|hindi\s+medium|\[hindi\])", comb_l))
        is_hi_subj = bool(
            re.search(r"\bhindi[_\s-]*(?:course|core|elective|lit|language|sec|srsec)\b", comb_l)
            or re.search(r"\bhindi[_\s-]*[ab]\b", comb_l)
            or re.search(r"(?:^|[/_\-\s])hindi[a-z]*-(?:sqp|ms)\.pdf", comb_l)
        )
        return has_hi and not is_hi_subj

    for row in rows:
        eid, brd, std, med, subj, title, url, cat, vstat, imp_id = row
        u_low = (url or "").lower()
        t_low = (title or "").lower()
        comb = f"{t_low} {u_low}"

        # 1. Reclassify material_category from legacy 'textbook' default
        new_cat = cat
        if cat == "textbook":
            if "marking-scheme" in comb or "-ms.pdf" in u_low or "-ms_hi.pdf" in u_low:
                new_cat = "marking_scheme"
            elif "sqp" in u_low or "-sqp" in comb or "sample" in comb:
                new_cat = "sample_paper"
            elif "question-paper" in u_low or "questbank" in u_low or "samques" in u_low or "question paper" in comb:
                new_cat = "previous_year"
            elif "curriculum" in u_low or ("syllabus" in comb and "/syllabuspdf/" not in u_low):
                new_cat = "syllabus"
        elif cat == "syllabus" and "/syllabuspdf/" in u_low and re.search(r"text\.pdf$", u_low):
            # TN SCERT textbooks live under /syllabuspdf/*_Text.pdf
            new_cat = "textbook"

        new_subj = subj
        new_med = med
        new_vstat = vstat
        new_reason = None

        # 2. Specific fix: HomeScience-SQP.pdf (ext#252 or matching URL)
        if "homescience-sqp" in u_low or (eid == 252 and "homescience" in comb):
            new_subj = "Home Science"
            new_cat = "sample_paper"

        # 2b. Bio-Chemistry / Biochemistry must NEVER sit under Chemistry
        if re.search(r"bio[_\s-]*chem", comb) and (subj or "").strip().lower() == "chemistry":
            new_subj = "Bio-Chemistry"

        # 2c. Multi-word Science subjects must NEVER collapse to bare 'Science'
        if (subj or "").strip().lower() == "science":
            if re.search(r"data[_\s-]+science", comb):
                new_subj = "Data Science"
            elif re.search(r"home[_\s-]+science", comb):
                new_subj = "Home Science"
            elif re.search(r"library[_\s-]*(?:and[_\s-]*)?(?:information|info)[_\s-]+science", comb):
                new_subj = "Library Information Science"
            elif re.search(r"political[_\s-]+science", comb):
                new_subj = "Political Science"
            elif re.search(r"computer[_\s-]+science", comb):
                new_subj = "Computer Science"
            elif re.search(r"social[_\s-]+science", comb):
                new_subj = "Social Science"

        # 3. Specific fix: Biology_SrSecXI under Mathematics
        if "biology_srsec" in u_low and subj == "Mathematics":
            new_subj = "Biology"

        # 3b. Fix legacy *_hi.pdf / *-ms_hi.pdf rows mislabeled as English medium
        if new_med != "Hindi" and _is_explicit_hindi_medium(title, url):
            new_med = "Hindi"

        # 4. Flag non-academic, sales homepage, and fragment-only #collapse anchor rows as rejected
        if eid in (263, 264, 265) or _is_non_acad_legacy(title, url) or _is_fragment_or_sales_link(title, url):
            if new_vstat != "rejected":
                new_vstat = "rejected"
                new_reason = "Flagged as non-academic/sales/fragment-anchor resource during DB hygiene backfill."

        if new_cat != cat or new_subj != subj or new_med != med or new_vstat != vstat:
            if new_reason:
                conn.execute(
                    text(
                        "UPDATE external_resources SET material_category=:cat, subject=:subj, medium=:med, "
                        "validation_status=:vs, review_reason=:rr WHERE id=:id"
                    ),
                    {"cat": new_cat, "subj": new_subj, "med": new_med, "vs": new_vstat, "rr": new_reason, "id": eid},
                )
            else:
                conn.execute(
                    text(
                        "UPDATE external_resources SET material_category=:cat, subject=:subj, medium=:med, "
                        "validation_status=:vs WHERE id=:id"
                    ),
                    {"cat": new_cat, "subj": new_subj, "med": new_med, "vs": new_vstat, "id": eid},
                )

    # 5. Fix /SrSec/ sitting under 10th -> 12th (conflict-safe)
    srsec_10 = conn.execute(
        text(
            "SELECT id, board, source_url FROM external_resources "
            "WHERE standard='10th' AND lower(source_url) LIKE '%/srsec/%'"
        )
    ).fetchall()
    for eid, brd, u in srsec_10:
        conflict = conn.execute(
            text(
                "SELECT id FROM external_resources "
                "WHERE board=:b AND standard='12th' AND source_url=:u"
            ),
            {"b": brd, "u": u},
        ).fetchone()
        if conflict is None:
            conn.execute(
                text("UPDATE external_resources SET standard='12th' WHERE id=:id"),
                {"id": eid},
            )
        else:
            conn.execute(
                text(
                    "UPDATE external_resources SET validation_status='rejected', "
                    "review_reason='Misclassified /SrSec/ duplicate under 10th.' WHERE id=:id"
                ),
                {"id": eid},
            )

    # 6. Fix /Sec/ sitting under 11th/12th -> 10th (carefully excluding SecPart2 / SrSec)
    sec_hi = conn.execute(
        text(
            "SELECT id, board, source_url FROM external_resources "
            "WHERE standard IN ('11th','12th') AND lower(source_url) LIKE '%/sec/%' "
            "AND lower(source_url) NOT LIKE '%secpart2%' AND lower(source_url) NOT LIKE '%srsec%'"
        )
    ).fetchall()
    for eid, brd, u in sec_hi:
        conflict = conn.execute(
            text(
                "SELECT id FROM external_resources "
                "WHERE board=:b AND standard='10th' AND source_url=:u"
            ),
            {"b": brd, "u": u},
        ).fetchone()
        if conflict is None:
            conn.execute(
                text("UPDATE external_resources SET standard='10th' WHERE id=:id"),
                {"id": eid},
            )
        else:
            conn.execute(
                text(
                    "UPDATE external_resources SET validation_status='rejected', "
                    "review_reason='Misclassified /Sec/ secondary link duplicated from 10th.' WHERE id=:id"
                ),
                {"id": eid},
            )

    # 6b. Repair misclassified 1200420241.pdf (HSE I = 11th, NOT 12th!) without deleting rows
    hse1_as_12 = conn.execute(
        text(
            "SELECT id, board, source_url FROM external_resources "
            "WHERE standard='12th' AND lower(source_url) LIKE '%1200420241%'"
        )
    ).fetchall()
    for eid, brd, u in hse1_as_12:
        conflict = conn.execute(
            text(
                "SELECT id FROM external_resources "
                "WHERE board=:b AND standard='11th' AND source_url=:u"
            ),
            {"b": brd, "u": u},
        ).fetchone()
        if conflict is None:
            conn.execute(
                text("UPDATE external_resources SET standard='11th' WHERE id=:id"),
                {"id": eid},
            )
        else:
            conn.execute(
                text(
                    "UPDATE external_resources SET validation_status='rejected', "
                    "review_reason='Misclassified HSE I (11th) booklet 1200420241.pdf under 12th; 11th copy exists.' WHERE id=:id"
                ),
                {"id": eid},
            )

    # 6c. Clear wrong marking_scheme_url pairings (e.g. Political_Science.zip on Data/Home/Library Science)
    has_ms_col = any(c[1] == "marking_scheme_url" for c in ext_table)
    if has_ms_col:
        conn.execute(
            text(
                "UPDATE external_resources SET marking_scheme_url = NULL "
                "WHERE id IN (437, 458, 471) AND lower(coalesce(marking_scheme_url, '')) LIKE '%political_science%'"
            )
        )
        conn.execute(
            text(
                "UPDATE external_resources SET marking_scheme_url = NULL "
                "WHERE marking_scheme_url IS NOT NULL "
                "AND lower(marking_scheme_url) LIKE '%political_science%' "
                "AND lower(source_url) NOT LIKE '%political_science%'"
            )
        )

    # 7. Fix pdf#4 (Maths_Sec_2025-26.pdf) -> syllabus
    pdf_table = conn.execute(text("PRAGMA table_info(pdf_documents)")).fetchall()
    if pdf_table:
        conn.execute(
            text(
                "UPDATE pdf_documents SET material_category='syllabus' "
                "WHERE filename='Maths_Sec_2025-26.pdf' AND material_category='textbook'"
            )
        )

        # 7b. Unlink bare-filename mislinked external_resources.imported_pdf_id rows where URLs/years disagree
        linked_rows = conn.execute(
            text(
                "SELECT e.id, e.source_url, p.source_url "
                "FROM external_resources e "
                "JOIN pdf_documents p ON e.imported_pdf_id = p.id "
                "WHERE p.source_url IS NOT NULL AND trim(p.source_url) != ''"
            )
        ).fetchall()
        for eid, e_url, p_url in linked_rows:
            if (e_url or "").strip().lower() != (p_url or "").strip().lower():
                conn.execute(
                    text("UPDATE external_resources SET imported_pdf_id = NULL WHERE id = :id"),
                    {"id": eid},
                )

        # 7c. Repair combined-booklet external_resources rows whose subject was overwritten
        # while imported_pdf_id still points to a PDF of a different subject (e.g. ext#350 -> pdf#28 Physics)
        subj_mismatch_rows = conn.execute(
            text(
                "SELECT e.id, e.subject, e.title, p.subject "
                "FROM external_resources e "
                "JOIN pdf_documents p ON e.imported_pdf_id = p.id "
                "WHERE lower(trim(e.subject)) != lower(trim(p.subject))"
            )
        ).fetchall()
        for eid, e_subj, e_title, p_subj in subj_mismatch_rows:
            fixed_title = re.sub(
                rf"\b{re.escape(e_subj)}\s+Section\b",
                f"{p_subj} Section",
                e_title or "",
                flags=re.IGNORECASE,
            )
            conn.execute(
                text("UPDATE external_resources SET subject=:ps, title=:t WHERE id=:id"),
                {"ps": p_subj, "t": fixed_title, "id": eid},
            )

        # 8. Backfill ExternalResource.imported_pdf_id ONLY by exact source_url (or year-guarded filename if pdf.source_url is NULL)
        pdfs = conn.execute(
            text(
                "SELECT id, board, standard, medium, subject, academic_year, exam_year, filename, source_url, validation_status "
                "FROM pdf_documents ORDER BY id"
            )
        ).fetchall()
        by_url: dict[str, int] = {}
        by_scope_file_year: dict[tuple[str, str, str, str, str, str], int] = {}
        for pid, brd, std, med, subj, ay, ey, fname, surl, pvstat in pdfs:
            if pvstat == "rejected":
                continue
            if surl:
                by_url[surl.strip().lower()] = pid
            elif fname:
                yr_key = (ey or ay or "").strip().lower()
                by_scope_file_year[(brd, std, med, (subj or "").lower(), fname.strip().lower(), yr_key)] = pid

        ext_unlinked = conn.execute(
            text(
                "SELECT id, board, standard, medium, subject, academic_year, exam_year, source_url "
                "FROM external_resources WHERE imported_pdf_id IS NULL AND validation_status != 'rejected'"
            )
        ).fetchall()
        for eid, brd, std, med, subj, ay, ey, surl in ext_unlinked:
            if not surl:
                continue
            matched_pid = by_url.get(surl.strip().lower())
            if matched_pid is None:
                leaf = Path(urlparse(surl).path).name.strip().lower()
                yr_key = (ey or ay or "").strip().lower()
                if leaf and yr_key:
                    matched_pid = by_scope_file_year.get((brd, std, med, (subj or "").lower(), leaf, yr_key))
            if matched_pid is not None:
                conn.execute(
                    text("UPDATE external_resources SET imported_pdf_id=:pid WHERE id=:id"),
                    {"pid": matched_pid, "id": eid},
                )

        # 9. Fix stale import_jobs#11 questions_extracted AND current_step if pdf#28 exists
        jobs_table = conn.execute(text("PRAGMA table_info(import_jobs)")).fetchall()
        if jobs_table:
            j11 = conn.execute(
                text("SELECT id, current_step, result_summary FROM import_jobs WHERE id=11")
            ).fetchone()
            p28_row = conn.execute(
                text("SELECT COUNT(*) FROM questions WHERE pdf_id=28")
            ).fetchone()
            if j11 and p28_row and p28_row[0] > 0:
                actual_q = int(p28_row[0])
                raw_step = j11[1] or ""
                raw_sum = j11[2]
                try:
                    summary = json.loads(raw_sum) if isinstance(raw_sum, str) else (dict(raw_sum) if raw_sum else {})
                except Exception:
                    summary = {}
                if "HSE2_2026_Q.pdf" in json.dumps(summary):
                    new_step = re.sub(r"\b\d+\s+questions\b", f"{actual_q} questions", raw_step)
                    if summary.get("questions_extracted") != actual_q or new_step != raw_step:
                        summary["questions_extracted"] = actual_q
                        conn.execute(
                            text("UPDATE import_jobs SET current_step=:st, result_summary=:s WHERE id=11"),
                            {"st": new_step, "s": json.dumps(summary)},
                        )

        # 10. Learnova AI Bug D separation: NEVER mix PYQ/SQP papers into textbook chapter lists!
        # Also backfill pdf_documents.volume and safely archive Hindi-medium PDFs (zero deletions).
        conn.execute(
            text(
                "UPDATE pdf_documents SET volume='Vol-1' "
                "WHERE (lower(replace(filename, '%20', ' ')) LIKE '%vol-1%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol 1%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol_1%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol_i%') "
            )
        )
        conn.execute(
            text(
                "UPDATE pdf_documents SET volume='Vol-2' "
                "WHERE (lower(replace(filename, '%20', ' ')) LIKE '%vol-2%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol 2%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol_2%' OR lower(replace(filename, '%20', ' ')) LIKE '%vol_ii%') "
            )
        )
        conn.execute(
            text(
                "UPDATE pdf_documents SET archived=1 "
                "WHERE lower(trim(medium))='hindi' AND coalesce(archived, 0)=0"
            )
        )
        ch_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(chapters)")).fetchall()}
        if "doc_kind" in ch_cols:
            conn.execute(
                text(
                    "UPDATE chapters SET doc_kind='paper_section' "
                    "WHERE pdf_id IN (SELECT id FROM pdf_documents WHERE material_category='previous_year') "
                    "AND coalesce(doc_kind, 'textbook_chapter') != 'paper_section'"
                )
            )
            conn.execute(
                text(
                    "UPDATE chapters SET doc_kind='sample_paper_section' "
                    "WHERE pdf_id IN (SELECT id FROM pdf_documents WHERE material_category='sample_paper') "
                    "AND coalesce(doc_kind, 'textbook_chapter') != 'sample_paper_section'"
                )
            )
            conn.execute(
                text(
                    "UPDATE chapters SET doc_kind='syllabus_unit' "
                    "WHERE pdf_id IN (SELECT id FROM pdf_documents WHERE material_category='syllabus') "
                    "AND coalesce(doc_kind, 'textbook_chapter') != 'syllabus_unit'"
                )
            )
            conn.execute(
                text(
                    "UPDATE chapters SET doc_kind='paper_section' "
                    "WHERE (lower(chapter_name) LIKE '%combined question booklet%' OR lower(chapter_name) LIKE '%-sqp.pdf%' OR lower(chapter_name) LIKE '%question paper%') "
                    "AND coalesce(doc_kind, 'textbook_chapter')='textbook_chapter'"
                )
            )
            conn.execute(
                text(
                    "UPDATE chapters SET volume=(SELECT p.volume FROM pdf_documents p WHERE p.id=chapters.pdf_id) "
                    "WHERE volume IS NULL"
                )
            )
        q_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(questions)")).fetchall()}
        if "answer_classification" in q_cols:
            conn.execute(
                text(
                    "UPDATE questions SET answer_classification = CASE "
                    "WHEN verification_status = 'Official Answer Key' THEN 'Official Answer Key' "
                    "WHEN verification_status LIKE 'Textbook Verified%' THEN 'Textbook Verified' "
                    "WHEN verification_status LIKE 'AI Generated%' THEN 'AI Generated' "
                    "WHEN answer_source = 'external_source' THEN 'External Reference Verified' "
                    "ELSE 'Unverified' END "
                    "WHERE coalesce(answer_classification, 'Unverified') = 'Unverified' "
                    "AND (verification_status != 'Unverified' OR answer_source = 'external_source')"
                )
            )
