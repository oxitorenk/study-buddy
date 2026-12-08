"""Tests for offline PDF viewer renderer, MCP App bundle, and server tools."""

from __future__ import annotations

import base64
from pathlib import Path
import re

import pymupdf

from study_buddy_mcp import server
from study_buddy_mcp.config import Settings
from study_buddy_mcp.retrieval.store import StudyBuddyStore
from study_buddy_mcp.viewer.renderer import render_pdf_page

_APP_HTML = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "study_buddy_mcp"
    / "viewer"
    / "app.html"
)


def _create_two_page_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 100, 555, 300),
        (
            '<p style="font-size:11pt;">'
            "Fenomen kavramı bilince doğrudan görünen olgudur ve estetik deneyimin "
            "temelini oluşturur. Baumgarten estetiği duyusal bilginin bilimi olarak tanımlar."
            "</p>"
        ),
    )
    p2 = doc.new_page(width=595, height=842)
    p2.insert_htmlbox(
        pymupdf.Rect(40, 100, 555, 300),
        (
            '<p style="font-size:11pt;">'
            "Kiç kavramı yapay beğeniye hitap eden ürünleri ifade eder."
            "</p>"
        ),
    )
    doc.save(str(path))
    doc.close()
    return path


def test_render_pdf_page_highlights_and_clamps(tmp_path: Path) -> None:
    pdf_path = _create_two_page_pdf(tmp_path / "sample.pdf")

    # Highlight exact phrase on page 1
    res = render_pdf_page(
        pdf_path,
        pdf_page=1,
        highlight_text="Fenomen kavramı bilince doğrudan görünen olgudur",
        zoom=1.5,
    )
    assert res["pdf_page"] == 1
    assert res["total_pages"] == 2
    assert res["highlighted"] is True
    assert res["highlight_count"] >= 1
    assert res["image_data_url"].startswith("data:image/png;base64,")
    png_bytes = base64.b64decode(res["image_data_url"].split(",", 1)[1])
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

    # Out-of-range page numbers clamp safely
    low = render_pdf_page(pdf_path, pdf_page=-5)
    assert low["pdf_page"] == 1
    high = render_pdf_page(pdf_path, pdf_page=99)
    assert high["pdf_page"] == 2


def test_app_html_is_offline_csp_compliant_and_under_500kb() -> None:
    assert _APP_HTML.is_file()
    raw_bytes = _APP_HTML.read_bytes()
    assert 0 < len(raw_bytes) < 500 * 1024

    html = raw_bytes.decode("utf-8")
    # Zero external script/stylesheet/image/font URLs
    assert not re.search(r'(?:src|href)\s*=\s*["\']https?://', html, re.IGNORECASE)
    assert "@import" not in html


def test_open_pdf_page_returns_metadata_only_and_empty_state(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, embedding_dim=4)
    settings.ensure_dirs()
    store = StudyBuddyStore(settings.db_path, embedding_dim=4)
    store.init_schema()
    server.configure_runtime(settings=settings, store=store, embedder=None)

    # Empty launch from '+' menu returns clean empty state
    empty = server.open_pdf_page()
    assert empty["status"] == "EMPTY"
    assert "image_data_url" not in empty

    # Resource serves compiled HTML
    served_html = server.pdf_viewer_app_html()
    assert "AÖF PDF Görüntüleyici" in served_html
