"""
Multi-Encoding Tamil PDF Text Detector, Span-Level Font Decoder, TAU-Paalai Unicode
Repairer, and Strict Encoding Validation Gate for Learnova AI.

Design principles:
1. NEVER blindly assume Bamini — detect encoding per font/span from verified signatures.
2. NEVER re-convert valid Unicode Tamil (U+0B80..U+0BFF).
3. Separate legacy Tamil spans from English/math/symbol spans inside mixed lines so English
   acronyms (FAO, GDP, A/B/C), numbers, and equations are never corrupted.
4. Repair only provably broken TAU-Paalai/TAU-Mullai InDesign CMap artifacts (U+FFFD,
   double-pulli U+0BCD{2,}, stray [EFH] or space inside circumfix vowels ொ/ோ/ௌ).
5. Reject/flag non-Tamil regional legacy scripts (Telugu, Kannada, Malayalam) instead of
   feeding them into a Tamil converter.
6. Provide a strict validation gate so corrupted text is never stored or displayed as
   a verified question.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# 1. Verified Vanavil-Avvaiyar (TN DGE TTxxxxO00 WinAnsi-1252) Mapping Table
#    Empirically verified against all 9 official TN DGE 10th/11th/12th booklets
#    (1200420241, 1713432060, 2025_MAR_10/11/12, 2200420242, HSE1/HSE2/SSLC_2026)
#    and visually confirmed against rendered PNG pages (incl. 2025_MAR_10 p.107-112).
# ---------------------------------------------------------------------------

_VANAVIL_PRE_E = "\u00F6"   # ö -> ெ (U+0BC6)
_VANAVIL_PRE_EE = "\u00F7"  # ÷ -> ே (U+0BC7)
_VANAVIL_PRE_AI = "\u00F8"  # ø -> ை (U+0BC8)
_VANAVIL_POST_AA = "\u00F5" # õ -> ா (U+0BBE)
_VANAVIL_POST_LA = "\u00CD" # Í -> ள (U+0BB3) — combines with ö+C -> ௌ (U+0BCC)

# Pure consonants & Grantha/aytham base characters that take visual pre-vowels (ö/÷/ø)
_VANAVIL_BASE_CONSONANTS: dict[str, str] = {
    "P": "க",
    "\\": "ச",
    "b": "ஞ",
    "h": "ட",
    "n": "ண",
    "u": "த",
    "|": "ந",
    "\u00A3": "ப",  # £
    "\u00A9": "ம",  # ©
    "\u00AF": "ய",  # ¯
    "\u00B5": "ர",  # µ
    "\u00BB": "ல",  # »
    "\u00C1": "வ",  # Á
    "\u00C7": "ழ",  # Ç
    "\u00CD": "ள",  # Í
    "\u00D3": "ற",  # Ó
    "\u00DA": "ன",  # Ú
    "\u00E1": "ஜ",  # á
    "\u00E5": "ஷ",  # å
    "\u00E9": "ஸ",  # é
    "\u00ED": "ஹ",  # í
    "\u00F1": "க்ஷ", # ñ
}

# Full single-codepoint map (vowels, consonants, pre-composed uyirmei, Grantha, pulli)
VANAVIL_SINGLE_MAP: dict[str, str] = {
    # Independent vowels
    "A": "அ",
    "B": "ஆ",
    "C": "இ",
    "D": "ஈ",
    "E": "உ",
    "F": "ஊ",
    "G": "எ",
    "H": "ஏ",
    "I": "ஐ",
    "J": "ஒ",
    "K": "ஓ",
    "L": "ஃ",  # Verified: GLS = எஃகு, ìöhL£õß = ஸ்டெஃபான்
    # க
    "P": "க", "Q": "கி", "R": "கீ", "S": "கு", "T": "கூ", "U": "க்",
    # ங
    "[": "ங்",  # Verified: h[PÀ = டங்கல், £[PÎ¨¦ = பங்களிப்பு, B[Q» = ஆங்கில
    # ச
    "\\": "ச", "]": "சி", "^": "சீ", "_": "சு", "`": "சூ", "a": "ச்",
    # ஞ
    "b": "ஞ", "g": "ஞ்",  # Verified: PÂbº = கவிஞர், ugø\ = தஞ்சை, ªg\ = மிஞ்ச
    # ட
    "h": "ட", "i": "டி", "j": "டீ", "k": "டு", "l": "டூ", "m": "ட்",
    # ண
    "n": "ண", "o": "ணி", "p": "ணீ", "q": "ணு", "r": "ணூ", "s": "ண்",
    # த
    "u": "த", "v": "தி", "w": "தீ", "x": "து", "y": "தூ", "z": "த்",
    # ந
    "|": "ந", "{": "நி", "}": "நீ", "~": "நு", "\u00A1": "நூ", "\u00A2": "ந்",
    # ப
    "\u00A3": "ப", "\u00A4": "பி", "\u00A5": "பீ", "\u00A6": "பு", "\u00A7": "பூ", "\u00A8": "ப்",
    # ம
    "\u00A9": "ம", "\u00AA": "மி", "\u00AB": "மீ", "\u2022": "மு", "\u2030": "மூ", "\u00AE": "ம்",
    # ய
    "\u00AF": "ய", "\u00B0": "யி", "\u00B1": "யீ", "\u00B2": "யு", "\u00B3": "யூ", "\u00B4": "ய்",
    # ர
    "\u00B5": "ர", "\u203A": "ரி", "\u0178": "ரீ", "\u00B8": "ரு", "\u00B9": "ரூ", "\u00BA": "ர்",
    # ல
    "\u00BB": "ல", "\u00BC": "லி", "\u00BD": "லீ", "\u00BE": "லு", "\u00BF": "லூ", "\u00C0": "ல்",
    # வ
    "\u00C1": "வ", "\u00C2": "வி", "\u00C3": "வீ", "\u00C4": "வு", "\u00C5": "வூ", "\u00C6": "வ்",
    # ழ
    "\u00C7": "ழ", "\u00C8": "ழி", "\u00CA": "ழு", "\u00CC": "ழ்",
    # ள
    "\u00CD": "ள", "\u00CE": "ளி", "\u00CF": "ளீ", "\u00D0": "ளு", "\u00D1": "ளூ", "\u00D2": "ள்",
    # ற
    "\u00D3": "ற", "\u00D4": "றி", "\u00D5": "றீ", "\u00D6": "று", "\u00D7": "றூ", "\u00D8": "ற்",
    # ன
    "\u00DA": "ன", "\u00DB": "னி", "\u00DC": "னீ", "\u00DD": "னு", "\u00DE": "னூ", "\u00DF": "ன்",
    # Grantha ஜ, ஷ, ஸ, ஹ, க்ஷ (empirically verified against TN DGE PDFs!)
    "\u00E1": "ஜ", "\u00E2": "ஜி", "\u00E3": "ஜீ", "\u00E4": "ஜ்",
    "\u00E5": "ஷ", "\u00E6": "ஷி", "\u00E7": "ஷீ", "\u00E8": "ஷ்",
    "\u00E9": "ஸ", "\u00EA": "ஸி", "\u00EB": "ஸீ", "\u00EC": "ஸ்",
    "\u00ED": "ஹ", "\u00EE": "ஹி", "\u00EF": "ஹீ",
    "\u00F1": "க்ஷ", "\u00F4": "க்ஷ்",
    # Post-base vowel sign ா (standalone after base consonant)
    "\u00F5": "ா",
    # Vanavil hyphen/dash inside Tamil font (e.g. ^Ú&á¨£õÛ¯¨ -> சீன-ஜப்பானியப், £Sv & II -> பகுதி - II)
    "&": "-",
    # Quotes commonly remapped inside Vanavil Tamil spans
    "\"": "‘",
    "'": "’",
}

# Note: In TN DGE Tamil font spans, "÷uºÄ" -> "தேர்வு", "öPõk" -> "கொடு", "JÍ" -> "ஔ" (rarely used)


def decode_vanavil_text(text: str) -> str:
    """
    Convert a string known to be encoded in Vanavil-Avvaiyar (TN DGE TTxxxxO00 WinAnsi-1252)
    into proper NFC UTF-8 Tamil Unicode with visual-to-logical vowel reordering.
    Call ONLY on spans/strings verified to be Vanavil-Avvaiyar!
    """
    if not text:
        return ""

    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]

        # Special circumfix vowel: J + Í = ஔ (ஒ + ள -> ஔ)
        if ch == "J" and i + 1 < n and text[i + 1] == _VANAVIL_POST_LA:
            out.append("ஔ")
            i += 2
            continue

        # 1. Pre-base vowel signs (visual order -> logical order)
        if ch in (_VANAVIL_PRE_E, _VANAVIL_PRE_EE, _VANAVIL_PRE_AI):
            # Look ahead to base consonant (including a rare single space/soft-hyphen between vowel & consonant? No, keep strict)
            if i + 1 < n and text[i + 1] in _VANAVIL_BASE_CONSONANTS:
                cons = _VANAVIL_BASE_CONSONANTS[text[i + 1]]
                if ch == _VANAVIL_PRE_E:
                    # ö + C + õ -> Cொ ; ö + C + Í -> Cௌ ; ö + C -> Cெ
                    if i + 2 < n and text[i + 2] == _VANAVIL_POST_AA:
                        out.append(cons + "\u0BCA")  # ொ
                        i += 3
                        continue
                    if i + 2 < n and text[i + 2] == _VANAVIL_POST_LA:
                        out.append(cons + "\u0BCC")  # ௌ
                        i += 3
                        continue
                    out.append(cons + "\u0BC6")      # ெ
                    i += 2
                    continue
                if ch == _VANAVIL_PRE_EE:
                    # ÷ + C + õ -> Cோ ; ÷ + C -> Cே
                    if i + 2 < n and text[i + 2] == _VANAVIL_POST_AA:
                        out.append(cons + "\u0BCB")  # ோ
                        i += 3
                        continue
                    out.append(cons + "\u0BC7")      # ே
                    i += 2
                    continue
                if ch == _VANAVIL_PRE_AI:
                    # ø + C -> Cை
                    out.append(cons + "\u0BC8")      # ை
                    i += 2
                    continue
            # Unpaired visual vowel sign — emit its logical sign safely
            fallback_v = {_VANAVIL_PRE_E: "\u0BC6", _VANAVIL_PRE_EE: "\u0BC7", _VANAVIL_PRE_AI: "\u0BC8"}
            out.append(fallback_v[ch])
            i += 1
            continue

        # 2. Regular mapped Vanavil character
        if ch in VANAVIL_SINGLE_MAP:
            out.append(VANAVIL_SINGLE_MAP[ch])
            i += 1
            continue

        # 3. Preserve digits, whitespace, standard punctuation, underscores, parens, etc.
        out.append(ch)
        i += 1

    res = unicodedata.normalize("NFC", "".join(out))
    # Fix rare TN DGE Tamil quote artifact where opening quote stays ‘ before a Tamil word ending with ’
    return res


# ---------------------------------------------------------------------------
# 2. Verified Bamini Mapping Table
#    Used ONLY when a font/span positively matches Bamini signatures
#    (e.g., diagram labels in 11th_Bio-Botany_TM.pdf: ªê™ Þ¬ô º¡ õ÷˜„C -> செல் இலை முன் வளர்ச்சி).
# ---------------------------------------------------------------------------

_BAMINI_PRE_E = "\u00AA"    # ª -> ெ
_BAMINI_PRE_EE = "\u00AB"   # « -> ே
_BAMINI_PRE_AI = "\u00AC"   # ¬ -> ை
_BAMINI_POST_AA = "\u00A3"  # £ -> ா
_BAMINI_POST_LA = "s"       # s -> ள (ª + C + s -> ௌ)

_BAMINI_BASE_CONSONANTS: dict[str, str] = {
    "f": "க",
    "q": "ங",
    "r": "ச", "ê": "ச",
    "[": "ஞ",
    "l": "ட", "ì": "ட",
    "z": "ண",
    "j": "த",
    "e": "ந",
    "g": "ப", "ð": "ப",
    "k": "ம",
    "a": "ய",
    "u": "ர", "ó": "ர",
    "y": "ல", "ô": "ல",
    "t": "வ", "õ": "வ",
    "o": "ழ",
    "s": "ள", "÷": "ள",
    "w": "ற",
    "d": "ன",
    "c": "உ",  # fallback guard not consonant
    "ü": "ஜ",
    "i": "ஷ",
    "h": "ஸ",
    "n": "ஹ",
    "\\b": "க்ஷ",
}
_BAMINI_BASE_CONSONANTS.pop("c", None)
_BAMINI_BASE_CONSONANTS.pop("\\b", None)

# Note: Bamini has TWO common variants (original ASCII Bamini & WinAnsi CP1252 subset seen in TN diagrams:
# ªê™ Þ¬ô º¡ õ÷˜„C Uv«ì£ªü¡ ªðKŠ÷‹!). This map covers the exact diagram variant cleanly:
BAMINI_CP1252_MAP: dict[str, str] = {
    # Vowels
    "m": "அ", "M": "ஆ", "Þ": "இ", "<": "ஈ", "c": "உ", "C": "சி",
    "v": "எ", "V": "ஏ", "I": "ஐ", "x": "ஒ", "X": "ஓ",
    # Base consonants & uyirmei in TN diagram Bamini (verified against 11th_Bio-Botany_TM.pdf)
    "f": "க", "g": "ப", "k": "ம", "y": "ல", "t": "வ", "s": "ள",
    "ê": "ச", "„": "ச்",
    "ì": "ட",
    "ð": "ப", "Š": "ப்", "‹": "ம்",
    "õ": "வ", "÷": "ள", "˜": "ர்",
    "ô": "ல", "™": "ல்",
    "¡": "ன்", "º": "மு",
    "ü": "ஜ", "U": "ஹி", "H": "பெ", "O": "ரி", "ó": "ர",
    "K": "ரி", "Q": "கி", "¸": "ரு",
    "\u00A3": "ா",
}


def decode_bamini_text(text: str) -> str:
    """
    Convert verified Bamini-encoded Tamil text (WinAnsi CP1252 variant) into NFC Unicode.
    Only call when detect_text_encoding() positively returns 'bamini'.
    """
    if not text:
        return ""

    # Standard Bamini multi-char & reordering table (longest first for unambiguous digraphs)
    # Apply circumfix pre-vowels first: « + C + £ -> Cோ ; ª + C + £ -> Cொ ; ¬ + C -> Cை
    out: list[str] = []
    n = len(text)
    i = 0
    # Consonants that combine with ª / « / ¬ in Bamini WinAnsi
    reord_map = {
        "f": "க", "ê": "ச", "ì": "ட", "î": "த", "ï": "ந",
        "ð": "ப", "ñ": "ம", "ò": "ய", "ó": "ர", "ô": "ல",
        "õ": "வ", "ö": "ழ", "÷": "ள", "ø": "ற", "ù": "ன",
        "ü": "ஜ", "ú": "ண", "û": "ஞ",
        "g": "ப", "k": "ம", "a": "ய", "u": "ர", "y": "ல",
        "t": "வ", "s": "ள", "w": "ற", "d": "ன", "e": "ந",
        "j": "த", "l": "ட", "r": "ச", "z": "ண",
    }
    direct_map = {
        "m": "அ", "M": "ஆ", "Þ": "இ", "ß": "ஈ", "à": "உ", "á": "ஊ",
        "â": "எ", "ã": "ஏ", "ä": "ஐ", "å": "ஒ", "æ": "ஓ",
        "™": "ல்", "š": "ற்", "›": "ன்", "œ": "ண்", "ž": "த்",
        "¡": "ன்", "¢": "ந்", "„": "ச்", "…": "ச்", "†": "ட்",
        "‡": "ண்", "ˆ": "த்", "‰": "ந்", "Š": "ப்", "‹": "ம்",
        "Œ": "ய்", "˜": "ர்", "Ž": "ல்", "Ÿ": "ள்", "’": "ழ்",
        "“": "ழ்", "”": "ள்", "•": "ற்", "–": "ன்", "—": "ம்",
        "º": "மு", "»": "மூ", "¼": "வி", "½": "வீ", "¾": "கு",
        "¿": "கூ", "À": "சு", "Á": "சூ", "Â": "டு", "Ã": "டூ",
        "Ä": "ணு", "Å": "ணூ", "Æ": "து", "Ç": "தூ", "È": "நு",
        "É": "நூ", "Ê": "பு", "Ë": "பூ", "Ì": "மு", "Í": "மூ",
        "Î": "யு", "Ï": "யூ", "Ð": "ரு", "Ñ": "ரூ", "Ò": "லு",
        "Ó": "லூ", "Ô": "வு", "Õ": "வூ", "Ö": "ழு", "×": "ழூ",
        "Ø": "ளு", "Ù": "ளூ", "Ú": "று", "Û": "றூ", "Ü": "னு",
        "Ý": "னூ", "C": "சி", "K": "ரி", "Q": "கி", "T": "தி",
        "W": "றி", "P": "பி", "R": "டி", "S": "ணி", "N": "நி",
        "L": "லி", "J": "யி", "G": "கி", "B": "மி", "A": "வி",
        "E": "ழி", "F": "ளி", "H": "டி", "I": "நி", "U": "ஹி",
        "v": "ஸ்", "£": "ா",
        **reord_map,
    }
    while i < n:
        ch = text[i]
        if ch in (_BAMINI_PRE_E, _BAMINI_PRE_EE, _BAMINI_PRE_AI):
            if i + 1 < n and text[i + 1] in reord_map:
                cons = reord_map[text[i + 1]]
                if ch == _BAMINI_PRE_E:
                    if i + 2 < n and text[i + 2] == _BAMINI_POST_AA:
                        out.append(cons + "\u0BCA")
                        i += 3
                        continue
                    out.append(cons + "\u0BC6")
                    i += 2
                    continue
                if ch == _BAMINI_PRE_EE:
                    if i + 2 < n and text[i + 2] == _BAMINI_POST_AA:
                        out.append(cons + "\u0BCB")
                        i += 3
                        continue
                    out.append(cons + "\u0BC7")
                    i += 2
                    continue
                if ch == _BAMINI_PRE_AI:
                    out.append(cons + "\u0BC8")
                    i += 2
                    continue
        if ch in direct_map:
            out.append(direct_map[ch])
            i += 1
            continue
        out.append(ch)
        i += 1
    return unicodedata.normalize("NFC", "".join(out))


# ---------------------------------------------------------------------------
# 3. TAU-Paalai / TAU-Mullai Broken Unicode Tamil Repairer
#    Fixes ONLY provably impossible InDesign/HarfBuzz CMap extraction glitches.
# ---------------------------------------------------------------------------

_TAM_CONS = r"[\u0B95-\u0BB9]"
_TAM_CHAR = r"[\u0B80-\u0BFF]"
_TAM_CIRCUMFIX = r"[\u0BCA\u0BCB\u0BCC]"  # ொ, ோ, ௌ
_TAM_VOWEL_SIGN = r"[\u0BBE-\u0BCC]"       # ா..ௌ


def repair_tau_unicode_tamil(text: str) -> tuple[str, bool]:
    """
    Repair known TAU-Paalai / TAU-Mullai PDF extraction artifacts inside Unicode Tamil text.
    Never modifies valid Tamil Unicode words (e.g. பட்டம், அண்ணன், மமதை, ததும்பு) or English.
    Returns (repaired_text, was_modified).
    """
    if not text or not re.search(r"[\u0B80-\u0BFF]", text):
        return text, False

    orig = text
    s = unicodedata.normalize("NFC", text)

    # 0. Remove harmless Adobe InDesign "Indent to Here" bell control byte (\x07) embedded in TAU-Paalai PDFs
    s = s.replace("\x07", "")

    # 1. Duplicate circumfix vowel sign separated by U+FFFD, stray [EFH], or space:
    #    e.g. ஐரோோப்பிய -> ஐரோப்பிய, போHோரில் -> போரில், தொEொகுப்பும் -> தொகுப்பும், கோ ோர்ப்்பர் -> கோர்ப்்பர்
    s = re.sub(rf"({_TAM_CIRCUMFIX})[\s\u00A0]*(?:\ufffd|[EFH])?[\s\u00A0]*\1", r"\1", s)

    # 2. Stray U+FFFD / [EFH] / single space between Tamil consonant and circumfix vowel sign:
    #    e.g. கொள்வோம் -> கொள்வோம், பHொருட்களின் -> பொருட்களின், க ொண்ட -> கொண்ட, ப ொருள் -> பொருள்
    s = re.sub(rf"({_TAM_CONS})\s*(?:\ufffd|[EFH])\s*({_TAM_CIRCUMFIX})", r"\1\2", s)
    s = re.sub(rf"({_TAM_CONS}) (?={_TAM_CIRCUMFIX})", r"\1", s)

    # 3. Remaining consonant + U+FFFD + vowel sign (e.g. பொறியியல் -> பொறியியல், தEொழில் -> தொழில்)
    s = re.sub(rf"({_TAM_CONS})(?:\ufffd|[EFH])({_TAM_VOWEL_SIGN})", r"\1\2", s)
    s = re.sub(rf"({_TAM_CONS})\ufffd", r"\1", s)
    # Remove isolated U+FFFD immediately adjacent to Tamil characters ONLY when sandwiched inside Tamil word
    s = re.sub(rf"(?<={_TAM_CHAR})\ufffd(?={_TAM_CHAR})", "", s)

    # 4. Double pulli + duplicated consonant + vowel sign (TAU-Paalai InDesign bug):
    #    e.g. தமிழ்்நநாடு -> தமிழ்நாடு, தாக்்கத்்ததை -> தாக்கத்தை, தீண்்டடாமை -> தீண்டாமை, பங்்ககேற்்க -> பங்கேற்க
    s = re.sub(rf"({_TAM_CONS})\u0BCD{{2,}}({_TAM_CONS})\2({_TAM_VOWEL_SIGN})", "\\1\u0BCD\\2\\3", s)

    # 5. Any remaining repeated pulli (்் -> ்): ALWAYS impossible in valid Tamil Unicode!
    s = re.sub(r"\u0BCD{2,}", "\u0BCD", s)

    # 6. Repeated identical vowel sign immediately adjacent (ாா -> ா, ிி -> ி, ைை -> ை): impossible in Tamil!
    s = re.sub(rf"({_TAM_VOWEL_SIGN})\1+", r"\1", s)

    # 7. Fix unwanted Tamil soft syllable-break hyphenation (e.g. வா-டைக்-கா-லத்-தில் -> வாடைக்காலத்தில்)
    s = fix_tamil_hyphenation(s)

    # Normalize composed forms cleanly.
    s = unicodedata.normalize("NFC", s)
    return s, (s != orig)


_TAMIL_COMPOUND_HYPHEN_KEEP = {
    "தமிழ்-தமிழ்",
    "இலாப-நட்ட",
    "இலாப-நட்டங்களை",
    "ஆங்கிலம்-தமிழ்",
    "தமிழ்-ஆங்கிலம்",
    "அப்துல்-ரசாக்",
    "பொருள்-இயல்",
    "அறிவியல்-தொழில்நுட்ப",
    "மெய்-பொருள்",
    "உயிர்-வேதியியல்",
    "மின்னியல்-மின்னணுவியல்",
    "வடக்கு-தெற்கு",
    "கிழக்கு-மேற்கு",
    "இரவு-பகல்",
    "தாய்-தந்தை",
    "வெற்றி-தோல்வி",
}
_TAMIL_HYPH_WORD_RE = re.compile(r"([\u0B80-\u0BFF]+(?:-[\u0B80-\u0BFF]+)+)")


def fix_tamil_hyphenation(text: str) -> str:
    """
    Collapse unwanted mid-word Tamil PDF hyphenation such as:
      வா-டைக்-கா-லத்-தில் -> வாடைக்காலத்தில்
      கொ-டுக்-கப்-பட்-டுள்ள-வற்-றுள் -> கொடுக்கப்பட்டுள்ளவற்றுள்
      மக்-கள் -> மக்கள், தொ-கைப் -> தொகைப், ஆண்-டுக் -> ஆண்டுக், தரத்-தை -> தரத்தை
    Preserves legitimate compound Tamil pairs (e.g. தமிழ்-தமிழ், இலாப-நட்டங்களை).
    """
    if not text or "-" not in text or not re.search(r"[\u0B80-\u0BFF]", text):
        return text

    def _replace(m: re.Match) -> str:
        tok = m.group(1)
        if tok in _TAMIL_COMPOUND_HYPHEN_KEEP:
            return tok
        parts = tok.split("-")
        # 3+ hyphenated Tamil syllables -> virtually always broken PDF hyphenation!
        if len(parts) >= 3:
            return "".join(parts)
        left, right = parts[0], parts[1]
        if left == right:
            return tok
        # Case/suffix attachment artifact like "தாஸ்-ஆல்" -> keep? Actually Tamil merges "-ஆல்" cleanly too ("தாஸ்ஆல்" -> skip proper-name case dash)
        if right in ("ஆல்", "உக்கு", "இல்", "இன்", "ஓடு", "ஐ"):
            return f"{left}{right}"
        # 2-part soft break: left ends with pulli (்) or short 1-2 char syllable stem (e.g. மக்-கள், தொ-கைப், தரத்-தை, மு-தல்)
        if left.endswith("\u0BCD") or len(left) <= 2 or len(right) <= 2:
            # Guard obvious hyphenated compound roots (e.g. மெய்ப்பொருளியல்-ஓர்)
            if right in ("ஓர்", "ஒரு", "பல", "நட்ட", "நட்டங்களை", "மற்றும்", "தெற்கு", "மேற்கு", "வடக்கு", "கிழக்கு"):
                return tok
            return f"{left}{right}"
        # Check common 2-syllable word breaks where right begins with a dependent syllable/ending
        if right.startswith(("கள்", "த்து", "த்தை", "த்த", "கிற", "கின்ற", "னால்", "வது", "னது", "யது", "முள்ள", "யுள்ள")):
            return f"{left}{right}"
        return tok

    return _TAMIL_HYPH_WORD_RE.sub(_replace, text)


# ---------------------------------------------------------------------------
# 4. Strict Encoding Detection (Font-Signature + Corpus Verified)
# ---------------------------------------------------------------------------

# High-confidence non-Tamil legacy script signatures (Telugu Anu/Priya, Kannada Nudi, Malayalam ML-TT)
_TELUGU_LEGACY_MARKERS = ("∑", "≥", "≤", "≈", "∫", "˚", "˝", "ﬁ", "ﬂ", "∆", "∏", "⁄", "eTV", "ü‰", "dü+", "ø£", "Á|ü")
_KANNADA_LEGACY_RE = re.compile(
    r"(?:WrOSÕL|j\}sSpL|SyLx\|s\]ðV|qL\^\|°t\]¤|SkRqÍV|"
    r"¸ÀÆZÀ|¥Àæ±Éß|ªÀÄÄ|GvÀÛj|§¼À¸À|£ÉUÀ¼ÀÄ|PÉÆnÖ|K£ÁzÀ)"
)
_MALAYALAM_LEGACY_RE = re.compile(r"(?:\]Ör|ˆœ\]Ö|%?\^Þ±|ò×è\]¤|e\^ÖÃ†)")
_NON_TAMIL_PAPER_HEADER_RE = re.compile(
    r"(?:Language\s*[—\-–]\s*Part\s*[IVX]+\s*[—\-–]\s*(?:TELUGU|MALAYALAM|KANNADA|URDU|HINDI|SANSKRIT|ARABIC|FRENCH|GUJARATI)|"
    r"Part\s*IV\s*[—\-–]\s*(?:TELUGU|MALAYALAM|KANNADA|URDU|HINDI|SANSKRIT|ARABIC|FRENCH|GUJARATI))",
    re.I,
)

# Strong multi-char Vanavil-Avvaiyar Tamil word/morpheme fingerprints (appear across all 9 TN DGE booklets)
_VANAVIL_SIGNATURES = (
    "ö©õ", "÷£õ", "•UQ", "ÂÚõ", "£Sv", "SÔ¨¦", "AøÚzx", "©ØÖ®", "EÒÍ",
    "v¸¨¦P", "ö\\õ", "öPõ", "GßÓ", "GßÚ", "Gß£", "÷uøÁ", "PÎß", "PøÍ",
    "UPÒ", "Áøµ", "¯õøÁ", "¯õx", "BS®", "BQ¯", "C¢v", "uªÌ", "ö£õ¸",
    "£¯ß", "GÊx", "PõsP", "C¸¢", "uõÁµ", "Põ»", "£õh", "Âøh", "÷|µ®",
    "AÔÄ", "QÓx", "÷£õx", "øÁzx", "GÆÁõ", "ö\\´", "HØ£", "Tmh", "÷ÁÍ",
    "£sh", "Á¸©", "PnU", "Ö®", "Û¯¨", "£õÛ",
)

# Strong Vanavil-only high-byte characters
_VANAVIL_CHARS_RE = re.compile(
    r"[ö÷øõ£¤¥¦§¨©ª«®¯°±²³´µ¸¹º»¼½¾ÀÁÂÃÄÅÆÇÈÊÌÍÎÏÐÒÓÔÕÖØÚÛÜÝÞß•‰›Ÿ]"
)

# Strong Bamini WinAnsi Tamil signatures (e.g., ªê™ Þ¬ô º¡ õ÷˜„C Uv«ì£ªü¡ ªðKŠ÷‹)
_BAMINI_SIGNATURES = (
    "ªê™", "Þ¬ô", "º¡", "õ÷˜", "„C", "ªð", "¨ð", "«ì£", "ªü¡", "Š÷‹",
    "ñõ", "ì£", "ð˜", "¬ô", "®ò", "‚°", "ƒ°", "„R", "‡¬", "«î", "ªî",
    "ªñ", "ªõ", "«õ", "¬õ", "¶š", "ñ¡", "ù£", "™ô", "‡¡", "Ÿ°",
)

_CONTROL_GARBLE_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]")
_PUA_RE = re.compile(r"[\uE000-\uF8FF]")


def _is_science_math_symbol_only(s: str) -> bool:
    """Return True if high-byte chars in s are strictly legitimate scientific/math units (° ± × ÷ µ ² ³ ¼ ½ ¾ Å º)."""
    stripped = re.sub(r"[\dA-Za-z\s.,:;!?()\[\]{}+\-=/%<>'\"`~@#&|^_\\]", "", s)
    stripped = re.sub(r"[°±×÷µ²³¼½¾ÅºπθαβγωΩ→←↔≤≥≠≡⊂∈∩∪∧∨∞⋅∆−–—‘’“”•·]", "", stripped)
    return len(stripped) == 0


def _looks_like_telugu_legacy(text: str) -> bool:
    # Careful: math font contains ≤, ≥, ≈, ∆, ∫, ∑, and Tamil Vanavil contains ø£ (= பை in பாதுகாப்பை/மதிப்பை)!
    # Require Telugu-Anu-exclusive sequences that NEVER appear in Tamil Vanavil!
    if any(tok in text for tok in ("Á|ü", "eTT", "dü+", "ñ|ü", "s¡T", "n+&É", "˝…’", "ÁøÏ", "Áyê", "yêìøÏ")):
        return True
    combo_hits = sum(1 for tok in ("eTT", "dü+", "n+&É", "s¡", "˝", "˚", "⁄", "ﬁ", "ﬂ", "ñ", "ü") if tok in text)
    if combo_hits >= 2 and any(c in text for c in ("∑", "≥", "≤", "≈", "˚", "˝", "ü")):
        return True
    return False


def _looks_like_kannada_legacy(text: str) -> bool:
    if _KANNADA_LEGACY_RE.search(text):
        return True
    # Kannada Nudi uses À (U+00C0) repeatedly with Kannada-only consonant markers (NEVER Tamil °À=யில், £À=பல், ©À=மல்!)
    if text.count("\u00C0") >= 3 and re.search(r"(?:ª\u00C0Ä|¸\u00C0Æ|¥\u00C0æ|£ÉU|PÉÆ|Gv\u00C0|§¼\u00C0|v\u00C0P|z\u00C0Ý|Cx\u00C0|±Á»)", text):
        return True
    if re.search(r"[A-Za-z]{2,}Õ[A-Za-z]|[A-Za-z]ð[A-Za-z]°", text) and not any(sig in text for sig in _VANAVIL_SIGNATURES):
        return True
    return False


def _looks_like_malayalam_legacy(text: str) -> bool:
    return bool(_MALAYALAM_LEGACY_RE.search(text))


def _is_vanavil_signature_match(text: str, font_name: str = "") -> bool:
    """Require positive Vanavil-Avvaiyar evidence AND reject Telugu/Kannada/Malayalam/English."""
    if not text:
        return False
    if _looks_like_telugu_legacy(text) or _looks_like_kannada_legacy(text) or _looks_like_malayalam_legacy(text):
        return False
    fn_low = (font_name or "").lower()
    fn_hint = any(k in fn_low for k in ("vanavil", "avvai", "stmzh", "senthamizh", "shree-tam"))
    sig_hits = sum(1 for sig in _VANAVIL_SIGNATURES if sig in text)
    # Remove single valid scientific units/degrees before counting Vanavil chars
    cleaned = re.sub(r"\d\s*[°±×÷µ²³¼½¾Åº]|[°±×÷µ²³Å]", "", text)
    char_hits = len(_VANAVIL_CHARS_RE.findall(cleaned))
    if fn_hint and char_hits >= 1:
        return True
    if sig_hits >= 2:
        return True
    if sig_hits == 1 and char_hits >= 2:
        return True
    # Short isolated Tamil label inside Vanavil font (e.g. "v¸¨¦P", "£Sv", "AøÚzx", "Âøh")
    if char_hits >= 3 and not re.search(r"\b(?:the|and|what|write|name|explain|which|from|with|calculate|find|answer|question|marks|section|part)\b", text, re.I):
        # Ensure it's not a Bamini string
        bam_hits = sum(1 for bs in _BAMINI_SIGNATURES if bs in text)
        if bam_hits == 0 and any(c in text for c in ("ö", "÷", "ø", "õ", "£", "©", "®", "¯", "ß", "Ð", "Ò", "Ó", "Ô", "Ö", "Ø", "Ú")):
            return True
    return False


def _is_bamini_signature_match(text: str, font_name: str = "") -> bool:
    """Require positive Bamini evidence (never blindly assume Bamini!)."""
    if not text:
        return False
    fn_low = (font_name or "").lower()
    if "bamini" in fn_low:
        return True
    bam_hits = sum(1 for sig in _BAMINI_SIGNATURES if sig in text)
    van_hits = sum(1 for sig in _VANAVIL_SIGNATURES if sig in text)
    if bam_hits >= 2 and bam_hits > van_hits:
        return True
    if bam_hits == 1 and van_hits == 0 and any(c in text for c in ("ª", "«", "¬", "Þ", "™", "Š", "‹", "˜")):
        return True
    return False


def detect_text_encoding(text: str, font_name: str = "") -> str:
    """
    Identify the actual encoding of a text span or string.
    Returns one of:
      'empty' | 'unicode_tamil' | 'unicode_tamil_broken' | 'vanavil_avvaiyar' |
      'bamini' | 'corrupted_regional' | 'corrupted_unknown' | 'english'
    """
    s = (text or "").strip()
    if not s:
        return "empty"

    tamil_u = len(re.findall(r"[\u0B80-\u0BFF]", s))
    if _CONTROL_GARBLE_RE.search(s) or _PUA_RE.search(s):
        return "corrupted_unknown"

    if tamil_u >= 2:
        # Check for TAU-Paalai broken Unicode artifacts
        if (
            "\ufffd" in s
            or "\u0BCD\u0BCD" in s
            or re.search(rf"{_TAM_CONS}\s*(?:[EFH])\s*{_TAM_CIRCUMFIX}", s)
            or re.search(rf"{_TAM_CONS} (?={_TAM_CIRCUMFIX})", s)
            or re.search(rf"({_TAM_VOWEL_SIGN})\1", s)
        ):
            return "unicode_tamil_broken"
        # Check if a legacy Bamini/Vanavil diagram string is ALSO embedded in the Unicode line!
        if _is_bamini_signature_match(s, font_name):
            return "bamini"
        if _is_vanavil_signature_match(s, font_name):
            return "vanavil_avvaiyar"
        return "unicode_tamil"

    if _looks_like_telugu_legacy(s) or _looks_like_kannada_legacy(s) or _looks_like_malayalam_legacy(s):
        return "corrupted_regional"

    if _is_vanavil_signature_match(s, font_name):
        return "vanavil_avvaiyar"

    if _is_bamini_signature_match(s, font_name):
        return "bamini"

    if "\ufffd" in s:
        return "corrupted_unknown"

    if _is_science_math_symbol_only(s):
        return "english"

    # Residual high density of WinAnsi 0xA0..0xFF glyphs that failed both Vanavil & Bamini
    cleaned = re.sub(r"\d\s*[°±×÷µ²³¼½¾Åº]|[°±×÷µ²³Å]", "", s)
    latin_ext = len(re.findall(r"[\u00A1-\u00FF\u0152\u0153\u0160\u0161\u0178\u017D\u017E\u0192]", cleaned))
    if latin_ext >= 3:
        return "corrupted_unknown"

    return "english"


# ---------------------------------------------------------------------------
# 5. Span-Level PDF Page Decoder (PyMuPDF dict -> exact font separation!)
# ---------------------------------------------------------------------------

def _classify_page_fonts(page_dict: dict) -> dict[str, str]:
    """
    Aggregate all text spans per font key on a single PDF page, then classify each font
    independently ('vanavil_avvaiyar', 'bamini', 'unicode_tamil', 'unicode_tamil_broken',
    'corrupted_regional', 'corrupted_unknown', 'english').
    """
    font_blobs: dict[str, list[str]] = {}
    all_page_text_parts: list[str] = []
    for blk in page_dict.get("blocks", []):
        if blk.get("type", 0) != 0:
            continue
        for ln in blk.get("lines", []):
            for sp in ln.get("spans", []):
                fn = sp.get("font", "") or ""
                tx = sp.get("text", "") or ""
                if tx.strip():
                    font_blobs.setdefault(fn, []).append(tx)
                    all_page_text_parts.append(tx)

    # Guard: if page header explicitly identifies a non-Tamil regional language paper (e.g. KANNADA/TELUGU/MALAYALAM),
    # NEVER classify any legacy font on this page as Tamil Vanavil/Bamini!
    page_head = " ".join(all_page_text_parts[:25])
    is_non_tamil_regional_page = bool(_NON_TAMIL_PAPER_HEADER_RE.search(page_head))

    font_cls: dict[str, str] = {}
    for fn, chunks in font_blobs.items():
        joined = " ".join(chunks)
        cls = detect_text_encoding(joined, font_name=fn)
        if is_non_tamil_regional_page and cls in ("vanavil_avvaiyar", "bamini"):
            cls = "corrupted_regional"
        # Handle short single-token Tamil font spans on bilingual pages (e.g. a bold header font
        # holding only '£Sv &' or 'v¸¨¦P' or 'AÔÂ¯À' or '\‰P'!)
        if cls == "english" and not is_non_tamil_regional_page:
            raw_no_sci = re.sub(r"\d\s*[°±×÷µ²³¼½¾Åº]|[°±×÷µ²³Å]", "", joined)
            van_cnt = len(_VANAVIL_CHARS_RE.findall(raw_no_sci))
            if van_cnt >= 1 and not re.search(
                r"\b(?:the|and|for|with|from|that|this|what|write|name|note|part|section|time|marks|answer|turn|over|page|instructions|printed|register|number|hours|maximum|science|social|mathematics|english)\b",
                joined,
                re.I,
            ):
                if any(tok in joined for tok in ("£Sv", "SÔ¨¦", "v¸¨¦P", "AÔÂ¯À", "\\‰P", "Pou®", "ö©õÈ", "£õh®", "¤›Ä", "Põ»", "©o", "÷|µ®", "GßÚ", "GÆÁõÖ", "¯õøÁ", "PõsP", "Cøh", "TØÖ", "Âøh", "&US", "&Âß", "&ß", "B]›¯º")):
                    cls = "vanavil_avvaiyar"
                elif van_cnt >= 2 and not _looks_like_telugu_legacy(joined) and not _looks_like_kannada_legacy(joined) and not _looks_like_malayalam_legacy(joined):
                    if any(c in joined for c in ("ö", "÷", "ø", "õ", "£", "¤", "¥", "¦", "§", "¨", "©", "ª", "«", "®", "¯", "°", "±", "²", "´", "µ", "¸", "º", "»", "¼", "¾", "À", "Á", "Â", "Ä", "Æ", "Ç", "È", "Ê", "Ì", "Í", "Î", "Ð", "Ò", "Ó", "Ô", "Ö", "Ø", "Ú", "Û", "Ý", "ß", "•", "‰", "›")):
                        cls = "vanavil_avvaiyar"
        font_cls[fn] = cls
    return font_cls


def _decode_span(text: str, font_cls: str, font_name: str = "") -> str:
    """Decode one individual span strictly according to its classified font encoding."""
    if not text:
        return ""
    if font_cls == "vanavil_avvaiyar":
        # Preserve pure whitespace unchanged; decode Vanavil chars
        if not text.strip():
            return text
        # Safety: if a font happens to carry an ASCII-only number/punctuation span like '1984' or '28',
        # keep digits untouched (VANAVIL_SINGLE_MAP doesn't touch digits anyway!).
        return decode_vanavil_text(text)
    if font_cls == "bamini":
        if not text.strip():
            return text
        return decode_bamini_text(text)
    if font_cls in ("unicode_tamil", "unicode_tamil_broken"):
        repaired, _ = repair_tau_unicode_tamil(text)
        return repaired
    # For english, preserve untouched! For mixed span with embedded TAU-Paalai Tamil Unicode, repair only Tamil parts.
    if re.search(r"[\u0B80-\u0BFF]", text):
        repaired, _ = repair_tau_unicode_tamil(text)
        return repaired
    return text


_INDESIGN_FOOTER_RE = re.compile(r"\.indd\s+\d+|\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2}", re.I)
_SYMBOL_PUA_SAFE_MAP = str.maketrans({
    "\uf024": "^",
    "\uf049": "∩",
    "\uf055": "∪",
    "\uf06f": "₀",
    "\uf072": "→",
    "\uf0ae": "→",
    "\uf0de": "⇒",
    "\uf0b0": "°",
    "\uf0b1": "±",
    "\uf0b4": "×",
    "\uf0b8": "÷",
    "\uf0d6": "√",
    "\uf0a3": "≤",
    "\uf0b3": "≥",
    "\uf0b9": "≠",
    "\uf0a5": "∞",
    "\uf8eb": "(", "\uf8ec": "", "\uf8ed": "(",
    "\uf8f6": ")", "\uf8f7": "", "\uf8f8": ")",
    "\uf8ee": "[", "\uf8ef": "", "\uf8f0": "[",
    "\uf8f9": "]", "\uf8fa": "", "\uf8fb": "]",
    "\uf8e7": "→",
})


def _block_plain_text(blk: dict) -> str:
    parts = []
    for ln in blk.get("lines", []):
        for sp in ln.get("spans", []):
            t = sp.get("text", "")
            if t:
                parts.append(t)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _order_blocks_column_aware(page_dict: dict, page_width: float, page_height: float) -> tuple[list[dict], str]:
    """
    Order PyMuPDF text blocks cleanly for single-column, two-column, and mixed-layout pages.
    Filters running InDesign footers, margin page numbers, and tiny isolated diagram labels
    overlapping image bboxes.
    Returns (ordered_text_blocks, layout_mode).
    """
    all_blocks = page_dict.get("blocks", [])
    image_bboxes = [b.get("bbox", (0, 0, 0, 0)) for b in all_blocks if b.get("type", 0) == 1]
    raw_text_blocks = [b for b in all_blocks if b.get("type", 0) == 0 and b.get("lines")]
    if not raw_text_blocks:
        return [], "empty"

    def _overlaps_image(bbox) -> bool:
        x0, y0, x1, y1 = bbox
        for ix0, iy0, ix1, iy1 in image_bboxes:
            if x1 > ix0 - 4 and x0 < ix1 + 4 and y1 > iy0 - 4 and y0 < iy1 + 4:
                return True
        return False

    kept_blocks: list[dict] = []
    for b in raw_text_blocks:
        bx0, by0, bx1, by1 = b.get("bbox", (0, 0, 0, 0))
        txt = _block_plain_text(b)
        if not txt:
            continue
        # Drop InDesign production timestamps / filenames in margins
        if _INDESIGN_FOOTER_RE.search(txt) and (by0 > page_height * 0.88 or by1 < page_height * 0.08):
            continue
        # Drop bare page numbers in top/bottom 6% margin
        if re.fullmatch(r"\d{1,4}", txt) and (by1 < page_height * 0.06 or by0 > page_height * 0.94):
            continue
        # Drop tiny isolated diagram labels (<= 2 chars like L, q, a, +) sitting on/near an image
        if len(txt) <= 2 and re.fullmatch(r"[A-Za-z0-9+\-°θ′']{1,2}", txt) and _overlaps_image((bx0, by0, bx1, by1)):
            continue
        kept_blocks.append(b)

    if not kept_blocks or page_width <= 0:
        return kept_blocks, "single"

    mid_x = page_width * 0.5
    tol = page_width * 0.06

    def _is_spanning(b: dict) -> bool:
        x0, _, x1, _ = b.get("bbox", (0, 0, 0, 0))
        return (x1 - x0) >= page_width * 0.56 and x0 < mid_x - 20 and x1 > mid_x + 20

    non_span = [b for b in kept_blocks if not _is_spanning(b) and len(_block_plain_text(b)) >= 6]
    left_side = [b for b in non_span if b["bbox"][2] <= mid_x + tol]
    right_side = [b for b in non_span if b["bbox"][0] >= mid_x - tol]

    # Verify vertical overlap between left and right columns so centered single-col blocks aren't misread
    has_side_by_side = False
    if len(left_side) >= 2 and len(right_side) >= 2:
        overlaps = 0
        for lb in left_side:
            ly0, ly1 = lb["bbox"][1], lb["bbox"][3]
            if any(min(ly1, rb["bbox"][3]) - max(ly0, rb["bbox"][1]) > 8 for rb in right_side):
                overlaps += 1
        if overlaps >= 2:
            has_side_by_side = True

    if not has_side_by_side:
        return sorted(kept_blocks, key=lambda b: (round(b["bbox"][1] / 6), b["bbox"][0])), "single"

    # Mixed/two-column: partition by full-width spanning blocks into vertical bands
    spanning = sorted([b for b in kept_blocks if _is_spanning(b)], key=lambda b: b["bbox"][1])
    layout_mode = "mixed" if spanning else "two_column"

    def _sort_band(band_blocks: list[dict]) -> list[dict]:
        left_b, right_b = [], []
        for b in band_blocks:
            cx = (b["bbox"][0] + b["bbox"][2]) / 2.0
            if cx <= mid_x:
                left_b.append(b)
            else:
                right_b.append(b)
        left_b.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        right_b.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
        return left_b + right_b

    remaining = [b for b in kept_blocks if not _is_spanning(b)]
    ordered: list[dict] = []
    prev_y = -1e9
    for sb in spanning:
        sy0 = sb["bbox"][1]
        band = [b for b in remaining if prev_y <= (b["bbox"][1] + b["bbox"][3]) / 2.0 < sy0]
        ordered.extend(_sort_band(band))
        ordered.append(sb)
        prev_y = sb["bbox"][3]
    tail = [b for b in remaining if (b["bbox"][1] + b["bbox"][3]) / 2.0 >= prev_y]
    ordered.extend(_sort_band(tail))
    return ordered, layout_mode


def decode_pdf_page_with_fonts(page) -> tuple[str, dict]:
    """
    Extract text from a PyMuPDF Page using span-level font classification AND
    column-aware block ordering (single-column, two-column, and mixed-layout pages).
    - Legacy Vanavil-Avvaiyar / Bamini Tamil spans convert cleanly to UTF-8 Unicode
    - English spans, numbers, acronyms (FAO, GDP, A, B, C), and math symbols stay clean
    - TAU-Paalai broken Unicode Tamil sequences are repaired safely
    - Running InDesign footers, margin page numbers, and tiny image-overlapping labels are filtered
    - Broken/missing text layers report needs_ocr=True
    Returns (decoded_text, meta_dict).
    """
    page_dict = page.get_text("dict")
    page_width = float(page_dict.get("width") or getattr(getattr(page, "rect", None), "width", 0.0) or 0.0)
    page_height = float(page_dict.get("height") or getattr(getattr(page, "rect", None), "height", 0.0) or 0.0)
    font_cls = _classify_page_fonts(page_dict)

    # Check if the PDF's embedded fonts have legacy/regional flags
    decoded_fonts = {fn: cls for fn, cls in font_cls.items() if cls != "english"}
    has_vanavil = any(cls == "vanavil_avvaiyar" for cls in font_cls.values())
    has_bamini = any(cls == "bamini" for cls in font_cls.values())
    has_unicode_repaired = any(cls == "unicode_tamil_broken" for cls in font_cls.values())
    has_regional = any(cls == "corrupted_regional" for cls in font_cls.values())
    has_unknown_corrupt = any(cls == "corrupted_unknown" for cls in font_cls.values())

    ordered_blocks, layout_mode = _order_blocks_column_aware(page_dict, page_width, page_height)

    lines_out: list[str] = []
    for blk in ordered_blocks:
        for ln in blk.get("lines", []):
            spans = ln.get("spans", [])
            if not spans:
                continue
            parts: list[str] = []
            for sp in spans:
                fn = sp.get("font", "") or ""
                tx = (sp.get("text", "") or "").replace("\x07", "")
                cls = font_cls.get(fn, "english")
                # Check if an individual span is clearly embedded Bamini inside a Unicode page
                # (e.g. diagram labels in 11th_Bio-Botany_TM.pdf!)
                if cls == "english" and tx.strip() and _is_bamini_signature_match(tx, fn):
                    cls = "bamini"
                    has_bamini = True
                decoded = _decode_span(tx, cls, fn)
                if cls == "english" and any(0xF000 <= ord(ch) <= 0xF8FF for ch in decoded):
                    decoded = decoded.translate(_SYMBOL_PUA_SAFE_MAP)
                parts.append(decoded)
            line_text = "".join(parts)
            # Final safe pass for cross-span TAU-Paalai glitches (e.g. 'க' in one span + '\ufffdொ' in next span)
            if re.search(r"[\u0B80-\u0BFF]", line_text):
                line_text, mod = repair_tau_unicode_tamil(line_text)
                if mod:
                    has_unicode_repaired = True
            lines_out.append(line_text)

    full_text = "\n".join(lines_out).strip()

    # Determine if text layer is missing/broken enough to warrant Tamil OCR
    fffd_count = full_text.count("\ufffd")
    ctrl_count = len(_CONTROL_GARBLE_RE.findall(full_text))
    pua_count = len(_PUA_RE.findall(full_text))
    non_ws = max(1, len(re.sub(r"\s+", "", full_text)))
    needs_ocr = (
        len(full_text) < 40
        or (fffd_count >= 5 and fffd_count / non_ws > 0.02)
        or (ctrl_count >= 5 and ctrl_count / non_ws > 0.02)
        or (pua_count >= 6 and pua_count / non_ws > 0.02)
    )

    encoding_used = "english"
    if has_vanavil:
        encoding_used = "vanavil_avvaiyar"
    elif has_bamini:
        encoding_used = "bamini"
    elif has_unicode_repaired:
        encoding_used = "unicode_tamil_broken"
    elif re.search(r"[\u0B80-\u0BFF]", full_text):
        encoding_used = "unicode_tamil"
    elif has_regional:
        encoding_used = "corrupted_regional"
    elif has_unknown_corrupt:
        encoding_used = "corrupted_unknown"

    meta = {
        "encoding_detected": encoding_used,
        "layout_mode": layout_mode,
        "font_classifications": decoded_fonts,
        "converted_legacy": has_vanavil or has_bamini,
        "repaired_unicode": has_unicode_repaired,
        "has_regional_legacy": has_regional,
        "has_unknown_corrupt": has_unknown_corrupt,
        "needs_ocr": needs_ocr,
        "fffd_count": fffd_count,
        "ctrl_count": ctrl_count,
    }
    return full_text, meta


def repair_plain_tamil_text(text: str) -> tuple[str, str]:
    """
    Best-effort safe repair for ALREADY-EXTRACTED plain text (e.g., repairing legacy SQLite rows
    when font spans aren't available). Handles:
    1. Valid Unicode Tamil -> untouched ('valid')
    2. TAU-Paalai broken Unicode Tamil -> repaired ('repaired_unicode')
    3. Verified Bamini segments -> decoded ('converted_legacy')
    4. Verified Vanavil-Avvaiyar segments (preserving ASCII English words!) -> decoded ('converted_legacy')
    Returns (cleaned_text, status).
    """
    if not text:
        return "", "valid"

    orig = text
    status = "valid"
    s = text

    if re.search(r"[\u0B80-\u0BFF]", s):
        s, mod = repair_tau_unicode_tamil(s)
        if mod:
            status = "repaired_unicode"
        # Also decode embedded Bamini diagram tail inside Unicode Tamil question (e.g., 11th Bio-Botany)
        # Split strictly at first Bamini signature token!
        for bsig in ("ªê™", "Þ¬ô", "º¡", "õ÷˜", "¸Q ªê™"):
            if bsig in s:
                idx = s.find(bsig)
                prefix = s[:idx]
                tail = s[idx:]
                if _is_bamini_signature_match(tail):
                    s = prefix + decode_bamini_text(tail)
                    status = "converted_legacy"
                break
        return s, status

    enc = detect_text_encoding(s)
    if enc == "vanavil_avvaiyar":
        # CRITICAL: Never blindly run decode_vanavil_text() on ASCII English words in plain text!
        # Convert a token ONLY if it contains Vanavil high-byte characters or verified Vanavil morphemes.
        # Plain ASCII words (e.g. 'Startup', 'Scheme', 'India', 'FAO') are preserved 100% untouched.
        tokens = re.split(r"(\s+)", s)
        out_tokens = []
        in_english_clause = False
        _van_high_re = re.compile(r"[ö÷øõ£¤¥¦§¨©ª«®¯°±²³´µ¸¹º»¼½¾ÀÁÂÃÄÅÆÇÈÊÌÍÎÏÐÑÒÓÔÕÖØÚÛÜÝÞß•‰›Ÿ\\^|`{}~]")
        _eng_stop_re = re.compile(
            r"^[‘'\"(\[]?(?:what|how|why|who|when|where|which|name|define|state|write|explain|describe|"
            r"list|give|mention|calculate|find|solve|show|prove|derive|obtain|draw|differentiate|"
            r"distinguish|assess|evaluate|discuss|note|answer|choose|in|the|if|let|for|two|three|"
            r"four|five|an|a|is|are|was|were|did|do|does|india|indian|tamil|startup|scheme|british|"
            r"great|depression|doctrine|lapse|annie|besant|deccan|plateau|high|court|food|security|"
            r"sino-japanese|fao|gdp|gnp|rbi|gst|wto|dna|rna|atp|section|part|or|and)[.,;:!?'’\")\]]*$",
            re.I,
        )
        for idx, tok in enumerate(tokens):
            if not tok or tok.isspace():
                out_tokens.append(tok)
                continue
            if re.match(r"^(?:\d+[.,:/\-]*|\(?[a-d]\)?|[.,;:!?()\[\]\-]+)$", tok):
                out_tokens.append(tok)
                continue
            if _van_high_re.search(tok):
                # Mixed token like "‘^Ú&..." or "FAO&Âß" -> convert only non-ASCII-English parts
                in_english_clause = False
                out_tokens.append(decode_vanavil_text(tok))
                continue
            # Pure ASCII token: NEVER corrupt English words!
            # Only decode short ASCII Vanavil particles (e.g. 'GßÓ', 'UP', 'PÒ', 'CÀ', 'EÒ', 'BS', 'BQ', 'v¸')
            # when NOT inside an English clause and NOT matching common English words/patterns!
            if _eng_stop_re.match(tok):
                in_english_clause = True
                out_tokens.append(tok)
                continue
            if in_english_clause and re.match(r"^[‘'\"(\[]?[A-Za-z][A-Za-z'’\-]*[.,;:!?'’\")\]]*$", tok):
                out_tokens.append(tok)
                continue
            bare = tok.strip("()[].,;:!?\"'‘’")
            # Decode pure-ASCII token ONLY if it contains exact Tamil Vanavil non-English consonant clusters
            is_known_ascii_vanavil = bool(
                re.match(r"^(?:Gß|GÊ|GÆ|Gzv|Gv|Gx|GS|Gs|Hß|HØ|C¢|CÀ|C¸|Cø|CÖ|EÒ|E°|E¸|EØ|UP|U[PQRS]|PÒ|PÎ|Pø|Põ|Po|Ph|Pn|Ps|Pv|SÔ|SÊ|Sz|Sv|v¸|vÓ|xß|xø|xÀ|zø|zx|zv|uª|uµ|uÀ|uø|u¸|iµ|iÀ|i¢|mÀ|m¨|s[P]|sø|n[P]|n®|o[P]|a[P]|bº|g[P]|h[P]|k[P]|l[P]|BS|BQ|BÀ|B[C]|D[P]|F[P]|I¢|J¸|Jß|JÊ|Kº|K[P]|RÌ|RÊ|TØ|TÖ|Tmk|V[P]|X[P]|Z[P])", bare)
            )
            if is_known_ascii_vanavil:
                out_tokens.append(decode_vanavil_text(tok))
            else:
                # Safe default: leave pure ASCII words untouched (prefer PDF span decode over guessing!)
                out_tokens.append(tok)
        return unicodedata.normalize("NFC", "".join(out_tokens)), "converted_legacy"

    if enc == "bamini":
        return decode_bamini_text(s), "converted_legacy"

    return orig, status


# ---------------------------------------------------------------------------
# 6. Strict Validation Gate (before saving or serving as verified!)
# ---------------------------------------------------------------------------

@dataclass
class TextValidationResult:
    is_valid: bool
    encoding_status: str  # valid | converted_legacy | repaired_unicode | ocr_recovered | needs_review
    issues: list[str] = field(default_factory=list)


def validate_question_text(
    question_text: str,
    options: Optional[dict[str, str]] = None,
    correct_answer: str = "",
    medium: str = "English",
    subject: str = "",
    base_status: str = "valid",
    source_pdf: str = "",
    page_number: int = 1,
) -> TextValidationResult:
    """
    Validate extracted question text, MCQ options, and answer before persisting or serving.
    Returns is_valid=False (encoding_status='needs_review') whenever corrupted/unreadable
    text remains — NEVER silently passes garbled bytes as verified!
    """
    issues: list[str] = []
    ref = f" (see {source_pdf}, p.{page_number})" if source_pdf else ""

    fields: list[tuple[str, str]] = [("question_text", question_text or "")]
    if isinstance(options, dict):
        for k, v in options.items():
            fields.append((f"option_{k}", str(v or "")))
    if (correct_answer or "").strip():
        fields.append(("correct_answer", correct_answer))

    for fname, val in fields:
        if not val.strip():
            continue
        if "\ufffd" in val:
            issues.append(f"Replacement character (U+FFFD) found in {fname}{ref}")
        if _CONTROL_GARBLE_RE.search(val):
            issues.append(f"Control/binary glyph bytes found in {fname}{ref}")
        if _PUA_RE.search(val):
            issues.append(f"Private-use unmapped glyph found in {fname}{ref}")
        if _looks_like_telugu_legacy(val) or _looks_like_kannada_legacy(val) or _looks_like_malayalam_legacy(val):
            issues.append(f"Non-Tamil regional legacy font text detected in {fname}{ref}")
        # Catch corrupted mixed Tamil+Latin intra-word collisions (e.g. 'குtச்ணூtதணீ' from wrong fallback!)
        if re.search(r"[\u0B80-\u0BFF][a-z]{1,2}[\u0B80-\u0BFF]", val) and not re.search(r"\b(?:[a-z]+\-[\u0B80-\u0BFF])\b", val):
            issues.append(f"Corrupted mixed Tamil-Latin characters inside word in {fname}{ref}")
        if _is_vanavil_signature_match(val):
            issues.append(f"Unconverted legacy Vanavil-Avvaiyar Tamil text in {fname}{ref}")
        elif _is_bamini_signature_match(val):
            issues.append(f"Unconverted legacy Bamini Tamil text in {fname}{ref}")
        else:
            # Also catch residual Latin-1 supplement garble bursts (excluding valid sci/math symbols)
            cleaned = re.sub(r"\d\s*[°±×÷µ²³¼½¾Åº]|[°±×÷µ²³Å]", "", val)
            ext_hits = len(re.findall(r"[¨ª«¬¯´¸¹º»¿ÀÁÂÃÄÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ]", cleaned))
            if ext_hits >= 3:
                issues.append(f"Suspicious legacy font character cluster ({ext_hits} glyphs) in {fname}{ref}")

    # Tamil-medium sanity check (skip for English subject or pure math formulas)
    if (medium or "").lower() == "tamil" and (subject or "").lower() not in ("english", "hindi"):
        qt = (question_text or "").strip()
        has_tamil = bool(re.search(r"[\u0B80-\u0BFF]", qt))
        has_math = bool(re.search(r"[=+\-*/^√∫∑πθ≤≥±×÷\d]{3,}", qt))
        if len(qt) >= 12 and not has_tamil and not has_math:
            issues.append(f"Tamil-medium question contains no Tamil Unicode text{ref}")

    if issues:
        # Deduplicate while preserving order
        uniq = list(dict.fromkeys(issues))[:4]
        return TextValidationResult(is_valid=False, encoding_status="needs_review", issues=uniq)

    final_status = base_status if base_status in ("valid", "converted_legacy", "repaired_unicode", "ocr_recovered") else "valid"
    return TextValidationResult(is_valid=True, encoding_status=final_status, issues=[])
