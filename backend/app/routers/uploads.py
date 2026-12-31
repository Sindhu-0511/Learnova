import uuid
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Student, UploadedAnswerImage
from app.services.auth import get_optional_student

router = APIRouter(prefix="/api/uploads", tags=["Uploads"])

ALLOWED_UPLOAD_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "application/pdf",
}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}

try:
    from PIL import Image, ImageOps, ImageEnhance
except ImportError:
    Image = None
    ImageOps = None
    ImageEnhance = None

try:
    import pytesseract
except ImportError:
    pytesseract = None

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None


def _detect_upload_magic(data: bytes) -> Optional[str]:
    """Validate real magic bytes for PNG, JPEG, WEBP, and PDF."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"%PDF-"):
        return "pdf"
    return None


def _attempt_ocr_or_pdf_extract(file_path: Path, kind: str) -> tuple[str, str, Optional[float]]:
    """
    Extract text honestly without inventing handwriting.
    Returns (ocr_status, extracted_text, confidence_0_to_1).
    """
    if kind == "pdf":
        if fitz is None:
            return "unavailable", "", None
        try:
            doc = fitz.open(str(file_path))
            texts = [page.get_text("text").strip() for page in doc]
            doc.close()
            joined = "\n\n".join(t for t in texts if t).strip()
            if len(joined) >= 10:
                return "completed", joined[:8000], 0.85
            return "low_confidence", joined, 0.2
        except Exception:
            return "unavailable", "", None

    if Image is None:
        return "unavailable", "", None

    try:
        img = Image.open(str(file_path))
        img = ImageOps.exif_transpose(img)
        gray = img.convert("L")
        gray = ImageEnhance.Contrast(gray).enhance(1.6)
        if pytesseract is None:
            return "unavailable", "", None
        if settings.TESSERACT_CMD:
            pytesseract.pytesseract.tesseract_cmd = settings.TESSERACT_CMD
        data = pytesseract.image_to_data(gray, output_type=pytesseract.Output.DICT)
        words = []
        confs = []
        for w, conf in zip(data.get("text", []), data.get("conf", [])):
            wt = (w or "").strip()
            try:
                cv = float(conf)
            except (TypeError, ValueError):
                cv = -1.0
            if wt and cv >= 0:
                words.append(wt)
                confs.append(cv)
        text_out = " ".join(words).strip()
        avg_conf = (sum(confs) / len(confs) / 100.0) if confs else 0.0
        if not text_out:
            return "low_confidence", "", 0.0
        if avg_conf < 0.55:
            return "low_confidence", text_out, round(avg_conf, 2)
        return "completed", text_out, round(avg_conf, 2)
    except Exception:
        # Tesseract binary not installed or unreadable handwriting
        return "unavailable", "", None


@router.post("/handwritten-answer")
async def upload_handwritten_images(
    files: list[UploadFile] = File(...),
    student_id: Optional[int] = Form(default=None),
    current_student=Depends(get_optional_student),
    db: Session = Depends(get_db),
):
    if student_id is not None:
        owner = db.query(Student).filter(Student.id == student_id).first()
        if current_student is not None and current_student.id != student_id:
            raise HTTPException(status_code=403, detail="Cannot upload files for another student.")
        if current_student is None and owner and owner.password_hash:
            raise HTTPException(status_code=401, detail="Authentication required to upload for this student account.")

    if not files:
        raise HTTPException(status_code=400, detail="Please upload at least one JPG, JPEG, PNG, WEBP, or PDF file.")

    saved = []
    for idx, file in enumerate(files, start=1):
        ext = Path(file.filename or "").suffix.lower()
        if ext not in ALLOWED_EXTENSIONS or (file.content_type and file.content_type.lower() not in ALLOWED_UPLOAD_TYPES):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid format for '{file.filename}'. Only JPG, JPEG, PNG, WEBP, and PDF are allowed.",
            )

        chunks: list[bytes] = []
        total = 0
        max_bytes = settings.MAX_PDF_SIZE_BYTES if ext == ".pdf" else settings.MAX_IMAGE_SIZE_BYTES
        while True:
            piece = await file.read(65536)
            if not piece:
                break
            total += len(piece)
            if total > max_bytes:
                limit_mb = max_bytes // (1024 * 1024)
                raise HTTPException(
                    status_code=400,
                    detail=f"File '{file.filename}' exceeds the {limit_mb} MB size limit.",
                )
            chunks.append(piece)

        content = b"".join(chunks)
        if not content:
            raise HTTPException(status_code=400, detail=f"Uploaded file '{file.filename}' is empty.")

        magic_kind = _detect_upload_magic(content[:16])
        expected_map = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp", ".pdf": "pdf"}
        if magic_kind is None or magic_kind != expected_map.get(ext):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid file content for '{file.filename}'. Magic bytes do not match {ext}.",
            )

        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest = settings.handwritten_upload_path / safe_name
        dest.write_bytes(content)

        ocr_status, extracted_text, ocr_confidence = _attempt_ocr_or_pdf_extract(dest, magic_kind)

        mime_map = {
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "pdf": "application/pdf",
        }
        rec = UploadedAnswerImage(
            filename=file.filename or safe_name,
            stored_path=str(dest),
            mime_type=mime_map[magic_kind],
            size_bytes=len(content),
            page_number=idx,
            ocr_status=ocr_status,
            ocr_confidence=ocr_confidence,
            extracted_text=extracted_text,
        )
        db.add(rec)
        db.flush()
        saved.append({
            "id": rec.id,
            "filename": rec.filename,
            "mime_type": rec.mime_type,
            "size_bytes": rec.size_bytes,
            "page_number": rec.page_number,
            "ocr_status": rec.ocr_status,
            "ocr_confidence": rec.ocr_confidence,
            "extracted_text": rec.extracted_text,
            "needs_human_review": rec.ocr_status in ("low_confidence", "unavailable"),
        })

    db.commit()
    return {"images": saved, "files": saved}
