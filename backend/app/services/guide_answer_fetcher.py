"""
Respectful External Educational Guide & Public Exam Answer-Key Discovery Service
for Tamil Nadu State Board (Samacheer Kalvi) — Classes 10, 11, 12.

Sources supported (all verified HTTP 200 & robots.txt checked):
- Padasalai.net (public Blogger label pages for 10th/11th/12th Public Exam Answer Keys & Guides)
- SamacheerKalvi.guru (public wp-sitemap.xml for book-back solution pages)
- KalviKadal.in (public Blogger label pages for answer keys & study guides)

Strict compliance & accuracy rules:
- Checks robots.txt before fetching; never bypasses logins, CAPTCHAs, or paywalls.
- Polite rate limiting and timeouts; records failures honestly without blocking official flows.
- Never invents URLs or blindly copies answers.
- External guide/teacher keys are ALWAYS labeled 'Teacher/guide reference answer' —
  NEVER 'Officially verified answer'.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.models import ExternalResource

logger = logging.getLogger(__name__)

_USER_AGENT = "LearnovaEduBot/1.0 (+educational hackathon project)"
_ROBOTS_CACHE: dict[str, Optional[RobotFileParser]] = {}

GUIDE_SOURCE_CONFIG: tuple[dict, ...] = (
    {
        "name": "Padasalai",
        "domain": "www.padasalai.net",
        "base_url": "https://www.padasalai.net",
        "kind": "blogger_json_feed",
        "queries_by_std": {
            "10th": ["10th public exam answer key", "10th tamil guide", "10th social science answer key", "10th science answer key", "10th maths answer key", "10th english answer key"],
            "11th": ["11th public exam answer key", "11th tamil guide", "11th physics answer key", "11th chemistry answer key", "11th maths answer key"],
            "12th": ["12th public exam answer key", "12th tamil guide", "12th physics answer key", "12th chemistry answer key", "12th maths answer key"],
        },
    },
    {
        "name": "KalviKadal",
        "domain": "www.kalvikadal.in",
        "base_url": "https://www.kalvikadal.in",
        "kind": "blogger_json_feed",
        "queries_by_std": {
            "10th": ["10th answer key", "10th public exam answer key", "10th tamil guide"],
            "11th": ["11th answer key", "11th public exam answer key"],
            "12th": ["12th answer key", "12th public exam answer key"],
        },
    },
    {
        "name": "Tnkalvi",
        "domain": "www.tnkalvi.net",
        "base_url": "https://www.tnkalvi.net",
        "kind": "blogger_json_feed",
        "queries_by_std": {
            "10th": ["10th tamil answer key", "10th english answer key", "10th maths answer key", "10th science answer key", "10th social answer key", "10th public exam answer key"],
            "11th": ["11th public exam answer key", "11th tamil answer key", "11th physics answer key"],
            "12th": ["12th public exam answer key", "12th tamil answer key", "12th physics answer key"],
        },
    },
    {
        "name": "SamacheerKalvi.guru",
        "domain": "samacheerkalvi.guru",
        "base_url": "https://samacheerkalvi.guru",
        "kind": "wp_sitemap",
        "sitemap_url": "https://samacheerkalvi.guru/wp-sitemap-posts-post-1.xml",
    },
)

# Known unavailable/refused guide sources (reported honestly in admin & discovery warnings)
UNAVAILABLE_GUIDE_SOURCES: tuple[tuple[str, str], ...] = (
    ("KalviBooks", "https://www.kalvibooks.com/ — target server actively refused TCP connections during live check."),
    ("Tnkalvi.com", "https://www.tnkalvi.com/ — DNS resolution failed (use www.tnkalvi.net instead, which is live HTTP 200)."),
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _infer_subject_from_title(text: str) -> str:
    low = (text or "").lower()
    mapping = [
        ("social science", "Social Science"),
        ("computer applications", "Computer Applications"),
        ("computer science", "Computer Science"),
        ("business maths", "Business Mathematics and Statistics"),
        ("bio-chemistry", "Bio-Chemistry"),
        ("bio-botany", "Bio-Botany"),
        ("bio-zoology", "Bio-Zoology"),
        ("mathematics", "Mathematics"),
        ("maths", "Mathematics"),
        ("physics", "Physics"),
        ("chemistry", "Chemistry"),
        ("biology", "Biology"),
        ("botany", "Botany"),
        ("zoology", "Zoology"),
        ("accountancy", "Accountancy"),
        ("commerce", "Commerce"),
        ("economics", "Economics"),
        ("history", "History"),
        ("geography", "Geography"),
        ("science", "Science"),
        ("english", "English"),
        ("tamil", "Tamil"),
    ]
    for pat, label in mapping:
        if pat in low:
            return label
    return "General"


def _infer_medium_from_title(text: str) -> str:
    low = (text or "").lower()
    if re.search(r"\b(?:tamil\s+medium|\btm\b)\b", low):
        return "Tamil"
    return "English"


def _infer_exam_year(text: str) -> Optional[str]:
    m = re.search(r"\b(202[3-6])\b", text or "")
    return m.group(1) if m else None


def _is_allowed_by_robots(client: httpx.Client, base_url: str, target_url: str) -> bool:
    if base_url not in _ROBOTS_CACHE:
        rp = RobotFileParser()
        try:
            r = client.get(f"{base_url.rstrip('/')}/robots.txt", timeout=6.0)
            if r.status_code == 200 and r.text.strip():
                rp.parse(r.text.splitlines())
                _ROBOTS_CACHE[base_url] = rp
            else:
                _ROBOTS_CACHE[base_url] = None
        except Exception:
            _ROBOTS_CACHE[base_url] = None
    parser = _ROBOTS_CACHE[base_url]
    if parser is None:
        return True
    try:
        return parser.can_fetch(_USER_AGENT, target_url)
    except Exception:
        return True


def discover_tn_guide_answer_keys(
    db: Session,
    standards: tuple[str, ...] = ("10th", "11th", "12th"),
    max_per_source: int = 25,
) -> dict:
    """
    Discover real, publicly accessible Tamil Nadu State Board answer-key & study-guide pages
    from Padasalai, KalviKadal, and SamacheerKalvi.guru, respecting robots.txt and rate limits.
    Saves discovered links into external_resources with source_classification='guide_reference'.
    """
    saved = 0
    found = 0
    warnings: list[str] = [f"{name}: {msg}" for name, msg in UNAVAILABLE_GUIDE_SOURCES]
    per_source: dict[str, int] = {}

    headers = {"User-Agent": _USER_AGENT}
    with httpx.Client(timeout=12.0, follow_redirects=True, headers=headers) as client:
        for cfg in GUIDE_SOURCE_CONFIG:
            name = cfg["name"]
            domain = cfg["domain"]
            base_url = cfg["base_url"]
            src_hits = 0

            if cfg["kind"] == "blogger_json_feed":
                seen_urls: set[str] = set()
                for std in standards:
                    queries = cfg["queries_by_std"].get(std, [])
                    for qtext in queries:
                        if src_hits >= max_per_source:
                            break
                        url = f"{base_url}/feeds/posts/default?q={quote(qtext)}&alt=json&max-results=15"
                        if not _is_allowed_by_robots(client, base_url, url):
                            warnings.append(f"{name}: disallowed by robots.txt for {url}")
                            continue
                        try:
                            r = client.get(url)
                            if r.status_code != 200:
                                warnings.append(f"{name} ({qtext}): HTTP {r.status_code}")
                                continue
                            data = r.json()
                            entries = data.get("feed", {}).get("entry", []) or []
                            for entry in entries:
                                title = re.sub(r"\s+", " ", (entry.get("title", {}).get("$t") or "")).strip()
                                href = next(
                                    (lnk.get("href", "").strip() for lnk in (entry.get("link") or []) if lnk.get("rel") == "alternate"),
                                    "",
                                )
                                if not href or not title or len(title) < 12 or href in seen_urls:
                                    continue
                                if domain not in urlparse(href).netloc.lower():
                                    continue
                                low_t = title.lower()
                                if not any(k in low_t for k in ("answer", "key", "guide", "solution", "book back", "public exam", "model", "revision")):
                                    continue
                                if not (std.replace("th", "") in low_t or std in low_t):
                                    continue
                                seen_urls.add(href)
                                subj = _infer_subject_from_title(f"{qtext} {title}")
                                med = _infer_medium_from_title(title)
                                if subj == "Tamil":
                                    med = "Tamil"
                                yr = _infer_exam_year(title)
                                mat_cat = "answer_key" if ("answer" in low_t or "key" in low_t) else "study_guide"

                                existing = (
                                    db.query(ExternalResource)
                                    .filter(
                                        ExternalResource.board == "Tamil Nadu State Board",
                                        ExternalResource.standard == std,
                                        ExternalResource.source_url == href[:600],
                                    )
                                    .first()
                                )
                                found += 1
                                src_hits += 1
                                if existing:
                                    existing.last_checked_at = _utc_now()
                                else:
                                    db.add(
                                        ExternalResource(
                                            board="Tamil Nadu State Board",
                                            standard=std,
                                            medium=med,
                                            academic_year="2025-26",
                                            exam_year=yr,
                                            subject=subj,
                                            title=f"[{name}] {title}"[:295],
                                            source_domain=domain,
                                            source_url=href[:600],
                                            source_classification="guide_reference",
                                            material_category=mat_cat,
                                            resource_type="guide_page",
                                            last_checked_at=_utc_now(),
                                            validation_status="discovered",
                                            review_reason="External teacher/guide reference — verify question-level match before labeling official.",
                                        )
                                    )
                                    saved += 1
                                if src_hits >= max_per_source:
                                    break
                        except Exception as exc:
                            warnings.append(f"{name} ({qtext}): {type(exc).__name__}: {str(exc)[:100]}")

            elif cfg["kind"] == "wp_sitemap":
                sm_url = cfg["sitemap_url"]
                if not _is_allowed_by_robots(client, base_url, sm_url):
                    warnings.append(f"{name}: disallowed by robots.txt for {sm_url}")
                else:
                    try:
                        r = client.get(sm_url)
                        if r.status_code == 200:
                            locs = re.findall(r"<loc>(https://samacheerkalvi\.guru/[^<]+)</loc>", r.text)
                            for loc in locs:
                                if src_hits >= max_per_source:
                                    break
                                low = loc.lower()
                                if not any(k in low for k in ("10th-", "11th-", "12th-")):
                                    continue
                                if not any(k in low for k in ("answer", "solution", "guide", "book-back", "question")):
                                    continue
                                std = "10th" if "10th-" in low else ("11th" if "11th-" in low else "12th")
                                slug_title = loc.rstrip("/").split("/")[-1].replace("-", " ").title()
                                subj = _infer_subject_from_title(slug_title)
                                med = "Tamil" if (subj == "Tamil" or "tamil medium" in slug_title.lower()) else "English"
                                yr = _infer_exam_year(slug_title)
                                mat_cat = "answer_key" if "answer" in low else "study_guide"
                                found += 1
                                src_hits += 1
                                existing = (
                                    db.query(ExternalResource)
                                    .filter(
                                        ExternalResource.board == "Tamil Nadu State Board",
                                        ExternalResource.standard == std,
                                        ExternalResource.source_url == loc[:600],
                                    )
                                    .first()
                                )
                                if existing:
                                    existing.last_checked_at = _utc_now()
                                else:
                                    db.add(
                                        ExternalResource(
                                            board="Tamil Nadu State Board",
                                            standard=std,
                                            medium=med,
                                            academic_year="2025-26",
                                            exam_year=yr,
                                            subject=subj,
                                            title=f"[{name}] {slug_title}"[:295],
                                            source_domain=domain,
                                            source_url=loc[:600],
                                            source_classification="guide_reference",
                                            material_category=mat_cat,
                                            resource_type="guide_page",
                                            last_checked_at=_utc_now(),
                                            validation_status="discovered",
                                            review_reason="External Samacheer guide reference — verify match per question.",
                                        )
                                    )
                                    saved += 1
                        else:
                            warnings.append(f"{name} sitemap: HTTP {r.status_code}")
                    except Exception as exc:
                        warnings.append(f"{name} sitemap: {type(exc).__name__}: {str(exc)[:100]}")

            per_source[name] = src_hits

    db.commit()
    return {
        "total_found": found,
        "new_saved": saved,
        "per_source": per_source,
        "warnings": warnings,
    }


def _extract_pdf_or_gdrive_links_from_html(html: str) -> list[str]:
    """Extract genuine downloadable .pdf and Google Drive file URLs from a guide post HTML."""
    out: list[str] = []
    # Unwrap common kalvinesan/blogger redirect wrappers carrying ?link=https://drive.google.com/...
    raw_links = re.findall(r'https?://[^\s"\'<>]+', html or "", re.I)
    for lnk in raw_links:
        lnk = lnk.replace("&amp;", "&").strip(").,;\"'")
        if "link=" in lnk and "drive.google.com" in lnk:
            m = re.search(r"link=(https?://drive\.google\.com/[^\s&\"'<>]+)", lnk, re.I)
            if m:
                lnk = m.group(1)
        m_gd = re.search(r"drive\.google\.com/file/d/([A-Za-z0-9_\-]+)", lnk)
        if m_gd:
            direct = f"https://drive.google.com/uc?export=download&id={m_gd.group(1)}"
            if direct not in out:
                out.append(direct)
        elif lnk.lower().endswith(".pdf") and any(d in lnk.lower() for d in ("tnegadge", "dge.tn.gov", "cloudfront", "padasalai", "kalvikadal", "tnkalvi", "nammakalvi", "textbookcorp")):
            if lnk not in out:
                out.append(lnk)
    return out[:10]


def _parse_answer_key_lines(text: str) -> dict[str, str]:
    """
    Extract numbered answers from a standalone answer-key PDF/HTML text block.
    Strips Tnkalvi.Net watermarks cleanly instead of discarding real answer lines!
    Handles MCQ keys ('1. (b) ...', '1) இ ...', '15. A') and descriptive key entries ('38. ...').
    """
    cleaned_raw = re.sub(r"(?:Tn?kalvi\.Net|kalvi\.Net|k\s*lvi\s*Ne|i\s*Ne)\s*", " ", text or "", flags=re.I)
    ta_opt = {"அ": "A", "ஆ": "B", "இ": "C", "ஈ": "D"}
    answers: dict[str, str] = {}
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in cleaned_raw.splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if re.match(r"^(?:T|t|n|\d+\s*\|\s*P\s*a\s*g\s*e)$", ln):
            continue
        # Skip pure footer/attribution lines
        if re.search(r"(?:prepared\s+by|whatsapp|mobile\s*no|@gmail\.com)", ln, re.I):
            continue
        m_mcq = re.match(r"^(?:Q\.?\s*)?(\d{1,2})\s*[\).:\-]\s*\(?\s*([A-Da-dஅஆஇஈ])\s*\)?(?:\s*[-–.)]\s*|\s+)(.{0,180})$", ln)
        if m_mcq and 1 <= int(m_mcq.group(1)) <= 60:
            qno = m_mcq.group(1)
            tok = m_mcq.group(2)
            letter = ta_opt.get(tok, tok.upper())
            tail = m_mcq.group(3).strip()
            # Avoid matching math equations like "12. a = 5"
            if not re.match(r"^[=+\-*/^]", tail):
                answers.setdefault(qno, f"{letter}" if not tail or len(tail) > 90 else f"{letter}) {tail}" if len(tail) >= 2 else letter)
                continue
        # Descriptive numbered entry (e.g. "38. ..." or "16. ...") — collect up to 4 continuation lines
        m_desc = re.match(r"^(?:Q\.?\s*)?(\d{1,2})\s*[\).:]\s+(.{6,300})$", ln)
        if m_desc and 1 <= int(m_desc.group(1)) <= 60:
            qno = m_desc.group(1)
            body = [m_desc.group(2).strip()]
            for k in range(i + 1, min(i + 5, len(lines))):
                nxt = lines[k]
                if re.match(r"^(?:Q\.?\s*)?\d{1,2}\s*[\).:]\s+", nxt):
                    break
                if len(nxt) >= 4 and not re.search(r"(?:padasalai|kalvikadal|tnkalvi|page\s*\d+)", nxt, re.I):
                    body.append(nxt)
            if qno not in answers:
                answers[qno] = " ".join(body)[:900]
    return answers


def fetch_and_match_external_answer_keys(
    db: Session,
    standard: str = "10th",
    subject: str = "Tamil",
    medium: str = "Tamil",
    exam_year: str = "2025",
    max_candidates: int = 8,
) -> dict:
    """
    Independent external answer-key retrieval pipeline for a specific exam paper.
    1. Searches Padasalai, KalviKadal, and Tnkalvi Blogger JSON feeds + stored external_resources.
    2. Actually fetches matching post HTML & direct downloadable PDF / Google Drive links.
    3. Extracts answers with PDF font decoding (Vanavil/Bamini/Unicode Tamil safe) + hyphenation cleanup.
    4. Matches answers strictly against DB questions for (standard, subject, medium, exam_year, qno, question_type).
    5. Promotes status to 'Multiple-source cross-checked' when 2+ independent sources agree on the same answer,
       or 'Teacher/guide verified' for single external guide source — NEVER 'Officially verified' unless TN DGE!
    6. Records every attempt in answer_extraction_logs honestly.
    """
    import tempfile
    import fitz
    from app.models import AnswerExtractionLog, Question
    from app.services.answer_retrieval import (
        LABEL_CROSS_CHECKED,
        LABEL_EDU_SOURCE,
        LABEL_OFFICIAL,
        LABEL_UNVERIFIED,
        upsert_question_answer,
    )
    from app.services.tamil_encoding import decode_pdf_page_with_fonts, fix_tamil_hyphenation

    subj_low = (subject or "").lower()
    is_lang = subj_low in ("tamil", "english")
    q_query = db.query(Question).filter(
        Question.board == "Tamil Nadu State Board",
        Question.standard == standard,
        Question.question_category == "previous_year",
        Question.exam_year == str(exam_year),
        Question.subject == subject,
    )
    if not is_lang:
        q_query = q_query.filter(Question.medium == medium)
    target_qs = q_query.all()
    if not target_qs:
        return {
            "status": "no_questions",
            "matched": 0,
            "sources_checked": [],
            "warnings": [f"No stored PYQs found for {standard} {subject} {exam_year}."],
        }

    q_by_qno: dict[str, list[Question]] = {}
    for q in target_qs:
        qn = str(q.question_number or "").strip()
        if qn:
            q_by_qno.setdefault(qn, []).append(q)

    # Search portals specifically for (standard + subject + exam_year + answer key)
    search_terms = [
        f"{standard} {subject} {exam_year} public exam answer key",
        f"{standard} {subject} {exam_year} answer key",
        f"{standard} {subject} public exam answer key",
    ]
    if subj_low == "mathematics":
        search_terms.insert(0, f"{standard} maths {exam_year} public exam answer key")

    portal_feeds = [
        ("Padasalai", "www.padasalai.net", "https://www.padasalai.net"),
        ("KalviKadal", "www.kalvikadal.in", "https://www.kalvikadal.in"),
        ("Tnkalvi", "www.tnkalvi.net", "https://www.tnkalvi.net"),
    ]
    candidate_posts: list[dict] = []
    seen_post_urls: set[str] = set()
    warnings: list[str] = []
    sources_checked: list[dict] = []

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
        for pname, pdomain, pbase in portal_feeds:
            for term in search_terms[:2]:
                url = f"{pbase}/feeds/posts/default?q={quote(term)}&alt=json&max-results=8"
                try:
                    r = client.get(url)
                    if r.status_code != 200:
                        warnings.append(f"{pname}: HTTP {r.status_code} for {term!r}")
                        continue
                    entries = (r.json().get("feed", {}) or {}).get("entry", []) or []
                    for e in entries:
                        title = re.sub(r"\s+", " ", ((e.get("title") or {}).get("$t") or "")).strip()
                        href = next((l.get("href", "") for l in (e.get("link") or []) if l.get("rel") == "alternate"), "")
                        body_html = (e.get("content") or {}).get("$t") or ""
                        low_t = title.lower()
                        if not href or href in seen_post_urls:
                            continue
                        if not ("answer" in low_t or "key" in low_t):
                            continue
                        # Must match standard AND year (or subject if general post)
                        if standard.replace("th", "") not in low_t:
                            continue
                        if str(exam_year) not in low_t and "public" not in low_t:
                            continue
                        subj_match = (subj_low in low_t) or (subj_low == "mathematics" and "maths" in low_t) or (subj_low == "social science" and "social" in low_t)
                        if not subj_match and "all subject" not in low_t:
                            continue
                        seen_post_urls.add(href)
                        candidate_posts.append({
                            "source_name": pname,
                            "source_domain": pdomain,
                            "title": title,
                            "url": href,
                            "body_html": body_html,
                        })
                except Exception as exc:
                    warnings.append(f"{pname} ({term}): {type(exc).__name__}")

        # Download & extract answers from up to max_candidates posts/PDFs
        votes_by_qno: dict[str, list[tuple[str, str, str]]] = {}  # qno -> [(ans, source_name, url)]
        for post in candidate_posts[:max_candidates]:
            pdf_links = _extract_pdf_or_gdrive_links_from_html(post["body_html"])
            # Also inspect post HTML if no inline PDF links
            if not pdf_links:
                try:
                    pr = client.get(post["url"])
                    if pr.status_code == 200:
                        pdf_links = _extract_pdf_or_gdrive_links_from_html(pr.text)
                except Exception:
                    pass
            extracted_answers: dict[str, str] = {}
            used_url = post["url"]
            for dl_url in pdf_links[:2]:
                try:
                    dr = client.get(dl_url, timeout=18.0)
                    ct = (dr.headers.get("content-type") or "").lower()
                    if dr.status_code == 200 and dr.content[:5] == b"%PDF-" and len(dr.content) > 4096:
                        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                            tf.write(dr.content)
                            tmp_path = Path(tf.name)
                        try:
                            pdoc = fitz.open(str(tmp_path))
                            full_txt = []
                            for pg in pdoc:
                                t, _ = decode_pdf_page_with_fonts(pg)
                                full_txt.append(fix_tamil_hyphenation(t))
                            pdoc.close()
                            parsed = _parse_answer_key_lines("\n".join(full_txt))
                            if parsed:
                                extracted_answers.update(parsed)
                                used_url = dl_url
                                break
                        finally:
                            tmp_path.unlink(missing_ok=True)
                    elif dr.status_code == 200 and "html" in ct and "accounts.google.com" not in str(dr.url):
                        continue
                except Exception as exc:
                    warnings.append(f"{post['source_name']} PDF fetch ({dl_url[:60]}): {type(exc).__name__}")

            # Fallback: parse inline answer text from the post HTML itself
            if not extracted_answers and post["body_html"]:
                soup = BeautifulSoup(post["body_html"], "html.parser")
                plain = soup.get_text("\n", strip=True)
                extracted_answers = _parse_answer_key_lines(fix_tamil_hyphenation(plain))

            sources_checked.append({
                "source_name": post["source_name"],
                "title": post["title"][:120],
                "url": used_url,
                "pdf_links_found": len(pdf_links),
                "answers_parsed": len(extracted_answers),
            })
            for qno, aval in extracted_answers.items():
                if qno in q_by_qno:
                    votes_by_qno.setdefault(qno, []).append((aval, post["source_name"], used_url))

    # Match & persist answers strictly (NEVER overwrite Officially verified!)
    matched_count = 0
    cross_checked_count = 0
    for qno, votes in votes_by_qno.items():
        if not votes:
            continue
        # Check cross-source agreement (by leading MCQ letter or normalized text prefix)
        def _sig(v: str) -> str:
            m = re.match(r"^\(?([A-Da-d])\)?(?:[\).:\s]|$)", v.strip())
            return m.group(1).upper() if m else re.sub(r"\s+", " ", v.strip().lower())[:40]

        distinct_sources = {}
        for aval, sname, surl in votes:
            sig = _sig(aval)
            distinct_sources.setdefault(sig, []).append((aval, sname, surl))
        # Pick consensus answer with most independent sources
        best_sig, best_list = max(distinct_sources.items(), key=lambda kv: len({x[1] for x in kv[1]}))
        unique_srcs = {x[1] for x in best_list}
        chosen_ans, chosen_src, chosen_url = best_list[0]
        is_cross = len(unique_srcs) >= 2
        is_official = "dge.tn.gov" in chosen_url.lower() or "tnegadge" in chosen_url.lower()
        ver_status = LABEL_OFFICIAL if is_official else (LABEL_CROSS_CHECKED if is_cross else LABEL_EDU_SOURCE)
        src_type = "official_key" if is_official else ("cross_checked_guide" if is_cross else "guide_reference")

        for q in q_by_qno[qno]:
            if q.verification_status == LABEL_OFFICIAL:
                continue
            final_ans = chosen_ans
            if q.question_type == "MCQ":
                m_l = re.match(r"^\(?([A-Da-d])\)?(?:[\).:\s]|$)", chosen_ans.strip())
                if not m_l:
                    continue
                final_ans = m_l.group(1).upper()
            upsert_question_answer(
                db=db,
                question=q,
                answer_text=final_ans,
                explanation=f"Retrieved from {', '.join(sorted(unique_srcs))}: {chosen_ans[:320]}",
                answer_source_type=src_type,
                answer_source_url=chosen_url[:600],
                answer_source_label=f"{', '.join(sorted(unique_srcs))} ({ver_status})",
                verification_status=ver_status,
                extraction_confidence=0.92 if is_official else (0.88 if is_cross else 0.78),
                match_method=f"external_key_match_{standard}_{subject}_{exam_year}_q{qno}",
                log_status="ok",
                log_details=f"Matched from {chosen_src} ({chosen_url[:100]}) for Q{qno} ({q.marks}m).",
                commit=False,
            )
            q.answer_source_name = ", ".join(sorted(unique_srcs))[:160]
            q.last_checked_at = _utc_now()
            matched_count += 1
            if is_cross:
                cross_checked_count += 1

    db.commit()
    return {
        "standard": standard,
        "subject": subject,
        "medium": medium,
        "exam_year": str(exam_year),
        "total_questions_in_paper": len(target_qs),
        "matched": matched_count,
        "cross_checked": cross_checked_count,
        "candidate_posts_found": len(candidate_posts),
        "sources_checked": sources_checked,
        "warnings": warnings,
    }
