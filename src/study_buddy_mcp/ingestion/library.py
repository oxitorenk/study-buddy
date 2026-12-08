"""Canonical managed PDF library copy and SHA-256 helpers."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_pdf_to_library(
    source_pdf: Path,
    library_dir: Path,
    course_slug: str,
    unit_slug: str,
) -> tuple[Path, str]:
    """Atomically copy a source PDF into the managed library and return (target_path, sha256)."""
    src = Path(source_pdf).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source PDF not found: {src}")

    course_dir = Path(library_dir).expanduser().resolve() / course_slug
    course_dir.mkdir(parents=True, exist_ok=True)
    target = (course_dir / f"{unit_slug}.pdf").resolve()

    if target.exists() and os.path.samefile(src, target):
        return target, _sha256_file(target)

    digest = hashlib.sha256()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{unit_slug}.", suffix=".tmp", dir=str(course_dir))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out_fh, src.open("rb") as in_fh:
            for chunk in iter(lambda: in_fh.read(65536), b""):
                digest.update(chunk)
                out_fh.write(chunk)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return target, digest.hexdigest()
