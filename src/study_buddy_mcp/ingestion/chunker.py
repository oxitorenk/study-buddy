"""Heading-aware contextual chunker for parsed AÖF PDF blocks."""

from __future__ import annotations

from dataclasses import dataclass
import re

from study_buddy_mcp.ingestion.pdf_parser import ParsedBlock
from study_buddy_mcp.ingestion.turkish_text import (
    ascii_fold_turkish,
    clean_aof_text,
    turkish_lower,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.?!])\s+")


@dataclass(slots=True)
class ContextualChunk:
    chunk_index: int
    section_title: str
    subsection_title: str
    block_type: str
    pdf_page: int
    book_page: int | None
    content: str
    content_tr: str
    content_ascii: str
    embed_text: str


def format_embed_text(
    course_name: str,
    unit_name: str,
    section_title: str,
    subsection_title: str,
    content: str,
) -> str:
    """Format a contextual passage string for E5 multilingual embeddings."""
    return (
        f"passage: Ders: {course_name} | Ünite: {unit_name} | "
        f"Bölüm: {section_title} > {subsection_title}\n{content}"
    )


def _split_into_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.strip()) if s.strip()]
    return parts if parts else ([text.strip()] if text.strip() else [])


def _split_text_with_overlap(
    text: str,
    target_min: int = 1200,
    target_max: int = 1600,
    overlap: int = 200,
) -> list[str]:
    """Split text into sentence-aligned chunks targeting target_min..target_max chars."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= target_max:
        return [cleaned]

    sentences = _split_into_sentences(cleaned)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for sentence in sentences:
        sep = 1 if current else 0
        if current and (current_len + sep + len(sentence)) > target_max:
            chunks.append(" ".join(current))
            # Build ~overlap tail from the end of current sentences
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(current):
                if tail and tail_len + 1 + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev) + (1 if len(tail) > 1 else 0)
                if tail_len >= overlap:
                    break
            current = tail
            current_len = sum(len(s) for s in current) + max(len(current) - 1, 0)

        current.append(sentence)
        current_len += (1 if len(current) > 1 else 0) + len(sentence)

        if current_len >= target_min and current_len <= target_max:
            # Wait for next sentence to see if it fits within target_max
            continue

    if current:
        final = " ".join(current)
        if not chunks or final != chunks[-1]:
            chunks.append(final)

    return chunks


def chunk_parsed_blocks(
    blocks: list[ParsedBlock],
    course_name: str,
    unit_name: str,
    target_min: int = 1200,
    target_max: int = 1600,
    overlap: int = 200,
) -> list[ContextualChunk]:
    """Group parsed blocks by heading/type and emit contextual chunks."""
    chunks: list[ContextualChunk] = []
    chunk_index = 0

    def _emit(
        section_title: str,
        subsection_title: str,
        block_type: str,
        pdf_page: int,
        book_page: int | None,
        content: str,
    ) -> None:
        nonlocal chunk_index
        cleaned = clean_aof_text(content)
        if not cleaned:
            return
        chunks.append(
            ContextualChunk(
                chunk_index=chunk_index,
                section_title=section_title,
                subsection_title=subsection_title,
                block_type=block_type,
                pdf_page=pdf_page,
                book_page=book_page,
                content=cleaned,
                content_tr=turkish_lower(cleaned),
                content_ascii=ascii_fold_turkish(cleaned),
                embed_text=format_embed_text(
                    course_name=course_name,
                    unit_name=unit_name,
                    section_title=section_title,
                    subsection_title=subsection_title,
                    content=cleaned,
                ),
            )
        )
        chunk_index += 1

    group_key: tuple[str, str, str] | None = None
    group_texts: list[str] = []
    group_pdf_page = 1
    group_book_page: int | None = None

    def _flush_group() -> None:
        nonlocal group_key, group_texts
        if group_key is None or not group_texts:
            group_key = None
            group_texts = []
            return
        sec, sub, btype = group_key
        merged = "\n\n".join(group_texts)
        for piece in _split_text_with_overlap(
            merged, target_min=target_min, target_max=target_max, overlap=overlap
        ):
            _emit(sec, sub, btype, group_pdf_page, group_book_page, piece)
        group_key = None
        group_texts = []

    for blk in blocks:
        text = clean_aof_text(blk.text)
        if not text:
            continue

        # Keep each callout_box intact as a dedicated chunk
        if blk.block_type == "callout_box":
            _flush_group()
            _emit(
                blk.section_title,
                blk.subsection_title,
                "callout_box",
                blk.pdf_page,
                blk.book_page,
                text,
            )
            continue

        key = (blk.section_title, blk.subsection_title, blk.block_type)
        if key != group_key:
            _flush_group()
            group_key = key
            group_pdf_page = blk.pdf_page
            group_book_page = blk.book_page
            group_texts = [text]
        else:
            group_texts.append(text)

    _flush_group()
    return chunks
