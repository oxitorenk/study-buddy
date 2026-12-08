"""Tests for plugin manifest, logo asset, and the 3 Antigravity skills."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pymupdf

from study_buddy_mcp import server
from study_buddy_mcp.config import Settings
from study_buddy_mcp.ingestion.turkish_text import ascii_fold_turkish
from study_buddy_mcp.retrieval.store import StudyBuddyStore

_REPO_ROOT = Path(__file__).resolve().parents[1]


def test_plugin_manifest_and_logo_exist_and_are_valid() -> None:
    manifest = json.loads((_REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "study-buddy"
    assert manifest["logo"] == "assets/logo.svg"

    logo_path = _REPO_ROOT / manifest["logo"]
    assert logo_path.is_file()
    svg = logo_path.read_text(encoding="utf-8")
    assert "<svg" in svg and "</svg>" in svg

    mcp_cfg = json.loads((_REPO_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
    assert "study-buddy" in mcp_cfg["mcpServers"]
    assert not (_REPO_ROOT / "rules").exists()


def test_three_skills_exist_with_required_guardrails() -> None:
    expected = {
        "study-buddy-index": ["CONFIRM_SIMILAR_COURSE", "index_unit_pdf"],
        "study-buddy-help": [
            "search_course",
            "LOW_CONFIDENCE",
            "open_pdf_page",
            "log_mistake",
            "Yüklenen AÖF kaynaklarında bu sorunun doğrudan cevabı bulunamadı",
        ],
        "study-buddy": [
            "get_progress_report",
            "list_courses",
            "search_course",
            "open_pdf_page",
            "Yüklenen AÖF kaynaklarında bu sorunun doğrudan cevabı bulunamadı",
        ],
    }

    for skill_name, markers in expected.items():
        skill_file = _REPO_ROOT / "skills" / skill_name / "SKILL.md"
        assert skill_file.is_file(), f"Missing {skill_file}"
        content = skill_file.read_text(encoding="utf-8")
        assert f"name: {skill_name}" in content
        for marker in markers:
            assert marker in content, f"Missing marker {marker!r} in {skill_file}"


class _E2EEmbedder:
    dimension = 4

    def _encode(self, text: str) -> list[float]:
        folded = ascii_fold_turkish(text)
        if "fenomen" in folded or "alginin nesnesi" in folded:
            vec = [1.0, 0.0, 0.0, 0.0]
        elif "kuantum" in folded or "dolaniklik" in folded:
            vec = [0.0, 0.0, 0.0, 1.0]
        else:
            vec = [0.0, 1.0, 0.0, 0.0]
        norm = math.sqrt(sum(x * x for x in vec))
        return [x / norm for x in vec]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


def test_e2e_aof_study_workflow(tmp_path: Path) -> None:
    """End-to-end verification: 2x index overwrite, Fenomen callout + highlight, fallback, progress."""
    settings = Settings(data_dir=tmp_path, embedding_dim=4)
    settings.ensure_dirs()
    store = StudyBuddyStore(settings.db_path, embedding_dim=4)
    store.init_schema()
    server.configure_runtime(settings=settings, store=store, embedder=_E2EEmbedder())

    pdf_path = tmp_path / "gorsel-estetik-bolum-1.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_htmlbox(
        pymupdf.Rect(40, 95, 555, 130),
        '<p style="font-size:15pt; font-weight:bold; color:#800020;">ESTETİĞİN KISA TARİHÇESİ</p>',
    )
    p1.insert_htmlbox(
        pymupdf.Rect(40, 145, 555, 320),
        (
            '<p style="font-size:10pt;">'
            "Estetik felsefe duyusal algı ve sanat eserinin değerlendirilmesi üzerine "
            "temellenir. Sanat kuramları tarihsel dönemlere göre farklı kavramsal çerçeveler "
            "geliştirmiş ve özne-nesne ilişkisini incelemiştir."
            "</p>"
        ),
    )
    box = pymupdf.Rect(40, 340, 555, 450)
    p1.draw_rect(box, color=(0.1, 0.4, 0.8), width=1.2)
    p1.insert_htmlbox(
        pymupdf.Rect(48, 348, 547, 442),
        (
            '<p style="font-size:10pt;">'
            "✓ Fenomen: Algının nesnesi, algılanan ya da bilince görünen şey anlamına gelir."
            "</p>"
        ),
    )
    p1.insert_htmlbox(pymupdf.Rect(520, 785, 560, 815), '<p style="font-size:10pt;">10</p>')
    doc.save(str(pdf_path))
    doc.close()

    # 1. Index Unit 1 twice -> 2nd run overwrites with identical chunk count
    r1 = server.index_unit_pdf("Görsel Estetik", "Bölüm 1", str(pdf_path))
    r2 = server.index_unit_pdf("Görsel Estetik", "Bölüm 1", str(pdf_path))
    assert r1["status"] == "OK" and r1["overwritten"] is False
    assert r2["status"] == "OK" and r2["overwritten"] is True
    assert r1["chunk_count"] == r2["chunk_count"]

    # 2. In-book query retrieves Fenomen callout_box and renders highlighted side-pane page
    found = server.search_course(
        "Görsel Estetik",
        "Algının nesnesi, algılanan ya da bilince görünen şey nedir?",
    )
    assert found["status"] == "FOUND"
    top = found["hits"][0]
    assert top["block_type"] == "callout_box"
    assert "Fenomen" in top["content"]
    assert top["book_page"] == 10

    opened = server.open_pdf_page(
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        pdf_page=top["pdf_page"],
        highlight_text="Algının nesnesi, algılanan ya da bilince görünen şey",
    )
    assert opened["status"] == "OK"
    assert "image_data_url" not in opened

    rendered = server.render_pdf_page_app(
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        pdf_page=top["pdf_page"],
        highlight_text="Algının nesnesi, algılanan ya da bilince görünen şey",
    )
    assert rendered["status"] == "OK"
    assert rendered["highlighted"] is True
    assert rendered["image_data_url"].startswith("data:image/png;base64,")

    # 3. Out-of-book query triggers strict LOW_CONFIDENCE fallback
    ood = server.search_course("Görsel Estetik", "Kuantum dolanıklık nedir?")
    assert ood["status"] == "LOW_CONFIDENCE"

    # 4. Mistake logging + progress summary
    m1 = server.log_mistake(
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title=top["section_title"],
        subsection_title="Fenomen",
        question_summary="Fenomen kavramı sorusu",
        user_answer="B",
        correct_answer="A",
        reason_short="Fenomen tanımı karıştırıldı.",
        pdf_page=top["pdf_page"],
        book_page=top["book_page"],
    )
    assert m1["is_recurring_weakness"] is False
    report = server.get_progress_report(course_name="Görsel Estetik")
    assert report["courses_summary"][0]["mistake_count"] == 1
    assert report["weak_topics"][0]["subsection_title"] == "Fenomen"
