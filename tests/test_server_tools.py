"""Integration tests for FastMCP server tools and canonical PDF library."""

from __future__ import annotations

import math
from pathlib import Path
import subprocess
import sys

import pymupdf

from study_buddy_mcp import server
from study_buddy_mcp.config import Settings
from study_buddy_mcp.ingestion.library import copy_pdf_to_library
from study_buddy_mcp.ingestion.turkish_text import ascii_fold_turkish
from study_buddy_mcp.retrieval.store import StudyBuddyStore


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else vec


class _FakeEmbedder:
    dimension = 4

    def _encode(self, text: str) -> list[float]:
        folded = ascii_fold_turkish(text)
        if "fenomen" in folded:
            return _l2([1.0, 0.0, 0.0, 0.0])
        if "frankfurt" in folded:
            return _l2([0.0, 1.0, 0.0, 0.0])
        return _l2([0.0, 0.0, 1.0, 0.0])

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


def _create_sample_pdf(path: Path, heading: str, body: str, book_page: int = 2) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_htmlbox(
        pymupdf.Rect(40, 95, 555, 130),
        f'<p style="font-size:15pt; font-weight:bold; color:#800020;">{heading}</p>',
    )
    page.insert_htmlbox(
        pymupdf.Rect(40, 150, 555, 450),
        f'<p style="font-size:10pt;">{body}</p>',
    )
    page.insert_htmlbox(
        pymupdf.Rect(520, 785, 560, 815),
        f'<p style="font-size:10pt;">{book_page}</p>',
    )
    doc.save(str(path))
    doc.close()
    return path


def _configure_test_runtime(tmp_path: Path) -> Settings:
    settings = Settings(data_dir=tmp_path, embedding_dim=4)
    settings.ensure_dirs()
    store = StudyBuddyStore(settings.db_path, embedding_dim=4)
    store.init_schema()
    server.configure_runtime(settings=settings, store=store, embedder=_FakeEmbedder())
    return settings


def test_copy_pdf_to_library_atomic_and_samefile_guard(tmp_path: Path) -> None:
    src = tmp_path / "source.pdf"
    src.write_bytes(b"%PDF-1.4 dummy content")

    target, sha1 = copy_pdf_to_library(src, tmp_path / "library", "gorsel-estetik", "bolum-1")
    assert target.is_file()
    assert target.read_bytes() == b"%PDF-1.4 dummy content"

    # Re-copying from the canonical target itself must not truncate
    target2, sha2 = copy_pdf_to_library(target, tmp_path / "library", "gorsel-estetik", "bolum-1")
    assert target2 == target
    assert sha1 == sha2
    assert target2.read_bytes() == b"%PDF-1.4 dummy content"


def test_index_validation_and_non_selectable_pdf(tmp_path: Path) -> None:
    _configure_test_runtime(tmp_path)

    assert server.index_unit_pdf("", "Bölüm 1", "a.pdf")["status"] == "VALIDATION_ERROR"
    assert server.index_unit_pdf("Ders", "Bölüm 1", str(tmp_path / "missing.pdf"))["status"] == "VALIDATION_ERROR"

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("not a pdf", encoding="utf-8")
    assert server.index_unit_pdf("Ders", "Bölüm 1", str(txt_file))["status"] == "VALIDATION_ERROR"

    empty_pdf = tmp_path / "empty.pdf"
    doc = pymupdf.open()
    doc.new_page(width=595, height=842)
    doc.save(str(empty_pdf))
    doc.close()
    assert server.index_unit_pdf("Ders", "Bölüm 1", str(empty_pdf))["status"] == "NON_SELECTABLE_PDF"


def test_end_to_end_server_tools_workflow(tmp_path: Path) -> None:
    _configure_test_runtime(tmp_path)

    pdf1 = _create_sample_pdf(
        tmp_path / "u1.pdf",
        "ESTETİĞİN KISA TARİHÇESİ",
        (
            "Fenomen kavramı bilince doğrudan görünen olgudur ve estetik deneyimin temelini "
            "oluşturur. Estetik süje sanat eserini algılayan ve beğeni yargısında bulunan "
            "öznedir. Baumgarten estetiği duyusal bilginin bilimi olarak tanımlar."
        ),
        book_page=2,
    )
    pdf2 = _create_sample_pdf(
        tmp_path / "u2.pdf",
        "ELEŞTİREL KURAM",
        (
            "Frankfurt Okulu düşünürleri kültür endüstrisi kavramını geliştirmiştir. "
            "Kitle kültürü ve sanat eserinin mekanik yeniden üretimi modern toplumda estetik "
            "algıyı dönüştürür ve eleştirel bakışı gerektirir."
        ),
        book_page=14,
    )

    # 1. Index Unit 1
    res1 = server.index_unit_pdf("Görsel Estetik", "Bölüm 1", str(pdf1))
    assert res1["status"] == "OK"
    assert res1["overwritten"] is False
    assert res1["page_count"] == 1
    assert res1["chunk_count"] >= 1
    assert res1["pdf_uri"].startswith("file://")

    # 2. Fuzzy similar course guard
    sim = server.index_unit_pdf("Görsel Estetiği", "Bölüm 1", str(pdf1))
    assert sim["status"] == "CONFIRM_SIMILAR_COURSE"
    assert sim["similar_course"] == "Görsel Estetik"

    # 3. Atomic overwrite of Unit 1
    res1_again = server.index_unit_pdf("Görsel Estetik", "Bölüm 1", str(pdf1))
    assert res1_again["status"] == "OK"
    assert res1_again["overwritten"] is True

    # 4. Index Unit 2 under same course
    res2 = server.index_unit_pdf("Görsel Estetik", "Bölüm 2", str(pdf2))
    assert res2["status"] == "OK"
    assert res2["indexed_units"] == ["Bölüm 1", "Bölüm 2"]

    # 5. List courses
    listed = server.list_courses()
    assert len(listed["courses"]) == 1
    assert len(listed["courses"][0]["units"]) == 2

    # 6. Multi-unit search
    found = server.search_course("Görsel Estetik", "Frankfurt Okulu kültür endüstrisi")
    assert found["status"] == "FOUND"
    assert found["hits"][0]["unit_name"] == "Bölüm 2"

    # 7. Page context
    ctx = server.get_page_context("Görsel Estetik", "Bölüm 1", pdf_page=1)
    assert ctx["status"] == "OK"
    assert ctx["book_page"] == 2
    assert "Fenomen" in ctx["full_text"]

    # 8. Mistake logging & progress report
    m1 = server.log_mistake(
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİĞİN KISA TARİHÇESİ",
        subsection_title="Fenomen",
        question_summary="Fenomen nedir?",
        user_answer="A",
        correct_answer="B",
        reason_short="Tanım karıştırıldı.",
        pdf_page=1,
        book_page=2,
    )
    assert m1["is_recurring_weakness"] is False

    report = server.get_progress_report(course_name="Görsel Estetik")
    assert report["courses_summary"][0]["mistake_count"] == 1
    assert len(report["recent_mistakes"]) == 1

    # 9. Delete unit removes DB row and managed PDF
    managed_pdf = tmp_path / "library" / "gorsel-estetik" / "bolum-2.pdf"
    assert managed_pdf.is_file()
    deleted = server.delete_unit("Görsel Estetik", "Bölüm 2")
    assert deleted["status"] == "OK"
    assert deleted["pdf_removed"] is True
    assert not managed_pdf.exists()


def test_server_import_does_not_load_model_or_pollute_stdout() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import study_buddy_mcp.server as s; "
                "assert s._embedder is None; "
                "assert 'fastembed' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""
