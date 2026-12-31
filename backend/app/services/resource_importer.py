import asyncio
import hashlib
import logging
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import func
from sqlalchemy.orm import Session

import app.database as app_db
from app.ai.context import ExecutionContext
from app.ai.supervisor import Supervisor
from app.config import settings
from app.models import (
    Chapter,
    ExternalResource,
    ImportJob,
    PDFDocument,
    Question,
    TextbookChunk,
)
from app.schemas import normalize_subject
from app.services.external_research import (
    discover_official_resources,
    download_resource_to_file,
    is_non_academic_resource,
    safe_extract_pdfs_from_zip,
)
from app.services.pdf_parser import parse_pdf_document

logger = logging.getLogger(__name__)

# Track running background job tasks to prevent duplicate concurrent fetches for the same selection
_ACTIVE_JOBS: dict[str, int] = {}


def current_academic_year() -> str:
    now = datetime.now(timezone.utc)
    start_year = now.year if now.month >= 4 else now.year - 1
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _selection_key(board: str, standard: str, medium: str, subject: str, category: str = "all") -> str:
    norm_s = normalize_subject(subject) or "ALL"
    return f"{board}|{standard}|{medium}|{norm_s.lower()}|{category.strip().lower()}"


def recover_stale_import_jobs(db: Optional[Session] = None) -> int:
    """
    On startup, mark stale in-progress ImportJob rows not tracked in _ACTIVE_JOBS as Failed
    so jobs interrupted by a server restart never spin forever in the UI.
    """
    owns_session = db is None
    sess = db if db is not None else app_db.SessionLocal()
    try:
        active_ids = set(_ACTIVE_JOBS.values())
        stale_jobs = (
            sess.query(ImportJob)
            .filter(ImportJob.status.in_(["Pending", "Discovering", "Downloading", "Processing"]))
            .all()
        )
        recovered = 0
        now = _utc_now()
        for job in stale_jobs:
            if job.id in active_ids:
                continue
            job.status = "Failed"
            job.progress_percent = 100
            job.current_step = "Server restarted during job"
            job.error_message = (job.error_message or "Server restarted during job; safe to retry.")[:900]
            job.updated_at = now
            recovered += 1
        if recovered:
            sess.commit()
            logger.info("Recovered %d stale in-progress ImportJob row(s) on startup.", recovered)
        return recovered
    finally:
        if owns_session:
            sess.close()


def is_selection_fresh(
    db: Session,
    board: str,
    standard: str,
    medium: str,
    subject: str,
    max_age_seconds: Optional[int] = None,
) -> tuple[bool, Optional[datetime]]:
    """Return (is_fresh, last_checked_at) strictly scoped to (board, standard, medium, normalized subject)."""
    ttl = max_age_seconds if max_age_seconds is not None else settings.RESOURCE_FRESHNESS_SECONDS
    norm_subj = normalize_subject(subject)
    subj_low = norm_subj.lower()
    latest_ext = (
        db.query(ExternalResource.last_checked_at)
        .filter(
            ExternalResource.board == board,
            ExternalResource.standard == standard,
            ExternalResource.medium == medium,
            func.lower(ExternalResource.subject) == subj_low,
            ExternalResource.validation_status != "rejected",
            ExternalResource.last_checked_at.isnot(None),
        )
        .order_by(ExternalResource.last_checked_at.desc())
        .first()
    )
    latest_pdf = (
        db.query(PDFDocument.last_checked_at)
        .filter(
            PDFDocument.board == board,
            PDFDocument.standard == standard,
            PDFDocument.medium == medium,
            func.lower(PDFDocument.subject) == subj_low,
            PDFDocument.validation_status != "rejected",
            PDFDocument.last_checked_at.isnot(None),
        )
        .order_by(PDFDocument.last_checked_at.desc())
        .first()
    )
    ts_candidates = [x[0] for x in (latest_ext, latest_pdf) if x and x[0] is not None]
    if not ts_candidates:
        return False, None
    latest = max(
        t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)
        for t in ts_candidates
    )
    fresh = (_utc_now() - latest) <= timedelta(seconds=ttl)
    return fresh, latest


def upsert_discovered_resource(db: Session, item: dict) -> ExternalResource:
    """Idempotently store a discovered external resource record."""
    now = _utc_now()
    norm_subj = normalize_subject(item.get("subject", "General")) or "General"
    existing = (
        db.query(ExternalResource)
        .filter(
            ExternalResource.board == item["board"],
            ExternalResource.standard == item["standard"],
            ExternalResource.source_url == item["source_url"],
        )
        .first()
    )
    if existing:
        existing.last_checked_at = now
        # Never overwrite an already-imported resource's subject/title with a different subject
        # (e.g. combined booklets like HSE2_2026_Q.pdf shared by Physics & Chemistry!)
        can_update_identity = True
        if existing.imported_pdf_id:
            linked_pdf = db.query(PDFDocument.subject).filter(PDFDocument.id == existing.imported_pdf_id).first()
            if linked_pdf and norm_subj and (linked_pdf[0] or "").strip().lower() != norm_subj.lower():
                can_update_identity = False
        if can_update_identity:
            if norm_subj and norm_subj != "General":
                existing.subject = norm_subj
            if item.get("title"):
                existing.title = item["title"][:300]
        if item.get("marking_scheme_url"):
            existing.marking_scheme_url = item["marking_scheme_url"]
        if item.get("exam_year"):
            existing.exam_year = item["exam_year"]
        if item.get("material_category"):
            existing.material_category = item["material_category"]
        return existing

    rec = ExternalResource(
        board=item["board"],
        standard=item["standard"],
        medium=item.get("medium", "English"),
        academic_year=item.get("academic_year", current_academic_year()),
        exam_year=item.get("exam_year"),
        subject=norm_subj,
        title=item["title"][:300],
        source_domain=item["source_domain"][:120],
        source_url=item["source_url"][:600],
        marking_scheme_url=item.get("marking_scheme_url"),
        source_classification=item.get("source_classification", "official"),
        material_category=item.get("material_category", "textbook"),
        resource_type=item.get("resource_type", "pdf"),
        last_checked_at=now,
        validation_status=item.get("validation_status", "discovered"),
        review_reason=item.get("review_reason", ""),
    )
    db.add(rec)
    db.flush()
    return rec


def process_pdf_into_db(
    pdf_doc: PDFDocument,
    file_path: Path,
    db: Session,
    target_subject: Optional[str] = None,
    extract_toc: bool = False,
    max_pages: Optional[int] = None,
    parse_meta_out: Optional[dict] = None,
) -> tuple[int, int, int]:
    """
    Parse a PDF file and idempotently replace its derived chapters, chunks, and questions.
    Returns (questions_count, chapters_count, chunks_count).
    If parse_meta_out dict is provided, populates {truncated, pages_parsed, total_pages}.
    """
    pdf_doc.status = "Processing"
    pdf_doc.processing_error = ""
    db.commit()

    is_syllabus = pdf_doc.material_category == "syllabus"
    is_textbook = pdf_doc.material_category == "textbook"

    try:
        parsed = parse_pdf_document(
            file_path,
            pdf_doc.chapter_name,
            medium=pdf_doc.medium or "English",
            target_subject=target_subject,
            max_pages=max_pages,
            extract_toc=extract_toc or is_textbook,
            skip_questions=is_syllabus,
        )
    except Exception as exc:
        pdf_doc.status = "Failed"
        pdf_doc.processing_error = str(exc)[:900]
        pdf_doc.validation_status = "needs_review"
        pdf_doc.review_reason = f"Extraction failed: {exc}"[:500]
        db.commit()
        return 0, 0, 0

    if parse_meta_out is not None:
        pages_parsed = parsed.pages_parsed or (min(parsed.total_pages, max_pages) if max_pages else parsed.total_pages)
        is_trunc = bool(parsed.truncated or (max_pages and parsed.total_pages > max_pages))
        parse_meta_out.update({
            "filename": pdf_doc.filename,
            "pages_parsed": pages_parsed,
            "total_pages": parsed.total_pages,
            "truncated": is_trunc,
        })
        if is_trunc:
            logger.warning(
                "Large PDF truncated during extraction: %s (parsed %d/%d pages, max_pages=%s)",
                pdf_doc.filename,
                pages_parsed,
                parsed.total_pages,
                max_pages,
            )

    if not parsed.raw_text.strip():
        pdf_doc.status = "NeedsReview"
        pdf_doc.validation_status = "needs_review"
        pdf_doc.review_reason = (
            f"No matching text found for subject '{target_subject}'."
            if target_subject
            else "PDF contained no extractable text."
        )
        pdf_doc.total_pages = parsed.total_pages
        pdf_doc.extraction_timestamp = _utc_now()
        db.commit()
        return 0, 0, 0

    # Replace derived records inside transaction only after successful parse
    db.query(Question).filter(Question.pdf_id == pdf_doc.id).delete()
    db.query(TextbookChunk).filter(TextbookChunk.pdf_id == pdf_doc.id).delete()
    db.query(Chapter).filter(Chapter.pdf_id == pdf_doc.id).delete()
    db.flush()

    pdf_doc.total_pages = parsed.total_pages
    pdf_doc.extracted_char_count = len(parsed.raw_text)
    pdf_doc.ocr_used = parsed.ocr_used
    pdf_doc.processing_error = ""
    pdf_doc.extraction_timestamp = _utc_now()

    # Determine chapter records (real TOC chapters for multi-chapter textbooks, else single doc chapter)
    created_chapters: list[Chapter] = []
    chapter_page_ranges: list[tuple[Chapter, int, Optional[int]]] = []
    if is_textbook and parsed.toc_chapters and len(parsed.toc_chapters) >= 2:
        seen_cnums: set[int] = set()
        kept_toc = []
        for ch_info in parsed.toc_chapters[:30]:
            if ch_info.chapter_number in seen_cnums:
                continue
            seen_cnums.add(ch_info.chapter_number)
            ch_rec = Chapter(
                pdf_id=pdf_doc.id,
                board=pdf_doc.board,
                standard=pdf_doc.standard,
                medium=pdf_doc.medium,
                academic_year=pdf_doc.academic_year,
                subject=pdf_doc.subject,
                chapter_number=ch_info.chapter_number,
                chapter_name=ch_info.chapter_name[:250],
                topics=[],
                summary=f"Extracted from official TOC (pages {ch_info.start_page}-{ch_info.end_page or 'end'}).",
            )
            db.add(ch_rec)
            created_chapters.append(ch_rec)
            kept_toc.append(ch_info)
        db.flush()
        for ch_rec, ch_info in zip(created_chapters, kept_toc):
            chapter_page_ranges.append((ch_rec, ch_info.start_page, ch_info.end_page))
    else:
        ch_rec = Chapter(
            pdf_id=pdf_doc.id,
            board=pdf_doc.board,
            standard=pdf_doc.standard,
            medium=pdf_doc.medium,
            academic_year=pdf_doc.academic_year,
            subject=pdf_doc.subject,
            chapter_number=pdf_doc.chapter_number,
            chapter_name=pdf_doc.chapter_name,
            topics=parsed.topics,
            summary=parsed.summary,
        )
        db.add(ch_rec)
        db.flush()
        created_chapters.append(ch_rec)
        chapter_page_ranges.append((ch_rec, 1, None))

    primary_chapter = created_chapters[0]

    def _resolve_chapter(page_num: int, text_hint: str = "") -> Chapter:
        if len(chapter_page_ranges) == 1:
            return primary_chapter
        # 1. Exact page-range match against extracted TOC ranges
        for ch_rec, sp, ep in chapter_page_ranges:
            if page_num >= sp and (ep is None or page_num <= ep):
                return ch_rec
        # 2. Fallback: title keyword match
        low_hint = (text_hint or "").lower()
        if low_hint:
            for ch_rec, _, _ in chapter_page_ranges:
                name_low = (ch_rec.chapter_name or "").strip().lower()
                if len(name_low) >= 4 and name_low in low_hint:
                    return ch_rec
        return primary_chapter

    for ch in parsed.chunks[:250]:
        target_ch = _resolve_chapter(int(ch.get("page_number") or 1), f"{ch.get('topic', '')} {ch.get('content', '')[:160]}")
        db.add(
            TextbookChunk(
                pdf_id=pdf_doc.id,
                chapter_id=target_ch.id,
                board=pdf_doc.board,
                standard=pdf_doc.standard,
                medium=pdf_doc.medium,
                subject=pdf_doc.subject,
                chapter_number=target_ch.chapter_number,
                chunk_index=ch["chunk_index"],
                topic=ch["topic"],
                content=ch["content"],
            )
        )

    # Strictly preserve material category provenance (SQP -> sample_paper, real PYQ -> previous_year!)
    is_sample_paper = (
        pdf_doc.material_category == "sample_paper"
        or bool(pdf_doc.source_url and ("/sqp/" in pdf_doc.source_url.lower() or "-sqp" in pdf_doc.filename.lower()))
    )
    is_pyq = (
        not is_sample_paper
        and (
            pdf_doc.material_category == "previous_year"
            or "dge" in (pdf_doc.source_domain or "").lower()
            or "tnegadge" in (pdf_doc.source_domain or "").lower()
        )
    )

    # Infer accurate exam_year from source_url (e.g. ClassX_2024_25 -> 2024-25) before falling back to academic_year
    url_yr_m = re.search(r"(20\d{2})[_\-]((?:20)?\d{2})\b", pdf_doc.source_url or "")
    inferred_url_year = f"{url_yr_m.group(1)}-{url_yr_m.group(2)[-2:]}" if url_yr_m else None
    if not inferred_url_year:
        yr_single_m = re.search(r"\b(20\d{2})\b", f"{pdf_doc.source_url or ''} {pdf_doc.filename or ''}")
        if yr_single_m:
            inferred_url_year = yr_single_m.group(1)

    if is_sample_paper or is_pyq:
        if inferred_url_year and (not pdf_doc.exam_year or len(pdf_doc.exam_year) == 4 and len(inferred_url_year) > 4):
            pdf_doc.exam_year = inferred_url_year

    for q in parsed.questions:
        if is_sample_paper:
            q_cat = "sample_paper"
            q_yr = pdf_doc.exam_year or inferred_url_year or q.exam_year or pdf_doc.academic_year
        elif is_pyq:
            q_cat = "previous_year"
            q_yr = pdf_doc.exam_year or inferred_url_year or q.exam_year or pdf_doc.academic_year
        else:
            q_cat = q.question_category or "textbook"
            q_yr = q.exam_year

        enc_stat = getattr(q, "encoding_status", "valid") or "valid"
        ext_issues = getattr(q, "extraction_issues", "") or ""
        orig_qt = getattr(q, "original_question_text", "") or q.question_text
        if enc_stat == "needs_review":
            ver_status = "Answer unavailable"
            ans_src = "unavailable"
        else:
            ver_status = "Officially verified answer" if (q.correct_answer or "").strip() else "Answer unavailable"
            ans_src = "pdf_answer_key" if (q.correct_answer or "").strip() else "unavailable"

        q_ch = _resolve_chapter(int(q.page_number or 1), f"{q.topic} {q.question_text[:120]}")
        db.add(
            Question(
                pdf_id=pdf_doc.id,
                chapter_id=q_ch.id,
                board=pdf_doc.board,
                standard=pdf_doc.standard,
                medium=pdf_doc.medium,
                academic_year=pdf_doc.academic_year,
                subject=pdf_doc.subject,
                chapter_number=q_ch.chapter_number,
                chapter_name=q_ch.chapter_name,
                question_number=q.question_number,
                page_number=q.page_number,
                is_math=q.is_math,
                question_category=q_cat,
                exam_year=q_yr,
                topic=q.topic,
                question_type=q.question_type,
                marks=q.marks,
                question_text=q.question_text,
                original_question_text=orig_qt,
                options=q.options,
                correct_answer=q.correct_answer,
                marking_scheme=q.marking_scheme,
                keywords=q.keywords,
                explanation=q.explanation,
                answer_source=ans_src,
                answer_source_url=pdf_doc.source_url,
                answer_source_name=pdf_doc.source_domain or pdf_doc.source_origin or "TN State Board PDF",
                verification_status=ver_status,
                encoding_status=enc_stat,
                extraction_issues=ext_issues,
                last_checked_at=_utc_now(),
                source_type="pdf_extracted",
            )
        )

    pdf_doc.status = "Completed"
    nr_cnt = getattr(parsed, "needs_review_count", 0) or 0
    if len(parsed.questions) == 0:
        if is_syllabus and len(created_chapters) > 0 and parsed.raw_text.strip():
            pdf_doc.validation_status = "verified"
            pdf_doc.review_reason = ""
        else:
            pdf_doc.validation_status = "needs_review"
            pdf_doc.review_reason = "No questions could be extracted from this PDF; manual review recommended."
    elif nr_cnt > 0:
        pdf_doc.validation_status = "needs_review"
        pdf_doc.review_reason = f"{nr_cnt} of {len(parsed.questions)} extracted question(s) flagged for encoding/text review (see source PDF)."
    else:
        pdf_doc.validation_status = "verified"
        pdf_doc.review_reason = ""
    db.commit()
    return len(parsed.questions), len(created_chapters), min(len(parsed.chunks), 250)


def _update_job(
    db: Session,
    job: ImportJob,
    *,
    status: Optional[str] = None,
    progress_percent: Optional[int] = None,
    current_step: Optional[str] = None,
    error_message: Optional[str] = None,
    result_summary: Optional[dict] = None,
):
    if status is not None:
        job.status = status
    if progress_percent is not None:
        job.progress_percent = max(0, min(100, progress_percent))
    if current_step is not None:
        job.current_step = current_step[:250]
    if error_message is not None:
        job.error_message = error_message[:950]
    if result_summary is not None:
        job.result_summary = result_summary
    job.updated_at = _utc_now()
    db.commit()


def _load_cached_candidates(
    db: Session,
    board: str,
    standard: str,
    medium: str,
    subject: str,
    category: str = "all",
    exam_year: Optional[str] = None,
) -> list[dict]:
    """
    Load already-discovered verified official URLs cached in external_resources so transient
    index DNS blips (e.g. emis3/apply1) do not block downloading known CloudFront/S3/CBSE PDFs.
    """
    q = db.query(ExternalResource).filter(
        ExternalResource.board == board,
        ExternalResource.standard == standard,
        ExternalResource.medium == medium,
        ExternalResource.validation_status != "rejected",
    )
    norm_s = normalize_subject(subject)
    if norm_s and norm_s.upper() != "ALL":
        q = q.filter(func.lower(ExternalResource.subject) == norm_s.lower())
    if category and category.lower() != "all":
        q = q.filter(ExternalResource.material_category == category.strip().lower())
    if exam_year:
        q = q.filter(ExternalResource.exam_year == exam_year)

    rows = (
        q.order_by(
            ExternalResource.imported_pdf_id.isnot(None),
            ExternalResource.last_checked_at.desc(),
            ExternalResource.id.desc(),
        )
        .limit(40)
        .all()
    )
    items: list[dict] = []
    for r in rows:
        u = r.source_url or ""
        if not u.lower().endswith((".pdf", ".zip")):
            continue
        if is_non_academic_resource(r.title, u):
            continue
        leaf = Path(urlparse(u).path).name.lower()
        is_combined = bool(
            r.material_category == "previous_year"
            and re.search(r"(?:hse[12]?|sslc|all[\s_\-]*subjects?|question[\s_\-]*paper|1200420241)", leaf, re.IGNORECASE)
        )
        items.append({
            "board": r.board,
            "standard": r.standard,
            "medium": r.medium,
            "academic_year": r.academic_year,
            "exam_year": r.exam_year,
            "subject": r.subject,
            "title": r.title,
            "source_domain": r.source_domain,
            "source_url": u,
            "marking_scheme_url": r.marking_scheme_url,
            "source_classification": r.source_classification,
            "material_category": r.material_category,
            "resource_type": "zip" if u.lower().endswith(".zip") else "pdf",
            "validation_status": r.validation_status,
            "is_combined_booklet": is_combined,
            "from_cached_fallback": True,
        })
    return items


async def run_resource_fetch_job(
    job_id: int,
    board: str,
    standard: str,
    medium: str,
    subject: str,
    category: str = "all",
    academic_year: str = "",
    exam_year: Optional[str] = None,
    max_files: int = 4,
    force_refresh: bool = False,
):
    """
    Execute the full async discovery -> download -> extract -> validate -> SQLite import pipeline
    orchestrated via the clean-room Supervisor (recording real agent_run_events traces).
    """
    db = app_db.SessionLocal()
    acad_year = academic_year.strip() or current_academic_year()
    norm_subject = normalize_subject(subject) or "ALL"
    sel_key = _selection_key(board, standard, medium, norm_subject, category)

    supervisor = Supervisor(
        max_rounds=settings.AI_MAX_ROUNDS,
        max_delegations=max(settings.AI_MAX_DELEGATIONS, 6),
        overall_timeout_s=max(settings.AI_OVERALL_TIMEOUT_S, 180.0),
        session_factory=lambda: app_db.SessionLocal(),
    )
    ctx = ExecutionContext(
        student_id=None,
        role="system",
        board=board,
        standard=standard,
        medium=medium,
        job_id=job_id,
    )

    try:
        job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
        if not job:
            return

        supervisor.record_event(
            "supervisor_agent",
            "ok",
            message=f"Queued official fetch pipeline for {board} {standard} {medium} {norm_subject} ({category})",
            metadata_json=ctx.redacted_dict(),
        )
        _update_job(
            db,
            job,
            status="Discovering",
            progress_percent=10,
            current_step=f"Searching official portals for {board} {standard} {medium} {norm_subject}...",
        )

        boards = ["Tamil Nadu State Board"]
        standards = ["10th", "11th", "12th"] if standard == "ALL" else [standard]

        all_candidates: list[dict] = []
        all_warnings: list[str] = []
        all_adapter_health: list[dict] = []
        queried_sources: list[str] = []
        cached_candidates_available = 0
        used_cached_fallback = False

        async def _research_task(_ctx: ExecutionContext, tdb: Session) -> dict:
            nonlocal cached_candidates_available, used_cached_fallback
            found: list[dict] = []
            warns: list[str] = []
            a_health: list[dict] = []
            q_sources: list[str] = []
            for brd in boards:
                for std in standards:
                    disc = await discover_official_resources(
                        board=brd,
                        standard=std,
                        medium=medium,
                        academic_year=acad_year,
                        subject=norm_subject,
                        category=category,
                        exam_year=exam_year,
                    )
                    warns.extend(disc.get("warnings", []))
                    for h in disc.get("adapter_health", []):
                        a_health.append(h)
                    for qs in disc.get("queried_sources", []):
                        if qs not in q_sources:
                            q_sources.append(qs)
                    for item in disc.get("resources", []):
                        if is_non_academic_resource(item.get("title", ""), item.get("source_url", "")):
                            continue
                        upsert_discovered_resource(tdb, item)
                        if item.get("resource_type") in ("pdf", "zip") or item.get("source_url", "").lower().endswith((".pdf", ".zip")):
                            found.append(item)
            tdb.commit()

            # Cached external_resources download fallback if live discovery returned 0 due to network/DNS errors!
            network_failed = any(h.get("status") in ("dns_error", "tls_error", "timeout", "http_error") for h in a_health)
            if not found:
                cached_pool: list[dict] = []
                for brd in boards:
                    for std in standards:
                        cached_pool.extend(
                            _load_cached_candidates(
                                tdb,
                                brd,
                                std,
                                medium,
                                norm_subject,
                                category=category,
                                exam_year=exam_year,
                            )
                        )
                cached_candidates_available = len(cached_pool)
                if network_failed and cached_pool:
                    found.extend(cached_pool)
                    used_cached_fallback = True
                    warns.append(f"Live index unreachable; falling back to {len(cached_pool)} cached official URL(s).")

            err_kinds = [h.get("error_kind") for h in a_health if h.get("status") in ("dns_error", "tls_error", "timeout", "http_error")]
            primary_err = err_kinds[0] if err_kinds else None
            r_status = "ok" if found and not network_failed else ("warning" if found and network_failed else ("error" if network_failed else "ok"))
            return {
                "status": r_status,
                "error_kind": primary_err,
                "source_domain": q_sources[0] if q_sources else None,
                "message": (
                    f"Discovered {len(found)} candidate(s) (cached_fallback={used_cached_fallback})"
                    + (f"; errors={sorted(set(err_kinds))}" if err_kinds else "")
                ),
                "metadata": {
                    "found_count": len(found),
                    "cached_fallback": used_cached_fallback,
                    "cached_candidates_available": cached_candidates_available,
                    "queried_sources": q_sources,
                },
                "found": found,
                "warnings": warns,
                "adapter_health": a_health,
                "queried_sources": q_sources,
            }

        research_out = await supervisor.delegate("research_agent", ctx, _research_task)
        all_candidates = list(research_out.get("found") or [])
        all_warnings.extend(research_out.get("warnings") or [])
        all_adapter_health = list(research_out.get("adapter_health") or [])
        queried_sources = list(research_out.get("queried_sources") or [])

        # Determine adapter failure summary accurately
        failed_adapters = [h for h in all_adapter_health if h.get("status") in ("dns_error", "tls_error", "timeout", "http_error")]
        failed_domains = sorted({h["domain"] for h in failed_adapters if h.get("domain")})
        primary_error_kind = failed_adapters[0]["error_kind"] if failed_adapters else None

        job.total_found = len(all_candidates)
        if not all_candidates:
            if failed_adapters:
                final_status = "SourceUnavailable"
                step = (
                    f"Official source(s) unavailable ({', '.join(failed_domains) or 'network error'} — {primary_error_kind}). "
                    "Please retry once network/DNS recovers."
                )
            else:
                final_status = "NoResults"
                step = "All queried official sources responded OK, but 0 matching documents were found."

            supervisor.record_event(
                "qa_audit_agent",
                "warning" if final_status == "NoResults" else "error",
                source_domain=failed_domains[0] if failed_domains else None,
                error_kind=primary_error_kind or "no_results",
                message=step,
            )
            _update_job(
                db,
                job,
                status=final_status,
                progress_percent=100,
                current_step=step,
                error_message=" | ".join(all_warnings[:3]) if all_warnings else "",
                result_summary={
                    "discovered": 0,
                    "imported": 0,
                    "skipped": 0,
                    "failed": len(failed_adapters),
                    "questions_extracted": 0,
                    "chapters_extracted": 0,
                    "warnings": all_warnings[:8],
                    "sources_checked": queried_sources,
                    "queried_sources": queried_sources,
                    "adapter_health": all_adapter_health,
                    "error_kind": primary_error_kind or ("no_results" if final_status == "NoResults" else "source_unavailable"),
                    "failed_domains": failed_domains,
                    "cached_candidates_available": cached_candidates_available,
                    "truncated_docs": [],
                },
            )
            return

        _update_job(
            db,
            job,
            status="Downloading",
            progress_percent=25,
            current_step=(
                f"Using {len(all_candidates)} cached official document(s) (live index unavailable)..."
                if used_cached_fallback
                else f"Discovered {len(all_candidates)} official document(s). Starting verified downloads..."
            ),
            result_summary={
                "discovered": len(all_candidates),
                "imported": 0,
                "skipped": 0,
                "failed": 0,
                "questions_extracted": 0,
                "chapters_extracted": 0,
                "warnings": all_warnings[:8],
                "sources_checked": sorted({c["source_domain"] for c in all_candidates} | set(queried_sources)),
                "queried_sources": queried_sources,
                "adapter_health": all_adapter_health,
                "error_kind": primary_error_kind,
                "cached_candidates_available": cached_candidates_available,
                "truncated_docs": [],
            },
        )

        imported = 0
        skipped = 0
        failed = 0
        total_q_extracted = 0
        total_ch_extracted = 0
        downloaded_urls: list[str] = []
        truncated_docs: list[dict] = []

        # Round-robin diversify selected_candidates across categories (PYQ + SQP + textbook + syllabus)
        buckets: dict[str, list[dict]] = {}
        cat_order = ("previous_year", "sample_paper", "textbook", "question_bank", "syllabus")
        for c in all_candidates:
            ck = c.get("material_category") or "textbook"
            buckets.setdefault(ck, []).append(c)
        ordered_keys = [k for k in cat_order if k in buckets] + [k for k in buckets if k not in cat_order]
        selected_candidates: list[dict] = []
        round_idx = 0
        while len(selected_candidates) < max_files:
            added_this_round = False
            for k in ordered_keys:
                if round_idx < len(buckets[k]):
                    selected_candidates.append(buckets[k][round_idx])
                    added_this_round = True
                    if len(selected_candidates) >= max_files:
                        break
            if not added_this_round:
                break
            round_idx += 1
        total_to_process = len(selected_candidates)

        async def _extraction_phase(_ctx: ExecutionContext, tdb: Session) -> dict:
            nonlocal imported, skipped, failed, total_q_extracted, total_ch_extracted
            for idx, item in enumerate(selected_candidates, start=1):
                url = item["source_url"]
                pct = 25 + int((idx - 1) / max(1, total_to_process) * 65)
                job_row = tdb.query(ImportJob).filter(ImportJob.id == job_id).first()
                if job_row:
                    _update_job(
                        tdb,
                        job_row,
                        status="Downloading",
                        progress_percent=pct,
                        current_step=f"[{idx}/{total_to_process}] Downloading {item['title'][:65]}...",
                    )

                ext_rec = (
                    tdb.query(ExternalResource)
                    .filter(
                        ExternalResource.board == item["board"],
                        ExternalResource.standard == item["standard"],
                        ExternalResource.source_url == url,
                    )
                    .first()
                )
                dest_dir = settings.textbook_dir_for(item["board"], item["standard"])

                # Do NOT send If-None-Match/If-Modified-Since when a combined booklet was previously
                # downloaded under a DIFFERENT subject (otherwise S3 returns 304 and skips extraction!).
                use_etag = None
                use_lm = None
                if not force_refresh and ext_rec:
                    same_subj_pdf_exists = bool(
                        ext_rec.file_hash
                        and tdb.query(PDFDocument.id)
                        .filter(
                            PDFDocument.file_hash == ext_rec.file_hash,
                            PDFDocument.board == item["board"],
                            PDFDocument.standard == item["standard"],
                            PDFDocument.medium == item["medium"],
                            func.lower(PDFDocument.subject) == (item["subject"] or "").lower(),
                        )
                        .first()
                    )
                    if same_subj_pdf_exists or (not item.get("is_combined_booklet") and (ext_rec.subject or "").lower() == (item["subject"] or "").lower()):
                        use_etag = ext_rec.etag
                        use_lm = ext_rec.last_modified

                try:
                    dl = await download_resource_to_file(
                        url=url,
                        dest_dir=dest_dir,
                        etag=use_etag,
                        last_modified=use_lm,
                    )
                    if dl is None:
                        skipped += 1
                        continue

                    if ext_rec:
                        ext_rec.etag = dl.etag
                        ext_rec.last_modified = dl.last_modified
                        ext_rec.file_hash = dl.sha256
                        ext_rec.download_timestamp = _utc_now()
                        ext_rec.last_checked_at = _utc_now()
                        tdb.commit()

                    # Handle ZIP archives (e.g. CBSE PYQ/MS bundles) safely
                    pdf_targets: list[tuple[Path, str]] = []
                    if dl.file_kind == "zip":
                        unzip_dir = dest_dir / f"unzipped_{dl.sha256[:12]}"
                        extracted_pdfs = safe_extract_pdfs_from_zip(
                            dl.file_path,
                            unzip_dir,
                            subject_filter=item["subject"] if item["subject"] != "General" else "",
                        )
                        for ep in extracted_pdfs[:3]:
                            ep_hash = hashlib.sha256(ep.read_bytes()).hexdigest()
                            pdf_targets.append((ep, ep_hash))
                    else:
                        pdf_targets.append((dl.file_path, dl.sha256))

                    for pdf_path, file_hash in pdf_targets:
                        existing = (
                            tdb.query(PDFDocument)
                            .filter(
                                PDFDocument.file_hash == file_hash,
                                PDFDocument.board == item["board"],
                                PDFDocument.standard == item["standard"],
                                PDFDocument.medium == item["medium"],
                                func.lower(PDFDocument.subject) == (item["subject"] or "").lower(),
                            )
                            .first()
                        )
                        if existing and not force_refresh:
                            if ext_rec and not ext_rec.imported_pdf_id:
                                ext_rec.imported_pdf_id = existing.id
                                ext_rec.validation_status = "verified"
                                tdb.commit()
                            skipped += 1
                            continue

                        if job_row:
                            _update_job(
                                tdb,
                                job_row,
                                status="Processing",
                                progress_percent=min(92, pct + 10),
                                current_step=f"[{idx}/{total_to_process}] Extracting {item['subject']} content from {pdf_path.name[:45]}...",
                            )

                        if existing and force_refresh:
                            pdf_doc = existing
                            pdf_doc.last_checked_at = _utc_now()
                            pdf_doc.etag = dl.etag
                            pdf_doc.last_modified = dl.last_modified
                        else:
                            next_ch = (
                                tdb.query(PDFDocument)
                                .filter(
                                    PDFDocument.board == item["board"],
                                    PDFDocument.standard == item["standard"],
                                    PDFDocument.medium == item["medium"],
                                    func.lower(PDFDocument.subject) == (item["subject"] or "").lower(),
                                )
                                .count()
                                + 1
                            )
                            pdf_doc = PDFDocument(
                                filename=Path(urlparse(url).path).name or pdf_path.name,
                                stored_path=str(pdf_path),
                                board=item["board"],
                                standard=item["standard"],
                                medium=item["medium"],
                                academic_year=item.get("academic_year", acad_year),
                                exam_year=item.get("exam_year"),
                                edition="Official Portal Import",
                                source_origin=dl.source_domain,
                                source_url=url,
                                source_domain=dl.source_domain,
                                source_classification=item.get("source_classification", "official"),
                                material_category=item.get("material_category", "textbook"),
                                file_hash=file_hash,
                                etag=dl.etag,
                                last_modified=dl.last_modified,
                                last_checked_at=_utc_now(),
                                download_timestamp=_utc_now(),
                                subject=normalize_subject(item["subject"]) or item["subject"],
                                chapter_number=next_ch,
                                chapter_name=item["title"][:200],
                                status="Pending",
                                validation_status="verified",
                            )
                            tdb.add(pdf_doc)
                            tdb.commit()
                            tdb.refresh(pdf_doc)

                        split_subj = item["subject"] if item.get("is_combined_booklet") and item["subject"] not in ("ALL", "General") else None
                        max_p = 40 if (item.get("material_category") == "textbook" and dl.file_size > 30 * 1024 * 1024) else None
                        parse_meta: dict = {}
                        q_cnt, ch_cnt, _ = process_pdf_into_db(
                            pdf_doc=pdf_doc,
                            file_path=pdf_path,
                            db=tdb,
                            target_subject=split_subj,
                            extract_toc=(item.get("material_category") == "textbook"),
                            max_pages=max_p,
                            parse_meta_out=parse_meta,
                        )
                        if parse_meta.get("truncated"):
                            truncated_docs.append(parse_meta)
                        if ext_rec:
                            linked_subj = None
                            if ext_rec.imported_pdf_id:
                                lp = tdb.query(PDFDocument.subject).filter(PDFDocument.id == ext_rec.imported_pdf_id).first()
                                linked_subj = (lp[0] or "").lower() if lp else None
                            if not ext_rec.imported_pdf_id or linked_subj == (pdf_doc.subject or "").lower():
                                ext_rec.imported_pdf_id = pdf_doc.id
                                ext_rec.validation_status = pdf_doc.validation_status
                                ext_rec.review_reason = pdf_doc.review_reason or ""
                                tdb.commit()

                        if pdf_doc.status == "Completed":
                            imported += 1
                            total_q_extracted += q_cnt
                            total_ch_extracted += ch_cnt
                            downloaded_urls.append(url)
                        else:
                            failed += 1
                            all_warnings.append(f"{pdf_doc.filename}: {pdf_doc.processing_error or pdf_doc.review_reason}")

                except Exception as exc:
                    failed += 1
                    msg = f"{url}: {exc}"
                    logger.warning("Failed fetching %s: %s", url, exc)
                    all_warnings.append(msg)
                    if ext_rec:
                        ext_rec.validation_status = "unavailable"
                        ext_rec.review_reason = str(exc)[:400]
                        tdb.commit()

            return {
                "status": "ok" if (imported > 0 or skipped > 0) and failed == 0 else ("warning" if imported > 0 else "error"),
                "message": f"Imported={imported}, Skipped={skipped}, Failed={failed}, Qs={total_q_extracted}, Truncated={len(truncated_docs)}",
                "metadata": {
                    "imported": imported,
                    "skipped": skipped,
                    "failed": failed,
                    "questions_extracted": total_q_extracted,
                    "chapters_extracted": total_ch_extracted,
                    "truncated_count": len(truncated_docs),
                },
            }

        extraction_role = "paper_extraction_agent" if category in ("previous_year", "sample_paper") else "syllabus_analysis_agent"
        await supervisor.delegate(extraction_role, ctx, _extraction_phase, per_task_timeout_s=max(settings.EXTERNAL_DOWNLOAD_TIMEOUT, 180.0))

        # Validation & QA audit trace events
        supervisor.record_event(
            "question_validation_agent",
            "ok" if total_q_extracted > 0 else "warning",
            message=f"Validated {total_q_extracted} extracted question(s) across {total_ch_extracted} chapter(s).",
            metadata_json={"questions_extracted": total_q_extracted, "chapters_extracted": total_ch_extracted},
        )

        # Refresh job row after extraction session commits
        db.expire_all()
        job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
        if not job:
            return

        job.imported_count = imported
        job.skipped_count = skipped
        all_sources_checked = sorted({c["source_domain"] for c in all_candidates} | set(queried_sources))
        summary = {
            "discovered": len(all_candidates),
            "attempted": total_to_process,
            "imported": imported,
            "skipped": skipped,
            "failed": failed,
            "questions_extracted": total_q_extracted,
            "chapters_extracted": total_ch_extracted,
            "downloaded_urls": downloaded_urls,
            "warnings": all_warnings[:10],
            "sources_checked": all_sources_checked,
            "queried_sources": queried_sources,
            "adapter_health": all_adapter_health,
            "error_kind": primary_error_kind,
            "failed_domains": failed_domains,
            "cached_candidates_available": cached_candidates_available,
            "used_cached_fallback": used_cached_fallback,
            "truncated_docs": truncated_docs,
        }

        trunc_suffix = f" ({len(truncated_docs)} large PDF(s) capped at 40 pages)" if truncated_docs else ""
        if imported == 0 and skipped == 0:
            final_status = "SourceUnavailable" if (failed_adapters and primary_error_kind in ("dns_error", "tls_error", "timeout", "http_error")) else "Failed"
            step = "Failed to download or process official resources."
        elif imported > 0 and (failed > 0 or used_cached_fallback):
            final_status = "PartialSuccess"
            step = f"Partially imported {imported} document(s) ({total_ch_extracted} chapters, {total_q_extracted} questions; {failed} failed){trunc_suffix}."
        elif imported == 0 and skipped > 0 and total_q_extracted == 0:
            final_status = "Completed" if failed == 0 else "PartialSuccess"
            step = f"Checked {len(all_candidates)} official resource(s); {skipped} already up-to-date."
        else:
            final_status = "Completed"
            step = f"Imported {imported} document(s) ({total_ch_extracted} chapters, {total_q_extracted} questions){trunc_suffix}."

        supervisor.record_event(
            "qa_audit_agent",
            "ok" if final_status == "Completed" else ("warning" if final_status == "PartialSuccess" else "error"),
            error_kind=primary_error_kind,
            message=step,
            metadata_json={"final_status": final_status, "truncated_docs": len(truncated_docs)},
        )

        _update_job(
            db,
            job,
            status=final_status,
            progress_percent=100,
            current_step=step,
            error_message=(" | ".join(all_warnings[:3])) if (failed > 0 or final_status in ("Failed", "SourceUnavailable", "PartialSuccess")) else "",
            result_summary=summary,
        )
    except Exception as exc:
        logger.exception("Resource fetch job %s crashed", job_id)
        supervisor.record_event("supervisor_agent", "error", error_kind=type(exc).__name__, message=str(exc)[:300])
        try:
            job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
            if job:
                _update_job(
                    db,
                    job,
                    status="Failed",
                    progress_percent=100,
                    current_step="Job failed unexpectedly.",
                    error_message=str(exc),
                )
        except Exception:
            pass
    finally:
        try:
            supervisor.finalize(ctx)
        except Exception as trace_exc:
            logger.warning("Failed persisting agent_run_events for job %s: %s", job_id, trace_exc)
        _ACTIVE_JOBS.pop(sel_key, None)
        db.close()


def enqueue_resource_fetch_job(
    db: Session,
    board: str,
    standard: str,
    medium: str,
    subject: str,
    category: str = "all",
    academic_year: str = "",
    exam_year: Optional[str] = None,
    max_files: int = 4,
    force_refresh: bool = False,
) -> tuple[ImportJob, bool]:
    """
    Create or reuse an active ImportJob and schedule background execution via asyncio.
    Returns (job, is_new).
    """
    norm_subject = normalize_subject(subject) or "ALL"
    sel_key = _selection_key(board, standard, medium, norm_subject, category)
    active_job_id = _ACTIVE_JOBS.get(sel_key)
    if active_job_id:
        existing = db.query(ImportJob).filter(ImportJob.id == active_job_id).first()
        if existing and existing.status in ("Pending", "Discovering", "Downloading", "Processing"):
            return existing, False

    job = ImportJob(
        board=board,
        standard=standard,
        medium=medium,
        subject=norm_subject,
        category=category,
        status="Pending",
        progress_percent=5,
        current_step=f"Queued official discovery for {board} {standard} {medium} {norm_subject}",
        result_summary={},
        updated_at=_utc_now(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    _ACTIVE_JOBS[sel_key] = job.id
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            run_resource_fetch_job(
                job_id=job.id,
                board=board,
                standard=standard,
                medium=medium,
                subject=norm_subject,
                category=category,
                academic_year=academic_year,
                exam_year=exam_year,
                max_files=max_files,
                force_refresh=force_refresh,
            )
        )
    except RuntimeError:
        # No active event loop: mark job Failed instead of leaving it permanently stuck in Pending
        _ACTIVE_JOBS.pop(sel_key, None)
        _update_job(
            db,
            job,
            status="Failed",
            progress_percent=100,
            current_step="Failed to schedule background job (no active event loop).",
            error_message="RuntimeError: no running event loop available to execute background fetch.",
        )

    return job, True
