from collections import defaultdict
import time
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AgentRunEvent, Chapter, ExternalResource, ImportJob, PDFDocument, Question
from app.schemas import (
    ExternalResourceOut,
    ImportJobOut,
    ResourceDiscoverRequest,
    ResourceFetchRequest,
    normalize_board,
    normalize_medium,
    normalize_standard,
    normalize_subject,
)
from app.services.external_research import discover_official_resources, is_non_academic_resource
from app.services.resource_importer import (
    current_academic_year,
    enqueue_resource_fetch_job,
    is_selection_fresh,
    upsert_discovered_resource,
)

router = APIRouter(prefix="/api/resources", tags=["External Resources"])

# Simple in-memory per-IP / per-key rate limiter for outbound discovery & fetch endpoints
_RATE_LIMIT_WINDOW_S = 60.0
_RATE_LIMIT_MAX_REQUESTS = 15
_KEY_COOLDOWN_S = 3.0
_IP_REQUEST_LOG: dict[str, list[float]] = defaultdict(list)
_KEY_LAST_HIT: dict[str, float] = {}


def _enforce_rate_limit(request: Request, action_key: str) -> None:
    client_ip = (request.client.host if request.client else None) or "unknown"
    now = time.monotonic()
    cutoff = now - _RATE_LIMIT_WINDOW_S

    # Bound in-memory rate-limit maps against unbounded growth
    if len(_IP_REQUEST_LOG) > 500:
        stale_ips = [ip for ip, ts_list in _IP_REQUEST_LOG.items() if not ts_list or ts_list[-1] < cutoff]
        for ip in stale_ips:
            _IP_REQUEST_LOG.pop(ip, None)
    if len(_KEY_LAST_HIT) > 1000:
        stale_keys = [k for k, ts in _KEY_LAST_HIT.items() if (now - ts) >= _KEY_COOLDOWN_S]
        for k in stale_keys:
            _KEY_LAST_HIT.pop(k, None)

    hits = [t for t in _IP_REQUEST_LOG[client_ip] if t >= cutoff]
    if len(hits) >= _RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded for resource discovery/fetch. Please wait a minute and retry.",
        )

    scoped_key = f"{client_ip}|{action_key}"
    last = _KEY_LAST_HIT.get(scoped_key, 0.0)
    if (now - last) < _KEY_COOLDOWN_S:
        raise HTTPException(
            status_code=429,
            detail="Please wait a few seconds before repeating the same resource request.",
        )

    hits.append(now)
    _IP_REQUEST_LOG[client_ip] = hits
    _KEY_LAST_HIT[scoped_key] = now


@router.post("/discover")
async def discover_resources_endpoint(
    payload: ResourceDiscoverRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Dynamically discover official resources matching the student's selection and record them."""
    _enforce_rate_limit(
        request,
        f"discover|{payload.board}|{payload.standard}|{payload.medium}|{payload.subject.lower()}|{payload.category.lower()}",
    )
    acad_year = payload.academic_year.strip() or current_academic_year()
    disc = await discover_official_resources(
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        academic_year=acad_year,
        subject=payload.subject,
        category=payload.category,
        exam_year=payload.exam_year,
    )
    saved = []
    for item in disc.get("resources", []):
        rec = upsert_discovered_resource(db, item)
        saved.append(rec)
    db.commit()

    return {
        "board": payload.board,
        "standard": payload.standard,
        "medium": payload.medium,
        "subject": payload.subject,
        "category": payload.category,
        "total_discovered": len(saved),
        "resources": [ExternalResourceOut.model_validate(r) for r in saved],
        "warnings": disc.get("warnings", []),
        "queried_sources": disc.get("queried_sources", []),
        "adapter_health": disc.get("adapter_health", []),
    }


@router.post("/fetch", status_code=status.HTTP_202_ACCEPTED)
async def fetch_resources_async(
    payload: ResourceFetchRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Queue an asynchronous discovery -> download -> parse -> SQLite import job and return HTTP 202."""
    _enforce_rate_limit(
        request,
        f"fetch|{payload.board}|{payload.standard}|{payload.medium}|{payload.subject.lower()}|{payload.category.lower()}",
    )
    job, is_new = enqueue_resource_fetch_job(
        db=db,
        board=payload.board,
        standard=payload.standard,
        medium=payload.medium,
        subject=payload.subject,
        category=payload.category,
        academic_year=payload.academic_year,
        exam_year=payload.exam_year,
        max_files=payload.max_files,
        force_refresh=payload.force_refresh,
    )
    return JSONResponse(
        status_code=202,
        content={
            "job_id": job.id,
            "status": job.status,
            "progress_percent": job.progress_percent or 0,
            "current_step": job.current_step or "",
            "message": (
                "Started background official resource fetch."
                if is_new
                else "An identical resource fetch job is already running."
            ),
            "poll_url": f"/api/resources/jobs/{job.id}",
            "board": payload.board,
            "standard": payload.standard,
            "medium": payload.medium,
            "subject": payload.subject,
        },
    )


@router.get("/jobs/{job_id}", response_model=ImportJobOut)
def get_resource_job_status(job_id: int, db: Session = Depends(get_db)):
    job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Import job not found.")
    return job


@router.get("/jobs/{job_id}/trace")
def get_resource_job_trace(job_id: int, db: Session = Depends(get_db)):
    job = db.query(ImportJob).filter(ImportJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Import job not found.")
    events = (
        db.query(AgentRunEvent)
        .filter(AgentRunEvent.job_id == job_id)
        .order_by(AgentRunEvent.id.asc())
        .all()
    )
    return {
        "job_id": job_id,
        "job_status": job.status,
        "event_count": len(events),
        "events": [
            {
                "id": e.id,
                "request_id": e.request_id,
                "agent_name": e.agent_name,
                "status": e.status,
                "duration_ms": e.duration_ms,
                "source_domain": e.source_domain,
                "error_kind": e.error_kind,
                "message": e.message,
                "metadata_json": e.metadata_json or {},
                "created_at": e.created_at,
            }
            for e in events
        ],
    }


@router.get("/search")
def search_discovered_resources(
    board: Optional[str] = None,
    standard: Optional[str] = None,
    medium: Optional[str] = None,
    subject: Optional[str] = None,
    category: Optional[str] = None,
    validation_status: Optional[str] = None,
    q: str = "",
    limit: int = 50,
    db: Session = Depends(get_db),
):
    query = db.query(ExternalResource)
    if board:
        query = query.filter(ExternalResource.board == normalize_board(board))
    if standard:
        query = query.filter(ExternalResource.standard == normalize_standard(standard))
    if medium:
        query = query.filter(ExternalResource.medium == normalize_medium(medium))
    if subject and subject.upper() != "ALL":
        norm_subj = normalize_subject(subject)
        query = query.filter(func.lower(ExternalResource.subject) == norm_subj.lower())
    if category and category.lower() != "all":
        query = query.filter(ExternalResource.material_category == category.strip())
    if validation_status:
        query = query.filter(ExternalResource.validation_status == validation_status.strip())
    else:
        query = query.filter(ExternalResource.validation_status != "rejected")
    safe_limit = max(1, min(limit, 200))
    if q.strip():
        needle_like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                ExternalResource.title.ilike(needle_like),
                ExternalResource.subject.ilike(needle_like),
                ExternalResource.source_domain.ilike(needle_like),
                ExternalResource.source_url.ilike(needle_like),
            )
        )
    rows = (
        query.order_by(ExternalResource.last_checked_at.desc(), ExternalResource.discovered_at.desc())
        .limit(min(safe_limit * 3, 500))
        .all()
    )
    rows = [r for r in rows if not is_non_academic_resource(r.title, r.source_url)][:safe_limit]
    return [ExternalResourceOut.model_validate(r) for r in rows]


@router.get("/status")
def get_resource_availability_status(
    board: str,
    standard: str,
    medium: str = "English",
    subject: str = "",
    db: Session = Depends(get_db),
):
    """Return exact DB provenance & freshness status for a given selection."""
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    subj = normalize_subject(subject)
    pdf_q = db.query(PDFDocument).filter(
        PDFDocument.board == brd,
        PDFDocument.standard == std,
        PDFDocument.medium == med,
        PDFDocument.status == "Completed",
        PDFDocument.validation_status != "rejected",
    )
    if subj and subj.upper() != "ALL":
        pdf_q = pdf_q.filter(func.lower(PDFDocument.subject) == subj.lower())
    pdfs = pdf_q.all()
    valid_pdf_ids = [p.id for p in pdfs]

    q_counts = {
        "textbook": 0,
        "exercise": 0,
        "important": 0,
        "previous_year": 0,
        "sample_paper": 0,
        "ai_generated": 0,
    }
    if valid_pdf_ids:
        for row in db.query(Question.question_category).filter(
            Question.pdf_id.in_(valid_pdf_ids),
            Question.generated_for_student_id.is_(None),
        ).all():
            cat = row[0] or "textbook"
            q_counts[cat] = q_counts.get(cat, 0) + 1

    chapter_count = (
        db.query(Chapter).filter(Chapter.pdf_id.in_(valid_pdf_ids)).count()
        if valid_pdf_ids
        else 0
    )

    ext_q = db.query(ExternalResource).filter(
        ExternalResource.board == brd,
        ExternalResource.standard == std,
        ExternalResource.medium == med,
        ExternalResource.validation_status != "rejected",
    )
    if subj and subj.upper() != "ALL":
        ext_q = ext_q.filter(func.lower(ExternalResource.subject) == subj.lower())
    ext_rows = [e for e in ext_q.all() if not is_non_academic_resource(e.title, e.source_url)]

    fresh, last_checked = is_selection_fresh(db, brd, std, med, subj) if subj else (False, None)
    latest_job = (
        db.query(ImportJob)
        .filter(
            ImportJob.board == brd,
            ImportJob.standard == std,
            ImportJob.medium == med,
            func.lower(ImportJob.subject) == (subj or "ALL").lower(),
        )
        .order_by(ImportJob.created_at.desc())
        .first()
    )

    return {
        "board": brd,
        "standard": std,
        "medium": med,
        "subject": subj or "ALL",
        "is_fresh": fresh,
        "last_checked_at": last_checked,
        "syllabus_count": sum(1 for p in pdfs if p.material_category == "syllabus"),
        "textbook_count": sum(1 for p in pdfs if p.material_category == "textbook"),
        "pyq_paper_count": sum(1 for p in pdfs if p.material_category == "previous_year"),
        "sample_paper_count": sum(1 for p in pdfs if p.material_category == "sample_paper"),
        "chapter_count": chapter_count,
        "question_counts": q_counts,
        "total_questions": sum(q_counts.values()),
        "discovered_external_count": len(ext_rows),
        "official_sources": sorted({p.source_domain for p in pdfs if p.source_domain}),
        "latest_job": ImportJobOut.model_validate(latest_job) if latest_job else None,
    }
