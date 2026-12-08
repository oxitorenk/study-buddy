"""PyMuPDF-based parser tailored for official Anadolu University AÖF unit PDFs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from statistics import median

import pymupdf

from study_buddy_mcp.ingestion.turkish_text import clean_aof_text, turkish_lower

_RESIM_CAPTION_RE = re.compile(r"^Resim\s+\d+\.\d+", re.IGNORECASE)
_PAGE_NUMBER_RE = re.compile(r"^\d{1,4}$")
_UNIT_COVER_RE = re.compile(r"(bölüm\s+\d+|anahtar\s+sözcükler)", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"öğrenme\s+çıktıları\s+ve\s+bölüm\s+özeti", re.IGNORECASE)
_ANSWER_KEY_RE = re.compile(
    r"(neler\s+öğrendik\s+yanıt\s+anahtarı|araştır\s+yanıt\s+anahtarı|yanıt\s+anahtarı)",
    re.IGNORECASE,
)
_SELF_TEST_RE = re.compile(r"neler\s+öğrendik\??", re.IGNORECASE)
_READING_BOX_RE = re.compile(r"araştırmalarla\s+ilişkilendir", re.IGNORECASE)
_ACTIVITY_RE = re.compile(
    r"(^araştır\s+\d+|^ilişkilendir$|^anlat\s*/\s*paylaş$)", re.IGNORECASE
)
_SKIP_SECTION_RE = re.compile(r"^(kaynakça|internet\s+kaynakları)\b", re.IGNORECASE)


class NonSelectablePdfError(ValueError):
    """Raised when a PDF has fewer than 200 characters of selectable text."""


@dataclass(slots=True)
class ParsedBlock:
    pdf_page: int
    book_page: int | None
    section_title: str
    subsection_title: str
    block_type: str
    text: str


@dataclass(slots=True)
class ParsedDocument:
    page_count: int
    blocks: list[ParsedBlock] = field(default_factory=list)
    page_texts: dict[int, str] = field(default_factory=dict)


@dataclass(slots=True)
class _RawBlock:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    max_font_size: float
    is_bold: bool
    is_colored: bool
    is_vertical: bool
    in_callout_box: bool = False

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def x_center(self) -> float:
        return (self.x0 + self.x1) / 2.0


def _is_colored(color: int) -> bool:
    """Return True if RGB integer color is neither black nor near-black/gray."""
    r = (color >> 16) & 0xFF
    g = (color >> 8) & 0xFF
    b = color & 0xFF
    if max(r, g, b) < 55:
        return False
    return (max(r, g, b) - min(r, g, b)) > 25


def _extract_callout_rects(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Detect bordered rectangles from page drawings that may enclose callout boxes."""
    page_rect = page.rect
    rects: list[pymupdf.Rect] = []
    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect is None:
            continue
        r = pymupdf.Rect(rect)
        if r.width < 40 or r.height < 20:
            continue
        if r.width > page_rect.width * 0.95 and r.height > page_rect.height * 0.90:
            continue
        rects.append(r)
    return rects


def _overlaps_any_rect(block: _RawBlock, rects: list[pymupdf.Rect]) -> bool:
    if not rects:
        return False
    b_rect = pymupdf.Rect(block.x0, block.y0, block.x1, block.y1)
    b_area = max(b_rect.get_area(), 1.0)
    for r in rects:
        inter = b_rect & r
        if not inter.is_empty and (inter.get_area() / b_area) >= 0.5:
            return True
    return False


def _detect_mode_from_text(text: str) -> str | None:
    lowered = turkish_lower(text).strip()
    if _SKIP_SECTION_RE.search(lowered):
        return "SKIP"
    if _ANSWER_KEY_RE.search(lowered):
        return "answer_key"
    if _SUMMARY_RE.search(lowered):
        return "summary"
    if _SELF_TEST_RE.search(lowered):
        return "self_test"
    if _READING_BOX_RE.search(lowered):
        return "reading_box"
    if _ACTIVITY_RE.search(lowered):
        return "activity"
    return None


def _order_mixed_columns(blocks: list[_RawBlock], page_width: float) -> list[_RawBlock]:
    """Order blocks in horizontal bands split by full-width blocks (left col, then right col)."""
    if not blocks:
        return []

    full_width_threshold = 0.58 * page_width
    mid_x = 0.50 * page_width

    sorted_by_y = sorted(blocks, key=lambda b: (b.y0, b.x0))
    ordered: list[_RawBlock] = []
    band: list[_RawBlock] = []

    def _flush_band() -> None:
        if not band:
            return
        left = [b for b in band if b.x_center < mid_x]
        right = [b for b in band if b.x_center >= mid_x]
        left.sort(key=lambda b: (b.y0, b.x0))
        right.sort(key=lambda b: (b.y0, b.x0))
        ordered.extend(left)
        ordered.extend(right)
        band.clear()

    for blk in sorted_by_y:
        if blk.width > full_width_threshold:
            _flush_band()
            ordered.append(blk)
        else:
            band.append(blk)
    _flush_band()
    return ordered


def _is_all_caps_turkish(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return bool(letters) and all(ch.isupper() for ch in letters)


def _is_h1(block: _RawBlock, body_size: float) -> bool:
    text = block.text.strip()
    if not text or len(text) >= 100 or text.endswith("."):
        return False
    if block.max_font_size < body_size + 1.5:
        return False
    return _is_all_caps_turkish(text) or (block.is_bold and block.is_colored)


def _is_h2(block: _RawBlock, body_size: float) -> bool:
    text = block.text.strip()
    if not text or len(text) >= 110 or text.endswith("."):
        return False
    if not block.is_bold:
        return False
    return block.max_font_size >= body_size + 0.8 or block.is_colored


def _extract_page_raw_blocks(
    page: pymupdf.Page,
) -> tuple[int | None, list[_RawBlock], list[float]]:
    """Extract book_page, body raw blocks, and body font sizes from a single page."""
    h = page.rect.height
    w = page.rect.width
    top_limit = 0.085 * h
    bottom_limit = 0.915 * h
    callout_rects = _extract_callout_rects(page)

    page_dict = page.get_text("dict")
    book_page: int | None = None
    raw_blocks: list[_RawBlock] = []
    font_sizes: list[float] = []

    for blk in page_dict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        x0, y0, x1, y1 = blk["bbox"]
        lines = blk.get("lines", [])
        if not lines:
            continue

        line_texts: list[str] = []
        max_size = 0.0
        is_bold = False
        is_colored = False
        vertical_lines = 0

        for line in lines:
            direction = line.get("dir", (1.0, 0.0))
            if abs(direction[1]) > abs(direction[0]):
                vertical_lines += 1
            span_parts: list[str] = []
            for span in line.get("spans", []):
                stext = span.get("text", "")
                if not stext:
                    continue
                span_parts.append(stext)
                size = float(span.get("size", 0.0))
                if size > max_size:
                    max_size = size
                flags = int(span.get("flags", 0))
                font_name = str(span.get("font", ""))
                if (flags & 16) or ("bold" in font_name.lower()):
                    is_bold = True
                if _is_colored(int(span.get("color", 0))):
                    is_colored = True
            if span_parts:
                line_texts.append("".join(span_parts))

        raw_text = "\n".join(line_texts).strip()
        if not raw_text:
            continue

        # Top margin: running header & unit badge
        if y1 < top_limit:
            continue

        # Bottom margin: printed book page number
        if y0 > bottom_limit:
            cleaned_margin = clean_aof_text(raw_text)
            if _PAGE_NUMBER_RE.match(cleaned_margin):
                book_page = int(cleaned_margin)
            continue

        cleaned = clean_aof_text(raw_text)
        if not cleaned:
            continue

        is_vertical = (vertical_lines == len(lines)) or (
            (x1 - x0) < 0.06 * w and (y1 - y0) > 3 * max(x1 - x0, 1.0)
        )
        raw_blk = _RawBlock(
            x0=x0,
            y0=y0,
            x1=x1,
            y1=y1,
            text=cleaned,
            max_font_size=max_size,
            is_bold=is_bold,
            is_colored=is_colored,
            is_vertical=is_vertical,
        )
        raw_blk.in_callout_box = cleaned.startswith(("✓", "✔")) or _overlaps_any_rect(
            raw_blk, callout_rects
        )
        raw_blocks.append(raw_blk)
        if not is_vertical and max_size > 0:
            font_sizes.append(max_size)

    return book_page, raw_blocks, font_sizes


def parse_aof_pdf(pdf_source: Path | str | pymupdf.Document) -> ParsedDocument:
    """Parse an official AÖF unit PDF into structured, ordered blocks."""
    owns_doc = not isinstance(pdf_source, pymupdf.Document)
    doc = pymupdf.open(str(pdf_source)) if owns_doc else pdf_source
    try:
        page_count = doc.page_count
        extracted_pages: list[tuple[int, int | None, list[_RawBlock], float]] = []
        all_font_sizes: list[float] = []

        for idx in range(page_count):
            page = doc.load_page(idx)
            book_page, raw_blocks, sizes = _extract_page_raw_blocks(page)
            extracted_pages.append((idx + 1, book_page, raw_blocks, page.rect.width))
            all_font_sizes.extend(sizes)

        body_size = float(median(all_font_sizes)) if all_font_sizes else 10.0

        blocks: list[ParsedBlock] = []
        page_texts: dict[int, str] = {}
        current_h1 = ""
        current_h2 = ""
        skip_rest = False
        total_chars = 0

        for pdf_page, book_page, raw_blocks, page_width in extracted_pages:
            if skip_rest:
                continue

            page_mode: str | None = None
            body_candidates: list[_RawBlock] = []
            for blk in raw_blocks:
                if blk.is_vertical:
                    detected = _detect_mode_from_text(blk.text)
                    if detected == "SKIP":
                        skip_rest = True
                        break
                    if detected:
                        page_mode = detected
                    continue
                body_candidates.append(blk)

            if skip_rest:
                break

            ordered = _order_mixed_columns(body_candidates, page_width)
            page_text_parts: list[str] = []
            active_mode = page_mode or "body"

            if pdf_page == 1 and any(
                _UNIT_COVER_RE.search(b.text) for b in ordered
            ):
                active_mode = "unit_intro"

            for blk in ordered:
                text = blk.text
                if _RESIM_CAPTION_RE.match(text):
                    continue

                detected = _detect_mode_from_text(text)
                if detected == "SKIP":
                    skip_rest = True
                    break
                if detected is not None:
                    active_mode = detected
                    if len(text) < 80:
                        continue

                if blk.in_callout_box:
                    block_type = "callout_box"
                else:
                    if _is_h1(blk, body_size):
                        current_h1 = text
                        current_h2 = ""
                        page_text_parts.append(text)
                        total_chars += len(text)
                        continue
                    if _is_h2(blk, body_size):
                        current_h2 = text
                        page_text_parts.append(text)
                        total_chars += len(text)
                        continue
                    block_type = active_mode

                blocks.append(
                    ParsedBlock(
                        pdf_page=pdf_page,
                        book_page=book_page,
                        section_title=current_h1,
                        subsection_title=current_h2,
                        block_type=block_type,
                        text=text,
                    )
                )
                page_text_parts.append(text)
                total_chars += len(text)

            if page_text_parts:
                page_texts[pdf_page] = "\n\n".join(page_text_parts)

        if total_chars < 200:
            raise NonSelectablePdfError(
                f"PDF contains only {total_chars} selectable characters (minimum 200 required)."
            )

        return ParsedDocument(
            page_count=page_count,
            blocks=blocks,
            page_texts=page_texts,
        )
    finally:
        if owns_doc:
            doc.close()
