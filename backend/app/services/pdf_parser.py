import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.config import settings

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    import os
    import pytesseract
    from PIL import Image
    _default_win_tess = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if settings.TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = settings.TESSERACT_CMD
    elif _default_win_tess.exists():
        pytesseract.pytesseract.tesseract_cmd = str(_default_win_tess)
    _local_tessdata = Path(__file__).resolve().parents[2] / "data" / "tessdata"
    if _local_tessdata.exists() and not os.environ.get("TESSDATA_PREFIX"):
        os.environ["TESSDATA_PREFIX"] = str(_local_tessdata)
except ImportError:
    pytesseract = None
    Image = None


STOPWORDS = {
    "the", "is", "are", "was", "were", "be", "been", "being", "a", "an", "and",
    "or", "but", "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "as", "that", "this", "these", "those", "it", "its", "which", "what",
    "when", "where", "who", "whom", "how", "why", "can", "could", "will",
    "would", "shall", "should", "may", "might", "must", "have", "has", "had",
    "do", "does", "did", "not", "no", "yes", "so", "if", "then", "than",
    "into", "over", "under", "between", "among", "through", "during", "about",
    "define", "explain", "state", "write", "name", "give", "list", "describe",
    "award", "mark", "marks", "covering", "key", "textbook", "concepts",
}


@dataclass
class ExtractedQuestion:
    question_number: str
    question_type: str  # MCQ, fill_blank, true_false, 1_mark, 2_mark, 3_mark, 4_mark, 5_mark, 10_mark
    marks: int
    question_text: str
    options: Optional[dict[str, str]]
    correct_answer: str
    marking_scheme: str = ""
    keywords: list[str] = field(default_factory=list)
    explanation: str = ""
    topic: str = "General"
    page_number: int = 1
    is_math: bool = False
    question_category: str = "textbook"
    exam_year: Optional[str] = None
    source_type: str = "pdf_extracted"
    encoding_status: str = "valid"
    extraction_issues: str = ""
    original_question_text: str = ""


@dataclass
class ExtractedChapterInfo:
    chapter_number: int
    chapter_name: str
    start_page: int = 1
    end_page: Optional[int] = None


@dataclass
class ParsedPDFResult:
    total_pages: int
    raw_text: str
    ocr_used: bool
    topics: list[str]
    summary: str
    chunks: list[dict]
    questions: list[ExtractedQuestion]
    toc_chapters: list[ExtractedChapterInfo] = field(default_factory=list)
    pages_parsed: int = 0
    truncated: bool = False
    encoding_summary: dict = field(default_factory=dict)
    needs_review_count: int = 0


def _normalize_dashes(text: str) -> str:
    """Normalize Unicode en-dash, em-dash, figure dash, and minus sign to ASCII hyphen."""
    return (
        (text or "")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2012", "-")
        .replace("\u2212", "-")
    )


def _gemini_ocr_pixmap(pix_bytes: bytes, medium: str = "English") -> str:
    """
    Fallback Vision OCR via Gemini when Tesseract is unavailable or returns empty output
    on scanned / broken-text-layer Tamil or mixed Tamil-English pages.
    Sends API key strictly in x-goog-api-key header (never in URL).
    """
    if settings.AI_PROVIDER.lower() != "gemini" or not settings.GEMINI_API_KEY.strip():
        return ""
    try:
        from app.services.rag_engine import _mark_gemini_quota_exhausted, is_ai_temporarily_unavailable
        if is_ai_temporarily_unavailable():
            return ""
        import base64
        import json as _json
        import httpx

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.GEMINI_MODEL}:generateContent"
        )
        lang_hint = (
            "Tamil and English mixed content (preserve all Tamil script in clean UTF-8 Tamil Unicode, "
            "all English words, numbers, MCQ markers (அ)/(ஆ)/(இ)/(ஈ) or (a)/(b)/(c)/(d), and math formulas)"
            if (medium or "").lower() == "tamil"
            else "English and any Tamil text present (preserve Tamil in clean UTF-8 Tamil Unicode, numbers, and math formulas)"
        )
        prompt = (
            f"Transcribe ALL readable text on this exam/textbook page faithfully in reading order. "
            f"Content language: {lang_hint}. Do NOT summarize, do NOT invent missing questions, "
            f"do NOT solve questions. Return strict JSON: {{\"text\": str}}"
        )
        payload = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(pix_bytes).decode("utf-8")}},
                ],
            }],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, headers={"x-goog-api-key": settings.GEMINI_API_KEY}, json=payload)
            if resp.status_code == 429 or "RESOURCE_EXHAUSTED" in resp.text:
                _mark_gemini_quota_exhausted(f"PDF OCR HTTP {resp.status_code}")
                return ""
            if resp.status_code != 200:
                return ""
            data = resp.json()
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
            return str(_json.loads(raw).get("text") or "").strip()
    except Exception:
        return ""


def _ocr_page_pixmap(page, medium: str = "English", allow_vision_fallback: bool = True) -> str:
    try:
        pix = page.get_pixmap(dpi=200)
        png_bytes = pix.tobytes("png")
    except Exception:
        return ""

    if pytesseract is not None and Image is not None:
        try:
            img = Image.open(io.BytesIO(png_bytes))
            lang = "eng+tam" if (medium or "").lower() == "tamil" else "eng"
            try:
                txt = (pytesseract.image_to_string(img, lang=lang) or "").strip()
            except Exception:
                txt = (pytesseract.image_to_string(img, lang="eng") or "").strip()
            if len(txt) >= 25:
                return txt
        except Exception:
            pass

    if allow_vision_fallback:
        return _gemini_ocr_pixmap(png_bytes, medium=medium)
    return ""


def extract_pages_from_pdf(
    file_path: Path,
    medium: str = "English",
    max_pages: Optional[int] = None,
    enable_ocr: bool = True,
    max_ocr_pages: int = 8,
) -> tuple[list[tuple[int, str]], int, bool]:
    """
    Extract text page-by-page using PyMuPDF span-level font classification (converting verified
    legacy Tamil fonts like Vanavil-Avvaiyar / Bamini, repairing TAU-Paalai Unicode quirks,
    and preserving English/math spans untouched), with Tesseract / Gemini Vision Tamil OCR fallback
    for scanned or broken text layers, plus pdfplumber fallback.
    Returns ([(page_number, page_text)], total_pages, ocr_used).
    """
    from app.services.tamil_encoding import decode_pdf_page_with_fonts, repair_tau_unicode_tamil

    ocr_used = False
    ocr_pages_done = 0
    if fitz is not None:
        doc = fitz.open(str(file_path))
        total_pages = len(doc)
        limit = min(total_pages, max_pages) if max_pages else total_pages
        pages: list[tuple[int, str]] = []
        for idx in range(limit):
            page = doc[idx]
            txt, meta = decode_pdf_page_with_fonts(page)
            # Trigger OCR for scanned pages (<40 chars) or broken/unmapped Tamil text layers
            should_ocr = enable_ocr and ocr_pages_done < max_ocr_pages and (
                len(txt) < 40
                or (
                    meta.get("needs_ocr")
                    and not meta.get("converted_legacy")
                    and not meta.get("has_regional_legacy")
                )
            )
            if should_ocr:
                ocr_txt = _ocr_page_pixmap(page, medium=medium, allow_vision_fallback=True).strip()
                ocr_pages_done += 1
                if ocr_txt:
                    ocr_txt, _ = repair_tau_unicode_tamil(ocr_txt)
                    txt = ocr_txt
                    ocr_used = True
            if txt:
                pages.append((idx + 1, txt))
        doc.close()
        if pages:
            return pages, total_pages, ocr_used

    if pdfplumber is not None:
        pages = []
        with pdfplumber.open(str(file_path)) as pdf:
            total_pages = len(pdf.pages)
            limit = min(total_pages, max_pages) if max_pages else total_pages
            for idx in range(limit):
                txt = (pdf.pages[idx].extract_text() or "").strip()
                if txt:
                    txt, _ = repair_tau_unicode_tamil(txt)
                    pages.append((idx + 1, txt))
        if pages:
            return pages, total_pages, ocr_used

    raise RuntimeError(
        "No readable text could be extracted from this PDF. If this is a scanned PDF, ensure Tesseract OCR or Vision AI is configured, or upload a text-selectable PDF."
    )


def extract_toc_chapters(file_path: Path) -> list[ExtractedChapterInfo]:
    """
    Extract real chapter/unit entries from a textbook PDF using its embedded PDF outline/TOC
    first, falling back to text-based table-of-contents parsing on the first 12 pages.
    Preserves English and Tamil Unicode titles and official chapter order.
    """
    if fitz is None:
        return []

    doc = fitz.open(str(file_path))
    total_pages = len(doc)
    chapters: list[ExtractedChapterInfo] = []

    try:
        # 1. Embedded PDF bookmarks / TOC (most reliable for SCERT & modern PDFs)
        toc = doc.get_toc() or []
        if toc:
            candidates: list[tuple[int, str, int]] = []
            seen_names: set[str] = set()
            skip_words = (
                "cover", "title", "preface", "contents", "index", "glossary",
                "appendix", "answer", "reference", "bibliography", "syllabus",
                "acknowledg", "prelim", "front", "back", "wrapper", "how to use",
                "learning outcome", "scope of", "career", "practical", "contents",
            )
            for level, title, page_no in toc:
                if level > 2:
                    continue
                t = re.sub(r"\s+", " ", (title or "")).strip()
                if not t or len(t) < 3:
                    continue
                tl = t.lower()
                if any(sw in tl for sw in skip_words):
                    continue
                m = re.match(r"^(?:unit|chapter|lesson|அலகு|பாடம்)\s*[-:.]?\s*(\d+)\s*[-:.]?\s*(.*)$", t, re.IGNORECASE)
                if m:
                    num = int(m.group(1))
                    name = (m.group(2) or t).strip(" -:.")
                    if len(name) >= 2 and name.lower() not in seen_names:
                        seen_names.add(name.lower())
                        candidates.append((num, name[:200], max(1, int(page_no or 1))))
                elif level == 1 and re.match(r"^(\d+)\s*[-:.]\s+(.+)$", t):
                    m2 = re.match(r"^(\d+)\s*[-:.]\s+(.+)$", t)
                    num = int(m2.group(1))
                    name = m2.group(2).strip(" -:.")
                    if 1 <= num <= 40 and len(name) >= 3 and name.lower() not in seen_names:
                        seen_names.add(name.lower())
                        candidates.append((num, name[:200], max(1, int(page_no or 1))))
            if candidates:
                candidates.sort(key=lambda x: (x[0], x[2]))
                for idx, (num, name, sp) in enumerate(candidates):
                    ep = candidates[idx + 1][2] - 1 if idx + 1 < len(candidates) and candidates[idx + 1][2] > sp else total_pages
                    chapters.append(ExtractedChapterInfo(chapter_number=num, chapter_name=name, start_page=sp, end_page=min(total_pages, ep)))
                return chapters

        # 2. Fallback: scan first 15 pages for a printed "CONTENTS" / "INDEX" table
        from app.services.tamil_encoding import decode_pdf_page_with_fonts

        toc_text_pages = []
        for idx in range(min(15, total_pages)):
            txt, _ = decode_pdf_page_with_fonts(doc[idx])
            if txt.strip():
                toc_text_pages.append((idx + 1, txt.strip()))

        in_contents = False
        seen_nums: set[int] = set()
        raw_items: list[tuple[int, str, int]] = []
        _bad_toc_re = re.compile(r"(?:\.indd|\d{2}-\d{2}-\d{4}|\d{2}:\d{2}:\d{2}|[=×÷±√∑∫^]|e-book|assessment|june|july|august|september|october|november|december|january|february|march|april|may|page\s*no|month|title|unit$)", re.IGNORECASE)
        for _, ptxt in toc_text_pages:
            lines = [re.sub(r"\s+", " ", ln).strip() for ln in ptxt.splitlines() if ln.strip()]
            li = 0
            while li < len(lines):
                ln = lines[li]
                low = ln.lower()
                if re.match(r"^(?:table\s+of\s+)?contents?\.?$|^index$|^பொருளடக்கம்", low):
                    in_contents = True
                    li += 1
                    continue
                if not in_contents:
                    li += 1
                    continue
                if re.match(r"^(?:appendix|glossary|practical|answers?|references?|key|career)\b", low):
                    if len(raw_items) >= 2:
                        break
                    li += 1
                    continue
                # Skip timestamps, .indd footers, and math lines
                if _bad_toc_re.search(ln):
                    li += 1
                    continue
                # Multi-line table row: bare unit number on one line, title on next line!
                if re.match(r"^(\d{1,2})$", ln):
                    num = int(ln)
                    if 1 <= num <= 25 and num not in seen_nums and li + 1 < len(lines):
                        nxt_title = lines[li + 1].strip()
                        if (
                            3 <= len(nxt_title) <= 100
                            and not _bad_toc_re.search(nxt_title)
                            and re.search(r"[A-Za-z\u0B80-\u0BFF]{3,}", nxt_title)
                            and not nxt_title.isdigit()
                        ):
                            page_hint = 1
                            if li + 2 < len(lines) and lines[li + 2].isdigit():
                                page_hint = int(lines[li + 2])
                            seen_nums.add(num)
                            raw_items.append((num, nxt_title, max(1, min(total_pages, page_hint))))
                            li += 2
                            continue
                # Single-line row: "1 Electrostatics 01" or "Unit 1: Electrostatics 1"
                m = re.match(
                    r"^(?:(?:unit|chapter|lesson|அலகு|பாடம்)\s*)?(\d{1,2})[\s.:–—-]+(.+?)(?:\s+(\d{1,3})(?:\s*[-–—]\s*\d{1,3})?)?$",
                    _normalize_dashes(ln),
                    re.IGNORECASE,
                )
                if m:
                    num = int(m.group(1))
                    title = re.sub(r"[.\s]{3,}.*$", "", m.group(2)).strip(" -:.")
                    page_hint = int(m.group(3)) if m.group(3) else 1
                    if (
                        1 <= num <= 25
                        and num not in seen_nums
                        and 3 <= len(title) <= 100
                        and not _bad_toc_re.search(title)
                        and re.search(r"[A-Za-z\u0B80-\u0BFF]{3,}", title)
                    ):
                        seen_nums.add(num)
                        raw_items.append((num, title, max(1, min(total_pages, page_hint))))
                li += 1
            if in_contents and len(raw_items) >= 2:
                # Stop after the CONTENTS page itself so Unit 1 equations never leak in!
                break

        if raw_items:
            raw_items.sort(key=lambda x: x[0])
            for idx, (num, name, sp) in enumerate(raw_items):
                ep = raw_items[idx + 1][2] - 1 if idx + 1 < len(raw_items) and raw_items[idx + 1][2] > sp else None
                chapters.append(ExtractedChapterInfo(chapter_number=num, chapter_name=name, start_page=sp, end_page=ep))
    finally:
        doc.close()

    return chapters


_SUBJECT_HEADER_ALIASES = {
    "physics": ["physics", "இயற்பியல்"],
    "chemistry": ["chemistry", "வேதியியல்"],
    "biology": ["biology", "உயிரியல்"],
    "botany": ["botany", "bio-botany", "தாவரவியல்"],
    "zoology": ["zoology", "bio-zoology", "விலங்கியல்"],
    "mathematics": ["mathematics", "maths", "கணிதம்"],
    "business mathematics and statistics": ["business mathematics and statistics", "business mathematics", "busimatheandstati"],
    "business mathematics": ["business mathematics", "busimatheandstati"],
    "computer science": ["computer science", "கணினி அறிவியல்"],
    "computer applications": ["computer applications", "கணினி பயன்பாடுகள்"],
    "english": ["english", "ஆங்கிலம்"],
    "tamil": ["tamil", "தமிழ்"],
    "economics": ["economics", "பொருளியல்"],
    "commerce": ["commerce", "வணிகவியல்"],
    "accountancy": ["accountancy", "கணக்குப்பதிவியல்"],
    "history": ["history", "வரலாறு"],
    "geography": ["geography", "புவியியல்"],
    "microbiology": ["microbiology"],
    "bio-chemistry": ["bio-chemistry", "biochemistry"],
    "science": ["science", "அறிவியல்"],
    "social science": ["social science", "சமூக அறிவியல்"],
}

_TN_DGE_BARCODE_RE = re.compile(r"!(\d{4})([A-Za-z][A-Za-z0-9 &\-_]{2,48})!")

_BARCODE_NORMALIZED_SUBJECTS = {
    "physics": "physics",
    "chemistry": "chemistry",
    "biology": "biology",
    "botany": "botany",
    "zoology": "zoology",
    "mathematics": "mathematics",
    "maths": "mathematics",
    "science": "science",
    "socialscience": "social science",
    "english": "english",
    "tamil": "tamil",
    "economics": "economics",
    "commerce": "commerce",
    "accountancy": "accountancy",
    "history": "history",
    "geography": "geography",
    "computerscience": "computer science",
    "computerapplications": "computer applications",
    "busimatheandstati": "business mathematics and statistics",
    "businessmathematics": "business mathematics and statistics",
    "businessmathematicsandstatistics": "business mathematics and statistics",
    "biochemistry": "bio-chemistry",
    "microbiology": "microbiology",
    "nutritionanddietetics": "nutrition and dietetics",
    "nutritiondiet": "nutrition and dietetics",
    "ethicsandindcult": "ethics and indian culture",
    "ethiandindicult": "ethics and indian culture",
    "communicativeengl": "communicative english",
    "communicativeeng": "communicative english",
    "advlangtam": "advanced tamil",
    "advancedtamil": "advanced tamil",
}


def _normalize_dge_barcode_label(raw_label: str) -> str:
    """Strip year/prefix markers from a TN DGE barcode stamp like 'IstYearPhysics' -> 'physics'."""
    lbl = re.sub(r"[^a-z0-9]", "", (raw_label or "").lower())
    lbl = re.sub(r"^(?:a|b|c)?(?:first|second|ist|iind|1st|2nd|sslc|hsei|hseii|hse1|hse2)(?:year)?", "", lbl)
    return _BARCODE_NORMALIZED_SUBJECTS.get(lbl, lbl)


def _line_matches_subject_banner(text: str, aliases: list[str]) -> bool:
    """Return True if a page's top heading strongly identifies the given subject section."""
    head_lines = [ln.strip() for ln in text.splitlines()[:24] if ln.strip()]
    head_block = " ".join(head_lines).lower()
    # Also check TN DGE barcode stamps like "!9017Physics!" or "!9117IstYearPhysics!" anywhere on cover page
    for alias in aliases:
        al = alias.lower()
        if re.search(rf"!\d{{3,6}}\s*(?:(?:i|ii|1st|ist|2nd|iind|first|second)\s*year\s*)?{re.escape(al)}\s*!", text.lower()):
            return True
        for ln in head_lines:
            lclean = re.sub(r"\s+", " ", _normalize_dashes(ln)).strip().lower()
            if lclean == al:
                return True
            if re.match(rf"^(?:part\s*[-:\w]*\s*)?(?:subject\s*[-:]\s*)?{re.escape(al)}(?:\s*[-:/(\[]|$)", lclean) and len(lclean) <= 65:
                return True
            # Handle bilingual TN DGE slash header e.g. "C¯Ø¤¯À / PHYSICS" or "÷Áv°¯À/CHEMISTRY"
            if "/" in lclean:
                right_part = lclean.split("/", 1)[1].strip()
                if right_part == al or re.match(rf"^{re.escape(al)}(?:\s*[-:/(\[]|$)", right_part):
                    return True
        if f"subject : {al}" in head_block or f"subject: {al}" in head_block:
            return True
    return False


_LEGACY_BAMINI_RE = re.compile(
    r"[©¨ª«¬®¯°±²³´µ¶·¸¹º»¼½¾¿ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ]"
)


def _is_legacy_font_line(line: str) -> bool:
    """Detect legacy Bamini/non-Unicode Tamil/Telugu font-encoded garble lines in English extraction."""
    if not line:
        return False
    # Keep normal English math symbols (° µ × ÷ ±) when rare
    cleaned = line.replace("°", "").replace("×", "").replace("÷", "").replace("±", "").replace("µ", "")
    hits = len(_LEGACY_BAMINI_RE.findall(cleaned))
    if hits >= 2:
        return True
    if hits == 1 and re.search(r"[øö÷£¤¥§©®¯ßÜÞÀÁÂÄÃÆÇÈÉÊËÌÍÎÏÑÒÓÔÕÖØÙÚÛÜõô]", cleaned):
        return True
    # Also detect Telugu Anu/Priya legacy font encoding clusters
    if any(tok in line for tok in ("eTV", "ü‰", "dü+", "ø£", "…", "‡", "ı", "˝", "˛", "ˇ", "˘", "˙", "˚", "¸", "˝", "˛")):
        return True
    return False


def _strip_bilingual_legacy_lines(pages: list[tuple[int, str]], medium: str, subject: str = "") -> list[tuple[int, str]]:
    """
    Strictly separate bilingual Tamil Nadu DGE booklets by medium:
    - Always drop unmapped non-Tamil regional legacy lines (Telugu/Kannada/Malayalam).
    - Subject 'Tamil' -> preserve Tamil Unicode lines (and inline numbers/acronyms).
    - Subject 'English' -> preserve English lines.
    - Non-language core subjects in medium='English' -> keep clean ENGLISH ONLY (no Tamil mixing!).
    - Non-language core subjects in medium='Tamil' -> keep clean TAMIL UNICODE ONLY (preserving
      inline English acronyms/formulas like FAO, GDP, 1994, x²+y²; drop duplicate standalone English lines!).
    """
    from app.services.tamil_encoding import _looks_like_kannada_legacy, _looks_like_malayalam_legacy, _looks_like_telugu_legacy

    subj_low = (subject or "").strip().lower()
    med_low = (medium or "english").strip().lower()
    is_lang = subj_low in ("tamil", "english")

    def _has_tamil(s: str) -> bool:
        return bool(re.search(r"[\u0B80-\u0BFF]", s))

    def _has_eng_prose(s: str) -> bool:
        # Standalone English sentence/word line (not bare acronyms like 'FAO' or 'A', 'B', '1994')
        words = re.findall(r"[A-Za-z]{3,}", s)
        return len(words) >= 2 or bool(re.search(r"\b(?:the|and|what|how|why|who|when|where|which|name|define|state|write|explain|describe|list|give|mention|calculate|find|solve|show|prove|derive|note|answer|choose|draw|highlight|analyze|assertion|reason)\b", s, re.I))

    out: list[tuple[int, str]] = []
    for pno, ptxt in pages:
        kept: list[str] = []
        for ln in ptxt.splitlines():
            s = ln.strip()
            if not s:
                kept.append("")
                continue
            if _looks_like_telugu_legacy(s) or _looks_like_kannada_legacy(s) or _looks_like_malayalam_legacy(s):
                continue

            # Handle bilingual slash header lines like "பகுதி - II / PART - II" or "சமூக அறிவியல் / SOCIAL SCIENCE"
            if "/" in s and _has_tamil(s):
                lhs, rhs = s.split("/", 1)
                lhs_s, rhs_s = lhs.strip(), rhs.strip()
                if lhs_s and rhs_s and _has_tamil(lhs_s) and re.search(r"[A-Za-z]{3,}", rhs_s) and not _has_tamil(rhs_s):
                    s = rhs_s if (med_low == "english" and subj_low != "tamil") else lhs_s
                    kept.append(s)
                    continue

            if not is_lang and med_low == "english":
                # English medium: DROP Tamil-only lines and strip Tamil prefix in mixed lines
                if _has_tamil(s):
                    # Check if line also has genuine English question text after Tamil
                    if _has_eng_prose(s):
                        eng_only = re.sub(r"[\u0B80-\u0BFF]+", " ", s)
                        eng_only = re.sub(r"\s+", " ", eng_only).strip(" -:;,.")
                        if len(eng_only) >= 8:
                            kept.append(eng_only)
                    continue
                kept.append(s)
                continue

            if not is_lang and med_low == "tamil":
                # Tamil medium: DROP duplicate standalone English translation lines & English (a)(b)(c)(d) options
                if not _has_tamil(s):
                    if re.match(r"^(?:\d+[\).]|Q\.?\s*\d+[\).]|[1-9]\d?\s*x\s*\d+\s*=\s*\d+|\(?[a-dA-D]\)\s*\d)", s):
                        kept.append(s)
                        continue
                    if re.match(r"^(?:Note\s*:|Instructions\s*:|Time\s+Allowed|Maximum\s+Marks|No\.\s+of\s+Printed|Register\s+Number)", s, re.I):
                        continue
                    if re.match(r"^\([a-d]\)(?:\s|$)", s):
                        continue
                    if _has_eng_prose(s) and not re.search(r"[=+\-*/^√∫∑πθαβ]", s):
                        continue
                    # Keep bare numbers, equations, short labels like '1984', 'FAO', 'SECTION - 1'
                kept.append(s)
                continue

            kept.append(s)
        out.append((pno, "\n".join(kept)))
    return out


def _line_is_other_subject_banner(text: str, target_key: str) -> bool:
    """Detect start of a different subject section inside a combined booklet."""
    for skey, aliases in _SUBJECT_HEADER_ALIASES.items():
        if skey == target_key:
            continue
        if _line_matches_subject_banner(text, aliases):
            return True
    return False


def _slice_by_dge_barcodes(
    pages: list[tuple[int, str]],
    target_key: str,
) -> Optional[tuple[list[tuple[int, str]], bool]]:
    """
    If this PDF is a TN DGE combined booklet with >= 3 distinct 4-digit barcode headers
    (e.g. !9017Physics!, !9157IstYearAccountancy!), slice strictly by barcode boundaries
    so adjacent subjects never leak into each other. Returns None if not barcoded.
    """
    markers: list[tuple[int, str, str]] = []  # (page_idx, code, normalized_subject)
    seen_codes: set[str] = set()
    for idx, (_, ptxt) in enumerate(pages):
        m = _TN_DGE_BARCODE_RE.search(ptxt)
        if not m:
            continue
        code, raw_lbl = m.group(1), m.group(2)
        norm = _normalize_dge_barcode_label(raw_lbl)
        markers.append((idx, code, norm))
        seen_codes.add(code)

    if len(seen_codes) < 3:
        return None

    # Deduplicate consecutive identical paper codes (some booklets repeat a stamp on cover pages or dual versions)
    target_norm = _BARCODE_NORMALIZED_SUBJECTS.get(re.sub(r"[^a-z0-9]", "", target_key), target_key)
    kept: list[tuple[int, str]] = []
    # Find each distinct barcode segment: [start_idx, next_different_code_start_idx)
    segments: list[tuple[int, int, str, str]] = []
    i = 0
    while i < len(markers):
        start_idx, code, norm = markers[i]
        j = i + 1
        while j < len(markers) and markers[j][1] == code:
            j += 1
        end_idx = markers[j][0] if j < len(markers) else len(pages)
        segments.append((start_idx, end_idx, code, norm))
        i = j

    # Take the FIRST matching segment (avoid duplicating identical Tamil/English reprint papers like 7401Tamil)
    for start_idx, end_idx, _code, norm in segments:
        if norm == target_norm:
            kept.extend(pages[start_idx:end_idx])
            break

    return kept, True


def extract_subject_pages(
    pages: list[tuple[int, str]],
    target_subject: str,
) -> tuple[list[tuple[int, str]], bool]:
    """
    For combined all-subject booklets (e.g., TN DGE HSE2_2026_Q.pdf), isolate ONLY the
    pages belonging to target_subject. Returns (filtered_pages, was_split).
    If the PDF is NOT a combined multi-subject booklet, returns (pages, False).
    """
    target_key = (target_subject or "").strip().lower()
    aliases = _SUBJECT_HEADER_ALIASES.get(target_key, [target_key]) if target_key else []
    if not aliases:
        return pages, False

    # Prefer exact TN DGE 4-digit barcode boundary slicing when present!
    bc_res = _slice_by_dge_barcodes(pages, target_key)
    if bc_res is not None:
        return bc_res

    # Fallback: check if this looks like a multi-subject booklet (at least 2 distinct subject banners)
    found_subjects: set[str] = set()
    target_start_indices: list[int] = []
    for idx, (_, ptxt) in enumerate(pages):
        for skey, saliases in _SUBJECT_HEADER_ALIASES.items():
            if _line_matches_subject_banner(ptxt, saliases):
                found_subjects.add(skey)
                if skey == target_key:
                    target_start_indices.append(idx)

    if len(found_subjects) < 2:
        # Single-subject PDF
        return pages, False

    if not target_start_indices:
        # Combined booklet does NOT appear to contain the requested subject at all
        return [], True

    # Keep contiguous blocks starting from each target subject banner until another subject banner begins
    kept_pages: list[tuple[int, str]] = []
    in_target = False
    for idx, (pno, ptxt) in enumerate(pages):
        if _line_matches_subject_banner(ptxt, aliases):
            in_target = True
        elif in_target and _line_is_other_subject_banner(ptxt, target_key):
            # Ensure it's a genuine new paper header (contains time/marks/register/part-I or upper heading)
            pl = ptxt.lower()
            if any(marker in pl for marker in ("register number", "reg. no", "time allowed", "maximum marks", "max. marks", "instructions", "part - i", "part-i", "part – i", "section - i", "choose the correct")):
                in_target = False
        if in_target:
            kept_pages.append((pno, ptxt))

    return kept_pages, True


def extract_keywords(text: str, max_keywords: int = 8) -> list[str]:
    tokens = re.findall(r"(?:[A-Za-z0-9][A-Za-z0-9\.\-/]{1,}|[\u0B80-\u0BFF]{2,})", (text or "").lower())
    seen = set()
    keywords = []
    for w in tokens:
        w_clean = w.strip(".,;:")
        if len(w_clean) >= 2 and w_clean not in STOPWORDS and w_clean not in seen:
            seen.add(w_clean)
            keywords.append(w_clean)
        if len(keywords) >= max_keywords:
            break
    return keywords


def detect_is_math(question_text: str, answer_text: str = "") -> bool:
    combined = f"{question_text} {answer_text}"
    if re.search(r"[=√^∫∑πθ±≤≥×÷]|\\frac|\\sqrt", combined):
        return True
    if re.search(
        r"\b(?:calculate|solve|evaluate|find\s+the\s+value|momentum|velocity|acceleration|equation|quadratic|integral|derivative|sin|cos|tan|log)\b",
        combined,
        re.IGNORECASE,
    ):
        return True
    if re.search(r"\b\d+(?:\.\d+)?\s*(?:m/s|km/h|kg|cm|mm|mol|hz|ohm|nm|j|w|n)\b", combined, re.IGNORECASE):
        return True
    return False


def detect_topics(text: str) -> list[str]:
    topics = []
    seen = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or len(stripped) > 90:
            continue
        if re.match(r"^(?:\d+\.\d+(?:\.\d+)?\s+[A-Z]|Topic\s*:\s*|Unit\s+\d+|Section\s+\d+)", stripped):
            cleaned = re.sub(r"^Topic\s*:\s*", "", stripped, flags=re.IGNORECASE).strip()
            if cleaned not in seen and len(cleaned) >= 4:
                seen.add(cleaned)
                topics.append(cleaned)
        elif stripped.isupper() and 5 <= len(stripped) <= 60 and not re.match(r"^(MCQ|PART|SECTION|ANSWER|NOTE)", stripped):
            title = stripped.title()
            if title not in seen:
                seen.add(title)
                topics.append(title)
    return topics[:25] if topics else ["Core Concepts"]


def chunk_text(text: str, topics: list[str], chunk_size: int = 850, overlap: int = 150, page_number: int = 1) -> list[dict]:
    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not cleaned:
        return []

    chunks = []
    start = 0
    idx = 0
    current_topic = topics[0] if topics else "Core Concepts"

    while start < len(cleaned):
        end = min(start + chunk_size, len(cleaned))
        segment = cleaned[start:end].strip()
        for t in topics:
            if t.lower() in segment.lower():
                current_topic = t
        if len(segment) >= 40:
            chunks.append({
                "chunk_index": idx,
                "topic": current_topic,
                "content": segment,
                "page_number": page_number,
            })
            idx += 1
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)

    return chunks


def chunk_pages(pages: list[tuple[int, str]], topics: list[str], chunk_size: int = 850, overlap: int = 150) -> list[dict]:
    """Chunk page-by-page so each TextbookChunk retains its exact source page_number."""
    chunks: list[dict] = []
    next_idx = 0
    current_topic = topics[0] if topics else "Core Concepts"
    for p_num, p_txt in pages:
        page_chunks = chunk_text(p_txt, topics, chunk_size=chunk_size, overlap=overlap, page_number=p_num)
        for ch in page_chunks:
            ch["chunk_index"] = next_idx
            if ch["topic"] == "Core Concepts" and current_topic != "Core Concepts":
                ch["topic"] = current_topic
            else:
                current_topic = ch["topic"]
            chunks.append(ch)
            next_idx += 1
    return chunks


def _marks_from_section_header(line: str) -> Optional[tuple[str, int]]:
    """
    Detect genuine exam/textbook section headers with Unicode dash normalization.
    Rejects prose/instruction lines such as:
    - "2. Section A would have 16 MCQs..."
    - "Section B is Chemistry and Section C is Physics."
    - "Assertion (A): ..."
    """
    # Strip wrapping square brackets/parens e.g. "[SECTION – A]"
    norm = _normalize_dashes(line).strip().strip("[]()")
    norm = norm.strip()
    if not norm or len(norm) > 105:
        return None
    low = norm.lower()

    # Reject bare mark weightage labels like "05 Marks" / "20 Marks" in syllabus tables
    if re.match(r"^(?:0?\d|[1-9]\d)\s*marks?\.?$", low):
        return None

    # Reject prose/instruction sentences mentioning sections
    if re.match(r"^(?:\d+[\).]|[ivx]+[\).]|assertion\s*\(|reason\s*\()", low):
        return None
    if any(
        prose in low
        for prose in (
            "would have", "has ", "consists of", "is chemistry", "is biology",
            "is physics", "are compulsory", "questions in", "to attempt",
            "general instructions", "following two questions",
        )
    ):
        return None

    # TN State Board numeric/letter section headers: SECTION - 1 / SECTION - 2 / SECTION - A..E / பிரிவு - 1..4
    m_sec = re.match(r"^(?:section|பிரிவு)\s*[-:]?\s*([1-5a-e])\b(?:\s*[-:(\[]|\s*$)", low)
    if m_sec:
        tok = m_sec.group(1)
        sec_map = {
            "a": ("MCQ", 1), "1": ("1_mark", 1),
            "b": ("2_mark", 2), "2": ("2_mark", 2),
            "c": ("3_mark", 3), "3": ("3_mark", 3),
            "d": ("5_mark", 5), "4": ("5_mark", 5),
            "e": ("4_mark", 4), "5": ("5_mark", 5),
        }
        return sec_map.get(tok, ("2_mark", 2))

    # Handle bilingual slash part headers e.g. "பகுதி - II / PART - II"
    if "/" in norm and ("part" in low or "பகுதி" in norm):
        norm = norm.split("/")[-1].strip()
        low = norm.lower()

    # Explicit N x M = TOTAL marking scheme line (e.g. "5x5=25", "3x8=24", "7x4=28", "3x7=21", "2x8=16", "1x14=14")
    # Extract M (per-question mark), NEVER the section total!
    m_formula = re.match(r"^(\d{1,2})\s*[x×\*]\s*(\d{1,2})\s*=\s*(\d{1,3})$", norm)
    if m_formula:
        n_q, per_m, tot = int(m_formula.group(1)), int(m_formula.group(2)), int(m_formula.group(3))
        if n_q * per_m == tot and 1 <= per_m <= 14:
            qtype = "MCQ" if per_m == 1 else f"{per_m}_mark"
            return (qtype, per_m)

    # Tamil TN DGE part headers: பகுதி - I / II / III / IV / V
    m_tam_part = re.match(r"^பகுதி\s*[-:]?\s*(i{1,3}|iv|v|[1-5])\b", norm, re.IGNORECASE)
    if m_tam_part:
        part_map_ta = {
            "i": ("MCQ", 1), "1": ("MCQ", 1),
            "ii": ("2_mark", 2), "2": ("2_mark", 2),
            "iii": ("3_mark", 3), "3": ("3_mark", 3),
            "iv": ("5_mark", 5), "4": ("5_mark", 5),
            "v": ("8_mark", 8), "5": ("8_mark", 8),
        }
        return part_map_ta[m_tam_part.group(1).lower()]

    # TN DGE Part - I / Part - II / Part - III / Part - IV / Part - V
    m_part = re.match(r"^part\s*[-:]?\s*(i{1,3}|iv|v)\b", low)
    if m_part:
        part_map = {
            "i": ("MCQ", 1),
            "ii": ("2_mark", 2),
            "iii": ("3_mark", 3),
            "iv": ("5_mark", 5),
            "v": ("8_mark", 8),
        }
        return part_map[m_part.group(1)]

    # Reject standalone "Assertion (A): ..." or "Note: ..."
    if low.startswith(("assertion", "reason", "note:", "hint:", "read the following", "குறிப்பு")):
        return None

    # TN State Board Tamil textbook book-back headings
    if any(k in norm for k in ("பலவுள் தெரிக", "சரியான விடையை", "சரியான விடை")):
        return ("MCQ", 1)
    if any(k in norm for k in ("கோடிட்ட இடங்களை", "கோடிட்ட இடம்")):
        return ("fill_blank", 1)
    if "சரியா தவறா" in norm or "சரியா, தவறா" in norm:
        return ("true_false", 1)
    if "பொருத்துக" in norm:
        return ("1_mark", 1)
    if "குறுவினா" in norm or "மிகச் சுருக்கமான" in norm:
        return ("2_mark", 2)
    if "சிறுவினா" in norm or "சுருக்கமான விடை" in norm:
        return ("3_mark", 3)
    if "நெடுவினா" in norm or "விரிவான விடை" in norm or "கட்டுரை" in norm:
        return ("5_mark", 5)

    if any(k in low for k in ["mcq", "multiple choice", "objective type", "choose the correct", "choose the most appropriate"]):
        return ("MCQ", 1)
    if any(k in low for k in ["fill in the blank", "fill in blank", "fill up"]):
        return ("fill_blank", 1)
    if any(k in low for k in ["true or false", "true/false", "state whether"]):
        return ("true_false", 1)
    if "match the following" in low:
        return ("1_mark", 1)
    if any(k in low for k in ["solved problem", "solved example", "answer briefly", "2 mark question", "two mark question", "short answer i", "short answer type i", "two marks each"]):
        return ("2_mark", 2)
    if any(k in low for k in ["solve the given", "3 mark question", "three mark question", "short answer ii", "short answer", "three marks each"]):
        return ("3_mark", 3)
    if any(k in low for k in ["4 mark question", "four mark question", "case study", "case based"]):
        return ("4_mark", 4)
    if any(k in low for k in ["answer in detail", "hot question", "higher order", "5 mark question", "five mark question", "long answer", "essay", "five marks each", "answer all the questions"]):
        return ("5_mark", 5)
    if any(k in low for k in ["1 mark question", "one mark question", "very short answer"]):
        return ("1_mark", 1)
    return None


def _is_header_or_footer(line: str, preserve_bare_numbers: bool = False) -> bool:
    s = line.strip()
    if not s:
        return True
    if re.match(r"^(?:page\s*\d+(?:\s*of\s*\d+)?|\-\s*\d+\s*\-)$", s, re.IGNORECASE):
        return True
    if not preserve_bare_numbers and re.match(r"^\d{1,3}$", s):
        return True
    if re.match(r"^\d{2}[-/]\d{2}[-/]\d{4}\s+\d{2}:\d{2}:\d{2}$", s):
        return True
    if re.search(r"(?:www\.tntextbooks\.|not\s+to\s+be\s+republished|\.indd\b|turn\s+over|திருப்புக|please\s+note\s+that\s+the\s+assessment\s+scheme|\[p\.t\.o\.?\]|for\s+visual\s+impaired\s+students|visually\s+impaired\s+candidates|no\.\s+of\s+printed\s+pages)", s, re.IGNORECASE):
        return True
    if re.match(r"^(?:10th|11th|12th)\s+Standard\s+\w+$", s, re.IGNORECASE):
        return True
    if re.match(r"^[-–—\s]{6,}$", s):
        return True
    return False


def _inline_marks(text: str) -> Optional[tuple[str, int]]:
    match = re.search(r"[\[(](\d{1,2})\s*(?:marks?|m)[\])]", text, flags=re.IGNORECASE)
    if not match:
        return None
    m = int(match.group(1))
    if not (1 <= m <= 20):
        return None
    return (f"{m}_mark", m)


_SECTION_NUM_HEADING_RE = re.compile(
    r"^[1-9]\d*\.\d+(?:\.\d+)?\s+(?!(?:MeV|keV|GeV|eV|Hz|kHz|MHz|GHz|cm|mm|nm|km|kg|mg|mA|kA|mV|kV|MV|mH|mF|kW|MW|m/s|km/h)\b)[A-Z][A-Za-z]{2,}"
)


def _is_prose_heading(line: str) -> bool:
    """Detect textbook explanation/summary headings that must NOT be absorbed into a question or answer."""
    low = line.strip().lower().rstrip(":")
    if len(line) > 85:
        return False
    prose_markers = (
        "general instructions", "instructions", "important points", "key points", "summary",
        "definitions", "definition", "introduction", "formulae", "key formulas", "formulas",
        "learning objectives", "chapter overview", "points to remember", "theorem",
        "activity", "textbook explanation", "concept", "answer key", "answers",
    )
    if low in prose_markers or any(low.startswith(m + " ") for m in prose_markers):
        return True
    if _SECTION_NUM_HEADING_RE.match(line.strip()):
        return True
    return False


_BAD_EXAMPLE_TAIL_RE = re.compile(
    r"^(?:(?:figure|fig\.?|reprint\s+20\d{2}|thus,|similarly|where|in\s+the\s+same\s+way|the\s+flux)\b|[·•]|electric\s+charges\s+and\s+fields\s+\d+$|\d+\s+physics$)",
    re.IGNORECASE,
)


def _is_bad_example_tail(tail: str) -> bool:
    if not tail:
        return False
    # Reject lowercase prose continuations (e.g. "each other...", "in this example...")
    if tail[0].islower():
        return True
    if _BAD_EXAMPLE_TAIL_RE.match(tail):
        return True
    if re.search(r"reprint\s+20\d{2}", tail, re.IGNORECASE):
        return True
    if re.match(r"^\d+\s+", tail) and len(tail) < 20:
        return True
    return False


def _match_question_start(line: str, allow_bare_number: bool = False) -> Optional[tuple[str, str]]:
    """
    Match individual question prefixes:
    - Q1. / Q.1 / Q 1: / 1. / 1) / 1(a) / 2(b) / Example 1.1 / Problem-1: / Problem 2:
    - Standalone bare table Q.No (e.g. '1', '12') when allow_bare_number=True.
    """
    stripped = line.strip()
    if _SECTION_NUM_HEADING_RE.match(stripped):
        return None

    # Handle decimal example numbers WITHOUT backtracking across the dot in "1.1"
    # Note: Example 1.1 / EXAMPLE 1.1 may appear alone on a line with the question body on the next line.
    ex_m = re.match(
        r"^(?:Solved\s+)?(?:Example|Problem)\s*[\-]?\s*(\d+(?:\.\d+)?(?:\([a-zA-Z0-9]+\))?)(?:\s*[:\-]\s*|\.\s+|\s+)?(.*)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if ex_m:
        tail = (ex_m.group(2) or "").strip()
        if tail and _is_bad_example_tail(tail):
            return None
        return (f"Ex {ex_m.group(1)}", tail)

    # Never treat decimal measurements/table values (e.g. "0.1 H", "3.9 MeV", "11.13") as numbered questions
    if re.match(r"^\d+\.\d+(?:\s|$)", stripped):
        return None

    q_m = re.match(
        r"^(?:Q\.?\s*(\d+(?:\s*\([a-zA-Z0-9]+\))?)|(\d+\s*\([a-zA-Z0-9]+\))|(\d+))[\).:\]]\s*(.*)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if q_m:
        q_num = (q_m.group(1) or q_m.group(2) or q_m.group(3) or "").replace(" ", "")
        rest = (q_m.group(4) or "").strip()
        if q_num.isdigit() and int(q_num) > 100:
            return None
        return (q_num, rest)

    if allow_bare_number and re.match(r"^\d{1,2}$", stripped):
        num = int(stripped)
        if 1 <= num <= 65:
            return (str(num), "")

    return None


_DEVANAGARI_OPT_MAP = {"क": "A", "ख": "B", "ग": "C", "घ": "D"}
_TAMIL_OPT_MAP = {"அ": "A", "ஆ": "B", "இ": "C", "ஈ": "D"}

_PUA_MATH_TRANSLATE = str.maketrans({
    "\uf8eb": "(", "\uf8ec": "", "\uf8ed": "(",
    "\uf8f6": ")", "\uf8f7": "", "\uf8f8": ")",
    "\uf8ee": "[", "\uf8ef": "", "\uf8f0": "[",
    "\uf8f9": "]", "\uf8fa": "", "\uf8fb": "]",
    "\uf8e7": "→",
    "": "(", "": "", "": "(",
    "": ")", "": "", "": ")",
    "": "[", "": "", "": "[",
    "": "]", "": "", "": "]",
})


def _clean_stacked_math_text(text: str) -> str:
    """Normalize PyMuPDF PUA bracket glyphs and stacked multi-line math expressions."""
    if not text:
        return ""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    s = s.translate(_PUA_MATH_TRANSLATE)
    # Strip any remaining private-use math glyph fragments (U+F800-U+F8FF)
    s = re.sub(r"[\uf800-\uf8ff]+", "", s)
    # Collapse repeated tall-paren pieces like "( (" or ") )"
    s = re.sub(r"\(\s*\(+", "(", s)
    s = re.sub(r"\)\s*\)+", ")", s)
    # Collapse whitespace inside stacked math tokens like "( Δ G ° / Δ T )"
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"\(\s*\)", "", s).strip()
    return s


def _extract_inline_options(line: str) -> dict[str, str]:
    """Extract single or multiple options from English ('A) 5 cm B) 20 cm'), Tamil ('(அ) ... (ஆ) ...'), or Hindi ('क. ... ख. ...') lines."""
    s = _clean_stacked_math_text(line)
    # Don't treat "Assertion (A): ..." or "Reason (R): ..." as MCQ options
    if re.match(r"^(?:assertion|reason|statement|column|अभिकथन|कारण|கூற்று|காரணம்)\b", s, re.IGNORECASE):
        return {}
    # Check Tamil MCQ option markers (அ), (ஆ), (இ), (ஈ)
    ta_matches = list(re.finditer(r"(?:^|\s)\(?([அஆஇஈ])\s*[\).:\]]\s*", s))
    if ta_matches and not (len(ta_matches) == 1 and ta_matches[0].start() > 2):
        opts_ta: dict[str, str] = {}
        for idx, m in enumerate(ta_matches):
            key = _TAMIL_OPT_MAP[m.group(1)]
            start = m.end()
            end = ta_matches[idx + 1].start() if idx + 1 < len(ta_matches) else len(s)
            val = s[start:end].strip()
            if val:
                opts_ta[key] = val
        if opts_ta:
            return opts_ta
    # Match ASCII options (allowing optional space before ')' e.g. "C ) √3" and no space before value e.g. "A)1")
    matches = list(re.finditer(r"(?:^|\s)\(?([A-Da-d])\s*[\).:\]]\s+", s))
    tight_matches = list(re.finditer(r"(?:^|\s)\(?([A-Da-d])\s*[\).:\]]\s*(?=\S)", s))
    if len(tight_matches) >= 2 and len(tight_matches) > len(matches):
        matches = tight_matches
    if not matches:
        # Fallback: Devanagari MCQ option markers (क., ख., ग., घ.)
        hi_matches = list(re.finditer(r"(?:^|\s)\(?([कखगघ])\s*[\).:\]]\s+", s))
        if not hi_matches:
            return {}
        if len(hi_matches) == 1 and hi_matches[0].start() > 2:
            return {}
        opts_hi: dict[str, str] = {}
        for idx, m in enumerate(hi_matches):
            key = _DEVANAGARI_OPT_MAP[m.group(1)]
            start = m.end()
            end = hi_matches[idx + 1].start() if idx + 1 < len(hi_matches) else len(s)
            val = s[start:end].strip()
            if val:
                opts_hi[key] = val
        return opts_hi
    if len(matches) == 1 and matches[0].start() > 2:
        return {}
    opts: dict[str, str] = {}
    for idx, m in enumerate(matches):
        key = m.group(1).upper()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(s)
        val = s[start:end].strip()
        if val:
            opts[key] = val
    return opts


def _match_standalone_option_label(line: str) -> Optional[str]:
    """Match a standalone option label on its own line like '(a)', '(A)', '(அ)', or 'क.'."""
    s = line.strip()
    m = re.match(r"^\(?([A-Da-d])\s*[\).:\]]$", s)
    if m:
        return m.group(1).upper()
    m_ta = re.match(r"^\(?([அஆஇஈ])\s*[\).:\]]$", s)
    if m_ta:
        return _TAMIL_OPT_MAP[m_ta.group(1)]
    m_hi = re.match(r"^\(?([कखगघ])\s*[\).:\]]$", s)
    if m_hi:
        return _DEVANAGARI_OPT_MAP[m_hi.group(1)]
    return None


def _parse_answer_key_section(lines: list[tuple[int, str]]) -> dict[str, str]:
    """Parse a dedicated 'Answer Key' / 'Answers' section if present at the end of a chapter."""
    in_key = False
    key_map: dict[str, str] = {}
    for _, raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^(?:answer\s*key|answers)\s*:?$", line, flags=re.IGNORECASE):
            in_key = True
            continue
        if not in_key:
            continue
        m = re.match(
            r"^(?:Q\.?\s*)?(\d+(?:\([a-zA-Z0-9]+\))?)[\).:\-\s]+(.+)$",
            line,
            flags=re.IGNORECASE,
        )
        if m:
            key_map[m.group(1).replace(" ", "")] = m.group(2).strip()
    return key_map


def _looks_like_marks_value(line: str) -> Optional[int]:
    s = line.strip()
    if re.match(r"^[1-5]$", s):
        return int(s)
    m = re.match(r"^\[?\(?([1-5]|10)\s*(?:marks?)?\)?\]?$", s, re.IGNORECASE)
    if m and not s.isdigit():
        return int(m.group(1))
    return None


def parse_questions_from_pages(
    pages: list[tuple[int, str]],
    default_topic: str = "General",
    is_bilingual: bool = False,
    medium: str = "English",
    subject: str = "",
    source_pdf: str = "",
    ocr_used: bool = False,
) -> list[ExtractedQuestion]:
    """
    Segment individual questions (MCQs, solved examples, 1/2/3/4/5-mark questions)
    including CBSE SQP table-style bare Q.No rows and TN DGE Part I-IV layouts,
    without absorbing textbook prose paragraphs or instruction lines.
    """
    tagged_lines: list[tuple[int, str]] = []
    for page_num, page_text in pages:
        for ln in page_text.splitlines():
            # Preserve bare numbers during question-table parsing; we filter page numbers intelligently below
            if not _is_header_or_footer(ln, preserve_bare_numbers=True):
                tagged_lines.append((page_num, ln.rstrip()))

    answer_key_map = _parse_answer_key_section(tagged_lines)
    questions: list[ExtractedQuestion] = []
    seen_q_texts: set[str] = set()
    seen_ex_nums: set[str] = set()
    seen_q_nums_in_table: set[int] = set()

    current_qtype = "1_mark"
    current_marks = 1
    current_topic = default_topic
    current_category = "textbook"
    current_exam_year: Optional[str] = None
    in_question_section = False
    is_table_paper = False
    last_table_qnum = 0

    ans_re = re.compile(r"^(?:Ans(?:wer)?|Correct\s*Answer|Sol(?:ution)?)\s*[:\-]\s*(.+)", re.IGNORECASE)
    exp_re = re.compile(r"^(?:Explanation|Reason|Hint)\s*[:\-]\s*(.+)", re.IGNORECASE)
    scheme_re = re.compile(r"^(?:Marking\s*Scheme|Rubric|Key\s*Points?)\s*[:\-]\s*(.+)", re.IGNORECASE)

    # Detect CBSE SQP table layout (including Hindi SQPs with खंड - 'क' and अंक)
    all_head_text = "\n".join(ln for _, ln in tagged_lines[:120]).lower()
    if (
        (
            re.search(r"\bsection\s*[-–—]?\s*a\b", all_head_text)
            and re.search(r"\b(?:q\.?\s*no|marks|mark\s*\n\s*s)\b", all_head_text)
        )
        or (
            re.search(r"खं?ड\.?\s*[-:]?\s*['‘’\"]?\s*क", all_head_text)
            and re.search(r"अंक|प्र\.?\s*सं|प्रश्न", all_head_text)
        )
    ) and not re.search(r"\bpart\s*[-–—]?\s*i\b", all_head_text):
        is_table_paper = True

    i = 0
    while i < len(tagged_lines):
        page_num, raw_line = tagged_lines[i]
        line = raw_line.strip()
        if not line:
            i += 1
            continue

        if re.match(r"^(?:answer\s*key|answers)\s*:?$", line, flags=re.IGNORECASE):
            break

        # Skip Hindi CBSE footnotes and Assertion-Reason direction blocks
        if re.match(r"^(?:\*कृपया|प्रश्न\s+संख्या\s+\d+\s+और\s+\d+)", line):
            i += 1
            continue

        # Skip table column headers ("Q. No", "Question", "Marks", "Mark", "s")
        if re.match(r"^(?:q\.?\s*no\.?|questions?|marks?|mark|s|max\.?\s*marks.*)$", line, re.IGNORECASE):
            i += 1
            continue

        if _SECTION_NUM_HEADING_RE.match(line):
            current_topic = line[:90]
            in_question_section = False
            i += 1
            continue

        sec = _marks_from_section_header(line)
        if sec and len(line) < 110:
            is_bare_formula = bool(re.match(r"^\d{1,2}\s*[x×\*]\s*\d{1,2}\s*=\s*\d{1,3}$", _normalize_dashes(line).strip()))
            # Guard against right-column TN DGE margin stamps (e.g. "2x3=6" floating at bottom of page 8
            # after "பகுதி - IV" 5x5=25 Q38-Q39!): a bare N×M=TOTAL formula MUST NOT downgrade marks without
            # an explicit PART/SECTION/பகுதி/பிரிவு header!
            if is_bare_formula and in_question_section and sec[1] < current_marks:
                i += 1
                continue
            current_qtype, current_marks = sec
            in_question_section = True
            low_sec = line.lower()
            if "previous" in low_sec or "pyq" in low_sec:
                current_category = "previous_year"
                yr_m = re.search(r"\b(20\d{2})\b", line)
                current_exam_year = yr_m.group(1) if yr_m else None
            elif any(k in line for k in ("மதிப்பீடு", "திறன் அறிவோம்", "பலவுள் தெரிக", "குறுவினா", "சிறுவினா", "நெடுவினா", "book back", "evaluation")):
                current_category = "book_back"
                current_exam_year = None
            elif "exercise" in low_sec or "பயிற்சி" in line:
                current_category = "exercise"
                current_exam_year = None
            elif "important" in low_sec:
                current_category = "important"
                current_exam_year = None
            i += 1
            continue

        if re.match(r"^(?:previous\s*year\s*questions?|pyqs?|board\s*exam\s*questions?)", line, re.IGNORECASE) and len(line) < 90:
            current_category = "previous_year"
            yr_m = re.search(r"\b(20\d{2})\b", line)
            current_exam_year = yr_m.group(1) if yr_m else None
            in_question_section = True
            i += 1
            continue
        if re.match(r"^(?:exercise\s*questions?|textbook\s*exercises?|textbook\s*evaluation|மதிப்பீடு|திறன்\s*அறிவோம்|மொழியை\s*ஆள்வோம்|பயிற்சி)", line, re.IGNORECASE) and len(line) < 90:
            current_category = "book_back" if any(k in line for k in ("மதிப்பீடு", "திறன்", "evaluation")) else "exercise"
            current_exam_year = None
            in_question_section = True
            i += 1
            continue
        if re.match(r"^(?:important\s*questions?)", line, re.IGNORECASE) and len(line) < 90:
            current_category = "important"
            current_exam_year = None
            in_question_section = True
            i += 1
            continue

        if _is_prose_heading(line):
            in_question_section = False
            i += 1
            continue

        allow_bare = in_question_section and is_table_paper
        q_start = _match_question_start(line, allow_bare_number=allow_bare)
        if not q_start:
            i += 1
            continue

        q_num, first_q_text = q_start
        is_bare = allow_bare and first_q_text == "" and q_num.isdigit()
        if is_bare:
            num_val = int(q_num)
            # In table papers, genuine bare Q.No must advance sequentially (prevent trailing marks cell 1/2/3/4/5 from starting a fake Q)
            if num_val in seen_q_nums_in_table or (last_table_qnum > 0 and (num_val < last_table_qnum or num_val > last_table_qnum + 3)):
                i += 1
                continue
            # Also peek ahead: the next non-empty line must be substantive question text, not another bare number
            next_nonempty = ""
            for k in range(i + 1, min(i + 4, len(tagged_lines))):
                cand = tagged_lines[k][1].strip()
                if cand:
                    next_nonempty = cand
                    break
            if not next_nonempty or re.match(r"^\d{1,3}$", next_nonempty) or len(next_nonempty) < 6:
                i += 1
                continue
            if num_val == 1 and last_table_qnum == 0:
                pass
            elif re.match(r"^(?:page\s*\d+|section|part)", next_nonempty, re.IGNORECASE):
                i += 1
                continue

        # Ignore numbered prose bullets unless inside a question section or explicitly prefixed (Q1 / Ex 1)
        if not in_question_section and not q_num.startswith("Ex") and not re.match(r"^Q", line, re.IGNORECASE):
            i += 1
            continue

        q_lines = [first_q_text] if first_q_text else []
        options: dict[str, str] = {}
        answer_lines: list[str] = []
        explanation_lines: list[str] = []
        scheme_lines: list[str] = []
        detected_table_marks: Optional[int] = None
        mode = "question"
        blank_streak = 0

        j = i + 1
        while j < len(tagged_lines):
            _, nxt_raw = tagged_lines[j]
            nxt = nxt_raw.strip()
            if not nxt:
                blank_streak += 1
                if blank_streak >= 2 and mode in ("answer", "explanation", "scheme"):
                    break
                j += 1
                continue
            blank_streak = 0

            # Skip VI-alternative separators cleanly inside a question block
            if re.match(r"^(?:for\s+visually?\s+impaired|visually\s+impaired|students\s+to\s+attempt\s+either|note\s*:\s*the\s+following)", nxt, re.IGNORECASE):
                j += 1
                continue

            # Also capture embedded inline N×M=TOTAL formulas inside instruction lines (e.g. "5x5=25")
            if _marks_from_section_header(nxt) and len(nxt) < 95:
                break
            if _is_prose_heading(nxt):
                break

            # Detect trailing standalone marks integer inside table layout
            if is_table_paper and re.match(r"^[1-5]$", nxt):
                m_val = int(nxt)
                # Peek next non-empty line: if it's the next sequential question number or section header, this is marks!
                peek = ""
                for k in range(j + 1, min(j + 4, len(tagged_lines))):
                    c = tagged_lines[k][1].strip()
                    if c:
                        peek = c
                        break
                if (
                    (q_lines or options)
                    and (
                        not peek
                        or (peek.isdigit() and q_num.isdigit() and int(peek) == int(q_num) + 1)
                        or bool(_marks_from_section_header(peek))
                        or peek.lower().startswith(("assertion", "the following", "students to attempt", "or"))
                    )
                ):
                    detected_table_marks = m_val
                    j += 1
                    break

            nxt_q = _match_question_start(nxt, allow_bare_number=allow_bare)
            if nxt_q:
                nq_num, nq_rest = nxt_q
                is_bare_nxt = nq_rest == "" and nq_num.isdigit() and re.match(r"^\d+$", nxt)
                if is_bare_nxt:
                    if allow_bare and q_num.isdigit() and int(nq_num) == int(q_num) + 1:
                        break
                else:
                    # Explicit punctuation like "2." or "Q2." or "2. Text" ALWAYS starts a new question!
                    break

            # Handle bilingual TN DGE uppercase duplicate Tamil option block "(A) ... (B) ... (C) ... (D)" appearing BEFORE the English stem
            if is_bilingual and not re.search(r"[A-Za-z]{4,}", " ".join(q_lines)) and (
                re.match(r"^\([A-D]\)(?:\s|$)", nxt)
                or (mode == "skip_tamil_opts" and not re.match(r"^[A-Z][a-z]+\s+[a-z]+", nxt) and len(nxt) <= 28)
            ):
                q_lines = []
                mode = "skip_tamil_opts"
                j += 1
                continue
            if mode == "skip_tamil_opts":
                mode = "question"

            # In bilingual papers, if we already collected Tamil options (uppercase A-D) with a very short/empty stem
            # and now hit a genuine English sentence, reset and parse the English question cleanly.
            if (
                is_bilingual
                and mode == "options"
                and len(options) >= 3
                and len(" ".join(q_lines).strip()) < 25
                and re.match(r"^[A-Z][a-z]+\s+[a-z]+", nxt)
                and len(nxt) >= 18
            ):
                q_lines = [nxt]
                options = {}
                mode = "question"
                j += 1
                continue

            ans_m = ans_re.match(nxt)
            exp_m = exp_re.match(nxt) if not re.match(r"^reason\s*\(r\)\s*:", nxt, re.IGNORECASE) else None
            sch_m = scheme_re.match(nxt)
            # CRITICAL FIX: In descriptive/long-answer sections (marks >= 2, e.g. TN DGE 5x5=25 Q38/Q39/Q42, 3x8=24 Q43-Q45),
            # "(அ) ... அல்லது (ஆ) ..." and "(a) ... OR (b) ..." are INTERNAL CHOICE alternatives — NOT MCQ options!
            is_internal_choice_section = current_marks >= 2 and current_qtype not in ("MCQ", "fill_blank", "true_false")
            is_choice_marker = bool(re.match(r"^(?:அல்லது|or|\([அஆab]\))\b", nxt.strip(), re.IGNORECASE))
            if is_internal_choice_section and (is_choice_marker or not options):
                inline_opts = {}
                standalone_opt = None
            else:
                inline_opts = _extract_inline_options(nxt) if not ans_m else {}
                standalone_opt = _match_standalone_option_label(nxt) if (not ans_m and not inline_opts) else None

            # Stop absorbing textbook solution/note paragraphs or Hindi A/R direction blocks into MCQ options
            if mode == "options" and re.match(r"^(?:solution\b|sol\.?\s*:|note\s*that\b|unit\s+\d+\b|example\s+\d+|fig(?:ure)?\.?\s+\d+|प्रश्न\s+संख्या\b|\*कृपया)", nxt, re.IGNORECASE):
                break
            # In CBSE table papers, a bare mark integer right after option D ends the MCQ
            if mode == "options" and is_table_paper and re.match(r"^[1-5]$", nxt):
                break

            if inline_opts:
                options.update(inline_opts)
                mode = "options"
            elif standalone_opt:
                # Option value may be on the next line(s); avoid treating "(b)" OR-parts in 2-5 mark Qs as MCQ opts
                if not (standalone_opt == "A" and not q_lines) and not (current_marks >= 2 and not options and standalone_opt != "A"):
                    # In bilingual papers, lowercase (a)/(b)/(c)/(d) is the English block: reset if Tamil block had only garbage
                    if is_bilingual and standalone_opt == "A" and nxt.startswith("(a)") and options and len(" ".join(q_lines).strip()) < 20:
                        options = {}
                    options.setdefault(standalone_opt, "")
                    mode = "options"
            elif ans_m:
                answer_lines.append(ans_m.group(1).strip())
                mode = "answer"
            elif exp_m:
                explanation_lines.append(exp_m.group(1).strip())
                mode = "explanation"
            elif sch_m:
                scheme_lines.append(sch_m.group(1).strip())
                mode = "scheme"
            else:
                # Allow more lines for bilingual/equation-heavy/internal-choice descriptive questions
                max_q_lines = 40 if (is_bilingual or current_marks >= 5) else 16
                if mode == "question" and len(q_lines) < max_q_lines:
                    # Skip bare TN DGE exam paper code lines like "9017" or single-letter "M"
                    if re.match(r"^\d{4}$", nxt) or nxt in ("M", "A", "B"):
                        j += 1
                        continue
                    # Stop absorbing visually-impaired alternative block at the end of a question
                    if re.search(r"செவி\s*மாற்றுத்\s*திறனாளர்களுக்கான\s*மாற்று\s*வினா", nxt):
                        break
                    q_lines.append(nxt)
                elif mode == "options" and options and len(nxt) < 120:
                    last_opt_key = list(options.keys())[-1]
                    candidate_val = _clean_stacked_math_text(f"{options[last_opt_key]} {nxt}".strip())
                    if len(candidate_val) <= 220:
                        options[last_opt_key] = candidate_val
                    else:
                        break
                elif mode == "answer" and len(answer_lines) < 12:
                    answer_lines.append(nxt)
                elif mode == "explanation" and len(explanation_lines) < 8:
                    explanation_lines.append(nxt)
                elif mode == "scheme" and len(scheme_lines) < 6:
                    scheme_lines.append(nxt)
                else:
                    break
            j += 1

        orig_q_text = " ".join(q_lines).strip()
        q_text = orig_q_text
        # Filter out standalone Example lines whose body starts with figure/prose continuation or duplicate margin label
        if q_num.startswith("Ex "):
            if not q_text or _is_bad_example_tail(q_text):
                i = j
                continue
            if q_num in seen_ex_nums and line.strip().isupper():
                i += 1
                continue
            if re.match(r"^(?:[=–\-+]|\([ivx]+\)|solution\b|notice\s+the\b)", q_text, re.IGNORECASE):
                i = j
                continue
            if q_num in seen_ex_nums:
                i = j
                continue
        # Strip trailing single-digit mark stamp from option D in table papers
        if is_table_paper and options:
            for ok in list(options.keys()):
                options[ok] = re.sub(r"\s+[1-5]\s*$", "", options[ok]).strip()
        # Strip TN DGE trailing mark-table, page-code & stray page-number footers (e.g. "6x2=12 7", "? 7", "3 9017 M")
        q_text = re.sub(r"\s+\d+\s*[x×]\s*\d+\s*=\s*\d+(?:\s+\d{1,2})?\s*$", "", q_text).strip()
        q_text = re.sub(r"\s+\d{1,2}\s+\d{4}\s+[A-Z]\s*$", "", q_text).strip()
        q_text = re.sub(r"([?.!])\s+\d{1,2}$", r"\1", q_text).strip()
        # Strip merged trailing SECTION / PART / பிரிவு / பகுதி block if any slipped past header check
        # (preserve legitimate references like "பகுதி 15" = Constitution Part 15 by checking separator dash/colon or end-of-block!)
        q_text = re.sub(r"\s+(?:SECTION|PART|பிரிவு|பகுதி)\s*[-–—:]\s*(?:[IVX1-5]|[A-E])\b.*$", "", q_text, flags=re.IGNORECASE).strip()
        # Normalize unwanted Tamil mid-word syllable hyphenation while preserving original_question_text!
        from app.services.tamil_encoding import fix_tamil_hyphenation
        q_text = fix_tamil_hyphenation(q_text)
        if options:
            cleaned_opts = {}
            for ok, ov in options.items():
                ov_clean = re.sub(r"\s+\d{1,2}\s+\d{4}\s+[A-Z]\s*$", "", ov).strip()
                ov_clean = re.sub(r"\s+\d+\s*[x×]\s*\d+\s*=\s*\d+(?:\s+\d{1,2})?\s*$", "", ov_clean).strip()
                if ov_clean:
                    cleaned_opts[ok] = ov_clean
            options = cleaned_opts
            # If only a single option "A" was captured and it looks like a numbered sub-solution "(i) ...", drop bogus option
            if len(options) == 1 and ("A" in options and re.match(r"^\(i\)\s+", options["A"])):
                options = {}
        # Drop pure half-cut lowercase continuation fragments (while keeping valid math/code/Greek starts!)
        _valid_lower_start = bool(re.match(r"^(?:[xyzabcmnpqk]\s*[=+\-*^<>\(]|let\s+|def\s+|str|print|int|for\s+|if\s+|α|β|γ|θ|λ|μ|π|σ|ω|sin|cos|tan|log|f\(|g\()", q_text))
        is_half_cut = bool(q_text and q_text[0].islower() and not _valid_lower_start and not re.search(r"[\u0B80-\u0BFF]", q_text[:3]))
        # In bilingual papers, keep cleanly decoded Tamil Unicode AND English text!
        # Strip ONLY unmapped non-Tamil regional legacy prefix if present.
        if is_bilingual:
            from app.services.tamil_encoding import _looks_like_kannada_legacy, _looks_like_malayalam_legacy, _looks_like_telugu_legacy
            if _looks_like_telugu_legacy(q_text) or _looks_like_kannada_legacy(q_text) or _looks_like_malayalam_legacy(q_text):
                eng_m = re.search(r"\b(The|A|An|In|If|When|Which|What|Why|How|Define|State|Mention|Write|Give|Draw|Derive|Obtain|Calculate|Two|Light|Show|Explain|List|Emission|Inside)\s+[A-Za-z]", q_text)
                if eng_m and eng_m.start() > 0:
                    q_text = q_text[eng_m.start():].strip()
        q_type, q_marks = current_qtype, current_marks
        if detected_table_marks:
            q_marks = detected_table_marks
            q_type = "MCQ" if (detected_table_marks == 1 and len(options) >= 2) else f"{detected_table_marks}_mark"

        inline = _inline_marks(q_text)
        if inline:
            q_type, q_marks = inline

        if len(options) >= 2 and q_marks <= 1:
            q_type = "MCQ"
            q_marks = 1
        elif "____" in q_text or "..." in q_text:
            if q_type == "1_mark" or (q_marks == 1 and len(options) < 2):
                q_type = "fill_blank"
                q_marks = 1

        ans_text = " ".join(answer_lines).strip()
        if not ans_text and q_num in answer_key_map:
            ans_text = answer_key_map[q_num]

        if q_type == "MCQ" and ans_text:
            letter_match = re.match(r"^\(?([A-Da-d])\)?(?:[\).:\s]|$)", ans_text)
            if letter_match:
                ans_text = letter_match.group(1).upper()

        norm_q_key = re.sub(r"\s+", " ", q_text.lower()).strip()
        is_instruction = bool(
            re.match(
                r"^(?:All Questions are compulsory|Draw neat and clean|Take\s+π|Use of calculators|This question paper contains|Read the following instructions|Question\s+\d+\s+to\s+\d+\s+are|Q\.?\s*No\.?\s+\d+\s+to\s+\d+\s+are|The following\s+(?:two|three|four)\s+questions\s+consist|Section\s+[A-E]\s+(?:would|has|is)|Answer\s+all\s+the\s+questions|Note\s*:)",
                q_text,
                re.IGNORECASE,
            )
        )
        # Allow up to 2200 chars for long internal-choice 5/7/8/10/14-mark questions!
        max_len = 2200 if q_marks >= 5 else 1100
        if 8 <= len(q_text) <= max_len and not is_instruction and not is_half_cut and norm_q_key not in seen_q_texts:
            seen_q_texts.add(norm_q_key)
            if q_num.startswith("Ex "):
                seen_ex_nums.add(q_num)
            if is_bare and q_num.isdigit():
                seen_q_nums_in_table.add(int(q_num))
                last_table_qnum = int(q_num)

            exp_text = " ".join(explanation_lines).strip()
            sch_text = " ".join(scheme_lines).strip()
            is_math = detect_is_math(q_text, ans_text)

            q_cat = current_category
            q_yr = current_exam_year
            yr_inline = re.search(r"[\[(](?:CBSE|TN|State\s*Board|Board)?\s*(20\d{2})[\])]", q_text, re.IGNORECASE)
            if yr_inline:
                q_cat = "previous_year"
                q_yr = yr_inline.group(1)

            default_exp = (
                (f"Textbook answer: {ans_text}" if q_type != "MCQ" else f"Correct option is {ans_text}.")
                if ans_text
                else "Answer key was not included in the source PDF."
            )

            from app.services.tamil_encoding import validate_question_text

            base_enc_status = "ocr_recovered" if ocr_used else ("converted_legacy" if re.search(r"[\u0B80-\u0BFF]", q_text) and is_bilingual else "valid")
            q_val = validate_question_text(
                question_text=q_text,
                options=options if options else None,
                correct_answer=ans_text,
                medium=medium,
                subject=subject,
                base_status=base_enc_status,
                source_pdf=source_pdf,
                page_number=page_num,
            )

            questions.append(
                ExtractedQuestion(
                    question_number=q_num,
                    question_type=q_type,
                    marks=q_marks,
                    question_text=q_text,
                    options=options if options else None,
                    correct_answer=ans_text,
                    marking_scheme=sch_text,
                    keywords=extract_keywords(f"{ans_text} {sch_text}"),
                    explanation=exp_text or default_exp,
                    topic=current_topic,
                    page_number=page_num,
                    is_math=is_math,
                    question_category=q_cat,
                    exam_year=q_yr,
                    source_type="pdf_extracted",
                    encoding_status=q_val.encoding_status,
                    extraction_issues="; ".join(q_val.issues),
                    original_question_text=orig_q_text,
                )
            )
        i = j

    return questions


def parse_pdf_document(
    file_path: Path,
    chapter_name: str,
    medium: str = "English",
    target_subject: Optional[str] = None,
    max_pages: Optional[int] = None,
    extract_toc: bool = False,
    skip_questions: bool = False,
) -> ParsedPDFResult:
    pages, total_pages, ocr_used = extract_pages_from_pdf(
        file_path,
        medium=medium,
        max_pages=max_pages,
        enable_ocr=(max_pages is None),
    )
    pages_parsed = min(total_pages, max_pages) if max_pages else total_pages
    truncated = bool(max_pages and total_pages > max_pages)
    toc_chapters: list[ExtractedChapterInfo] = []
    if extract_toc:
        toc_chapters = extract_toc_chapters(file_path)

    was_split = False
    if target_subject:
        split_pages, was_split = extract_subject_pages(pages, target_subject)
        if was_split:
            pages = split_pages
            pages = _strip_bilingual_legacy_lines(pages, medium, subject=target_subject)

    cleaned_pages: list[tuple[int, str]] = []
    for p_num, p_txt in pages:
        kept = [ln for ln in p_txt.splitlines() if not _is_header_or_footer(ln, preserve_bare_numbers=True)]
        cleaned_pages.append((p_num, "\n".join(kept)))
    raw_text = "\n\n".join(txt for _, txt in cleaned_pages)
    topics = detect_topics(raw_text)
    chunks = chunk_pages(cleaned_pages, topics)
    questions = (
        []
        if skip_questions
        else parse_questions_from_pages(
            cleaned_pages,
            default_topic=topics[0] if topics else chapter_name,
            is_bilingual=was_split,
            medium=medium,
            subject=target_subject or "",
            source_pdf=file_path.name,
            ocr_used=ocr_used,
        )
    )
    enc_counts: dict[str, int] = {}
    for q in questions:
        enc_counts[q.encoding_status] = enc_counts.get(q.encoding_status, 0) + 1
    needs_review_count = enc_counts.get("needs_review", 0)
    summary = raw_text[:600].replace("\n", " ").strip()
    if len(raw_text) > 600:
        summary += "..."
    return ParsedPDFResult(
        total_pages=total_pages,
        raw_text=raw_text,
        ocr_used=ocr_used,
        topics=topics,
        summary=summary,
        chunks=chunks,
        questions=questions,
        toc_chapters=toc_chapters,
        pages_parsed=pages_parsed,
        truncated=truncated,
        encoding_summary=enc_counts,
        needs_review_count=needs_review_count,
    )
