"""Tests for AÖF PDF parser and heading-aware contextual chunker."""

from __future__ import annotations

import pymupdf
import pytest

from study_buddy_mcp.ingestion.chunker import chunk_parsed_blocks, format_embed_text
from study_buddy_mcp.ingestion.pdf_parser import NonSelectablePdfError, parse_aof_pdf


def _build_synthetic_aof_pdf() -> pymupdf.Document:
    """Create an in-memory 2-page AÖF-style PDF with 2-column layout, headings, and callout box."""
    doc = pymupdf.open()
    w, h = 595.0, 842.0  # A4

    # --- Page 1 (pdf_page=1, printed book_page=2) ---
    p1 = doc.new_page(width=w, height=h)

    # Top running header (y < 0.085 * H = 71.5)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 20, 555, 55),
        '<p style="font-size:9pt;">Görsel Estetik — Bölüm 1</p>',
    )

    # H1 heading (full width, ALL-CAPS, larger font)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 95, 555, 130),
        '<p style="font-size:15pt; font-weight:bold; color:#800020;">ESTETİĞİN KISA TARİHÇESİ</p>',
    )

    # H2 heading (bold, slightly larger)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 135, 280, 165),
        '<p style="font-size:12pt; font-weight:bold;">Estetik Süje</p>',
    )

    # Left column paragraphs (x_center < 297.5)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 175, 275, 360),
        (
            '<p style="font-size:10pt;">'
            "SOL_1: Günlük dilde kul\u00adlandığımız estetik kavramı tarihsel süreçte "
            "biçimlenmiştir. Estetik süje sanat eserini algılayan ve değerlendiren öznedir."
            "</p>"
        ),
    )
    p1.insert_htmlbox(
        pymupdf.Rect(40, 380, 275, 520),
        (
            '<p style="font-size:10pt;">'
            "SOL_2: Sanat felsefesi kapsamında beğeni yargıları incelenir ve duyusal algı "
            "temel bir rol oynar."
            "</p>"
        ),
    )

    # Right column paragraph (x_center >= 297.5)
    p1.insert_htmlbox(
        pymupdf.Rect(315, 175, 555, 360),
        (
            '<p style="font-size:10pt;">'
            "SAG_1: Sağ sütundaki bu metin sol sütun bittikten sonra okunmalıdır. "
            "Baumgarten estetiği bağımsız bir bilim dalı olarak tanımlamıştır."
            "</p>"
        ),
    )

    # Bordered ✓ callout box in right column
    box_rect = pymupdf.Rect(315, 390, 555, 520)
    p1.draw_rect(box_rect, color=(0.1, 0.4, 0.8), width=1.2)
    p1.insert_htmlbox(
        pymupdf.Rect(322, 398, 548, 512),
        (
            '<p style="font-size:10pt;">'
            "✓ Fenomen: Bilince doğrudan görünen, algılanan olgu veya görünüş anlamına gelir."
            "</p>"
        ),
    )

    # Image caption (should be skipped)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 550, 275, 585),
        '<p style="font-size:9pt;">Resim 1.2 Antik Yunan heykeli örneği</p>',
    )

    # Bottom margin printed book page number (y0 > 0.915 * H = 770.4)
    p1.insert_htmlbox(
        pymupdf.Rect(520, 785, 560, 815),
        '<p style="font-size:10pt;">2</p>',
    )

    # --- Page 2 (pdf_page=2, printed book_page=3) ---
    p2 = doc.new_page(width=w, height=h)

    # Body paragraph continuing under carried H1 / H2 state
    p2.insert_htmlbox(
        pymupdf.Rect(40, 100, 555, 220),
        (
            '<p style="font-size:10pt;">'
            "İkinci sayfada devam eden bu paragraf önceki sayfanın başlık hiyerarşisini "
            "korumalıdır. Estetik deneyim nesne ve özne ilişkisine dayanır."
            "</p>"
        ),
    )

    # Kaynakça section (should be skipped completely)
    p2.insert_htmlbox(
        pymupdf.Rect(40, 260, 555, 295),
        '<p style="font-size:14pt; font-weight:bold;">Kaynakça</p>',
    )
    p2.insert_htmlbox(
        pymupdf.Rect(40, 300, 555, 400),
        '<p style="font-size:10pt;">Tunalı, İ. (2012). Estetik. Remzi Kitabevi.</p>',
    )

    p2.insert_htmlbox(
        pymupdf.Rect(40, 785, 80, 815),
        '<p style="font-size:10pt;">3</p>',
    )

    return doc


def test_parse_aof_pdf_rules() -> None:
    doc = _build_synthetic_aof_pdf()
    try:
        parsed = parse_aof_pdf(doc)
    finally:
        doc.close()

    assert parsed.page_count == 2

    # Book page 2 extracted on pdf_page 1
    p1_blocks = [b for b in parsed.blocks if b.pdf_page == 1]
    assert p1_blocks
    assert all(b.book_page == 2 for b in p1_blocks)

    # Soft-hyphen artifact cleaned
    combined_p1 = " ".join(b.text for b in p1_blocks)
    assert "kullandığımız" in combined_p1
    assert "\u00ad" not in combined_p1

    # Running header and Resim caption stripped
    assert "Resim 1.2" not in combined_p1

    # Unscrambled 2-column reading order: SOL_1 -> SOL_2 -> SAG_1
    idx_sol1 = combined_p1.index("SOL_1")
    idx_sol2 = combined_p1.index("SOL_2")
    idx_sag1 = combined_p1.index("SAG_1")
    assert idx_sol1 < idx_sol2 < idx_sag1

    # Callout box preserved intact as block_type="callout_box"
    callouts = [b for b in parsed.blocks if b.block_type == "callout_box"]
    assert len(callouts) == 1
    assert "Fenomen" in callouts[0].text

    # H1 / H2 carried across page boundary to page 2
    p2_blocks = [b for b in parsed.blocks if b.pdf_page == 2]
    assert len(p2_blocks) == 1
    assert p2_blocks[0].book_page == 3
    assert p2_blocks[0].section_title == "ESTETİĞİN KISA TARİHÇESİ"
    assert p2_blocks[0].subsection_title == "Estetik Süje"

    # Kaynakça skipped completely
    all_text = " ".join(b.text for b in parsed.blocks)
    assert "Remzi Kitabevi" not in all_text
    assert "Kaynakça" not in all_text


def test_non_selectable_pdf_raises_error() -> None:
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    try:
        with pytest.raises(NonSelectablePdfError):
            parse_aof_pdf(doc)
    finally:
        doc.close()


def test_contextual_chunker_preserves_callout_and_formats_embed_text() -> None:
    doc = _build_synthetic_aof_pdf()
    try:
        parsed = parse_aof_pdf(doc)
    finally:
        doc.close()

    chunks = chunk_parsed_blocks(
        parsed.blocks,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
    )
    assert len(chunks) >= 2

    callout_chunks = [c for c in chunks if c.block_type == "callout_box"]
    assert len(callout_chunks) == 1
    assert "Fenomen" in callout_chunks[0].content
    assert callout_chunks[0].embed_text == format_embed_text(
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİĞİN KISA TARİHÇESİ",
        subsection_title="Estetik Süje",
        content=callout_chunks[0].content,
    )
    assert callout_chunks[0].embed_text.startswith(
        "passage: Ders: Görsel Estetik | Ünite: Bölüm 1 | Bölüm: ESTETİĞİN KISA TARİHÇESİ > Estetik Süje\n"
    )
