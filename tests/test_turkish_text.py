"""Tests for Turkish AÖF text normalization and slug utilities."""

from __future__ import annotations

from study_buddy_mcp.ingestion.turkish_text import (
    ascii_fold_turkish,
    clean_aof_text,
    extract_unit_number,
    find_similar_course,
    sanitize_fts_query,
    slugify_turkish,
    turkish_lower,
)


def test_clean_aof_text_fixes_indesign_artifacts_and_whitespace() -> None:
    raw = (
        "Günlük dilde kul\ufffdlandığımız kavramlar bağlamın\u00ad\nda "
        "değişebilir.\n\n\n"
        "“Estetik” sözcüğü, Platon’un yaklaşımında   önemlidir."
    )
    cleaned = clean_aof_text(raw)
    assert cleaned == (
        "Günlük dilde kullandığımız kavramlar bağlamında değişebilir.\n\n"
        '"Estetik" sözcüğü, Platon\'un yaklaşımında önemlidir.'
    )


def test_clean_aof_text_rejoins_regular_line_break_hyphen() -> None:
    assert clean_aof_text("feno-\nmenoloji ve estetik") == "fenomenoloji ve estetik"


def test_turkish_lower_handles_dotted_and_dotless_i() -> None:
    assert turkish_lower("İSTANBUL") == "istanbul"
    assert turkish_lower("IŞIK") == "ışık"
    assert turkish_lower("GÖRSEL ESTETİK") == "görsel estetik"


def test_ascii_fold_turkish() -> None:
    assert ascii_fold_turkish("Kiç ve Öğrenme") == "kic ve ogrenme"
    assert ascii_fold_turkish("İSTANBUL IŞIK Şehir Âlem") == "istanbul isik sehir alem"


def test_slugify_turkish() -> None:
    assert slugify_turkish("Görsel Estetik") == "gorsel-estetik"
    assert slugify_turkish("Bölüm 1: Estetik") == "bolum-1-estetik"
    assert slugify_turkish("  İktisada Giriş - I  ") == "iktisada-giris-i"


def test_extract_unit_number() -> None:
    assert extract_unit_number("Ünite 3") == 3
    assert extract_unit_number("3. Ünite") == 3
    assert extract_unit_number("Bölüm 1") == 1
    assert extract_unit_number("u04") == 4
    assert extract_unit_number("Önsöz") is None
    assert extract_unit_number("Ünite 0") is None


def test_find_similar_course_positive_and_negative() -> None:
    existing = [
        ("gorsel-estetik", "Görsel Estetik"),
        ("iktisat", "İktisat"),
    ]
    # Exact slug match -> same course, not a collision
    assert find_similar_course("Görsel Estetik", existing) is None
    assert find_similar_course("gorsel estetik", existing) is None

    # Similar / typo match
    assert find_similar_course("Görsel Estetiği", existing) == "Görsel Estetik"
    # Whole-word containment match
    assert find_similar_course("İktisat 1", existing) == "İktisat"

    # Unrelated course
    assert find_similar_course("Temel Hukuk", existing) is None


def test_sanitize_fts_query_strips_special_syntax() -> None:
    result = sanitize_fts_query("Platon'un (devlet) - mimesis?")
    assert result == "Platon OR un OR devlet OR mimesis"
    assert sanitize_fts_query('a "AND" * : - ?') == ""
