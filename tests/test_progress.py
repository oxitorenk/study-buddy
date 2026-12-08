"""Tests for mistake tracking and study progress reporting module."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from study_buddy_mcp.config import Settings
from study_buddy_mcp.retrieval.store import StudyBuddyStore, UnitInsert
from study_buddy_mcp.tracker.progress import get_progress_report, log_mistake


def _setup_store(tmp_path: Path) -> tuple[StudyBuddyStore, Settings]:
    settings = Settings(data_dir=tmp_path, embedding_dim=4)
    store = StudyBuddyStore(settings.db_path, embedding_dim=4)
    store.init_schema()

    c1 = store.upsert_course("Görsel Estetik")
    store.replace_unit_atomic(
        c1.id,
        UnitInsert(
            slug="bolum-1",
            display_name="Bölüm 1",
            pdf_path="/lib/gorsel-estetik/bolum-1.pdf",
            pdf_sha256="sha1",
            page_count=28,
            unit_number=1,
        ),
        [],
        [],
    )
    c2 = store.upsert_course("Temel Hukuk")
    store.replace_unit_atomic(
        c2.id,
        UnitInsert(
            slug="unite-1",
            display_name="Ünite 1",
            pdf_path="/lib/temel-hukuk/unite-1.pdf",
            pdf_sha256="sha2",
            page_count=20,
            unit_number=1,
        ),
        [],
        [],
    )
    return store, settings


def test_recurring_weakness_on_topic_and_unit_thresholds(tmp_path: Path) -> None:
    store, settings = _setup_store(tmp_path)

    # 1st mistake on Topic A -> not recurring
    r1 = log_mistake(
        store,
        settings,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİĞİN KISA TARİHÇESİ",
        subsection_title="Estetik Süje/Özne",
        question_summary="Estetik süje tanımı",
        user_answer="A",
        correct_answer="C",
        reason_short="Özne ve nesne kavramları karıştırıldı.",
        pdf_page=4,
        book_page=5,
    )
    assert r1.topic_mistake_count == 1
    assert r1.unit_mistake_count == 1
    assert r1.is_recurring_weakness is False
    assert r1.warning_message == ""

    # 2nd mistake on same topic (case/diacritic variant) -> triggers topic threshold (2)
    r2 = log_mistake(
        store,
        settings,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="Estetigin Kisa Tarihcesi",
        subsection_title="estetik suje/ozne",
        question_summary="Estetik süjenin rolü",
        user_answer="B",
        correct_answer="D",
        reason_short="Algılayan özne rolü yanlış seçildi.",
        pdf_page=5,
        book_page=6,
    )
    assert r2.topic_mistake_count == 2
    assert r2.unit_mistake_count == 2
    assert r2.is_recurring_weakness is True
    assert "2. yanlışın" in r2.warning_message

    # 3rd mistake in same unit on a DIFFERENT topic -> triggers unit threshold (3)
    r3 = log_mistake(
        store,
        settings,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİĞİN KISA TARİHÇESİ",
        subsection_title="Kiç Kavramı",
        question_summary="Kiç nedir?",
        user_answer="D",
        correct_answer="A",
        reason_short="Kiç ile avangart karıştırıldı.",
        pdf_page=10,
        book_page=11,
    )
    assert r3.topic_mistake_count == 1
    assert r3.unit_mistake_count == 3
    assert r3.is_recurring_weakness is True
    assert "3. yanlışın" in r3.warning_message


def test_progress_report_filters_by_course_and_days(tmp_path: Path) -> None:
    store, settings = _setup_store(tmp_path)

    old_res = log_mistake(
        store,
        settings,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİK",
        subsection_title="Fenomen",
        question_summary="Eski hata",
    )
    # Backdate the first mistake by 30 days
    old_ts = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    with store.connect() as conn:
        conn.execute(
            "UPDATE mistakes SET created_at = ? WHERE id = ?",
            (old_ts, old_res.mistake_id),
        )
        conn.commit()

    log_mistake(
        store,
        settings,
        course_name="Görsel Estetik",
        unit_name="Bölüm 1",
        section_title="ESTETİK",
        subsection_title="Kiç",
        question_summary="Güncel estetik hatası",
    )
    log_mistake(
        store,
        settings,
        course_name="Temel Hukuk",
        unit_name="Ünite 1",
        section_title="HUKUK KURALLARI",
        subsection_title="Yaptırım Türleri",
        question_summary="Hukuk hatası",
    )

    # Full report includes both courses and all 3 mistakes
    full = get_progress_report(store)
    assert len(full.courses_summary) == 2
    assert len(full.recent_mistakes) == 3

    # Filter by course_name
    estetik_only = get_progress_report(store, course_name="Görsel Estetik")
    assert len(estetik_only.courses_summary) == 1
    assert estetik_only.courses_summary[0].course_name == "Görsel Estetik"
    assert estetik_only.courses_summary[0].mistake_count == 2
    assert len(estetik_only.recent_mistakes) == 2

    # Filter by days=7 excludes the 30-day-old mistake
    recent_estetik = get_progress_report(store, course_name="Görsel Estetik", days=7)
    assert recent_estetik.courses_summary[0].mistake_count == 1
    assert len(recent_estetik.recent_mistakes) == 1
    assert recent_estetik.recent_mistakes[0].question_summary == "Güncel estetik hatası"
    assert len(recent_estetik.weak_topics) == 1
    assert recent_estetik.weak_topics[0].subsection_title == "Kiç"
    assert len(recent_estetik.weak_units) == 1
    assert recent_estetik.weak_units[0].unit_name == "Bölüm 1"
