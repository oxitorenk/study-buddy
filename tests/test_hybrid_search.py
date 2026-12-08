"""Tests for hybrid Dense + FTS5 RRF search and confidence gate."""

from __future__ import annotations

import math
from pathlib import Path

from study_buddy_mcp.config import Settings
from study_buddy_mcp.ingestion.turkish_text import ascii_fold_turkish, turkish_lower
from study_buddy_mcp.retrieval.hybrid_search import search_course
from study_buddy_mcp.retrieval.store import ChunkInsert, StudyBuddyStore, UnitInsert


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else vec


class _DeterministicEmbedder:
    """Simple keyword-bucket embedder for predictable cosine similarity tests."""

    dimension = 4

    def _encode(self, text: str) -> list[float]:
        folded = ascii_fold_turkish(text)
        if "kic" in folded:
            return _l2([0.85, 0.52, 0.0, 0.0])
        if "fenomen" in folded:
            return _l2([0.95, 0.1, 0.0, 0.0])
        if "frankfurt" in folded:
            return _l2([0.0, 0.95, 0.1, 0.0])
        if "kuantum" in folded:
            return _l2([0.0, 0.0, 0.0, 1.0])
        return _l2([0.0, 0.0, 1.0, 0.0])

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text)


def _chunk(
    idx: int,
    text: str,
    pdf_page: int,
    book_page: int,
    block_type: str = "body",
    section: str = "ESTETİK",
    subsection: str = "Kavramlar",
) -> ChunkInsert:
    return ChunkInsert(
        chunk_index=idx,
        pdf_page=pdf_page,
        book_page=book_page,
        section_title=section,
        subsection_title=subsection,
        block_type=block_type,
        content=text,
        content_tr=turkish_lower(text),
        content_ascii=ascii_fold_turkish(text),
    )


def _setup_store(tmp_path: Path) -> tuple[StudyBuddyStore, _DeterministicEmbedder, Settings]:
    settings = Settings(data_dir=tmp_path, embedding_dim=4)
    store = StudyBuddyStore(settings.db_path, embedding_dim=4)
    store.init_schema()
    embedder = _DeterministicEmbedder()

    course = store.upsert_course("Görsel Estetik")
    u1_pdf = tmp_path / "library" / "gorsel-estetik" / "bolum-1.pdf"
    u2_pdf = tmp_path / "library" / "gorsel-estetik" / "bolum-2.pdf"

    u1_chunks = [
        _chunk(
            0,
            "✓ Kiç: Sanat değeri taşımayan, ucuz ve yapay beğeniye hitap eden ürünlerdir.",
            pdf_page=4,
            book_page=5,
            block_type="callout_box",
        ),
        _chunk(
            1,
            "Kiç kavramı hangi soruda test edilmiştir?",
            pdf_page=24,
            book_page=25,
            block_type="self_test",
        ),
        _chunk(
            2,
            "Yanıt anahtarı: Kiç sorusunun cevabı B seçeneğidir.",
            pdf_page=26,
            book_page=27,
            block_type="answer_key",
        ),
    ]
    store.replace_unit_atomic(
        course.id,
        UnitInsert(
            slug="bolum-1",
            display_name="Bölüm 1",
            pdf_path=str(u1_pdf),
            pdf_sha256="u1",
            page_count=28,
            unit_number=1,
        ),
        u1_chunks,
        embedder.embed_passages([c.content for c in u1_chunks]),
    )

    u2_chunks = [
        _chunk(
            0,
            "Frankfurt Okulu kültür endüstrisi ve eleştirel kuramı geliştirmiştir.",
            pdf_page=7,
            book_page=8,
            block_type="body",
        ),
        _chunk(
            1,
            "Fenomen kavramı bilince doğrudan görünen olgudur.",
            pdf_page=9,
            book_page=10,
            block_type="body",
        ),
    ]
    store.replace_unit_atomic(
        course.id,
        UnitInsert(
            slug="bolum-2",
            display_name="Bölüm 2",
            pdf_path=str(u2_pdf),
            pdf_sha256="u2",
            page_count=22,
            unit_number=2,
        ),
        u2_chunks,
        embedder.embed_passages([c.content for c in u2_chunks]),
    )
    return store, embedder, settings


def test_diacritic_free_query_hits_callout_box_and_excludes_answer_key(tmp_path: Path) -> None:
    store, embedder, settings = _setup_store(tmp_path)
    resp = search_course(store, embedder, settings, "Görsel Estetik", "kic nedir")

    assert resp.status == "FOUND"
    assert resp.indexed_units == ["Bölüm 1", "Bölüm 2"]
    assert resp.hits
    # callout_box should rank above self_test, and answer_key must be excluded
    assert resp.hits[0].block_type == "callout_box"
    assert "Kiç" in resp.hits[0].content
    assert resp.hits[0].pdf_uri.startswith("file://")
    assert all(h.block_type not in {"answer_key", "activity"} for h in resp.hits)


def test_searches_across_all_indexed_units(tmp_path: Path) -> None:
    store, embedder, settings = _setup_store(tmp_path)
    resp = search_course(
        store,
        embedder,
        settings,
        "Görsel Estetik",
        "Frankfurt Okulu kültür endüstrisi",
    )
    assert resp.status == "FOUND"
    assert resp.hits[0].unit_slug == "bolum-2"
    assert resp.hits[0].unit_name == "Bölüm 2"


def test_out_of_domain_query_triggers_low_confidence(tmp_path: Path) -> None:
    store, embedder, settings = _setup_store(tmp_path)
    resp = search_course(
        store,
        embedder,
        settings,
        "Görsel Estetik",
        "kuantum mekaniği dalga fonksiyonu",
    )
    assert resp.status == "LOW_CONFIDENCE"
    assert len(resp.hits) <= 3


def test_missing_course_returns_no_indexed_course_with_available_courses(tmp_path: Path) -> None:
    store, embedder, settings = _setup_store(tmp_path)
    resp = search_course(store, embedder, settings, "Temel Hukuk", "hukuk normu")

    assert resp.status == "NO_INDEXED_COURSE"
    assert resp.indexed_units == []
    assert resp.hits == []
    assert resp.available_courses == ["Görsel Estetik"]
