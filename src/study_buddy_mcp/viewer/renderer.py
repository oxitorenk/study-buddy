"""In-memory PyMuPDF PNG renderer with automatic yellow quote highlighting."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pymupdf

from study_buddy_mcp.ingestion.turkish_text import clean_aof_text

_MAX_PNG_BYTES = 450 * 1024
_MIN_ZOOM = 0.75
_MAX_ZOOM = 3.0


def _find_highlight_rects(page: pymupdf.Page, highlight_text: str) -> list[pymupdf.Rect]:
    cleaned = clean_aof_text(highlight_text)
    if not cleaned:
        return []

    # 1. Try the full quote first
    rects = list(page.search_for(cleaned))
    if rects:
        return rects

    # 2. Fall back to distinctive 4-8 word sub-phrases
    words = cleaned.split()
    if len(words) >= 4:
        for window in (8, 6, 4):
            if len(words) < window:
                continue
            step = max(1, window // 2)
            matched: list[pymupdf.Rect] = []
            for start in range(0, len(words) - window + 1, step):
                phrase = " ".join(words[start : start + window])
                found = page.search_for(phrase)
                if found:
                    matched.extend(found)
            if matched:
                return matched

    # 3. Last resort: longest distinctive single word (>= 6 chars)
    long_words = sorted((w for w in words if len(w) >= 6), key=len, reverse=True)
    for word in long_words[:3]:
        found = page.search_for(word)
        if found:
            return list(found)

    return []


def render_pdf_page(
    pdf_path: Path | str,
    pdf_page: int,
    highlight_text: str = "",
    zoom: float = 2.0,
) -> dict[str, Any]:
    """Render a PDF page to a base64 PNG data URL with optional yellow highlight."""
    path = Path(pdf_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"PDF file not found: {path}")

    effective_zoom = max(_MIN_ZOOM, min(_MAX_ZOOM, float(zoom)))

    doc = pymupdf.open(str(path))
    try:
        total_pages = doc.page_count
        if total_pages == 0:
            raise ValueError(f"PDF has no pages: {path}")

        clamped_page = max(1, min(total_pages, int(pdf_page)))
        page = doc.load_page(clamped_page - 1)

        highlight_rects = _find_highlight_rects(page, highlight_text)
        for rect in highlight_rects:
            page.draw_rect(
                rect,
                color=None,
                fill=(1.0, 0.92, 0.23),
                fill_opacity=0.38,
                overlay=True,
            )

        png_bytes = b""
        width = 0
        height = 0
        while True:
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(effective_zoom, effective_zoom),
                alpha=False,
            )
            png_bytes = pix.tobytes("png")
            width = pix.width
            height = pix.height
            if len(png_bytes) <= _MAX_PNG_BYTES or effective_zoom <= _MIN_ZOOM:
                break
            effective_zoom = max(_MIN_ZOOM, round(effective_zoom * 0.8, 2))

        encoded = base64.b64encode(png_bytes).decode("ascii")
        return {
            "pdf_page": clamped_page,
            "total_pages": total_pages,
            "highlighted": bool(highlight_rects),
            "highlight_count": len(highlight_rects),
            "zoom": effective_zoom,
            "width": width,
            "height": height,
            "image_data_url": f"data:image/png;base64,{encoded}",
        }
    finally:
        doc.close()
