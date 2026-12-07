"""Runtime configuration for Study Buddy MCP."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def _default_data_dir() -> Path:
    env_dir = os.environ.get("STUDY_BUDDY_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "data"


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value else default


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    return float(value) if value else default


class Settings(BaseModel):
    """Runtime settings for Study Buddy MCP."""

    data_dir: Path = Field(default_factory=_default_data_dir)
    embedding_model: str = Field(
        default_factory=lambda: _env_str(
            "STUDY_BUDDY_EMBEDDING_MODEL", "intfloat/multilingual-e5-large"
        )
    )
    embedding_dim: int = Field(
        default_factory=lambda: _env_int("STUDY_BUDDY_EMBEDDING_DIM", 1024)
    )
    rrf_k: int = Field(default_factory=lambda: _env_int("STUDY_BUDDY_RRF_K", 60))
    dense_found_threshold: float = Field(
        default_factory=lambda: _env_float("STUDY_BUDDY_DENSE_FOUND_THRESHOLD", 0.78)
    )
    dense_low_threshold: float = Field(
        default_factory=lambda: _env_float("STUDY_BUDDY_DENSE_LOW_THRESHOLD", 0.65)
    )
    repeat_topic_threshold: int = Field(
        default_factory=lambda: _env_int("STUDY_BUDDY_REPEAT_TOPIC_THRESHOLD", 2)
    )
    repeat_unit_threshold: int = Field(
        default_factory=lambda: _env_int("STUDY_BUDDY_REPEAT_UNIT_THRESHOLD", 3)
    )

    @property
    def db_path(self) -> Path:
        return self.data_dir / "study_buddy.db"

    @property
    def library_dir(self) -> Path:
        return self.data_dir / "library"

    def ensure_dirs(self) -> None:
        """Create data and library directories if they do not exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.library_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Return a freshly loaded Settings instance from the current environment."""
    return Settings()
