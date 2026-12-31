"""
Comprehensive Tamil PDF Encoding & Question Extraction Test Suite.
Tests:
1. Official TN 10th Social Science 2025 question paper (2025_MAR_10_QUESTION_PAPER.pdf)
2. English-only PDF (100% pure English preserved)
3. Unicode Tamil PDF (valid Unicode Tamil preserved + TAU-Paalai repair without damaging valid Tamil)
4. Legacy Tamil font PDFs (Vanavil-Avvaiyar AND Bamini — distinct detection, no blind assumption)
5. Scanned Tamil PDF (image-only PDF triggers OCR path cleanly — Gemini Vision OCR / Tesseract)
6. Mixed Tamil-English questions (preserves FAO, A/B/C, numbers, math symbols, units)
7. Non-Tamil regional legacy fonts (Telugu, Kannada, Malayalam never mis-converted to Tamil)
8. Validation gate (corrupted / binary / U+FFFD text marked needs_review with PDF ref, NEVER verified)
"""
import io
import sys
import tempfile
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, r"c:\Users\sindhu\smart learning website\backend")

from app.services.tamil_encoding import (
    decode_bamini_text,
    decode_pdf_page_with_fonts,
    decode_vanavil_text,
    detect_text_encoding,
    repair_tau_unicode_tamil,
    validate_question_text,
)
from app.services.pdf_parser import extract_pages_from_pdf, parse_pdf_document


def _make_text_pdf(path: Path, lines: list[str]) -> Path:
    doc = fitz.open()
    pg = doc.new_page()
    y = 72
    for ln in lines:
        pg.insert_text((50, y), ln, fontsize=11)
        y += 18
    doc.save(str(path))
    doc.close()
    return path


def _make_scanned_pdf_from_page(src_pdf: Path, src_page_idx: int, dest_pdf: Path) -> Path:
    """Render a real PDF page to a raster PNG and wrap it in an image-only PDF (zero text layer!)."""
    src = fitz.open(str(src_pdf))
    pix = src[src_page_idx].get_pixmap(dpi=180)
    png = pix.tobytes("png")
    src.close()

    out = fitz.open()
    pg = out.new_page(width=pix.width, height=pix.height)
    pg.insert_image(fitz.Rect(0, 0, pix.width, pix.height), stream=png)
    out.save(str(dest_pdf))
    out.close()
    return dest_pdf


def test_vanavil_2025_tn_10th_social_science_exact_match():
    """Verify exact decoded match against 2025_MAR_10_QUESTION_PAPER.pdf visual PNGs."""
    # Exact string from user's bug report (Q15, p.111)
    assert (
        decode_vanavil_text("^Ú&á¨£õÛ¯¨ ÷£õ›ß •UQ¯zxÁzøu } GÆÁõÖ ©v¨¥k ö\\´Áõ´ ?")
        == "சீன-ஜப்பானியப் போரின் முக்கியத்துவத்தை நீ எவ்வாறு மதிப்பீடு செய்வாய் ?"
    )
    # Verify actual PDF file on disk via span-level decoder
    candidates = list(Path(r"c:\Users\sindhu\smart learning website\backend\data\textbooks").rglob("2025_MAR_10_QUESTION_PAPER.pdf"))
    if not candidates:
        pytest.skip("2025_MAR_10_QUESTION_PAPER.pdf not stored locally")
    pdf_path = candidates[0]
    doc = fitz.open(str(pdf_path))

    # p.111 (0-idx 110): Q13, Q14, Q15, Q16, Q17
    t111, m111 = decode_pdf_page_with_fonts(doc[110])
    assert m111["encoding_detected"] == "vanavil_avvaiyar"
    assert "சீன-ஜப்பானியப் போரின் முக்கியத்துவத்தை நீ எவ்வாறு மதிப்பீடு செய்வாய் ?" in t111
    assert "How do you assess the importance of Sino-Japanese war ?" in t111
    assert "பொருளாதாரப் பெருமந்தம் இந்திய வேளாண்மையின் மீது எத்தகையத் தாக்கத்தை" in t111
    assert "பாளையக்காரர்களின் கடமைகள் யாவை ?" in t111
    assert "(அ) செலவு முறை" in t111
    assert "(ஆ) மதிப்பு கூட்டு முறை" in t111
    assert "1994" in t111

    # p.112 (0-idx 111): Q27 mixed English acronym + Tamil!
    t112, m112 = decode_pdf_page_with_fonts(doc[111])
    assert m112["encoding_detected"] == "vanavil_avvaiyar"
    assert "FAO -வின் படி உணவு பாதுகாப்பை வரையறு." in t112
    assert "Define food security according to FAO." in t112
    assert "ஸ்டார்ட் அப் இந்தியா திட்டம் குறித்து நீவிர் அறிவது யாது ?" in t112

    # Non-Tamil regional pages in SAME booklet MUST NOT be mis-decoded as Tamil!
    for pno, label in [(12, "Telugu"), (20, "Malayalam"), (26, "Kannada")]:
        _, m_reg = decode_pdf_page_with_fonts(doc[pno])
        assert m_reg["converted_legacy"] is False, f"{label} p.{pno+1} must NOT be converted as Tamil!"
        assert m_reg["encoding_detected"] == "corrupted_regional"

    doc.close()


def test_bamini_distinct_detection_and_conversion():
    """Detect Bamini strictly (not blindly) and convert cleanly."""
    sample = "ªê™ Þ¬ô º¡ õ÷˜„C"
    assert detect_text_encoding(sample) == "bamini"
    assert decode_bamini_text(sample) == "செல் இலை முன் வளர்ச்சி"

    sample2 = "Uv«ì£ªü¡ ªðKŠ÷‹"
    assert detect_text_encoding(sample2) == "bamini"
    assert decode_bamini_text(sample2) == "ஹிஸ்டோஜென் பெரிப்ளம்"

    # Vanavil must NOT be classified as Bamini
    assert detect_text_encoding("^Ú&á¨£õÛ¯¨ ÷£õ›ß •UQ¯zxÁzøu") == "vanavil_avvaiyar"


def test_unicode_tamil_preserved_and_tau_paalai_repaired():
    """Valid Tamil Unicode MUST stay untouched; only broken TAU-Paalai glitches get fixed."""
    valid_ta = "பட்டம், அண்ணன், மமதை, ததும்பு, நியூட்டனின் இரண்டாம் விதி: F = ma"
    assert detect_text_encoding(valid_ta) == "unicode_tamil"
    repaired, mod = repair_tau_unicode_tamil(valid_ta)
    assert repaired == valid_ta
    assert mod is False

    # Broken TAU-Paalai artifacts from official TN SCERT textbooks
    broken = "தமிழ்்நநாடு அரசு — ஐரோ\ufffdோப்பிய போHோரில் இருபHொருட்களின் தாக்்கத்்ததை க ொண்ட சொ\ufffdொற்்கள்"
    assert detect_text_encoding(broken) == "unicode_tamil_broken"
    fixed, mod2 = repair_tau_unicode_tamil(broken)
    assert mod2 is True
    assert "தமிழ்நாடு" in fixed
    assert "ஐரோப்பிய" in fixed
    assert "போரில்" in fixed
    assert "இருபொருட்களின்" in fixed
    assert "தாக்கத்தை" in fixed
    assert "கொண்ட" in fixed
    assert "சொற்கள்" in fixed
    assert "\ufffd" not in fixed


def test_english_only_and_scientific_symbols_preserved():
    """English-only text with math/science symbols (° ± × ÷ µ ² ³ Å π Ω) stays 100% untouched."""
    with tempfile.TemporaryDirectory() as td:
        pdf_p = _make_text_pdf(
            Path(td) / "eng.pdf",
            [
                "PART - I",
                "1. Wavelength of light is 4000 A and angle is 45 deg.",
                "A) 2.5 m/s  B) 0.5 m/s  C) 10 N m  D) 36 N m",
                "Answer: B",
            ],
        )
        res = parse_pdf_document(pdf_p, "Physics Ch 1", medium="English")
        assert len(res.questions) >= 1
        q = res.questions[0]
        assert q.encoding_status == "valid"
        assert "Wavelength of light is 4000 A" in q.question_text

    # Scientific units check
    v = validate_question_text(
        "Calculate energy for wavelength 4000 Å, sin15º cos15º, angle 60°, R = 10 Ω, Δx = 2×10⁻³ m.",
        medium="English",
        subject="Physics",
    )
    assert v.is_valid is True


def test_validation_gate_flags_corrupted_text_as_needs_review():
    """Corrupted legacy / binary / U+FFFD text MUST be flagged needs_review with PDF ref."""
    v1 = validate_question_text(
        "^Ú&á¨£õÛ¯¨ ÷£õ›ß •UQ¯zxÁzøu",
        medium="Tamil",
        subject="Social Science",
        source_pdf="sample.pdf",
        page_number=5,
    )
    assert v1.is_valid is False
    assert v1.encoding_status == "needs_review"
    assert any("sample.pdf" in iss and "p.5" in iss for iss in v1.issues)

    v2 = validate_question_text(
        "விந்துத்திரவம் \x81¼{f\x88 ºg\x88 \x82Às",
        medium="Tamil",
        subject="Zoology",
        source_pdf="12th_Zoology_TM_Text.pdf",
        page_number=22,
    )
    assert v2.is_valid is False
    assert v2.encoding_status == "needs_review"

    v3 = validate_question_text(
        "What is the capital city of India?",
        medium="Tamil",
        subject="Social Science",
        source_pdf="broken.pdf",
        page_number=3,
    )
    assert v3.is_valid is False
    assert v3.encoding_status == "needs_review"


def test_mixed_tamil_english_validation():
    """Mixed Tamil + English + math expressions pass validation cleanly."""
    q = "FAO -வின் படி உணவு பாதுகாப்பை வரையறு. Define food security. Given F = 40 N, d = 90 cm = 0.90 m, M = 36 Nm."
    v = validate_question_text(q, medium="Tamil", subject="Social Science")
    assert v.is_valid is True


def test_scanned_tamil_pdf_triggers_ocr_recovery():
    """Wrap p.111 of 2025_MAR_10_QUESTION_PAPER.pdf as image-only (0 text layer) and verify OCR recovers Tamil."""
    candidates = list(Path(r"c:\Users\sindhu\smart learning website\backend\data\textbooks").rglob("2025_MAR_10_QUESTION_PAPER.pdf"))
    if not candidates:
        pytest.skip("2025_MAR_10_QUESTION_PAPER.pdf not stored locally")
    from app.services.rag_engine import has_ai_credentials
    import shutil
    if not has_ai_credentials() and not shutil.which("tesseract"):
        pytest.skip("No OCR engine (Tesseract or Gemini Vision) configured")

    with tempfile.TemporaryDirectory() as td:
        scanned_p = _make_scanned_pdf_from_page(candidates[0], 110, Path(td) / "scanned_ta_2025.pdf")
        # Confirm image-only PDF truly has zero text layer
        d_chk = fitz.open(str(scanned_p))
        assert (d_chk[0].get_text("text") or "").strip() == ""
        d_chk.close()

        pages, total, ocr_used = extract_pages_from_pdf(scanned_p, medium="Tamil", enable_ocr=True, max_ocr_pages=1)
        assert total == 1
        assert ocr_used is True
        assert pages
        recovered_txt = pages[0][1]
        assert "சீன" in recovered_txt or "ஜப்பானிய" in recovered_txt or "பாளையக்கார" in recovered_txt
        v = validate_question_text(recovered_txt, medium="Tamil", subject="Social Science", base_status="ocr_recovered")
        assert v.is_valid is True
        assert v.encoding_status == "ocr_recovered"
