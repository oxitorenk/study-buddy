"""Turkish AÖF text normalization, slugification, and FTS5 query helpers."""

from __future__ import annotations

import difflib
import re
import unicodedata

_TR_LETTERS = "A-Za-zçğıİöşüÇĞÖŞÜâîûÂÎÛ"

_LINE_BREAK_HYPHEN_RE = re.compile(
    rf"([{_TR_LETTERS}])[\u00ad\ufffd\u2010\-]\s*\n\s*([{_TR_LETTERS}])"
)
_MID_WORD_ARTIFACT_RE = re.compile(
    rf"(?<=[{_TR_LETTERS}])[\u00ad\ufffd]+(?=[{_TR_LETTERS}])"
)
_HORIZONTAL_WS_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_DIGITS_RE = re.compile(r"\d+")
_FTS_PUNCT_RE = re.compile(r'["*:\-()^\'?\.,;!/@#$%&+=~\[\]{}\\|<>]+')

_ASCII_FOLD_TABLE = str.maketrans(
    {
        "ç": "c",
        "ğ": "g",
        "ı": "i",
        "ö": "o",
        "ş": "s",
        "ü": "u",
        "â": "a",
        "î": "i",
        "û": "u",
    }
)

_QUOTE_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)

_FTS_RESERVED = {"and", "or", "not", "near"}


def clean_aof_text(text: str) -> str:
    """Clean extracted AÖF PDF text, fixing InDesign soft-hyphen artifacts."""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _LINE_BREAK_HYPHEN_RE.sub(r"\1\2", cleaned)
    cleaned = _MID_WORD_ARTIFACT_RE.sub("", cleaned)
    cleaned = cleaned.replace("\u00ad", "")
    cleaned = cleaned.translate(_QUOTE_TABLE)

    lines = [_HORIZONTAL_WS_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def turkish_lower(text: str) -> str:
    """Lowercase text with Turkish İ->i and I->ı rules."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def ascii_fold_turkish(text: str) -> str:
    """Lowercase and fold Turkish diacritics to ASCII equivalents."""
    return turkish_lower(text).translate(_ASCII_FOLD_TABLE)


def slugify_turkish(text: str) -> str:
    """Convert Turkish text into a URL/filesystem-safe ASCII slug."""
    folded = ascii_fold_turkish(text)
    return _NON_ALNUM_RE.sub("-", folded).strip("-")


def extract_unit_number(unit_name: str) -> int | None:
    """Extract the first positive integer from a unit name, or None if absent."""
    for match in _DIGITS_RE.findall(unit_name):
        number = int(match)
        if number > 0:
            return number
    return None


def find_similar_course(
    candidate_name: str,
    existing_courses: list[tuple[str, str]],
    threshold: float = 0.78,
) -> str | None:
    """Return the closest existing course display_name if similar, else None.

    Returns None when the candidate's slug already exists verbatim.
    """
    candidate_slug = slugify_turkish(candidate_name)
    if not candidate_slug:
        return None

    for slug, _display_name in existing_courses:
        if slug == candidate_slug:
            return None

    candidate_folded = ascii_fold_turkish(candidate_name).strip()
    candidate_words = set(re.findall(r"[a-z0-9]+", candidate_folded))

    best_match: str | None = None
    best_score = 0.0

    for _slug, display_name in existing_courses:
        existing_folded = ascii_fold_turkish(display_name).strip()
        ratio = difflib.SequenceMatcher(None, candidate_folded, existing_folded).ratio()

        existing_words = set(re.findall(r"[a-z0-9]+", existing_folded))
        containment = bool(
            candidate_words
            and existing_words
            and (
                candidate_words.issubset(existing_words)
                or existing_words.issubset(candidate_words)
            )
        )

        score = max(ratio, threshold) if containment else ratio
        if score >= threshold and score > best_score:
            best_score = score
            best_match = display_name

    return best_match


def sanitize_fts_query(query: str) -> str:
    """Sanitize a user query into a safe FTS5 OR expression."""
    stripped = _FTS_PUNCT_RE.sub(" ", query)
    tokens: list[str] = []
    seen: set[str] = set()
    for raw_token in stripped.split():
        token = raw_token.strip()
        if len(token) < 2:
            continue
        lowered = turkish_lower(token)
        if lowered in _FTS_RESERVED or lowered in seen:
            continue
        seen.add(lowered)
        tokens.append(token)
    return " OR ".join(tokens)
