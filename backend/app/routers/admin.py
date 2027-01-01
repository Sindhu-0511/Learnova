import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, get_db
from app.models import (
    AnswerReview,
    Chapter,
    ExternalResource,
    ImportJob,
    MockTest,
    MockTestResult,
    PDFDocument,
    Question,
    ResourceFetchLog,
    Student,
    StudentResponse,
    TextbookChunk,
)
from app.schemas import (
    ExternalResourceOut,
    ExternalSearchRequest,
    ImportJobOut,
    OfficialImportRequest,
    PDFDocumentOut,
    QuestionCreate,
    QuestionDetailOut,
    QuestionUpdate,
    normalize_board,
    normalize_medium,
    normalize_standard,
    normalize_subject,
)
from app.services.auth import require_admin
from app.services.external_research import (
    check_url_health,
    discover_official_resources,
    download_resource_to_file,
    is_non_academic_resource,
)
from app.services.pdf_parser import extract_keywords, parse_pdf_document
from app.services.resource_importer import (
    current_academic_year,
    process_pdf_into_db,
    upsert_discovered_resource,
)

router = APIRouter(prefix="/api/admin", tags=["Admin"])


@router.get("/stats", dependencies=[Depends(require_admin)])
def get_admin_stats(db: Session = Depends(get_db)):
    last_log = db.query(ResourceFetchLog).order_by(ResourceFetchLog.created_at.desc()).first()
    last_success_job = (
        db.query(ImportJob)
        .filter(ImportJob.status == "Completed")
        .order_by(ImportJob.created_at.desc())
        .first()
    )
    failed_jobs = db.query(ImportJob).filter(ImportJob.status == "Failed").count()
    return {
        "total_pdfs": db.query(PDFDocument).filter(PDFDocument.archived == False).count(),  # noqa: E712
        "archived_pdfs": db.query(PDFDocument).filter(PDFDocument.archived == True).count(),  # noqa: E712
        "completed_pdfs": db.query(PDFDocument).filter(PDFDocument.status == "Completed", PDFDocument.archived == False).count(),  # noqa: E712
        "waiting_pdfs": db.query(PDFDocument).filter(PDFDocument.status.in_(["Pending", "Processing"]), PDFDocument.archived == False).count(),  # noqa: E712
        "failed_pdfs": db.query(PDFDocument).filter(PDFDocument.status == "Failed").count(),
        "quarantined_pdfs": db.query(PDFDocument).filter(PDFDocument.status == "Quarantined").count(),
        "review_pdfs": db.query(PDFDocument).filter(PDFDocument.status.in_(["NeedsReview", "Quarantined"])).count(),
        "pending_reviews": db.query(AnswerReview).filter(AnswerReview.status == "pending").count(),
        "resources_discovered": db.query(ExternalResource).filter(ExternalResource.validation_status != "rejected", ExternalResource.medium != "Hindi").count(),
        "official_resources": db.query(ExternalResource).filter(ExternalResource.source_classification == "official", ExternalResource.validation_status != "rejected").count(),
        "secondary_resources": db.query(ExternalResource).filter(ExternalResource.source_classification == "secondary", ExternalResource.validation_status != "rejected").count(),
        "failed_downloads": failed_jobs,
        "total_chapters": db.query(Chapter).join(PDFDocument, Chapter.pdf_id == PDFDocument.id).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected", PDFDocument.archived == False, Chapter.doc_kind.in_(["textbook_chapter", "syllabus_unit"])).count(),  # noqa: E712
        "total_questions": db.query(Question).join(PDFDocument, Question.pdf_id == PDFDocument.id).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected", PDFDocument.archived == False).count(),  # noqa: E712
        "total_pyqs": db.query(Question).join(PDFDocument, Question.pdf_id == PDFDocument.id).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected", PDFDocument.archived == False, Question.question_category == "previous_year").count(),  # noqa: E712
        "total_sample_questions": db.query(Question).join(PDFDocument, Question.pdf_id == PDFDocument.id).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected", PDFDocument.archived == False, Question.question_category == "sample_paper").count(),  # noqa: E712
        "total_chunks": db.query(TextbookChunk).join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id).filter(PDFDocument.status == "Completed", PDFDocument.validation_status != "rejected", PDFDocument.archived == False).count(),  # noqa: E712
        "total_students": db.query(Student).count(),
        "total_mock_tests": db.query(MockTest).count(),
        "last_fetch_status": last_log.status if last_log else "Never Run",
        "last_fetch_at": (last_success_job.created_at if last_success_job else (last_log.created_at if last_log else None)),
    }


def _current_academic_year() -> str:
    now = datetime.now(timezone.utc)
    start_year = now.year if now.month >= 4 else now.year - 1
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def _process_pdf_record(pdf_doc: PDFDocument, dest_path: Path, db: Session) -> tuple[int, int]:
    """Delegate to unified resource_importer pipeline with proper SQP/PYQ/syllabus separation."""
    split_subj = (
        pdf_doc.subject
        if (pdf_doc.source_url and ("questbank" in pdf_doc.source_url.lower() or "hse" in pdf_doc.filename.lower() or "sslc" in pdf_doc.filename.lower()))
        else None
    )
    q_cnt, _, c_cnt = process_pdf_into_db(
        pdf_doc=pdf_doc,
        file_path=dest_path,
        db=db,
        target_subject=split_subj,
        extract_toc=(pdf_doc.material_category == "textbook"),
    )
    return q_cnt, c_cnt


def _pdf_out(pdf_doc: PDFDocument, db: Session) -> PDFDocumentOut:
    qs = db.query(Question).filter(Question.pdf_id == pdf_doc.id).all()
    c_count = db.query(TextbookChunk).filter(TextbookChunk.pdf_id == pdf_doc.id).count()
    mcq_count = sum(1 for q in qs if q.question_type == "MCQ")
    desc_count = sum(1 for q in qs if q.question_type != "MCQ")
    math_count = sum(1 for q in qs if q.is_math)
    return PDFDocumentOut(
        id=pdf_doc.id,
        filename=pdf_doc.filename,
        board=pdf_doc.board,
        standard=pdf_doc.standard,
        medium=pdf_doc.medium,
        academic_year=pdf_doc.academic_year,
        exam_year=pdf_doc.exam_year,
        edition=pdf_doc.edition or "Standard Edition",
        source_origin=pdf_doc.source_origin or "Admin Upload",
        source_url=pdf_doc.source_url,
        source_domain=pdf_doc.source_domain,
        source_classification=pdf_doc.source_classification or "admin_upload",
        material_category=pdf_doc.material_category or "textbook",
        validation_status=pdf_doc.validation_status or "verified",
        review_reason=pdf_doc.review_reason or "",
        last_checked_at=pdf_doc.last_checked_at,
        download_timestamp=pdf_doc.download_timestamp,
        extraction_timestamp=pdf_doc.extraction_timestamp,
        subject=pdf_doc.subject,
        chapter_number=pdf_doc.chapter_number,
        chapter_name=pdf_doc.chapter_name,
        total_pages=pdf_doc.total_pages,
        extracted_char_count=pdf_doc.extracted_char_count,
        ocr_used=bool(pdf_doc.ocr_used),
        status=pdf_doc.status,
        processing_error=pdf_doc.processing_error or "",
        uploaded_at=pdf_doc.uploaded_at,
        question_count=len(qs),
        mcq_count=mcq_count,
        descriptive_count=desc_count,
        math_count=math_count,
        chunk_count=c_count,
    )


ALLOWED_MATERIAL_CATEGORIES = frozenset({
    "textbook",
    "syllabus",
    "previous_year",
    "sample_paper",
    "question_bank",
    "answer_key",
    "marking_scheme",
})


@router.post("/upload-pdf", response_model=PDFDocumentOut, dependencies=[Depends(require_admin)])
async def upload_pdf(
    board: str = Form("Tamil Nadu State Board"),
    standard: str = Form(...),
    medium: str = Form("English"),
    academic_year: str = Form("2025-26"),
    edition: str = Form("Standard Edition"),
    source_origin: str = Form("Admin Upload"),
    material_category: str = Form("textbook"),
    subject: str = Form(...),
    chapter_number: int = Form(..., ge=1),
    chapter_name: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    mat_cat = (material_category or "textbook").strip().lower()
    if mat_cat not in ALLOWED_MATERIAL_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid material_category '{material_category}'. Allowed: {', '.join(sorted(ALLOWED_MATERIAL_CATEGORIES))}.",
        )

    subj = normalize_subject(subject)
    chap_name = chapter_name.strip()
    acad_year = academic_year.strip() or "2025-26"
    if not subj or not chap_name:
        raise HTTPException(status_code=400, detail="Subject and chapter name are required.")

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    # Bounded streaming read (prevents unbounded in-memory allocation)
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        piece = await file.read(65536)
        if not piece:
            break
        total_bytes += len(piece)
        if total_bytes > settings.MAX_PDF_SIZE_BYTES:
            raise HTTPException(status_code=400, detail="PDF file exceeds the 25 MB limit.")
        chunks.append(piece)
    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file header. Only genuine PDF documents are allowed.")

    file_hash = hashlib.sha256(content).hexdigest()
    existing_dup = (
        db.query(PDFDocument)
        .filter(
            PDFDocument.file_hash == file_hash,
            PDFDocument.board == brd,
            PDFDocument.standard == std,
            PDFDocument.medium == med,
            PDFDocument.subject == subj,
            PDFDocument.chapter_number == chapter_number,
        )
        .first()
    )
    if existing_dup:
        out = _pdf_out(existing_dup, db)
        out.duplicate_detected = True
        return out

    safe_name = f"{uuid.uuid4().hex}_{Path(file.filename).name}"
    dest_path = settings.textbook_dir_for(brd, std) / safe_name
    dest_path.write_bytes(content)

    pdf_doc = PDFDocument(
        filename=file.filename,
        stored_path=str(dest_path),
        board=brd,
        standard=std,
        medium=med,
        academic_year=acad_year,
        edition=edition.strip() or "Standard Edition",
        source_origin=source_origin.strip() or "Admin Upload",
        material_category=mat_cat,
        file_hash=file_hash,
        subject=subj,
        chapter_number=chapter_number,
        chapter_name=chap_name,
        status="Pending",
    )
    db.add(pdf_doc)
    db.commit()
    db.refresh(pdf_doc)

    q_count, c_count = _process_pdf_record(pdf_doc, dest_path, db)
    db.refresh(pdf_doc)

    if pdf_doc.status == "Failed":
        raise HTTPException(
            status_code=422,
            detail=f"PDF saved but text extraction failed: {pdf_doc.processing_error}",
        )

    return _pdf_out(pdf_doc, db)


@router.post("/pdfs/{pdf_id}/reprocess", response_model=PDFDocumentOut, dependencies=[Depends(require_admin)])
def reprocess_pdf(pdf_id: int, db: Session = Depends(get_db)):
    pdf_doc = db.query(PDFDocument).filter(PDFDocument.id == pdf_id).first()
    if not pdf_doc:
        raise HTTPException(status_code=404, detail="PDF document not found.")
    stored = Path(pdf_doc.stored_path)
    if not stored.exists():
        pdf_doc.status = "Failed"
        pdf_doc.processing_error = "Stored PDF file is missing on disk."
        db.commit()
        raise HTTPException(status_code=404, detail="Stored PDF file not found on disk.")

    _process_pdf_record(pdf_doc, stored, db)
    db.refresh(pdf_doc)
    return _pdf_out(pdf_doc, db)


@router.get("/pdfs", response_model=list[PDFDocumentOut], dependencies=[Depends(require_admin)])
def list_pdfs(
    board: Optional[str] = None,
    standard: Optional[str] = None,
    subject: Optional[str] = None,
    status: Optional[str] = None,
    material_category: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(PDFDocument)
    if board:
        q = q.filter(PDFDocument.board == normalize_board(board))
    if standard:
        q = q.filter(PDFDocument.standard == normalize_standard(standard))
    if subject:
        norm_s = normalize_subject(subject)
        q = q.filter(func.lower(PDFDocument.subject) == norm_s.lower())
    if status:
        q = q.filter(PDFDocument.status == status.strip())
    if material_category:
        q = q.filter(PDFDocument.material_category == material_category.strip())
    pdfs = q.order_by(
        PDFDocument.board,
        PDFDocument.standard,
        PDFDocument.subject,
        PDFDocument.chapter_number,
    ).all()

    return [_pdf_out(p, db) for p in pdfs]


@router.delete("/pdfs/{pdf_id}", dependencies=[Depends(require_admin)])
def delete_pdf(pdf_id: int, db: Session = Depends(get_db)):
    pdf_doc = db.query(PDFDocument).filter(PDFDocument.id == pdf_id).first()
    if not pdf_doc:
        raise HTTPException(status_code=404, detail="PDF document not found.")

    stored = Path(pdf_doc.stored_path)
    if stored.exists():
        stored.unlink(missing_ok=True)

    db.delete(pdf_doc)
    db.commit()
    return {"message": "PDF document and associated chapter content deleted."}


@router.get("/pdfs/{pdf_id}/questions", response_model=list[QuestionDetailOut], dependencies=[Depends(require_admin)])
def list_pdf_questions(pdf_id: int, db: Session = Depends(get_db)):
    return (
        db.query(Question)
        .filter(Question.pdf_id == pdf_id)
        .order_by(Question.question_type, Question.id)
        .all()
    )


@router.post("/questions", response_model=QuestionDetailOut, dependencies=[Depends(require_admin)])
def add_question_manually(payload: QuestionCreate, db: Session = Depends(get_db)):
    chapter = db.query(Chapter).filter(
        Chapter.id == payload.chapter_id,
        Chapter.pdf_id == payload.pdf_id,
        Chapter.board == payload.board,
        Chapter.standard == payload.standard,
        Chapter.medium == payload.medium,
        Chapter.subject == payload.subject,
    ).first()
    if not chapter:
        raise HTTPException(
            status_code=404,
            detail="Matching chapter/PDF not found for this board, standard, medium & subject.",
        )

    keywords = payload.keywords or extract_keywords(f"{payload.correct_answer} {payload.marking_scheme}")
    q = Question(
        pdf_id=payload.pdf_id,
        chapter_id=payload.chapter_id,
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        academic_year=chapter.academic_year,
        subject=payload.subject,
        chapter_number=payload.chapter_number,
        chapter_name=chapter.chapter_name,
        topic=payload.topic,
        question_type=payload.question_type,
        question_category="textbook",
        marks=payload.marks,
        question_text=payload.question_text,
        options=payload.options,
        correct_answer=payload.correct_answer,
        marking_scheme=payload.marking_scheme,
        keywords=keywords,
        explanation=payload.explanation,
        answer_source="admin_verified",
        verification_status="Official Answer Key",
        source_type="pdf_extracted",
    )
    db.add(q)
    db.commit()
    db.refresh(q)
    return q


@router.put("/questions/{question_id}", response_model=QuestionDetailOut, dependencies=[Depends(require_admin)])
def update_question(question_id: int, payload: QuestionUpdate, db: Session = Depends(get_db)):
    q = db.query(Question).filter(Question.id == question_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Question not found.")

    for field in (
        "question_number",
        "topic",
        "question_type",
        "marks",
        "question_text",
        "options",
        "correct_answer",
        "marking_scheme",
        "explanation",
        "is_math",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(q, field, val)

    q.keywords = extract_keywords(f"{q.correct_answer} {q.marking_scheme}")
    db.commit()
    db.refresh(q)
    return q


@router.delete("/questions/{question_id}", dependencies=[Depends(require_admin)])
def delete_question(question_id: int, db: Session = Depends(get_db)):
    q = db.query(Question).filter(Question.id == question_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Question not found.")
    db.delete(q)
    db.commit()
    return {"message": "Question deleted."}


# --- External Official Syllabus & Textbook Discovery ---

@router.post("/external-resources/discover", dependencies=[Depends(require_admin)])
async def discover_resources(payload: ExternalSearchRequest, db: Session = Depends(get_db)):
    result = await discover_official_resources(
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        academic_year=payload.academic_year,
        subject=payload.subject,
    )
    saved_items = []
    for item in result["resources"]:
        if is_non_academic_resource(item.get("title", ""), item.get("source_url", "")):
            continue
        existing = upsert_discovered_resource(db, item)
        saved_items.append(existing)
    db.commit()
    return {
        "resources": [ExternalResourceOut.model_validate(r) for r in saved_items],
        "warnings": result["warnings"],
    }


@router.get("/external-resources", response_model=list[ExternalResourceOut], dependencies=[Depends(require_admin)])
def list_external_resources(
    board: Optional[str] = None,
    standard: Optional[str] = None,
    medium: Optional[str] = None,
    subject: Optional[str] = None,
    category: Optional[str] = None,
    validation_status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(ExternalResource)
    if board:
        q = q.filter(ExternalResource.board == normalize_board(board))
    if standard:
        q = q.filter(ExternalResource.standard == normalize_standard(standard))
    if medium:
        q = q.filter(ExternalResource.medium == normalize_medium(medium))
    if subject and subject.upper() != "ALL":
        norm_s = normalize_subject(subject)
        q = q.filter(func.lower(ExternalResource.subject) == norm_s.lower())
    if category and category.lower() != "all":
        q = q.filter(ExternalResource.material_category == category.strip())
    if validation_status:
        q = q.filter(ExternalResource.validation_status == validation_status.strip())
    return q.order_by(ExternalResource.discovered_at.desc()).limit(100).all()


@router.post("/external-resources/{resource_id}/approve", response_model=ExternalResourceOut, dependencies=[Depends(require_admin)])
def approve_external_resource(resource_id: int, db: Session = Depends(get_db)):
    res = db.query(ExternalResource).filter(ExternalResource.id == resource_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="External resource not found.")
    res.approved_by_admin = True
    db.commit()
    db.refresh(res)
    return res


@router.get("/import-jobs", response_model=list[ImportJobOut], dependencies=[Depends(require_admin)])
def list_import_jobs(db: Session = Depends(get_db)):
    return db.query(ImportJob).order_by(ImportJob.created_at.desc()).limit(25).all()


@router.post("/import-jobs/{job_id}/retry", response_model=ImportJobOut, dependencies=[Depends(require_admin)])
async def retry_import_job(job_id: int, db: Session = Depends(get_db)):
    old_job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
    if not old_job:
        raise HTTPException(status_code=404, detail="Import job not found.")
    req = OfficialImportRequest(
        board="Tamil Nadu State Board",
        standard=old_job.standard if old_job.standard in ("ALL", "10th", "11th", "12th") else "ALL",
        medium=old_job.medium if old_job.medium in ("English", "Tamil") else "English",
        subject=old_job.subject or "ALL",
        category=old_job.category if old_job.category in ("textbook", "syllabus", "previous_year", "sample_paper", "question_bank", "all") else "all",
        academic_year=_current_academic_year(),
        max_files=10,
    )
    return await import_official_textbooks_or_pyqs(req, db)


@router.post("/import-official", response_model=ImportJobOut, dependencies=[Depends(require_admin)])
async def import_official_textbooks_or_pyqs(payload: OfficialImportRequest, db: Session = Depends(get_db)):
    """
    Discover and import permitted official PDFs via the unified resource_importer pipeline.
    Tracks progress, deduplicates safely, preserves SQP vs PYQ separation, and links imported_pdf_id.
    """
    from app.services.resource_importer import run_resource_fetch_job

    job = ImportJob(
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        subject=payload.subject,
        category=payload.category,
        status="Pending",
        progress_percent=5,
        current_step="Starting official resource import...",
        result_summary={},
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    await run_resource_fetch_job(
        job_id=job.id,
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        subject=payload.subject,
        category=payload.category,
        academic_year=payload.academic_year.strip() or _current_academic_year(),
        max_files=payload.max_files,
    )
    db.refresh(job)
    return job


async def run_scheduled_resource_check(trigger_type: str = "scheduled"):
    """Discover and record official resources cleanly (never imports non-academic PDFs)."""
    db = SessionLocal()
    acad_year = _current_academic_year()
    try:
        for brd in ("Tamil Nadu State Board",):
            found_count = 0
            warnings: list[str] = []

            for std in ("10th", "11th", "12th"):
                try:
                    disc = await discover_official_resources(
                        board=brd,
                        standard=std,
                        medium="English",
                        academic_year=acad_year,
                        subject="ALL",
                        category="all",
                    )
                    warnings.extend(disc.get("warnings", []))
                    for item in disc.get("resources", []):
                        if is_non_academic_resource(item.get("title", ""), item.get("source_url", "")):
                            continue
                        existed = (
                            db.query(ExternalResource.id)
                            .filter(
                                ExternalResource.source_url == item["source_url"],
                                ExternalResource.board == item["board"],
                                ExternalResource.standard == item["standard"],
                            )
                            .first()
                        )
                        upsert_discovered_resource(db, item)
                        if not existed:
                            found_count += 1
                except Exception as exc:
                    warnings.append(str(exc))

            status = "Success" if not warnings else ("Partial" if found_count > 0 else "Failed")
            db.add(
                ResourceFetchLog(
                    trigger_type=trigger_type,
                    board=brd,
                    status=status,
                    resources_found=found_count,
                    pdfs_imported=0,
                    details=" | ".join(warnings[:3])[:800] if warnings else "Discovered & refreshed official resource metadata successfully.",
                )
            )
        db.commit()
    finally:
        db.close()


@router.get("/fetch-logs", dependencies=[Depends(require_admin)])
def list_fetch_logs(db: Session = Depends(get_db)):
    return db.query(ResourceFetchLog).order_by(ResourceFetchLog.created_at.desc()).limit(25).all()


@router.post("/refresh-resources", dependencies=[Depends(require_admin)])
async def trigger_resource_refresh(background_tasks: BackgroundTasks):
    background_tasks.add_task(run_scheduled_resource_check, "manual")
    return {"message": "Background resource discovery started."}


OFFICIAL_HEALTH_PROBES: tuple[tuple[str, str], ...] = (
    ("TN SCERT API", "https://emis3.tnschools.gov.in/api/get_scert_books"),
    ("TN SCERT CloudFront", "https://d21mc000xink7q.cloudfront.net/scert/textbook/syllabuspdf/10th_Tamil_Text.pdf"),
    ("TN DGE QuestBank", "https://apply1.tndge.org/dge-notification/questbank"),
    ("TN DGE S3 (dot)", "https://tnegadge.s3.ap-south-1.amazonaws.com/notification/questbank/HSE2_2026_Q.pdf"),
    ("TN DGE S3 (hyphen)", "https://tnegadge.s3-ap-south-1.amazonaws.com/notification/questbank/2023_Mar_HSE_II.pdf"),
)


@router.get("/sources/health", dependencies=[Depends(require_admin)])
async def get_official_sources_health():
    """Probe all configured official board domains with strict TLS + GET (emis3 returns 400 on HEAD)."""
    checks = await asyncio.gather(*(check_url_health(url, timeout=12.0) for _, url in OFFICIAL_HEALTH_PROBES))
    sources = []
    for (label, _), res in zip(OFFICIAL_HEALTH_PROBES, checks):
        sources.append({"label": label, **res})
    ok_count = sum(1 for s in sources if s["status"] == "ok")
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "total": len(sources),
        "healthy": ok_count,
        "degraded": len(sources) - ok_count,
        "sources": sources,
    }


@router.get("/students", dependencies=[Depends(require_admin)])
def admin_list_students(db: Session = Depends(get_db)):
    """Admin Student Management list — NEVER exposes password_hash."""
    students = db.query(Student).order_by(Student.created_at.desc()).limit(200).all()
    out = []
    for s in students:
        tests_count = db.query(MockTest).filter(MockTest.student_id == s.id).count()
        results = db.query(MockTestResult).filter(MockTestResult.student_id == s.id).all()
        avg_pct = round(sum(r.percentage for r in results) / len(results), 1) if results else 0.0
        out.append({
            "id": s.id,
            "name": s.name,
            "email": s.email,
            "board": s.board,
            "standard": s.standard,
            "medium": s.medium,
            "academic_group": s.academic_group,
            "academic_year": s.academic_year or "2026-27",
            "roll_number": s.roll_number,
            "has_password": bool(s.password_hash),
            "mock_tests_count": tests_count,
            "average_percentage": avg_pct,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        })
    return {"total": len(out), "students": out}


@router.post("/pdfs/{pdf_id}/archive", dependencies=[Depends(require_admin)])
def toggle_archive_pdf(pdf_id: int, archived: bool = True, db: Session = Depends(get_db)):
    doc = db.query(PDFDocument).filter(PDFDocument.id == pdf_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="PDF document not found.")
    doc.archived = archived
    db.commit()
    return {"id": doc.id, "filename": doc.filename, "archived": doc.archived}


@router.get("/reviews", dependencies=[Depends(require_admin)])
def list_answer_reviews(status: str = "pending", db: Session = Depends(get_db)):
    q = db.query(AnswerReview)
    if status and status != "all":
        q = q.filter(AnswerReview.status == status)
    rows = q.order_by(AnswerReview.created_at.desc()).limit(100).all()
    out = []
    for r in rows:
        sr = db.query(StudentResponse).filter(StudentResponse.id == r.student_response_id).first()
        qn = db.query(Question).filter(Question.id == r.question_id).first()
        stu = db.query(Student).filter(Student.id == r.student_id).first() if r.student_id else None
        out.append({
            "id": r.id,
            "mock_test_id": r.mock_test_id,
            "student_name": stu.name if stu else "Guest Student",
            "question_text": qn.question_text if qn else "",
            "subject": qn.subject if qn else "",
            "max_marks": sr.max_marks if sr else (qn.marks if qn else 1),
            "student_answer": sr.student_answer if sr else "",
            "extracted_handwriting_text": sr.extracted_handwriting_text if sr else "",
            "proposed_marks": r.proposed_marks,
            "final_marks": r.final_marks,
            "status": r.status,
            "reason": r.reason,
            "reviewer_notes": r.reviewer_notes,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })
    return {"reviews": out, "total": len(out)}


@router.post("/reviews/{review_id}/resolve", dependencies=[Depends(require_admin)])
def resolve_answer_review(review_id: int, final_marks: float, notes: str = "", db: Session = Depends(get_db)):
    rev = db.query(AnswerReview).filter(AnswerReview.id == review_id).first()
    if not rev:
        raise HTTPException(status_code=404, detail="Review item not found.")
    sr = db.query(StudentResponse).filter(StudentResponse.id == rev.student_response_id).first()
    if not sr:
        raise HTTPException(status_code=404, detail="Associated student response not found.")

    clamped = max(0.0, min(float(sr.max_marks or 1.0), float(final_marks)))
    rev.final_marks = clamped
    rev.reviewer_notes = notes
    rev.status = "overridden" if abs(clamped - float(rev.proposed_marks or 0.0)) > 1e-6 else "approved"
    rev.resolved_at = datetime.now(timezone.utc)

    sr.marks_awarded = clamped
    sr.is_correct = clamped >= (0.6 * float(sr.max_marks or 1.0))
    sr.feedback = f"Admin reviewed ({clamped}/{sr.max_marks}). {notes}".strip()

    # Recompute test result accurately
    res = db.query(MockTestResult).filter(MockTestResult.mock_test_id == rev.mock_test_id).first()
    if res:
        all_sr = db.query(StudentResponse).filter(StudentResponse.mock_test_id == rev.mock_test_id).all()
        res.marks_obtained = round(sum(float(x.marks_awarded or 0.0) for x in all_sr), 2)
        res.total_marks = round(sum(float(x.max_marks or 0.0) for x in all_sr), 2)
        res.percentage = round((res.marks_obtained / res.total_marks) * 100.0, 2) if res.total_marks > 0 else 0.0
        res.correct_count = sum(1 for x in all_sr if x.is_correct)
        res.unanswered_count = sum(1 for x in all_sr if not (x.student_answer or "").strip() and not (x.image_paths or []))
        res.incorrect_count = max(0, len(all_sr) - res.correct_count - res.unanswered_count)

    db.commit()
    return {"id": rev.id, "status": rev.status, "final_marks": rev.final_marks}


@router.get("/system-health", dependencies=[Depends(require_admin)])
def get_system_health(db: Session = Depends(get_db)):
    import shutil
    from sqlalchemy import text as sql_text
    from app.ai.supervisor import get_ai_status_snapshot
    from app.config import settings

    integrity = "unknown"
    try:
        if settings.effective_database_url.startswith("sqlite"):
            integrity = db.execute(sql_text("PRAGMA integrity_check")).scalar() or "unknown"
        else:
            ok = db.execute(sql_text("SELECT 1")).scalar()
            integrity = "ok" if ok == 1 else "error"
    except Exception:
        integrity = "error"

    disk = shutil.disk_usage(str(settings.textbooks_root))
    return {
        "brand": "Learnova AI",
        "database_integrity": integrity,
        "disk_free_gb": round(disk.free / (1024 ** 3), 2),
        "disk_total_gb": round(disk.total / (1024 ** 3), 2),
        "allowed_boards": list(settings.ALLOWED_BOARDS),
        "allowed_standards": list(settings.ALLOWED_STANDARDS),
        "allowed_mediums": list(settings.ALLOWED_MEDIUMS),
        "tesseract_configured": bool(settings.TESSERACT_CMD),
        "ai_status": get_ai_status_snapshot(),
    }


@router.get("/answers", dependencies=[Depends(require_admin)])
def list_admin_answers(
    status: str = "all",
    board: str = "",
    standard: str = "",
    medium: str = "",
    subject: str = "",
    search: str = "",
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """Admin Answer Management: inspect questions, missing/unverified/AI-assisted/verified answers."""
    from sqlalchemy import or_
    from app.models import QuestionAnswer

    q = db.query(Question).filter(Question.generated_for_student_id.is_(None))
    if board:
        q = q.filter(Question.board == board)
    if standard:
        q = q.filter(Question.standard == standard)
    if medium:
        q = q.filter(Question.medium == medium)
    if subject:
        q = q.filter(func.lower(Question.subject) == subject.strip().lower())
    if search.strip():
        like = f"%{search.strip()}%"
        q = q.filter(or_(Question.question_text.ilike(like), Question.correct_answer.ilike(like)))

    st = (status or "all").strip().lower()
    if st == "missing":
        q = q.filter(or_(Question.correct_answer.is_(None), func.trim(Question.correct_answer) == ""))
    elif st == "unverified":
        q = q.filter(Question.verification_status.in_(["Answer unavailable", "Unverified"]))
    elif st == "ai_assisted":
        q = q.filter(Question.verification_status.in_(["AI-generated suggested answer", "AI-Assisted", "AI Generated Answer"]))
    elif st == "verified":
        q = q.filter(Question.verification_status.in_(["Officially verified", "Teacher/guide verified", "Multiple-source cross-checked", "Verified Official", "Verified Educational Source", "Official Answer Key", "Textbook Verified Answer"]))

    total = q.count()
    rows = q.order_by(Question.id.desc()).limit(max(1, min(limit, 200))).all()
    qids = [r.id for r in rows]
    qa_map = {
        qa.question_id: qa
        for qa in (db.query(QuestionAnswer).filter(QuestionAnswer.question_id.in_(qids)).all() if qids else [])
    }

    summary = {
        "total_questions": db.query(Question).filter(Question.generated_for_student_id.is_(None)).count(),
        "verified_official": db.query(Question).filter(Question.verification_status.in_(["Officially verified", "Multiple-source cross-checked", "Verified Official", "Official Answer Key", "Textbook Verified Answer"])).count(),
        "verified_edu_source": db.query(Question).filter(Question.verification_status.in_(["Teacher/guide verified", "Verified Educational Source"])).count(),
        "ai_assisted": db.query(Question).filter(Question.verification_status.in_(["AI-generated suggested answer", "AI-Assisted", "AI Generated Answer"])).count(),
        "missing_answers": db.query(Question).filter(or_(Question.correct_answer.is_(None), func.trim(Question.correct_answer) == "")).count(),
    }

    return {
        "summary": summary,
        "total": total,
        "items": [
            {
                "question_id": r.id,
                "board": r.board,
                "standard": r.standard,
                "medium": r.medium,
                "subject": r.subject,
                "chapter_number": r.chapter_number,
                "chapter_name": r.chapter_name,
                "question_number": r.question_number,
                "question_type": r.question_type,
                "question_category": r.question_category,
                "marks": r.marks,
                "exam_year": r.exam_year,
                "question_text": r.question_text,
                "options": r.options,
                "correct_answer": (qa_map[r.id].answer_text if r.id in qa_map else (r.correct_answer or "")),
                "explanation": (qa_map[r.id].explanation if r.id in qa_map else (r.explanation or "")),
                "marking_scheme": (qa_map[r.id].marking_scheme if r.id in qa_map else (r.marking_scheme or "")),
                "answer_source_type": (qa_map[r.id].answer_source_type if r.id in qa_map else (getattr(r, "answer_source_type", "unavailable") or "unavailable")),
                "answer_source_label": (qa_map[r.id].answer_source_label if r.id in qa_map else ""),
                "answer_source_url": (qa_map[r.id].answer_source_url if r.id in qa_map else r.answer_source_url),
                "verification_status": (qa_map[r.id].verification_status if r.id in qa_map else (r.verification_status or "Unverified")),
                "extraction_confidence": float(qa_map[r.id].extraction_confidence if r.id in qa_map else (getattr(r, "extraction_confidence", 0.0) or 0.0)),
                "is_approved": (qa_map[r.id].is_approved if r.id in qa_map else None),
            }
            for r in rows
        ],
    }


@router.put("/answers/{question_id}", dependencies=[Depends(require_admin)])
def update_admin_answer(
    question_id: int,
    payload: dict,
    db: Session = Depends(get_db),
):
    """Manually add or correct an authoritative answer without re-uploading the textbook."""
    from app.services.answer_retrieval import (
        upsert_question_answer,
        validate_answer_for_question,
    )

    q = db.query(Question).filter(Question.id == question_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Question not found.")

    answer_text = str(payload.get("answer_text") or "").strip()
    ok, cleaned, reason = validate_answer_for_question(q, answer_text)
    if not ok:
        raise HTTPException(status_code=422, detail=f"Answer rejected by mismatch validator: {reason}")

    qa = upsert_question_answer(
        db=db,
        question=q,
        answer_text=cleaned,
        explanation=str(payload.get("explanation") or ""),
        marking_scheme=str(payload.get("marking_scheme") or ""),
        answer_source_type=str(payload.get("answer_source_type") or "admin_manual"),
        answer_source_url=payload.get("answer_source_url") or None,
        answer_source_label=str(payload.get("answer_source_label") or "Admin Verified"),
        verification_status=str(payload.get("verification_status") or "Verified Official"),
        extraction_confidence=float(payload.get("extraction_confidence") or 1.0),
        match_method="admin_manual_edit",
        is_approved=True,
        reviewed_by="admin",
        log_status="manual_edit",
        log_details="Admin updated verified answer directly.",
        commit=True,
    )
    return {"question_id": q.id, "answer_text": qa.answer_text, "verification_status": qa.verification_status}


@router.post("/answers/{question_id}/approve", dependencies=[Depends(require_admin)])
def approve_or_reject_answer(
    question_id: int,
    payload: dict,
    db: Session = Depends(get_db),
):
    """Approve or reject an AI-Assisted answer."""
    from app.models import AnswerExtractionLog, QuestionAnswer
    from app.services.answer_retrieval import LABEL_EDU_SOURCE, LABEL_UNVERIFIED

    q = db.query(Question).filter(Question.id == question_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Question not found.")
    qa = db.query(QuestionAnswer).filter(QuestionAnswer.question_id == question_id).first()
    if not qa:
        raise HTTPException(status_code=404, detail="No answer record found for this question.")

    approve = bool(payload.get("approve", True))
    if approve:
        qa.is_approved = True
        qa.verification_status = LABEL_EDU_SOURCE if qa.answer_source_type != "official_key" else "Verified Official"
        qa.extraction_confidence = max(float(qa.extraction_confidence or 0.0), 0.90)
        q.verification_status = qa.verification_status
        q.answer_classification = qa.verification_status
        q.extraction_confidence = qa.extraction_confidence
        log_st = "approved"
    else:
        qa.is_approved = False
        qa.answer_text = ""
        qa.verification_status = LABEL_UNVERIFIED
        qa.extraction_confidence = 0.0
        q.correct_answer = ""
        q.verification_status = LABEL_UNVERIFIED
        q.answer_classification = LABEL_UNVERIFIED
        q.extraction_confidence = 0.0
        log_st = "rejected"

    qa.reviewed_by = "admin"
    db.add(
        AnswerExtractionLog(
            question_id=q.id,
            pdf_id=q.pdf_id,
            strategy="admin_review",
            status=log_st,
            confidence=qa.extraction_confidence,
            details=str(payload.get("notes") or f"Admin {log_st} answer."),
        )
    )
    db.commit()
    return {"question_id": q.id, "approved": approve, "verification_status": qa.verification_status}


@router.post("/answers/reprocess", dependencies=[Depends(require_admin)])
def reprocess_answers(db: Session = Depends(get_db)):
    """Run validation + mismatch repair + grammar solver across all questions safely."""
    from app.services.answer_retrieval import repair_existing_answer_mappings

    stats = repair_existing_answer_mappings(db)
    return {"status": "completed", "stats": stats}


@router.get("/answers/logs", dependencies=[Depends(require_admin)])
def get_answer_logs(limit: int = 50, db: Session = Depends(get_db)):
    from app.models import AnswerExtractionLog

    rows = (
        db.query(AnswerExtractionLog)
        .order_by(AnswerExtractionLog.created_at.desc())
        .limit(max(1, min(limit, 200)))
        .all()
    )
    return [
        {
            "id": r.id,
            "question_id": r.question_id,
            "pdf_id": r.pdf_id,
            "strategy": r.strategy,
            "status": r.status,
            "confidence": r.confidence,
            "source_url": r.source_url,
            "details": r.details,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/answers/discover-guides", dependencies=[Depends(require_admin)])
def discover_guide_answer_keys(db: Session = Depends(get_db)):
    """Discover real TN State Board public-exam answer keys & guides from Padasalai, KalviKadal, Tnkalvi, and SamacheerKalvi.guru."""
    from app.services.guide_answer_fetcher import discover_tn_guide_answer_keys

    return discover_tn_guide_answer_keys(db)


@router.post("/answers/fetch-keys", dependencies=[Depends(require_admin)])
def trigger_fetch_separate_answer_keys(
    standard: str = "10th",
    subject: str = "Tamil",
    medium: str = "Tamil",
    exam_year: str = "2025",
    db: Session = Depends(get_db),
):
    """Independently search, download, parse, and match external answer-key PDFs/HTML for a specific TN exam paper."""
    from app.services.guide_answer_fetcher import fetch_and_match_external_answer_keys

    return fetch_and_match_external_answer_keys(
        db=db,
        standard=standard,
        subject=subject,
        medium=medium,
        exam_year=exam_year,
    )


@router.post("/answers/reprocess-unavailable", dependencies=[Depends(require_admin)])
def trigger_reprocess_unavailable_answers(db: Session = Depends(get_db)):
    """Reprocess unanswered English grammar/word-formation items without creating duplicates."""
    from app.services.answer_retrieval import (
        LABEL_AI_ASSISTED,
        LABEL_UNVERIFIED,
        solve_grammar_transformation,
        upsert_question_answer,
    )

    eng_qs = (
        db.query(Question)
        .filter(
            Question.board == "Tamil Nadu State Board",
            Question.subject == "English",
            Question.verification_status.in_([LABEL_UNVERIFIED, "Unverified", ""]),
        )
        .all()
    )
    solved_cnt = 0
    for q in eng_qs:
        solved = solve_grammar_transformation(q.question_text or "")
        if solved:
            ans_t, expl_t = solved
            upsert_question_answer(
                db=db,
                question=q,
                answer_text=ans_t,
                explanation=expl_t,
                answer_source_type="ai_assisted",
                answer_source_label="Rule-Based English Grammar Solver (AI-generated suggested answer)",
                verification_status=LABEL_AI_ASSISTED,
                extraction_confidence=0.90,
                match_method="rule_based_english_solver",
                log_status="ok",
                commit=False,
            )
            solved_cnt += 1
    db.commit()
    return {"reprocessed_english_questions": len(eng_qs), "solved_deterministically": solved_cnt}


@router.get("/extraction-validation", dependencies=[Depends(require_admin)])
def get_extraction_validation_report(db: Session = Depends(get_db)):
    """Per-paper PYQ extraction validation report: stored, missing Q#s, duplicates, marks validation."""
    papers = (
        db.query(PDFDocument)
        .filter(
            PDFDocument.board == "Tamil Nadu State Board",
            PDFDocument.material_category == "previous_year",
            PDFDocument.archived == False,  # noqa: E712
            PDFDocument.status == "Completed",
        )
        .order_by(PDFDocument.exam_year.desc(), PDFDocument.standard, PDFDocument.subject)
        .all()
    )
    report = []
    for p in papers:
        qs = db.query(Question).filter(Question.pdf_id == p.id).all()
        qnos = sorted({int(q.question_number) for q in qs if str(q.question_number or "").isdigit()})
        max_q = max(qnos) if qnos else 0
        missing = [n for n in range(1, max_q + 1) if n not in qnos] if max_q else []
        marks_dist: dict[str, int] = {}
        needs_rev = 0
        for q in qs:
            mk = str(q.marks or 1)
            marks_dist[mk] = marks_dist.get(mk, 0) + 1
            if (q.encoding_status or "valid") == "needs_review":
                needs_rev += 1
        seen_q = set()
        dups = 0
        for q in qs:
            k = (q.question_text or "").strip().lower()[:100]
            if k in seen_q:
                dups += 1
            else:
                seen_q.add(k)
        report.append({
            "pdf_id": p.id,
            "standard": p.standard,
            "medium": p.medium,
            "subject": p.subject,
            "exam_year": p.exam_year,
            "filename": p.filename,
            "total_stored": len(qs),
            "max_question_number": max_q,
            "missing_question_numbers": missing,
            "duplicate_count": dups,
            "needs_review": needs_rev,
            "marks_distribution": marks_dist,
            "marks_validation_status": "ok" if (len(qs) > 0 and max_q > 0 and len(missing) <= 2) else "review_required",
        })
    return {"total_papers": len(report), "papers": report}


@router.get("/quality-report", dependencies=[Depends(require_admin)])
def get_content_quality_report(db: Session = Depends(get_db)):
    """Live TN State Board data quality telemetry: duplicates, incomplete Qs, merged Qs, missing answers, encoding status."""
    import re as _re
    from sqlalchemy import func as _func

    active_qs = (
        db.query(Question)
        .join(PDFDocument, Question.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.archived == False,  # noqa: E712
            PDFDocument.status == "Completed",
            PDFDocument.board == "Tamil Nadu State Board",
        )
        .all()
    )
    total = len(active_qs)
    seen_keys: set[tuple] = set()
    dup_cnt = 0
    half_cut_cnt = 0
    merged_cnt = 0
    tamil_in_eng_cnt = 0
    unavailable_ans_cnt = 0
    by_ver: dict[str, int] = {}
    by_enc: dict[str, int] = {}

    for q in active_qs:
        qt = (q.question_text or "").strip()
        k = (q.standard, q.medium, (q.subject or "").lower(), _re.sub(r"\s+", " ", qt.lower())[:160])
        if k in seen_keys:
            dup_cnt += 1
        else:
            seen_keys.add(k)
        if qt and qt[0].islower() and not _re.match(r"^(?:[xyzabcmnpqk]\s*[=+\-*^<>\(]|let\s+|def\s+|str|print|α|β|γ|θ|λ|μ|π|σ|ω|sin|cos|tan|log|f\(|g\()", qt) and not _re.search(r"[\u0B80-\u0BFF]", qt[:3]):
            half_cut_cnt += 1
        if _re.search(r"\b(?:PART|SECTION|பகுதி|பிரிவு)\s*[-–—:]?\s*(?:[IVX1-5]|[A-E])\b", qt, _re.I):
            merged_cnt += 1
        if q.medium == "English" and q.subject not in ("Tamil", "General") and (q.encoding_status or "valid") != "needs_review" and _re.search(r"[\u0B80-\u0BFF]", qt):
            tamil_in_eng_cnt += 1
        vs = q.verification_status or "Answer unavailable"
        by_ver[vs] = by_ver.get(vs, 0) + 1
        if vs in ("Unverified", "Answer unavailable") or not (q.correct_answer or "").strip():
            unavailable_ans_cnt += 1
        es = q.encoding_status or "valid"
        by_enc[es] = by_enc.get(es, 0) + 1

    return {
        "board": "Tamil Nadu State Board",
        "total_questions": total,
        "duplicate_count": dup_cnt,
        "duplicate_groups": dup_cnt,
        "incomplete_half_cut_count": half_cut_cnt,
        "incomplete_questions": half_cut_cnt,
        "merged_section_count": merged_cnt,
        "merged_header_questions": merged_cnt,
        "tamil_mixed_in_english_count": tamil_in_eng_cnt,
        "unavailable_answers_count": unavailable_ans_cnt,
        "verification_breakdown": by_ver,
        "answer_status_counts": by_ver,
        "encoding_breakdown": by_enc,
        "encoding_needs_review": by_enc.get("needs_review", 0),
        "guide_links_discovered": db.query(ExternalResource).filter(ExternalResource.source_classification == "guide_reference").count(),
    }


@router.get("/ai-generation/status", dependencies=[Depends(require_admin)])
def get_ai_generation_status(db: Session = Depends(get_db)):
    from app.services.ai_batch_generator import get_generation_dashboard_status
    return get_generation_dashboard_status(db)


@router.post("/ai-generation/test-connection", dependencies=[Depends(require_admin)])
def test_ai_generation_connection():
    from app.services.ai_batch_generator import verify_gemini_connection
    return verify_gemini_connection()


@router.post("/ai-generation/start", dependencies=[Depends(require_admin)])
def start_ai_generation_batch(payload: dict):
    from app.services.ai_batch_generator import start_batch_background
    limit_raw = payload.get("limit")
    limit = int(limit_raw) if limit_raw not in (None, "", 0, "all") else None
    mode = str(payload.get("mode") or ("all" if limit is None else "batch"))
    return start_batch_background(
        limit=limit,
        standard=str(payload.get("standard") or ""),
        medium=str(payload.get("medium") or ""),
        subject=str(payload.get("subject") or ""),
        chapter_id=int(payload["chapter_id"]) if payload.get("chapter_id") else None,
        mode=mode,
        delay_seconds=max(0.5, float(payload.get("delay_seconds") or 4.0)),
    )


@router.post("/ai-generation/pause", dependencies=[Depends(require_admin)])
def pause_ai_generation_batch():
    from app.services.ai_batch_generator import pause_batch
    return pause_batch()


@router.post("/ai-generation/resume", dependencies=[Depends(require_admin)])
def resume_ai_generation_batch():
    from app.services.ai_batch_generator import start_batch_background
    return start_batch_background(mode="resume", delay_seconds=4.0)


@router.get("/pyq-recovery/status", dependencies=[Depends(require_admin)])
def get_pyq_recovery_status(db: Session = Depends(get_db)):
    from app.services.pyq_answer_recovery import get_eligible_pyq_query, load_recovery_state
    return {
        "eligible_pyqs": get_eligible_pyq_query(db).count(),
        "state": load_recovery_state(),
    }


@router.post("/pyq-recovery/index-chunks", dependencies=[Depends(require_admin)])
def index_missing_textbook_chunks(payload: dict = {}, db: Session = Depends(get_db)):
    from app.services.pyq_answer_recovery import index_textbook_pdf_chunks
    subj = str((payload or {}).get("subject") or "").strip()
    std = str((payload or {}).get("standard") or "").strip()
    force = bool((payload or {}).get("force", False))
    q = db.query(PDFDocument).filter(PDFDocument.material_category == "textbook", PDFDocument.status == "Completed")
    if subj:
        q = q.filter(func.lower(PDFDocument.subject) == subj.lower())
    if std:
        q = q.filter(PDFDocument.standard == std)
    docs = q.all()
    indexed = {}
    for p in docs:
        cnt = index_textbook_pdf_chunks(db, p, force=force)
        if cnt > 0:
            indexed[p.filename] = cnt
    return {"pdfs_scanned": len(docs), "pdfs_indexed": len(indexed), "chunks_created": sum(indexed.values()), "details": indexed}


@router.post("/pyq-recovery/start", dependencies=[Depends(require_admin)])
def start_pyq_recovery(payload: dict):
    import threading
    from app.services.pyq_answer_recovery import run_pyq_recovery_batch
    batch_size = int(payload.get("batch_size") or 10)
    if batch_size not in (10, 25, 50) and not (1 <= batch_size <= 100):
        raise HTTPException(status_code=400, detail="batch_size must be 10, 25, or 50.")
    kwargs = {
        "batch_size": batch_size,
        "standard": str(payload.get("standard") or ""),
        "medium": str(payload.get("medium") or ""),
        "subject": str(payload.get("subject") or ""),
        "resume": bool(payload.get("resume", False)),
        "delay_seconds": max(1.0, float(payload.get("delay_seconds") or 2.5)),
    }
    threading.Thread(target=run_pyq_recovery_batch, kwargs=kwargs, daemon=True).start()
    return {"started": True, "message": "Textbook-based PYQ recovery started.", **kwargs}


@router.post("/pyq-recovery/pause", dependencies=[Depends(require_admin)])
def pause_pyq_recovery_endpoint():
    from app.services.pyq_answer_recovery import pause_pyq_recovery
    return pause_pyq_recovery()
