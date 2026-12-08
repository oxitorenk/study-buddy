"""FastMCP stdio server exposing Study Buddy indexing, search, and progress tools."""

from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover - fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP  # type: ignore[no-redef]

from study_buddy_mcp.config import Settings, get_settings
from study_buddy_mcp.ingestion.chunker import chunk_parsed_blocks
from study_buddy_mcp.ingestion.library import copy_pdf_to_library
from study_buddy_mcp.ingestion.pdf_parser import NonSelectablePdfError, parse_aof_pdf
from study_buddy_mcp.ingestion.turkish_text import (
    extract_unit_number,
    find_similar_course,
    slugify_turkish,
)
from study_buddy_mcp.retrieval.embeddings import (
    EmbeddingProvider,
    create_embedding_provider,
)
from study_buddy_mcp.retrieval.hybrid_search import search_course as run_hybrid_search
from study_buddy_mcp.retrieval.store import ChunkInsert, StudyBuddyStore, UnitInsert
from study_buddy_mcp.tracker.progress import (
    get_progress_report as run_progress_report,
    log_mistake as run_log_mistake,
)
from study_buddy_mcp.viewer.renderer import render_pdf_page as render_pdf_page_image

# Direct all logging strictly to stderr so stdio JSON-RPC frames on stdout stay clean.
logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("study_buddy_mcp")

mcp = FastMCP("study-buddy")

APP_URI = "ui://study-buddy/pdf-viewer.html"
_APP_HTML_PATH = Path(__file__).resolve().parent / "viewer" / "app.html"

_OPEN_PDF_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [{"type": "aux_pane", "title": "AÖF PDF Viewer"}]
    },
}
_APP_ONLY_META: dict[str, Any] = {"ui": {"visibility": ["app"]}}

_settings: Settings | None = None
_store: StudyBuddyStore | None = None
_embedder: EmbeddingProvider | None = None


def configure_runtime(
    settings: Settings | None = None,
    store: StudyBuddyStore | None = None,
    embedder: EmbeddingProvider | None = None,
) -> None:
    """Override or reset lazy runtime singletons (primarily for tests)."""
    global _settings, _store, _embedder
    _settings = settings
    _store = store
    _embedder = embedder


def _get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = get_settings()
    return _settings


def _get_store() -> StudyBuddyStore:
    global _store
    if _store is None:
        settings = _get_settings()
        settings.ensure_dirs()
        _store = StudyBuddyStore(
            db_path=settings.db_path,
            embedding_dim=settings.embedding_dim,
        )
        _store.init_schema()
    return _store


def _get_embedder() -> EmbeddingProvider:
    global _embedder
    if _embedder is None:
        _embedder = create_embedding_provider(_get_settings())
    return _embedder


@mcp.tool()
def index_unit_pdf(
    course_name: str,
    unit_name: str,
    pdf_path: str,
    confirm_new_course: bool = False,
) -> dict[str, Any]:
    """Copy, parse, embed, and atomically index an official AÖF unit PDF."""
    clean_course = course_name.strip()
    clean_unit = unit_name.strip()
    clean_path = pdf_path.strip()

    if not clean_course or not clean_unit or not clean_path:
        return {
            "status": "VALIDATION_ERROR",
            "message": "course_name, unit_name, and pdf_path are required.",
        }

    course_slug = slugify_turkish(clean_course)
    unit_slug = slugify_turkish(clean_unit)
    if not course_slug or not unit_slug:
        return {
            "status": "VALIDATION_ERROR",
            "message": "course_name and unit_name must contain alphanumeric characters.",
        }

    src_path = Path(clean_path).expanduser()
    if not src_path.is_file():
        return {
            "status": "VALIDATION_ERROR",
            "message": f"PDF file not found: {src_path}",
        }
    if src_path.suffix.lower() != ".pdf":
        return {
            "status": "VALIDATION_ERROR",
            "message": f"Expected a .pdf file, got: {src_path.name}",
        }

    settings = _get_settings()
    store = _get_store()

    existing_overviews = store.list_courses_with_units()
    existing_pairs = [(o.course.slug, o.course.display_name) for o in existing_overviews]
    if not confirm_new_course:
        similar = find_similar_course(clean_course, existing_pairs)
        if similar is not None:
            return {
                "status": "CONFIRM_SIMILAR_COURSE",
                "course_name": clean_course,
                "similar_course": similar,
                "message": (
                    f"Course '{clean_course}' is similar to existing course '{similar}'. "
                    "Pass confirm_new_course=True to create a new course or reuse the existing name."
                ),
            }

    try:
        parsed = parse_aof_pdf(src_path)
    except NonSelectablePdfError as exc:
        return {
            "status": "NON_SELECTABLE_PDF",
            "message": str(exc),
        }

    contextual_chunks = chunk_parsed_blocks(
        parsed.blocks,
        course_name=clean_course,
        unit_name=clean_unit,
    )

    embedder = _get_embedder()
    embeddings = embedder.embed_passages([c.embed_text for c in contextual_chunks])

    settings.ensure_dirs()
    managed_pdf, sha256_hex = copy_pdf_to_library(
        source_pdf=src_path,
        library_dir=settings.library_dir,
        course_slug=course_slug,
        unit_slug=unit_slug,
    )

    course = store.upsert_course(clean_course)
    chunk_inserts = [
        ChunkInsert(
            chunk_index=c.chunk_index,
            pdf_page=c.pdf_page,
            book_page=c.book_page,
            section_title=c.section_title,
            subsection_title=c.subsection_title,
            block_type=c.block_type,
            content=c.content,
            content_tr=c.content_tr,
            content_ascii=c.content_ascii,
        )
        for c in contextual_chunks
    ]
    unit_insert = UnitInsert(
        slug=unit_slug,
        display_name=clean_unit,
        pdf_path=str(managed_pdf),
        pdf_sha256=sha256_hex,
        page_count=parsed.page_count,
        unit_number=extract_unit_number(clean_unit),
    )

    unit_record, overwritten = store.replace_unit_atomic(
        course_id=course.id,
        unit_data=unit_insert,
        chunks=chunk_inserts,
        embeddings=embeddings,
    )

    headings = {
        (c.section_title, c.subsection_title)
        for c in contextual_chunks
        if c.section_title or c.subsection_title
    }
    updated_overviews = store.list_courses_with_units()
    course_overview = next((o for o in updated_overviews if o.course.id == course.id), None)
    indexed_units = [u.display_name for u in course_overview.units] if course_overview else []

    return {
        "status": "OK",
        "overwritten": overwritten,
        "course_name": course.display_name,
        "unit_name": unit_record.display_name,
        "page_count": unit_record.page_count,
        "chunk_count": unit_record.chunk_count,
        "headings_count": len(headings),
        "pdf_uri": managed_pdf.resolve().as_uri(),
        "indexed_units": indexed_units,
    }


@mcp.tool()
def list_courses() -> dict[str, Any]:
    """List all indexed courses, their units, page/chunk counts, and mistake counts."""
    store = _get_store()
    overviews = store.list_courses_with_units()
    return {
        "courses": [
            {
                "course_name": o.course.display_name,
                "course_slug": o.course.slug,
                "mistake_count": o.mistake_count,
                "units": [
                    {
                        "unit_name": u.display_name,
                        "unit_slug": u.slug,
                        "unit_number": u.unit_number,
                        "page_count": u.page_count,
                        "chunk_count": u.chunk_count,
                        "pdf_uri": Path(u.pdf_path).resolve().as_uri(),
                        "indexed_at": u.indexed_at,
                    }
                    for u in o.units
                ],
            }
            for o in overviews
        ]
    }


@mcp.tool()
def delete_unit(course_name: str, unit_name: str) -> dict[str, Any]:
    """Delete an indexed unit from SQLite (including vec and fts) and remove its managed PDF."""
    course_slug = slugify_turkish(course_name)
    unit_slug = slugify_turkish(unit_name)
    if not course_slug or not unit_slug:
        return {
            "status": "VALIDATION_ERROR",
            "message": "course_name and unit_name are required.",
        }

    store = _get_store()
    deleted, old_pdf_path = store.delete_unit(course_slug, unit_slug)
    if not deleted:
        return {
            "status": "NOT_FOUND",
            "course_name": course_name,
            "unit_name": unit_name,
        }

    pdf_removed = False
    if old_pdf_path:
        pdf_file = Path(old_pdf_path)
        if pdf_file.is_file():
            pdf_file.unlink()
            pdf_removed = True

    return {
        "status": "OK",
        "deleted": True,
        "pdf_removed": pdf_removed,
        "course_slug": course_slug,
        "unit_slug": unit_slug,
    }


@mcp.tool()
def search_course(
    course_name: str,
    query: str,
    extra_terms: list[str] | None = None,
    top_k: int = 6,
) -> dict[str, Any]:
    """Search all indexed units of a course via Dense + FTS5 RRF hybrid search."""
    response = run_hybrid_search(
        store=_get_store(),
        embedder=_get_embedder(),
        settings=_get_settings(),
        course_name=course_name,
        query=query,
        extra_terms=extra_terms,
        top_k=top_k,
    )
    return response.model_dump()


@mcp.tool()
def get_page_context(
    course_name: str,
    unit_name: str,
    pdf_page: int,
) -> dict[str, Any]:
    """Return full cleaned text and metadata for a specific PDF page in an indexed unit."""
    store = _get_store()
    course = store.get_course_by_name_or_slug(course_name)
    if course is None:
        return {"status": "NOT_FOUND", "message": f"Course not found: {course_name}"}

    unit_slug = slugify_turkish(unit_name)
    overviews = store.list_courses_with_units()
    course_overview = next((o for o in overviews if o.course.id == course.id), None)
    unit = (
        next(
            (
                u
                for u in course_overview.units
                if u.slug == unit_slug or u.display_name == unit_name.strip()
            ),
            None,
        )
        if course_overview
        else None
    )
    if unit is None:
        return {"status": "NOT_FOUND", "message": f"Unit not found: {unit_name}"}

    chunks = store.get_page_chunks(course.id, unit.id, pdf_page)
    book_page = next((c.book_page for c in chunks if c.book_page is not None), None)
    return {
        "status": "OK",
        "course_name": course.display_name,
        "unit_name": unit.display_name,
        "pdf_page": pdf_page,
        "book_page": book_page,
        "pdf_uri": Path(unit.pdf_path).resolve().as_uri(),
        "chunks": [
            {
                "chunk_index": c.chunk_index,
                "section_title": c.section_title,
                "subsection_title": c.subsection_title,
                "block_type": c.block_type,
                "content": c.content,
            }
            for c in chunks
        ],
        "full_text": "\n\n".join(c.content for c in chunks),
    }


@mcp.tool()
def log_mistake(
    course_name: str,
    unit_name: str,
    section_title: str,
    subsection_title: str,
    question_summary: str,
    user_answer: str = "",
    correct_answer: str = "",
    reason_short: str = "",
    pdf_page: int | None = None,
    book_page: int | None = None,
    confidence: str = "FOUND",
) -> dict[str, Any]:
    """Log an analyzed wrong answer and return recurring weakness telemetry."""
    result = run_log_mistake(
        store=_get_store(),
        settings=_get_settings(),
        course_name=course_name,
        unit_name=unit_name,
        section_title=section_title,
        subsection_title=subsection_title,
        question_summary=question_summary,
        user_answer=user_answer,
        correct_answer=correct_answer,
        reason_short=reason_short,
        pdf_page=pdf_page,
        book_page=book_page,
        confidence=confidence,
    )
    return result.model_dump()


@mcp.tool()
def get_progress_report(
    course_name: str | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    """Return aggregated mistakes, weak topics, weak units, and recent errors."""
    report = run_progress_report(
        store=_get_store(),
        course_name=course_name,
        days=days,
    )
    return report.model_dump()


def _resolve_course_unit(course_name: str, unit_name: str) -> tuple[Any, Any] | tuple[None, None]:
    store = _get_store()
    course = store.get_course_by_name_or_slug(course_name)
    if course is None:
        return None, None
    unit_slug = slugify_turkish(unit_name)
    overviews = store.list_courses_with_units()
    course_overview = next((o for o in overviews if o.course.id == course.id), None)
    unit = (
        next(
            (
                u
                for u in course_overview.units
                if u.slug == unit_slug or u.display_name == unit_name.strip()
            ),
            None,
        )
        if course_overview
        else None
    )
    if unit is None:
        return course, None
    return course, unit


@mcp.resource(
    APP_URI,
    name="AÖF PDF Viewer",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def pdf_viewer_app_html() -> str:
    """Serve the compiled offline single-file MCP App HTML for the PDF viewer."""
    return _APP_HTML_PATH.read_text(encoding="utf-8")


@mcp.tool(meta=_OPEN_PDF_META)
def open_pdf_page(
    course_name: str = "",
    unit_name: str = "",
    pdf_page: int = 1,
    highlight_text: str = "",
) -> dict[str, Any]:
    """Open the AÖF PDF Viewer side-pane MCP App at a specific page (metadata only)."""
    if not course_name.strip() or not unit_name.strip():
        return {
            "status": "EMPTY",
            "course_name": "",
            "unit_name": "",
            "pdf_page": 1,
            "book_page": None,
            "total_pages": 0,
            "highlight_text": "",
            "pdf_uri": "",
            "message": "Henüz açık bir ders sayfası yok. Bir soru analizi yaptığınızda sayfa burada açılır.",
        }

    course, unit = _resolve_course_unit(course_name, unit_name)
    if course is None:
        return {"status": "NOT_FOUND", "message": f"Course not found: {course_name}"}
    if unit is None:
        return {"status": "NOT_FOUND", "message": f"Unit not found: {unit_name}"}

    total_pages = max(1, int(unit.page_count))
    clamped_page = max(1, min(total_pages, int(pdf_page)))
    chunks = _get_store().get_page_chunks(course.id, unit.id, clamped_page)
    book_page = next((c.book_page for c in chunks if c.book_page is not None), None)

    return {
        "status": "OK",
        "course_name": course.display_name,
        "unit_name": unit.display_name,
        "pdf_page": clamped_page,
        "book_page": book_page,
        "total_pages": total_pages,
        "highlight_text": highlight_text.strip(),
        "pdf_uri": Path(unit.pdf_path).resolve().as_uri(),
    }


@mcp.tool(meta=_APP_ONLY_META)
def render_pdf_page_app(
    course_name: str,
    unit_name: str,
    pdf_page: int,
    highlight_text: str = "",
    zoom: float = 2.0,
) -> dict[str, Any]:
    """App-only tool that renders a PDF page PNG with yellow quote highlight."""
    course, unit = _resolve_course_unit(course_name, unit_name)
    if course is None:
        return {"status": "NOT_FOUND", "message": f"Course not found: {course_name}"}
    if unit is None:
        return {"status": "NOT_FOUND", "message": f"Unit not found: {unit_name}"}

    rendered = render_pdf_page_image(
        pdf_path=Path(unit.pdf_path),
        pdf_page=pdf_page,
        highlight_text=highlight_text,
        zoom=zoom,
    )
    chunks = _get_store().get_page_chunks(course.id, unit.id, rendered["pdf_page"])
    book_page = next((c.book_page for c in chunks if c.book_page is not None), None)
    return {
        "status": "OK",
        "course_name": course.display_name,
        "unit_name": unit.display_name,
        "book_page": book_page,
        **rendered,
    }


def main() -> None:
    """Run the Study Buddy MCP server over stdio."""
    logger.info("Starting study-buddy MCP server (stdio)")
    mcp.run(transport="stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
