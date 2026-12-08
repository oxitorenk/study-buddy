"""Tests for single-file SQLite store (sqlite-vec + FTS5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from study_buddy_mcp.ingestion.turkish_text import ascii_fold_turkish, turkish_lower
from study_buddy_mcp.retrieval.store import ChunkInsert, StudyBuddyStore, UnitInsert


def _make_chunk(
    idx: int,
    text: str,
    pdf_page: int = 1,
    book_page: int | None = 2,
    section_title: str = "ESTETİĞİN KISA TARİHÇESİ",
    subsection_title: str = "Estetik Süje",
    block_type: str = "body",
) -> ChunkInsert:
    return ChunkInsert(
        chunk_index=idx,
        pdf_page=pdf_page,
        book_page=book_page,
        section_title=section_title,
        subsection_title=subsection_title,
        block_type=block_type,
        content=text,
        content_tr=turkish_lower(text),
        content_ascii=ascii_fold_turkish(text),
    )


def _table_counts(store: StudyBuddyStore) -> tuple[int, int, int]:
    with store.connect() as conn:
        chunks_cnt = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        fts_cnt = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
        vec_cnt = conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0]
    return int(chunks_cnt), int(fts_cnt), int(vec_cnt)


def test_schema_init_and_course_crud(tmp_path: Path) -> None:
    store = StudyBuddyStore(tmp_path / "study_buddy.db", embedding_dim=4)
    store.init_schema()
    store.init_schema()  # idempotent

    c1 = store.upsert_course("Görsel Estetik")
    c2 = store.upsert_course("görsel estetik")
    assert c1.id == c2.id
    assert c1.slug == "gorsel-estetik"

    found = store.get_course_by_name_or_slug("gorsel-estetik")
    assert found is not None
    assert found.display_name == "Görsel Estetik"
    assert store.get_course_by_name_or_slug("Yok Ders") is None


def test_replace_unit_atomic_prevents_duplicates_and_rolls_back(tmp_path: Path) -> None:
    store = StudyBuddyStore(tmp_path / "study_buddy.db", embedding_dim=4)
    store.init_schema()
    course = store.upsert_course("Görsel Estetik")

    unit = UnitInsert(
        slug="bolum-1",
        display_name="Bölüm 1",
        pdf_path="/lib/gorsel-estetik/bolum-1.pdf",
        pdf_sha256="aaa111",
        page_count=28,
        unit_number=1,
    )
    chunks_v1 = [
        _make_chunk(0, "Fenomen kavramı görünüş anlamına gelir.", pdf_page=3, book_page=4),
        _make_chunk(1, "Kiç kavramı yapay beğeni ile ilgilidir.", pdf_page=5, book_page=6),
    ]
    vecs_v1 = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]]

    rec1, overwritten1 = store.replace_unit_atomic(course.id, unit, chunks_v1, vecs_v1)
    assert overwritten1 is False
    assert rec1.chunk_count == 2
    assert _table_counts(store) == (2, 2, 2)

    # Re-index same unit with 3 new chunks -> zero duplicates
    chunks_v2 = [
        _make_chunk(0, "Frankfurt Okulu eleştirel kuramı geliştirir.", pdf_page=10),
        _make_chunk(1, "Tin veya Geist kavramı Hegel felsefesinde yer alır.", pdf_page=11),
        _make_chunk(2, "Estetik yargı beğeni ile ilişkilidir.", pdf_page=12),
    ]
    vecs_v2 = [
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
        [0.5, 0.5, 0.5, 0.5],
    ]
    rec2, overwritten2 = store.replace_unit_atomic(course.id, unit, chunks_v2, vecs_v2)
    assert overwritten2 is True
    assert rec2.id == rec1.id
    assert rec2.chunk_count == 3
    assert _table_counts(store) == (3, 3, 3)

    # Old text should no longer match FTS
    assert store.fts_search(course.id, "fenomen") == []
    assert len(store.fts_search(course.id, "frankfurt")) == 1

    # Failure mid-transaction rolls back completely
    bad_vecs = [[1.0, 0.0]]  # wrong dimension
    with pytest.raises(ValueError):
        store.replace_unit_atomic(course.id, unit, [_make_chunk(0, "Yeni")], bad_vecs)
    assert _table_counts(store) == (3, 3, 3)


def test_multi_course_isolation_and_delete_unit(tmp_path: Path) -> None:
    store = StudyBuddyStore(tmp_path / "study_buddy.db", embedding_dim=4)
    store.init_schema()
    c_estetik = store.upsert_course("Görsel Estetik")
    c_hukuk = store.upsert_course("Temel Hukuk")

    store.replace_unit_atomic(
        c_estetik.id,
        UnitInsert(
            slug="bolum-1",
            display_name="Bölüm 1",
            pdf_path="/lib/estetik/b1.pdf",
            pdf_sha256="e1",
            page_count=20,
            unit_number=1,
        ),
        [
            _make_chunk(0, "Estetik fenomen ve sanat kuramı.", pdf_page=2, block_type="body"),
            _make_chunk(1, "Yanıt anahtarı 1-A 2-B", pdf_page=20, block_type="answer_key"),
        ],
        [[1.0, 0.0, 0.0, 0.0], [0.9, 0.1, 0.0, 0.0]],
    )
    store.replace_unit_atomic(
        c_hukuk.id,
        UnitInsert(
            slug="unite-1",
            display_name="Ünite 1",
            pdf_path="/lib/hukuk/u1.pdf",
            pdf_sha256="h1",
            page_count=15,
            unit_number=1,
        ),
        [_make_chunk(0, "Hukuk normları ve fenomen kavramı.", pdf_page=1, block_type="body")],
        [[1.0, 0.0, 0.0, 0.0]],
    )

    # Vector search is strictly isolated to c_estetik and respects exclude_block_types
    vec_hits = store.vector_search(
        c_estetik.id,
        [1.0, 0.0, 0.0, 0.0],
        top_k=5,
        exclude_block_types=("answer_key",),
    )
    assert len(vec_hits) == 1
    assert vec_hits[0].chunk.course_id == c_estetik.id
    assert vec_hits[0].chunk.block_type == "body"

    # FTS search is strictly isolated to c_hukuk
    fts_hits = store.fts_search(c_hukuk.id, "fenomen")
    assert len(fts_hits) == 1
    assert fts_hits[0].chunk.course_id == c_hukuk.id

    # Page chunks lookup
    overviews = store.list_courses_with_units()
    assert len(overviews) == 2
    estetik_unit = next(o.units[0] for o in overviews if o.course.id == c_estetik.id)
    page_chunks = store.get_page_chunks(c_estetik.id, estetik_unit.id, pdf_page=2)
    assert len(page_chunks) == 1

    # Delete unit leaves zero orphan rows in chunks_vec and chunks_fts
    deleted, old_pdf = store.delete_unit("gorsel-estetik", "bolum-1")
    assert deleted is True
    assert old_pdf == "/lib/estetik/b1.pdf"
    assert _table_counts(store) == (1, 1, 1)

    deleted_again, old_pdf_again = store.delete_unit("gorsel-estetik", "bolum-1")
    assert deleted_again is False
    assert old_pdf_again is None
