"""Hybrid Dense + FTS5 BM25 (RRF) search with zero-hallucination confidence gate."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from study_buddy_mcp.config import Settings
from study_buddy_mcp.ingestion.turkish_text import (
    ascii_fold_turkish,
    sanitize_fts_query,
    turkish_lower,
)
from study_buddy_mcp.retrieval.embeddings import EmbeddingProvider
from study_buddy_mcp.retrieval.store import ScoredChunk, StudyBuddyStore

EXCLUDED_PRIMARY_BLOCK_TYPES: tuple[str, ...] = ("activity", "answer_key")

_BLOCK_TYPE_WEIGHTS: dict[str, float] = {
    "callout_box": 1.12,
    "body": 1.05,
    "summary": 1.0,
    "reading_box": 1.0,
    "unit_intro": 1.0,
    "self_test": 0.85,
}


class SearchHit(BaseModel):
    unit_name: str
    unit_slug: str
    section_title: str
    subsection_title: str
    block_type: str
    pdf_page: int
    book_page: int | None
    content: str
    pdf_path: str
    pdf_uri: str
    dense_score: float | None = None
    fts_rank: int | None = None
    rrf_score: float


class SearchResponse(BaseModel):
    status: Literal["FOUND", "LOW_CONFIDENCE", "NO_INDEXED_COURSE"]
    course_name: str
    indexed_units: list[str] = Field(default_factory=list)
    available_courses: list[str] = Field(default_factory=list)
    hits: list[SearchHit] = Field(default_factory=list)


def _build_pdf_uri(pdf_path: str) -> str:
    if not pdf_path:
        return ""
    return Path(pdf_path).expanduser().resolve().as_uri()


def _build_fts_query(query: str, extra_terms: list[str] | None) -> str:
    parts = [query]
    if extra_terms:
        parts.extend(term for term in extra_terms if term and term.strip())
    combined = " ".join(parts)
    tr_form = turkish_lower(combined)
    ascii_form = ascii_fold_turkish(combined)
    return sanitize_fts_query(f"{tr_form} {ascii_form}")


def _build_dense_query(query: str, extra_terms: list[str] | None) -> str:
    parts = [query.strip()]
    if extra_terms:
        parts.extend(term.strip() for term in extra_terms if term and term.strip())
    return " ".join(p for p in parts if p)


def search_course(
    store: StudyBuddyStore,
    embedder: EmbeddingProvider,
    settings: Settings,
    course_name: str,
    query: str,
    extra_terms: list[str] | None = None,
    top_k: int = 6,
) -> SearchResponse:
    """Search all indexed units of a course using Dense + FTS5 RRF and a confidence gate."""
    overviews = store.list_courses_with_units()
    available_courses = [o.course.display_name for o in overviews]

    course = store.get_course_by_name_or_slug(course_name)
    if course is None:
        return SearchResponse(
            status="NO_INDEXED_COURSE",
            course_name=course_name,
            indexed_units=[],
            available_courses=available_courses,
            hits=[],
        )

    course_overview = next((o for o in overviews if o.course.id == course.id), None)
    units = course_overview.units if course_overview is not None else []
    indexed_units = [u.display_name for u in units]
    if not indexed_units:
        return SearchResponse(
            status="NO_INDEXED_COURSE",
            course_name=course.display_name,
            indexed_units=[],
            available_courses=available_courses,
            hits=[],
        )

    candidate_k = max(top_k * 4, 25)
    dense_query_text = _build_dense_query(query, extra_terms)
    query_vec = embedder.embed_query(dense_query_text)
    dense_results = store.vector_search(
        course.id,
        query_vec,
        top_k=candidate_k,
        exclude_block_types=EXCLUDED_PRIMARY_BLOCK_TYPES,
    )

    fts_query = _build_fts_query(query, extra_terms)
    fts_results = (
        store.fts_search(
            course.id,
            fts_query,
            top_k=candidate_k,
            exclude_block_types=EXCLUDED_PRIMARY_BLOCK_TYPES,
        )
        if fts_query
        else []
    )

    candidates: dict[int, ScoredChunk] = {}
    dense_ranks: dict[int, int] = {}
    dense_scores: dict[int, float] = {}
    fts_ranks: dict[int, int] = {}

    for rank, item in enumerate(dense_results, start=1):
        cid = item.chunk.id
        candidates[cid] = item
        dense_ranks[cid] = rank
        dense_scores[cid] = item.score

    for rank, item in enumerate(fts_results, start=1):
        cid = item.chunk.id
        if cid not in candidates:
            candidates[cid] = item
        fts_ranks[cid] = rank

    k = settings.rrf_k
    hits: list[SearchHit] = []
    for cid, item in candidates.items():
        d_rank = dense_ranks.get(cid)
        f_rank = fts_ranks.get(cid)
        base_rrf = (1.0 / (k + d_rank) if d_rank is not None else 0.0) + (
            1.0 / (k + f_rank) if f_rank is not None else 0.0
        )
        weight = _BLOCK_TYPE_WEIGHTS.get(item.chunk.block_type, 1.0)
        rrf_score = base_rrf * weight

        hits.append(
            SearchHit(
                unit_name=item.unit_display_name,
                unit_slug=item.unit_slug,
                section_title=item.chunk.section_title,
                subsection_title=item.chunk.subsection_title,
                block_type=item.chunk.block_type,
                pdf_page=item.chunk.pdf_page,
                book_page=item.chunk.book_page,
                content=item.chunk.content,
                pdf_path=item.pdf_path,
                pdf_uri=_build_pdf_uri(item.pdf_path),
                dense_score=dense_scores.get(cid),
                fts_rank=f_rank,
                rrf_score=rrf_score,
            )
        )

    hits.sort(
        key=lambda h: (h.rrf_score, h.dense_score if h.dense_score is not None else -1.0),
        reverse=True,
    )

    best_dense_sim = max(dense_scores.values(), default=0.0)
    top3_has_fts = any(h.fts_rank is not None for h in hits[:3])

    if best_dense_sim >= settings.dense_found_threshold or (
        best_dense_sim >= settings.dense_low_threshold and top3_has_fts
    ):
        return SearchResponse(
            status="FOUND",
            course_name=course.display_name,
            indexed_units=indexed_units,
            available_courses=available_courses,
            hits=hits[:top_k],
        )

    return SearchResponse(
        status="LOW_CONFIDENCE",
        course_name=course.display_name,
        indexed_units=indexed_units,
        available_courses=available_courses,
        hits=hits[:3],
    )
