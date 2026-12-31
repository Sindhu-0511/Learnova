import asyncio
import hashlib
import ipaddress
import logging
import re
import socket
import ssl
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx
import truststore
from bs4 import BeautifulSoup

from app.config import settings
from app.schemas import normalize_subject

logger = logging.getLogger(__name__)

# Gate 2 approved: use OS native trust store with FULL TLS verification (NEVER verify=False)
truststore.inject_into_ssl()

# Strictly verified official TN State Board domains + permitted TN guide discovery domains
ALLOWED_OFFICIAL_DOMAINS: frozenset[str] = frozenset({
    "emis3.tnschools.gov.in",
    "d21mc000xink7q.cloudfront.net",
    "apply1.tndge.org",
    "tnegadge.s3.ap-south-1.amazonaws.com",
    "tnegadge.s3-ap-south-1.amazonaws.com",
    "tnegadge.s3.amazonaws.com",
    "www.dge.tn.gov.in",
    "www.padasalai.net",
    "padasalai.net",
    "samacheerkalvi.guru",
    "www.samacheerkalvi.guru",
    "www.kalvikadal.in",
    "kalvikadal.in",
})

NON_ACADEMIC_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"\brti\b", re.IGNORECASE),
    re.compile(r"\btender\b", re.IGNORECASE),
    re.compile(r"\be-?tender\b", re.IGNORECASE),
    re.compile(r"\bprice[\s-]*list\b", re.IGNORECASE),
    re.compile(r"\bpricelist\b", re.IGNORECASE),
    re.compile(r"\bprice\s+(?:sheet|schedule|catalogue|catalog)\b", re.IGNORECASE),
    re.compile(r"\b(?:book|textbook|retail|sale|mrp)\s+price\b", re.IGNORECASE),
    re.compile(r"\bretailer\b", re.IGNORECASE),
    re.compile(r"\bbook[\s-]*fair\b", re.IGNORECASE),
    re.compile(r"\bbookfair\b", re.IGNORECASE),
    re.compile(r"\bvacancy\b", re.IGNORECASE),
    re.compile(r"\brecruitment\b", re.IGNORECASE),
    re.compile(r"\b(?:internal|external|statutory|annual|financial|comptroller|cag)\s+audit\b", re.IGNORECASE),
    re.compile(r"\baudit\s+(?:report|para|objection|notice|circular|compliance)\b", re.IGNORECASE),
    re.compile(r"\bbudget\s+(?:allocation|estimate|report|circular|speech|document|statement)\b", re.IGNORECASE),
    re.compile(r"\bgazette\b", re.IGNORECASE),
    re.compile(r"\bproforma\b", re.IGNORECASE),
    re.compile(r"\bquotation\b", re.IGNORECASE),
    re.compile(r"\bniq\b", re.IGNORECASE),
    re.compile(r"\bcorrigendum\b", re.IGNORECASE),
    re.compile(r"\blogin\b", re.IGNORECASE),
    re.compile(r"\bsign[\s-]*in\b", re.IGNORECASE),
    re.compile(r"\bto\s+buy\s+textbooks\b", re.IGNORECASE),
)

NON_ACADEMIC_LITERALS: tuple[str, ...] = (
    "final 09.01.23",
    "final%2009.01.23",
    "textbookcorp.in/users",
    "210.212.62.107",
    "error.pdf",
    "உரிமைச் சட்டம்",
    "ஒப்பந்தப் புள்ளி",
    "விலை பட்டியல்",
    "அரிய நூல் - விற்பனை",
    "உள்நுழை",
    "textbook_sales",
)

KNOWN_SUBJECTS = (
    # Multi-word & compound subjects FIRST so they never collapse to shorter tokens!
    "Library Information Science",
    "Computer Applications",
    "Computer Science",
    "Social Science",
    "Data Science",
    "Physical Education",
    "Business Studies",
    "Bio-Chemistry",
    "Bio-Botany",
    "Bio-Zoology",
    "Applied Mathematics",
    "Mathematics",
    "Physics",
    "Chemistry",
    "Biology",
    "Botany",
    "Zoology",
    "Science",
    "Accountancy",
    "Economics",
    "Commerce",
    "History",
    "Geography",
    "English",
    "Tamil",
    "Hindi",
    "Sociology",
    "Psychology",
)

SUBJECT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mathematics": ("mathematics", "maths", "math", "applied-maths", "applied_maths", "applied_mathematics"),
    "applied mathematics": ("applied mathematics", "applied_mathematics", "applied-maths", "applied_maths", "applied math"),
    "physics": ("physics", "phy"),
    "chemistry": ("chemistry", "chem"),
    "bio-chemistry": ("bio-chemistry", "bio_chemistry", "biochemistry", "bio chemistry"),
    "biology": ("biology", "bio-botany", "bio-zoology", "botany", "zoology"),
    "bio-botany": ("bio-botany", "bio_botany", "bio botany"),
    "bio-zoology": ("bio-zoology", "bio_zoology", "bio zoology"),
    "computer science": ("computer science", "computer_science", "computer-science", "computerscience", "cs"),
    "computer applications": ("computer applications", "computer_applications", "computer-applications"),
    "social science": ("social science", "social_science", "social-science", "socialscience", "sst"),
    "data science": ("data science", "data_science", "data-science", "datascience"),
    "library information science": (
        "library information science",
        "library_information_science",
        "library-information-science",
        "library and information science",
        "library_info_science",
    ),
    "physical education": ("physical education", "physical_education", "physical-education"),
    "science": ("science",),
    "english": ("english", "englishcore", "englishl", "english_core", "english_elective"),
    "tamil": ("tamil",),
    "hindi": ("hindi",),
    "accountancy": ("accountancy", "accounts", "bookkeeping"),
    "economics": ("economics", "econ"),
    "commerce": ("commerce", "business"),
    "business studies": ("business studies", "business_studies", "business-studies", "businessstudies"),
    "history": ("history",),
    "geography": ("geography",),
}

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
_ROBOTS_CACHE: dict[str, Optional[RobotFileParser]] = {}
_DOWNLOAD_SEMAPHORE = asyncio.Semaphore(settings.EXTERNAL_MAX_CONCURRENCY)


@dataclass
class DownloadResult:
    file_path: Path
    file_size: int
    sha256: str
    file_kind: str  # "pdf" | "zip"
    content_type: str
    etag: Optional[str]
    last_modified: Optional[str]
    final_url: str
    source_domain: str


def _encode_url_path(url: str) -> str:
    """Percent-encode spaces and unsafe chars in URL path without double-encoding."""
    parsed = urlparse(url.strip())
    # Only encode unencoded spaces / non-ASCII in path
    path = quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")
    return urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, ""))


NAT64_WELL_KNOWN_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")


def _is_ip_blocked(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    # Handle IPv4-mapped IPv6 (::ffff:a.b.c.d)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # Handle RFC 6052 NAT64 prefix (64:ff9b::/96) by validating the embedded IPv4 destination
    elif isinstance(ip, ipaddress.IPv6Address) and ip in NAT64_WELL_KNOWN_PREFIX:
        ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or str(ip) in ("169.254.169.254", "100.100.100.200")
    )


class TransientDNSError(ValueError):
    """Raised when DNS resolution fails transiently (safe to retry, still fail-closed)."""


def _classify_network_error(exc: Exception) -> str:
    if isinstance(exc, TransientDNSError) or isinstance(exc, socket.gaierror):
        return "dns_error"
    msg = str(exc).lower()
    if "getaddrinfo" in msg or "dns resolution" in msg or "name or service not known" in msg or "nodename nor servname" in msg:
        return "dns_error"
    if isinstance(exc, (ssl.SSLError, httpx.ConnectError)) and ("ssl" in msg or "tls" in msg or "certificate" in msg or "cert" in msg):
        return "tls_error"
    if "ssl" in msg or "tls" in msg or "certificate" in msg:
        return "tls_error"
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)) or "timed out" in msg or "timeout" in msg:
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        return "http_error"
    return "http_error"


def validate_safe_external_url(url: str, require_allowlist: bool = True) -> str:
    """
    Strict SSRF & domain-allowlist validation:
    - Requires https:// or http:// scheme (blocks file://, ftp://, data:, etc.)
    - Rejects raw IP hosts & localhost
    - Rejects non-allowlisted domains when require_allowlist=True
    - Resolves DNS and blocks any private/loopback/link-local/metadata IP
    """
    if not url or not isinstance(url, str):
        raise ValueError("Empty URL.")
    encoded = _encode_url_path(url)
    parsed = urlparse(encoded)
    if parsed.scheme.lower() not in ("https", "http"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("URL is missing a hostname.")
    if hostname in ("localhost", "localhost.localdomain") or hostname.endswith(".local"):
        raise ValueError(f"Blocked local hostname: {hostname}")

    # Reject literal IP addresses directly (also blocks http://210.212.62.107:8080/...)
    try:
        ipaddress.ip_address(hostname)
        raise ValueError(f"Direct IP-based URLs are blocked: {hostname}")
    except ValueError as e:
        if "Direct IP-based URLs" in str(e):
            raise

    if require_allowlist and hostname not in ALLOWED_OFFICIAL_DOMAINS:
        raise ValueError(f"Domain '{hostname}' is not in the verified official allowlist.")

    # Resolve DNS to block DNS-rebinding / private network destinations
    try:
        infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise TransientDNSError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    for info in infos:
        addr = info[4][0]
        if _is_ip_blocked(addr):
            raise ValueError(f"SSRF guard blocked non-public IP {addr} for '{hostname}'.")

    return encoded


async def validate_safe_external_url_async(url: str, require_allowlist: bool = True) -> str:
    """Run blocking socket.getaddrinfo SSRF validation off the event loop."""
    return await asyncio.to_thread(validate_safe_external_url, url, require_allowlist)


def is_non_academic_resource(text: str, url: str = "") -> bool:
    combined = f"{text or ''} {url or ''}"
    low = combined.lower()
    if any(lit in low for lit in NON_ACADEMIC_LITERALS):
        return True
    return any(pat.search(combined) for pat in NON_ACADEMIC_PATTERNS)


def _strip_js_comments(js_text: str) -> str:
    """Remove // single-line and /* ... */ block comments from HTML/JS text."""
    no_block = re.sub(r"/\*.*?\*/", "", js_text, flags=re.DOTALL)
    # Remove // comments only when not preceded by ':' (to preserve https://)
    no_line = re.sub(r"(?<!:)//[^\n]*", "", no_block)
    return no_line


def _infer_subject(text: str, default_subject: str) -> str:
    if default_subject and default_subject.upper() not in ("ALL", "GENERAL"):
        return normalize_subject(default_subject)
    # Normalize separators while keeping word boundaries clean
    low = re.sub(r"[_/\\]+", " ", (text or "").lower())
    low = re.sub(r"\s+", " ", low).strip()

    # Check explicit multi-word / compound subjects first (most specific wins!)
    compound_patterns: tuple[tuple[str, str], ...] = (
        (r"\blibrary\s*(?:and\s*)?(?:information|info)\s*science\b", "Library Information Science"),
        (r"\bpolitical\s*science\b", "Political Science"),
        (r"\bcomputer\s*applications?\b", "Computer Applications"),
        (r"\bcomputer\s*science\b", "Computer Science"),
        (r"\bsocial\s*science\b", "Social Science"),
        (r"\bhome\s*science\b", "Home Science"),
        (r"\bdata\s*science\b", "Data Science"),
        (r"\bphysical\s*education\b", "Physical Education"),
        (r"\bbusiness\s*studies\b", "Business Studies"),
        (r"\bbio\s*-?\s*chemistry\b|\bbiochemistry\b", "Bio-Chemistry"),
        (r"\bbio\s*-?\s*botany\b", "Bio-Botany"),
        (r"\bbio\s*-?\s*zoology\b", "Bio-Zoology"),
        (r"\bapplied\s*math(?:ematics|s)?\b", "Applied Mathematics"),
    )
    for pat, label in compound_patterns:
        if re.search(pat, low):
            return label

    # Check single-word subjects with strict word boundaries (never substring-match 'chem' in 'scheme', 'cs' in 'physics', 'econ' in 'second'!)
    single_patterns: tuple[tuple[str, str], ...] = (
        (r"\b(?:mathematics|maths|math)\b", "Mathematics"),
        (r"\bphysics\b", "Physics"),
        (r"\bchemistry\b", "Chemistry"),
        (r"\bbiology\b", "Biology"),
        (r"\bbotany\b", "Botany"),
        (r"\bzoology\b", "Zoology"),
        (r"\baccountancy\b|\baccounts\b|\bbook\s*keeping\b", "Accountancy"),
        (r"\beconomics\b", "Economics"),
        (r"\bcommerce\b", "Commerce"),
        (r"\bhistory\b", "History"),
        (r"\bgeography\b", "Geography"),
        (r"\bsociology\b", "Sociology"),
        (r"\bpsychology\b", "Psychology"),
        (r"\benglish(?:\s*(?:core|elective|lit|language))?\b|\benglishcore\b|\benglishl\b", "English"),
        (r"\btamil\b", "Tamil"),
        (r"\bhindi\b", "Hindi"),
        (r"\bscience\b", "Science"),
    )
    # Scrub non-bare-science qualifiers before checking bare "science"
    scrubbed_for_single = re.sub(
        r"\b(?:computer|social|political|home|data|library|environmental|forensic|food|dairy|health|life|military|applied|physical|earth|cognitive|material|actuarial|sports|info(?:rmation)?)\s+(?:and\s+)?(?:info(?:rmation)?\s+)?sciences?\b",
        "",
        low,
    )
    for pat, label in single_patterns:
        hay = scrubbed_for_single if label == "Science" else low
        if re.search(pat, hay):
            return label
    # Compact CamelCase / hyphen-stripped filenames like "HomeScience-SQP.pdf", "DataScience", "BioChemistry"
    compact = re.sub(r"[^a-z]", "", low)
    if "homescience" in compact:
        return "Home Science"
    if "datascience" in compact:
        return "Data Science"
    if "politicalscience" in compact:
        return "Political Science"
    if "computerscience" in compact:
        return "Computer Science"
    if "socialscience" in compact:
        return "Social Science"
    if "libraryinformationscience" in compact:
        return "Library Information Science"
    if "biochemistry" in compact:
        return "Bio-Chemistry"
    if "physicaleducation" in compact:
        return "Physical Education"
    if "businessstudies" in compact:
        return "Business Studies"
    if "appliedmath" in compact:
        return "Applied Mathematics"
    return "General"


def _subject_matches(candidate_text: str, target_subject: str) -> bool:
    """Strict word-boundary subject matching (blocks Bio-Chemistry->Chemistry, Scheme->Chemistry, Physics/Economics->CS, Second->Economics, multi-word Sciences->Science)."""
    if not target_subject or target_subject.strip().upper() == "ALL":
        return True
    norm_target = normalize_subject(target_subject)
    t_low = norm_target.strip().lower()
    raw = (candidate_text or "").lower()
    # Normalize separators to spaces so `_12_` / `Chemistry-SQP` / `Bio-Chemistry` preserve clear boundaries
    c_norm = re.sub(r"[_\-/\\.,()\[\]]+", " ", raw)
    c_norm = re.sub(r"\s+", " ", c_norm).strip()
    c_compact = re.sub(r"[^a-z]", "", raw)

    # Reject compound-subject collisions explicitly
    if t_low == "chemistry":
        if re.search(r"\bbio\s*chem(?:istry)?\b", c_norm) or "biochemistry" in c_compact:
            return False
        # Scrub "marking scheme" / "scheme" so "chem" inside "scheme" can never match!
        scrubbed = re.sub(r"\bmarking\s+schemes?\b|\bschemes?\b", "", c_norm)
        return bool(re.search(r"(?<![a-z])(?:chemistry|chem)(?![a-z])", scrubbed))

    if t_low == "bio-chemistry":
        return bool(re.search(r"\bbio\s*chem(?:istry)?\b", c_norm)) or "biochemistry" in c_compact

    if t_low == "physics":
        if re.search(r"\bphysical\s+(?:education|activity)\b", c_norm):
            return False
        if re.search(r"\bpe\b", c_norm) and "physics" not in c_norm:
            return False
        return bool(re.search(r"(?<![a-z])(?:physics|phy)(?![a-z])", c_norm))

    if t_low == "computer science":
        # NEVER match bare "cs" inside "physics" / "economics" / "mathematics" / "ethics"!
        if re.search(r"\bcomputer\s*sciences?\b", c_norm) or "computerscience" in c_compact:
            return True
        return bool(re.search(r"(?<![a-z])cs(?![a-z])", c_norm))

    if t_low == "economics":
        # NEVER match "econ" inside "second" / "secondary"!
        scrubbed = re.sub(r"\bsecondary\b|\bsecond\b", "", c_norm)
        return bool(re.search(r"(?<![a-z])(?:economics|econ)(?![a-z])", scrubbed))

    if t_low == "science":
        scrubbed = re.sub(
            r"\b(?:computer|social|political|home|data|library|environmental|forensic|food|dairy|health|life|military|applied|physical|earth|cognitive|material|actuarial|sports|foundation\s+skills\s+for)\s+(?:and\s+)?(?:information\s+|info\s+)?sciences?\b",
            "",
            c_norm,
        )
        scrubbed_compact = re.sub(
            r"(?:computer|social|political|home|data|library(?:and)?(?:information|info)?|environmental|forensic|food|dairy|health|life|military|applied|physical|earth|cognitive|material|actuarial|sports)sciences?",
            "",
            c_compact,
        )
        return bool(re.search(r"(?<![a-z])science(?![a-z])", scrubbed)) and "science" in scrubbed_compact

    if t_low in ("home science", "data science", "political science", "library information science", "social science", "physical education", "computer applications", "business studies", "applied mathematics"):
        if t_low.replace(" ", "") in c_compact:
            return True
        return bool(re.search(rf"(?<![a-z]){re.escape(t_low)}(?![a-z])", c_norm))

    if t_low == "biology":
        if re.search(r"\bbio\s*chem", c_norm) or "biochemistry" in c_compact:
            return False
        return bool(re.search(r"(?<![a-z])(?:biology|bio\s*botany|bio\s*zoology|botany|zoology|bio)(?![a-z])", c_norm))

    if t_low == "mathematics":
        if re.search(r"\bapplied\s*math", c_norm):
            return False
        return bool(re.search(r"(?<![a-z])(?:mathematics|maths|math)(?![a-z])", c_norm))

    tokens = SUBJECT_SYNONYMS.get(t_low, (t_low,))
    for tok in tokens:
        tok_norm = re.sub(r"[_\-/]+", " ", tok.lower()).strip()
        if re.search(rf"(?<![a-z]){re.escape(tok_norm)}(?![a-z])", c_norm):
            return True
    return False


def _detect_magic_kind(first_bytes: bytes) -> str:
    """Detect real file type via magic bytes, never trusting Content-Type alone."""
    if first_bytes.startswith(b"%PDF-"):
        return "pdf"
    if first_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    return "unknown"


def _infer_medium_from_entry(title: str, url: str, requested_medium: str) -> str:
    """Infer document medium ONLY from explicit medium markers, not subject names like 'Hindi Course-A'."""
    low = f"{title or ''} {url or ''}".lower()
    # Explicit Hindi medium indicators (e.g. Science-SQP_hi.pdf, -hi.pdf, /hi/, "Hindi Medium", "[Hindi]")
    has_explicit_hi = bool(re.search(r"(?:[_\-]hi(?:\.pdf|\.zip|$)|/hi/|hindi\s+medium|\[hindi\])", low))
    is_hindi_subject_only = bool(
        re.search(r"\bhindi[_\s-]*(?:course|core|elective|lit|language|sec|srsec)\b", low)
        or re.search(r"\bhindi[_\s-]*[ab]\b", low)
        or re.search(r"(?:^|[/_\-\s])hindi[a-z]*-(?:sqp|ms)\.pdf", low)
    )
    if has_explicit_hi and not is_hindi_subject_only:
        return "Hindi"
    # Explicit Tamil medium indicators (e.g. _tm, _ta.pdf, /tm/, "Tamil Medium")
    if re.search(r"(?:[_\-]tm\b|[_\-]ta(?:\.pdf|\.zip|$)|/tm/|tamil\s+medium|\[tamil\])", low):
        if "subject" not in low and not low.endswith("tamil_srsec_2025-26.pdf"):
            return "Tamil"
    return requested_medium


def _is_official_domain(domain: str) -> bool:
    return domain.lower() in ALLOWED_OFFICIAL_DOMAINS


async def _check_robots_allowed(client: httpx.AsyncClient, url: str) -> bool:
    """Respect robots.txt where a real plain-text robots.txt exists (gracefully handle SPA HTML fallbacks)."""
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    if base in _ROBOTS_CACHE:
        rp = _ROBOTS_CACHE[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    robots_url = f"{base}/robots.txt"
    try:
        resp = await client.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=8.0)
        ct = (resp.headers.get("content-type") or "").lower()
        body = resp.text or ""
        # SPA servers return index.html with 200 OK for /robots.txt -> ignore HTML
        if resp.status_code != 200 or "html" in ct or body.lstrip().lower().startswith("<!doctype") or body.lstrip().lower().startswith("<html"):
            _ROBOTS_CACHE[base] = None
            return True
        if "user-agent" not in body.lower():
            _ROBOTS_CACHE[base] = None
            return True
        rp = RobotFileParser()
        rp.parse(body.splitlines())
        _ROBOTS_CACHE[base] = rp
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        _ROBOTS_CACHE[base] = None
        return True


def _make_client(timeout: Optional[float] = None) -> httpx.AsyncClient:
    """Create httpx client using OS truststore with strict TLS verification (verify=True)."""
    return httpx.AsyncClient(
        timeout=timeout or settings.EXTERNAL_REQUEST_TIMEOUT,
        follow_redirects=False,  # Handle redirects manually so every hop is SSRF-validated!
        headers={"User-Agent": USER_AGENT},
        verify=True,
    )


async def _safe_get_with_redirects(
    client: httpx.AsyncClient,
    url: str,
    max_redirects: int = 5,
    retries: int = 3,
    extra_headers: Optional[dict[str, str]] = None,
) -> tuple[httpx.Response, str]:
    """
    Fetch URL with exponential backoff, async off-thread SSRF/DNS validation INSIDE the retry loop,
    strict allowlist enforcement, and SSRF validation on every redirect hop.
    """
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)

    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            # DNS resolution + SSRF guard runs INSIDE retry loop on every attempt!
            hop_url = await validate_safe_external_url_async(url, require_allowlist=True)
            hops = 0
            while hops <= max_redirects:
                resp = await client.get(hop_url, headers=headers)
                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location")
                    if not loc:
                        return resp, hop_url
                    next_url = urljoin(hop_url, loc.strip())
                    hop_url = await validate_safe_external_url_async(next_url, require_allowlist=True)
                    hops += 1
                    continue
                return resp, hop_url
            raise ValueError("Too many redirects.")
        except (TransientDNSError, httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt == retries - 1:
                raise
            wait_s = min(6.0, 0.8 * (2 ** attempt))
            logger.warning("Retry %d/%d for %s after %s (sleep %.1fs)", attempt + 1, retries, url, exc, wait_s)
            await asyncio.sleep(wait_s)
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Failed to fetch {url}")


async def check_url_health(url: str, timeout: float = 12.0) -> dict:
    """
    Perform a strict-TLS health check against an official domain URL using GET
    (emis3.tnschools.gov.in returns 400 for HEAD). Streams and closes immediately.
    """
    parsed = urlparse(url)
    domain = (parsed.hostname or "").lower()
    t0 = time.monotonic()
    try:
        hop_url = await validate_safe_external_url_async(url, require_allowlist=True)
        async with _make_client(timeout=timeout) as client:
            hops = 0
            while hops <= 4:
                async with client.stream("GET", hop_url, headers={"User-Agent": USER_AGENT}) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                        hop_url = await validate_safe_external_url_async(
                            urljoin(hop_url, resp.headers["location"].strip()),
                            require_allowlist=True,
                        )
                        hops += 1
                        continue
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    if 200 <= resp.status_code < 400:
                        return {
                            "domain": domain,
                            "url": url,
                            "status": "ok",
                            "error_kind": "ok",
                            "http_status": resp.status_code,
                            "latency_ms": latency_ms,
                            "message": f"HTTP {resp.status_code} OK",
                        }
                    return {
                        "domain": domain,
                        "url": url,
                        "status": "http_error",
                        "error_kind": "http_error",
                        "http_status": resp.status_code,
                        "latency_ms": latency_ms,
                        "message": f"HTTP {resp.status_code}",
                    }
            raise ValueError("Too many redirects.")
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        err_kind = _classify_network_error(exc)
        return {
            "domain": domain,
            "url": url,
            "status": err_kind,
            "error_kind": err_kind,
            "http_status": None,
            "latency_ms": latency_ms,
            "message": str(exc)[:240],
        }


async def _validate_url_with_dns_retry(url: str, *, require_allowlist: bool = True, retries: int = 3) -> str:
    """Validate URL with off-thread DNS resolution retried on transient DNS errors (never retries SSRF blocks)."""
    for dns_attempt in range(retries):
        try:
            return await validate_safe_external_url_async(url, require_allowlist=require_allowlist)
        except TransientDNSError:
            if dns_attempt == retries - 1:
                raise
            await asyncio.sleep(min(4.0, 0.8 * (2 ** dns_attempt)))
    raise ValueError(f"Unable to validate URL: {url}")


async def download_resource_to_file(
    url: str,
    dest_dir: Path,
    etag: Optional[str] = None,
    last_modified: Optional[str] = None,
    max_bytes: Optional[int] = None,
) -> Optional[DownloadResult]:
    """
    Stream a verified official PDF or ZIP to a temp file, validate magic bytes (%PDF- vs PK\\x03\\x04),
    enforce streaming size cap, compute SHA-256, and return DownloadResult.
    Returns None if HTTP 304 Not Modified matches ETag/Last-Modified.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    size_cap = max_bytes or settings.MAX_EXTERNAL_PDF_SIZE_BYTES

    req_headers = {"User-Agent": USER_AGENT}
    if etag:
        req_headers["If-None-Match"] = etag
    if last_modified:
        req_headers["If-Modified-Since"] = last_modified

    async with _DOWNLOAD_SEMAPHORE:
        tmp_path: Optional[Path] = None
        try:
            validated_url = await _validate_url_with_dns_retry(url, require_allowlist=True)

            async with _make_client(timeout=settings.EXTERNAL_DOWNLOAD_TIMEOUT) as client:
                if not await _check_robots_allowed(client, validated_url):
                    raise ValueError(f"Disallowed by robots.txt: {validated_url}")

                hop_url = validated_url
                for hop in range(6):
                    async with client.stream("GET", hop_url, headers=req_headers) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("location")
                            if not loc:
                                raise ValueError("Redirect without Location header.")
                            hop_url = await _validate_url_with_dns_retry(urljoin(hop_url, loc.strip()), require_allowlist=True)
                            continue
                        if resp.status_code == 304:
                            return None
                        resp.raise_for_status()

                        content_len = resp.headers.get("content-length")
                        if content_len and content_len.isdigit() and int(content_len) > size_cap:
                            raise ValueError(f"Remote file too large ({int(content_len)} bytes > {size_cap} bytes cap).")

                        content_type = (resp.headers.get("content-type") or "").lower()
                        resp_etag = resp.headers.get("etag")
                        resp_lm = resp.headers.get("last-modified")

                        fd, tmp_name = tempfile.mkstemp(prefix="smartlearn_dl_", suffix=".part", dir=str(dest_dir))
                        tmp_path = Path(tmp_name)
                        hasher = hashlib.sha256()
                        total = 0
                        first_chunk = b""

                        import os
                        with os.fdopen(fd, "wb") as f:
                            async for chunk in resp.aiter_bytes(chunk_size=131072):
                                if not chunk:
                                    continue
                                if not first_chunk:
                                    first_chunk = chunk[:16]
                                total += len(chunk)
                                if total > size_cap:
                                    raise ValueError(f"Download exceeded size limit ({size_cap} bytes).")
                                hasher.update(chunk)
                                f.write(chunk)

                        if total < 64:
                            raise ValueError(f"Downloaded file is too small ({total} bytes) to be valid.")

                        file_kind = _detect_magic_kind(first_chunk)
                        if file_kind == "unknown":
                            raise ValueError(
                                f"Invalid document magic bytes (got {first_chunk[:8]!r}, content-type={content_type!r}). "
                                "Expected %PDF- or ZIP archive."
                            )

                        ext = ".pdf" if file_kind == "pdf" else ".zip"
                        raw_leaf = Path(urlparse(hop_url).path).name or "resource"
                        raw_stem = Path(raw_leaf).stem or "resource"
                        prefix = f"{hasher.hexdigest()[:16]}_"
                        max_stem_len = max(16, 235 - len(str(dest_dir)) - 1 - len(prefix) - len(ext))
                        safe_stem = re.sub(r"[^A-Za-z0-9._-]", "_", raw_stem)[:max_stem_len]
                        final_path = dest_dir / f"{prefix}{safe_stem}{ext}"
                        if final_path.exists():
                            tmp_path.unlink(missing_ok=True)
                        else:
                            tmp_path.replace(final_path)
                        tmp_path = None

                        return DownloadResult(
                            file_path=final_path,
                            file_size=total,
                            sha256=hasher.hexdigest(),
                            file_kind=file_kind,
                            content_type=content_type,
                            etag=resp_etag,
                            last_modified=resp_lm,
                            final_url=hop_url,
                            source_domain=urlparse(hop_url).hostname or "",
                        )
                raise ValueError("Too many redirects during download.")
        except Exception:
            if tmp_path and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise


async def download_pdf_bytes(url: str) -> bytes:
    """Backward-compatible helper for small PDFs (< MAX_PDF_SIZE_BYTES)."""
    with tempfile.TemporaryDirectory(prefix="sl_pdf_") as td:
        res = await download_resource_to_file(url, Path(td), max_bytes=settings.MAX_PDF_SIZE_BYTES)
        if not res or res.file_kind != "pdf":
            raise ValueError(f"URL did not return a valid PDF document: {url}")
        return res.file_path.read_bytes()


def safe_extract_pdfs_from_zip(zip_path: Path, out_dir: Path, subject_filter: str = "") -> list[Path]:
    """
    Safely extract PDF entries from a ZIP archive with:
    - Zip-slip path traversal protection
    - Zip-bomb total size and entry count limits
    - PDF magic-byte check on each extracted entry
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    total_written = 0
    resolved_out = out_dir.resolve()

    with zipfile.ZipFile(str(zip_path), "r") as zf:
        infos = zf.infolist()
        if len(infos) > settings.MAX_ZIP_ENTRIES:
            raise ValueError(f"ZIP archive has too many entries ({len(infos)} > {settings.MAX_ZIP_ENTRIES}).")

        for info in infos:
            if info.is_dir():
                continue
            inner_name = info.filename.replace("\\", "/")
            if inner_name.startswith("/") or ".." in Path(inner_name).parts:
                logger.warning("Skipping unsafe ZIP entry path: %s", inner_name)
                continue
            if not inner_name.lower().endswith(".pdf"):
                continue
            if subject_filter and not _subject_matches(inner_name, subject_filter):
                continue
            if info.file_size > settings.MAX_EXTERNAL_PDF_SIZE_BYTES:
                continue

            safe_leaf = re.sub(r"[^A-Za-z0-9._-]", "_", Path(inner_name).name)
            target = (resolved_out / safe_leaf).resolve()
            if not str(target).startswith(str(resolved_out)):
                raise ValueError(f"Zip-slip attempt blocked: {inner_name}")

            with zf.open(info, "r") as src:
                head = src.read(16)
                if not head.startswith(b"%PDF-"):
                    continue
                rest = src.read(settings.MAX_EXTERNAL_PDF_SIZE_BYTES - len(head))
                data = head + rest
                total_written += len(data)
                if total_written > settings.MAX_ZIP_EXTRACT_BYTES:
                    raise ValueError("ZIP extraction aborted: zip-bomb size limit reached.")
                target.write_bytes(data)
                extracted.append(target)

    return extracted


# =====================================================================
# ADAPTER BASE & 5 OFFICIAL PORTAL ADAPTERS
# =====================================================================

class BaseResourceAdapter:
    name: str = "base"
    board: str = ""
    domains: tuple[str, ...] = ()

    async def discover(
        self,
        client: httpx.AsyncClient,
        standard: str,
        medium: str,
        subject: str,
        category: str,
        academic_year: str,
        exam_year: Optional[str] = None,
    ) -> tuple[list[dict], list[str]]:
        raise NotImplementedError


class TNTextbooksAdapter(BaseResourceAdapter):
    """Tamil Nadu SCERT textbooks via official JSON API -> CloudFront PDFs."""
    name = "tn_scert_textbooks"
    board = "Tamil Nadu State Board"
    domains = ("emis3.tnschools.gov.in", "d21mc000xink7q.cloudfront.net")
    API_URL = "https://emis3.tnschools.gov.in/api/get_scert_books"

    async def discover(self, client, standard, medium, subject, category, academic_year, exam_year=None):
        if category not in ("all", "textbook", "syllabus"):
            return [], []
        resources: list[dict] = []
        warnings: list[str] = []
        std_num = standard.replace("th", "")

        try:
            resp, _ = await _safe_get_with_redirects(client, self.API_URL)
            if resp.status_code != 200:
                return [], [f"TN SCERT API returned HTTP {resp.status_code}."]
            data = resp.json()
        except Exception as exc:
            return [], [f"TN SCERT API unreachable ({self.API_URL}): {exc}"]

        # emis3 returns nested dict: result -> class_key -> subject_key -> term_key -> medium_id -> record dict
        records: list[dict] = []

        def _collect_book_dicts(node):
            if isinstance(node, dict):
                if "book_path" in node or "pdf_url" in node:
                    records.append(node)
                else:
                    for v in node.values():
                        _collect_book_dicts(v)
            elif isinstance(node, list):
                for v in node:
                    _collect_book_dicts(v)

        if isinstance(data, dict) and "result" in data:
            _collect_book_dicts(data["result"])
        else:
            _collect_book_dicts(data)

        for rec in records:
            if not isinstance(rec, dict):
                continue
            cls_id = str(rec.get("class_id") or "").strip()
            cls_raw = str(rec.get("class_name") or rec.get("class") or rec.get("cls") or rec.get("std") or "").strip()
            # Match exact standard (10, 11, 12)
            matched_std = False
            if cls_id == std_num:
                matched_std = True
            else:
                roman_map = {"10": "X", "11": "XI", "12": "XII"}
                cls_match = re.search(r"\b(10|11|12)\b", cls_raw)
                if (cls_match and cls_match.group(1) == std_num) or cls_raw.upper() == roman_map.get(std_num, ""):
                    matched_std = True
            if not matched_std:
                continue

            subj_raw = re.sub(r"\s+", " ", str(rec.get("subject") or rec.get("subj") or "")).strip()
            if "(cbse)" in subj_raw.lower():
                continue
            if not _subject_matches(subj_raw, subject):
                continue

            med_raw = str(rec.get("medium_name") or rec.get("medium") or rec.get("med") or "").strip()
            med_low = med_raw.lower()
            if medium and medium.lower() != "all":
                if not med_low or medium.lower() not in med_low:
                    continue

            pdf_url = str(
                rec.get("book_path") or rec.get("pdf_url") or rec.get("url") or rec.get("link") or rec.get("book_url") or rec.get("file_url") or ""
            ).strip()
            if not pdf_url or not pdf_url.lower().endswith(".pdf"):
                continue

            try:
                safe_url = validate_safe_external_url(pdf_url, require_allowlist=True)
            except ValueError:
                continue

            if is_non_academic_resource(subj_raw, safe_url):
                continue

            term = str(rec.get("term") or rec.get("volume") or rec.get("part") or "").strip()
            norm_subj = _infer_subject(subj_raw, subject if subject.upper() != "ALL" else "General")
            title_bits = [f"TN SCERT {standard} {norm_subj}"]
            if term and term.lower() not in ("0", "none", "null"):
                title_bits.append(f"({term})")
            if med_raw:
                title_bits.append(f"[{med_raw}]")
            title = " ".join(title_bits)

            if "tamil" in med_low:
                norm_med = "Tamil"
            elif "hindi" in med_low:
                norm_med = "Hindi"
            else:
                norm_med = "English"

            resources.append({
                "board": self.board,
                "standard": standard,
                "medium": norm_med,
                "academic_year": academic_year,
                "exam_year": None,
                "subject": norm_subj,
                "title": title[:280],
                "source_domain": urlparse(safe_url).hostname or "d21mc000xink7q.cloudfront.net",
                "source_url": safe_url,
                "marking_scheme_url": None,
                "source_classification": "official",
                "material_category": "textbook",
                "resource_type": "pdf",
                "validation_status": "discovered",
            })

        return resources, warnings


class TNPYQAdapter(BaseResourceAdapter):
    """Tamil Nadu DGE official previous-year question bank (apply1.tndge.org -> S3 PDFs)."""
    name = "tn_dge_pyqs"
    board = "Tamil Nadu State Board"
    domains = (
        "apply1.tndge.org",
        "tnegadge.s3.ap-south-1.amazonaws.com",
        "tnegadge.s3-ap-south-1.amazonaws.com",
        "tnegadge.s3.amazonaws.com",
    )
    PAGE_URL = "https://apply1.tndge.org/dge-notification/questbank"

    async def discover(self, client, standard, medium, subject, category, academic_year, exam_year=None):
        if category not in ("all", "previous_year", "question_bank"):
            return [], []
        resources: list[dict] = []
        warnings: list[str] = []

        try:
            resp, _ = await _safe_get_with_redirects(client, self.PAGE_URL)
            if resp.status_code != 200:
                return [], [f"TN DGE Question Bank returned HTTP {resp.status_code}."]
            soup = BeautifulSoup(resp.text, "html.parser")
        except Exception as exc:
            return [], [f"TN DGE Question Bank unreachable ({self.PAGE_URL}): {exc}"]

        # Standard markers in TN DGE links/labels (use non-alnum boundary so `_11_` & `1200420241` work cleanly!)
        std_patterns = {
            "10th": (r"(?<![a-z0-9])sslc(?![a-z0-9])", r"(?<![a-z0-9])10(?:th)?(?![a-z0-9])", r"(?<![a-z0-9])x(?![a-z0-9])"),
            "11th": (
                r"(?<![a-z0-9])hse[\s_\-]*(?:1|i)(?![a-z0-9])",
                r"hse1",
                r"(?<![a-z0-9])\+1(?![a-z0-9])",
                r"(?<![a-z0-9])11(?:th)?(?![a-z0-9])",
                r"(?<![a-z0-9])xi(?![a-z0-9])",
                r"first[\s_\-]*year",
                r"1200420241",
            ),
            "12th": (
                r"(?<![a-z0-9])hse[\s_\-]*(?:2|ii)(?![a-z0-9])",
                r"hse2",
                r"(?<![a-z0-9])\+2(?![a-z0-9])",
                r"(?<![a-z0-9])12(?:th)?(?![a-z0-9])",
                r"(?<![a-z0-9])xii(?![a-z0-9])",
                r"second[\s_\-]*year",
                r"higher[\s_\-]*secondary",
                r"2200420242",
            ),
        }
        pats = std_patterns.get(standard, ())

        seen_names: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            text = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            parent_text = re.sub(r"\s+", " ", a.parent.get_text(" ", strip=True)).strip() if a.parent else ""
            combined = f"{text} {parent_text} {href}".lower()

            if not href.lower().endswith(".pdf"):
                continue
            if is_non_academic_resource(text, href):
                continue

            try:
                safe_url = validate_safe_external_url(urljoin(self.PAGE_URL, href), require_allowlist=True)
            except ValueError:
                continue

            # Deduplicate identical filename across tnegadge.s3.ap-south-1 / s3-ap-south-1 / s3.amazonaws.com
            leaf_key = Path(urlparse(safe_url).path).name.lower()
            if leaf_key in seen_names:
                continue

            # Verify standard match (avoid 12th matching 11th parent text by checking href/text first when explicit)
            own_text = f"{text} {leaf_key}".lower()
            matched_own = any(re.search(p, own_text, re.IGNORECASE) for p in pats)
            if not matched_own:
                if not any(re.search(p, combined, re.IGNORECASE) for p in pats):
                    continue
                # Guard against 12th rows accidentally pulling 11th files from shared table parents
                if standard == "12th" and re.search(r"(?:hse[\s_\-]*1\b|hse1|first[\s_\-]*year|(?<![a-z0-9])11(?![a-z0-9])|(?<![a-z0-9])xi(?![a-z0-9]))", own_text):
                    continue
                if standard == "11th" and re.search(r"(?:hse[\s_\-]*2\b|hse2|second[\s_\-]*year|(?<![a-z0-9])12(?![a-z0-9])|(?<![a-z0-9])xii(?![a-z0-9]))", own_text):
                    continue

            # Combined HSE2/HSE1/SSLC/ALLSUBJECT booklets contain ALL subjects inside one PDF!
            is_combined_booklet = bool(
                re.search(r"(?:hse[12]?|sslc|all[\s_\-]*subjects?|question[\s_\-]*paper|1200420241|2200420242)", leaf_key, re.IGNORECASE)
                or "question booklet" in combined
                or "all subject" in combined
                or "allsubject" in combined
            )
            if not is_combined_booklet and subject.upper() != "ALL" and not _subject_matches(combined, subject):
                continue

            yr_m = re.search(r"(20\d{2})", f"{text} {href}")
            found_yr = yr_m.group(1) if yr_m else None
            if exam_year and found_yr and exam_year != found_yr:
                continue

            # Do not falsely stamp requested medium without explicit marker in title/URL
            inferred_med = _infer_medium_from_entry(text, safe_url, "English")
            if medium and medium.lower() != "all" and inferred_med.lower() != medium.lower():
                continue

            seen_names.add(leaf_key)
            title_label = text if len(text) > 5 else leaf_key
            norm_subj = normalize_subject(subject) if subject.upper() != "ALL" else _infer_subject(combined, "General")
            if is_combined_booklet and subject.upper() != "ALL":
                title_label = f"TN DGE {standard} Combined Question Booklet ({found_yr or 'PYQ'}) - {norm_subj} Section [{title_label}]"
            else:
                title_label = f"TN DGE {standard} {title_label}"

            resources.append({
                "board": self.board,
                "standard": standard,
                "medium": inferred_med,
                "academic_year": academic_year,
                "exam_year": found_yr,
                "subject": norm_subj,
                "title": title_label[:280],
                "source_domain": urlparse(safe_url).hostname or "apply1.tndge.org",
                "source_url": safe_url,
                "marking_scheme_url": None,
                "source_classification": "official",
                "material_category": "previous_year",
                "resource_type": "pdf",
                "validation_status": "discovered",
                "is_combined_booklet": is_combined_booklet,
            })

        # Sort newest exam year first
        resources.sort(key=lambda r: (r.get("exam_year") or "0000"), reverse=True)
        return resources, warnings


ADAPTERS: list[BaseResourceAdapter] = [
    TNTextbooksAdapter(),
    TNPYQAdapter(),
]


async def discover_official_resources(
    board: str,
    standard: str,
    medium: str,
    academic_year: str,
    subject: str,
    category: str = "all",
    exam_year: Optional[str] = None,
) -> dict:
    """
    Run all permitted official-portal adapters matching the requested board concurrently
    (bounded semaphore) and return deduplicated, domain-validated candidates PLUS structured
    per-adapter health and queried_sources.
    """
    norm_subject = normalize_subject(subject) or "ALL"
    selected_adapters = [a for a in ADAPTERS if a.board == board]
    all_resources: list[dict] = []
    all_warnings: list[str] = []
    adapter_health: list[dict] = []
    queried_sources: list[str] = []
    sem = asyncio.Semaphore(max(1, settings.EXTERNAL_MAX_CONCURRENCY))

    async def _run_adapter(client: httpx.AsyncClient, adapter: BaseResourceAdapter) -> tuple[list[dict], list[str], dict]:
        async with sem:
            t0 = time.monotonic()
            primary_domain = adapter.domains[0] if adapter.domains else ""
            try:
                items, warns = await adapter.discover(
                    client=client,
                    standard=standard,
                    medium=medium,
                    subject=norm_subject,
                    category=category,
                    academic_year=academic_year,
                    exam_year=exam_year,
                )
                latency_ms = int((time.monotonic() - t0) * 1000)
                if items:
                    status, error_kind, msg = "ok", "ok", f"Found {len(items)} candidate(s)"
                elif warns:
                    w_low = " ".join(warns).lower()
                    if "getaddrinfo" in w_low or "dns" in w_low or "name or service" in w_low:
                        status, error_kind = "dns_error", "dns_error"
                    elif "ssl" in w_low or "tls" in w_low or "certificate" in w_low:
                        status, error_kind = "tls_error", "tls_error"
                    elif "timeout" in w_low or "timed out" in w_low:
                        status, error_kind = "timeout", "timeout"
                    else:
                        status, error_kind = "http_error", "http_error"
                    msg = warns[0][:240]
                else:
                    status, error_kind, msg = "empty", "empty", "Source responded OK; 0 matching documents"
                return items, warns, {
                    "adapter": adapter.name,
                    "domain": primary_domain,
                    "status": status,
                    "error_kind": error_kind,
                    "count": len(items),
                    "latency_ms": latency_ms,
                    "message": msg,
                }
            except Exception as exc:
                latency_ms = int((time.monotonic() - t0) * 1000)
                err_kind = _classify_network_error(exc)
                msg = f"Adapter {adapter.name} failed: {exc}"
                logger.warning(msg)
                return [], [msg], {
                    "adapter": adapter.name,
                    "domain": primary_domain,
                    "status": err_kind,
                    "error_kind": err_kind,
                    "count": 0,
                    "latency_ms": latency_ms,
                    "message": str(exc)[:240],
                }

    async with _make_client(timeout=settings.EXTERNAL_REQUEST_TIMEOUT) as client:
        results = await asyncio.gather(*(_run_adapter(client, a) for a in selected_adapters))

    for items, warns, health in results:
        all_resources.extend(items)
        all_warnings.extend(warns)
        adapter_health.append(health)
        if health["domain"] and health["domain"] not in queried_sources:
            queried_sources.append(health["domain"])

    # Deduplicate by URL & prioritize PDFs (PYQs & textbooks first)
    seen: set[str] = set()
    unique: list[dict] = []
    cat_priority = {"previous_year": 0, "sample_paper": 1, "textbook": 2, "question_bank": 3, "syllabus": 4}
    all_resources.sort(key=lambda r: (
        cat_priority.get(r.get("material_category", "textbook"), 9),
        0 if r.get("resource_type") == "pdf" else 1,
        -(int(r["exam_year"]) if (r.get("exam_year") or "").isdigit() else 0),
    ))
    for item in all_resources:
        u = item.get("source_url", "")
        if not u or u in seen:
            continue
        if is_non_academic_resource(item.get("title", ""), u):
            continue
        seen.add(u)
        unique.append(item)

    return {
        "resources": unique[:60],
        "warnings": all_warnings,
        "queried_sources": queried_sources,
        "adapter_health": adapter_health,
    }
