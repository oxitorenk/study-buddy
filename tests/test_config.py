"""Tests for runtime configuration module."""

from __future__ import annotations

from pathlib import Path

from study_buddy_mcp.config import Settings, get_settings


def test_default_data_dir_and_derived_paths(monkeypatch) -> None:
    monkeypatch.delenv("STUDY_BUDDY_DATA_DIR", raising=False)
    settings = get_settings()

    expected_root = Path(__file__).resolve().parents[1]
    assert settings.data_dir == expected_root / "data"
    assert settings.db_path == expected_root / "data" / "study_buddy.db"
    assert settings.library_dir == expected_root / "data" / "library"
    assert settings.embedding_model == "intfloat/multilingual-e5-large"
    assert settings.embedding_dim == 1024
    assert settings.rrf_k == 60
    assert settings.dense_found_threshold == 0.78
    assert settings.dense_low_threshold == 0.65
    assert settings.repeat_topic_threshold == 2
    assert settings.repeat_unit_threshold == 3


def test_data_dir_env_override_and_ensure_dirs(monkeypatch, tmp_path: Path) -> None:
    custom_dir = tmp_path / "custom_study_buddy_data"
    monkeypatch.setenv("STUDY_BUDDY_DATA_DIR", str(custom_dir))

    settings = get_settings()
    assert settings.data_dir == custom_dir.resolve()
    assert settings.db_path == custom_dir.resolve() / "study_buddy.db"
    assert settings.library_dir == custom_dir.resolve() / "library"

    assert not settings.data_dir.exists()
    settings.ensure_dirs()
    assert settings.data_dir.is_dir()
    assert settings.library_dir.is_dir()


def test_configurable_defaults_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("STUDY_BUDDY_EMBEDDING_MODEL", "custom/model")
    monkeypatch.setenv("STUDY_BUDDY_EMBEDDING_DIM", "384")
    monkeypatch.setenv("STUDY_BUDDY_RRF_K", "40")
    monkeypatch.setenv("STUDY_BUDDY_DENSE_FOUND_THRESHOLD", "0.82")
    monkeypatch.setenv("STUDY_BUDDY_DENSE_LOW_THRESHOLD", "0.60")
    monkeypatch.setenv("STUDY_BUDDY_REPEAT_TOPIC_THRESHOLD", "3")
    monkeypatch.setenv("STUDY_BUDDY_REPEAT_UNIT_THRESHOLD", "5")

    settings = Settings()
    assert settings.embedding_model == "custom/model"
    assert settings.embedding_dim == 384
    assert settings.rrf_k == 40
    assert settings.dense_found_threshold == 0.82
    assert settings.dense_low_threshold == 0.60
    assert settings.repeat_topic_threshold == 3
    assert settings.repeat_unit_threshold == 5
