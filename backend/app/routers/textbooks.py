import mimetypes
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Chapter, PDFDocument, Question
from app.schemas import normalize_board, normalize_medium, normalize_standard, normalize_subject
from app.services.auth import decode_access_token

router = APIRouter(prefix="/api/textbooks", tags=["Digital Textbook Library"])


def _is_safe_storage_path(file_path: Path) -> bool:
    try:
        resolved = file_path.resolve(strict=True)
    except FileNotFoundError:
        return False
    allowed_roots = [
        settings.textbooks_root.resolve(),
        settings.upload_path.resolve(),
    ]
    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _is_admin_header(authorization: Optional[str]) -> bool:
    if not authorization or not authorization.lower().startswith("bearer "):
        return False
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    return bool(payload and payload.get("role") == "admin")


@router.get("")
def list_textbooks(
    board: str = "Tamil Nadu State Board",
    standard: str = "12th",
    medium: str = "English",
    subject: str = "",
    db: Session = Depends(get_db),
):
    """List real downloaded/uploaded textbook PDFs grouped by subject & volume with true chapters only."""
    try:
        brd = normalize_board(board)
        std = normalize_standard(standard)
        med = normalize_medium(medium)
        subj = normalize_subject(subject) if subject.strip() else ""
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    from sqlalchemy import or_

    q = db.query(PDFDocument).filter(
        PDFDocument.board == brd,
        PDFDocument.standard == std,
        or_(PDFDocument.medium == med, PDFDocument.subject.in_(["Tamil", "English"])),
        PDFDocument.material_category.in_(["textbook", "syllabus"]),
        PDFDocument.status == "Completed",
        PDFDocument.validation_status != "rejected",
        PDFDocument.archived == False,  # noqa: E712
    )
    if subj and subj.upper() != "ALL":
        q = q.filter(func.lower(PDFDocument.subject) == subj.lower())

    pdfs = q.order_by(PDFDocument.subject, PDFDocument.volume, PDFDocument.id).all()

    books = []
    for p in pdfs:
        disk_path = Path(p.stored_path) if p.stored_path else None
        available = bool(disk_path and _is_safe_storage_path(disk_path))
        chapters = (
            db.query(Chapter)
            .filter(
                Chapter.pdf_id == p.id,
                Chapter.doc_kind.in_(["textbook_chapter", "syllabus_unit"]),
            )
            .order_by(Chapter.chapter_number)
            .all()
        )
        chapters_out = []
        for c in chapters:
            qc = (
                db.query(Question)
                .filter(
                    Question.chapter_id == c.id,
                    Question.generated_for_student_id.is_(None),
                )
                .count()
            )
            chapters_out.append({
                "id": c.id,
                "chapter_number": c.chapter_number,
                "chapter_name": c.chapter_name,
                "unit_name": c.unit_name,
                "volume": c.volume or p.volume or "Single",
                "pdf_page": c.pdf_page or 1,
                "doc_kind": c.doc_kind,
                "topics": c.topics or [],
                "summary": c.summary or "",
                "question_count": qc,
            })

        total_qs = (
            db.query(Question)
            .filter(
                Question.pdf_id == p.id,
                Question.generated_for_student_id.is_(None),
            )
            .count()
        )

        books.append({
            "id": p.id,
            "subject": p.subject,
            "title": p.chapter_name or p.filename,
            "filename": p.filename,
            "volume": p.volume or "Single",
            "edition": p.edition or "Standard Edition",
            "material_category": p.material_category,
            "academic_year": p.academic_year,
            "total_pages": p.total_pages or 0,
            "source_url": p.source_url,
            "source_domain": p.source_domain,
            "source_classification": p.source_classification,
            "status": p.status,
            "validation_status": p.validation_status,
            "available": available,
            "file_url": f"/api/textbooks/{p.id}/file" if available else None,
            "chapter_count": len(chapters_out),
            "question_count": total_qs,
            "chapters": chapters_out,
        })

    return {
        "board": brd,
        "standard": std,
        "medium": med,
        "subject": subj or "ALL",
        "total_books": len(books),
        "textbooks": books,
    }


@router.get("/{pdf_id}/file")
def stream_textbook_pdf(
    pdf_id: int,
    request: Request,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Safely stream an actual imported PDF with HTTP Range support for the in-app Digital Library viewer."""
    doc = db.query(PDFDocument).filter(PDFDocument.id == pdf_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Textbook document not found.")

    if (doc.status == "Quarantined" or doc.validation_status == "rejected" or doc.archived) and not _is_admin_header(authorization):
        raise HTTPException(status_code=404, detail="Document is unavailable.")

    if not doc.stored_path:
        raise HTTPException(status_code=404, detail="PDF file path is missing.")

    path = Path(doc.stored_path)
    if not _is_safe_storage_path(path):
        raise HTTPException(status_code=404, detail="PDF file is not available on server storage.")

    resolved = path.resolve(strict=True)
    file_size = resolved.stat().st_size
    safe_filename = Path(doc.filename or resolved.name).name.replace('"', "")
    content_type = mimetypes.guess_type(resolved.name)[0] or "application/pdf"

    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            str(resolved),
            media_type=content_type,
            headers={
                "Content-Disposition": f'inline; filename="{safe_filename}"',
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, max-age=3600",
            },
        )

    # Parse HTTP Range: bytes=start-end
    try:
        units, rng = range_header.split("=", 1)
        if units.strip().lower() != "bytes":
            raise ValueError("Unsupported range unit")
        start_s, end_s = rng.split("-", 1)
        start = int(start_s) if start_s.strip() else 0
        end = int(end_s) if end_s.strip() else file_size - 1
        end = min(end, file_size - 1)
        if start < 0 or start > end or start >= file_size:
            raise HTTPException(status_code=416, detail="Requested Range Not Satisfiable")
    except HTTPException:
        raise
    except Exception:
        return FileResponse(
            str(resolved),
            media_type=content_type,
            headers={"Accept-Ranges": "bytes", "Content-Disposition": f'inline; filename="{safe_filename}"'},
        )

    chunk_len = end - start + 1

    def _iter_range():
        remaining = chunk_len
        with open(resolved, "rb") as fh:
            fh.seek(start)
            while remaining > 0:
                buf = fh.read(min(65536, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    return StreamingResponse(
        _iter_range(),
        status_code=206,
        media_type=content_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_len),
            "Content-Disposition": f'inline; filename="{safe_filename}"',
        },
    )
