"""Single-file SQLite storage layer using sqlite-vec and FTS5."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import sqlite_vec

from study_buddy_mcp.ingestion.turkish_text import slugify_turkish


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class CourseRecord:
    id: int
    slug: str
    display_name: str
    created_at: str


@dataclass(slots=True)
class UnitInsert:
    slug: str
    display_name: str
    pdf_path: str
    pdf_sha256: str
    page_count: int
    unit_number: int | None = None


@dataclass(slots=True)
class UnitRecord:
    id: int
    course_id: int
    unit_number: int | None
    slug: str
    display_name: str
    pdf_path: str
    pdf_sha256: str
    page_count: int
    chunk_count: int
    indexed_at: str


@dataclass(slots=True)
class CourseOverview:
    course: CourseRecord
    units: list[UnitRecord] = field(default_factory=list)
    mistake_count: int = 0


@dataclass(slots=True)
class ChunkInsert:
    chunk_index: int
    pdf_page: int
    content: str
    content_tr: str
    content_ascii: str
    section_title: str = ""
    subsection_title: str = ""
    block_type: str = "body"
    book_page: int | None = None


@dataclass(slots=True)
class ChunkRecord:
    id: int
    unit_id: int
    course_id: int
    chunk_index: int
    section_title: str
    subsection_title: str
    block_type: str
    pdf_page: int
    book_page: int | None
    content: str
    content_tr: str
    content_ascii: str


@dataclass(slots=True)
class ScoredChunk:
    chunk: ChunkRecord
    unit_slug: str
    unit_display_name: str
    unit_number: int | None
    pdf_path: str
    score: float
    distance: float | None = None


class StudyBuddyStore:
    """Single-file SQLite store combining relational tables, FTS5, and sqlite-vec."""

    def __init__(self, db_path: Path, embedding_dim: int = 1024) -> None:
        self.db_path = Path(db_path)
        self.embedding_dim = embedding_dim

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection with sqlite-vec, foreign keys, and WAL enabled."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create all relational and virtual tables idempotently."""
        with self.connect() as conn:
            conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS courses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS units (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
                    unit_number INTEGER,
                    slug TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    pdf_path TEXT NOT NULL,
                    pdf_sha256 TEXT NOT NULL,
                    page_count INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    indexed_at TEXT NOT NULL,
                    UNIQUE(course_id, slug)
                );

                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    unit_id INTEGER NOT NULL REFERENCES units(id) ON DELETE CASCADE,
                    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    section_title TEXT NOT NULL DEFAULT '',
                    subsection_title TEXT NOT NULL DEFAULT '',
                    block_type TEXT NOT NULL DEFAULT 'body',
                    pdf_page INTEGER NOT NULL,
                    book_page INTEGER,
                    content TEXT NOT NULL,
                    content_tr TEXT NOT NULL,
                    content_ascii TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    section_title,
                    subsection_title,
                    content_tr,
                    content_ascii,
                    content='chunks',
                    content_rowid='id',
                    tokenize='unicode61'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(
                    chunk_id INTEGER PRIMARY KEY,
                    embedding float[{self.embedding_dim}] distance_metric=cosine
                );

                CREATE TABLE IF NOT EXISTS mistakes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
                    unit_id INTEGER REFERENCES units(id) ON DELETE SET NULL,
                    section_title TEXT NOT NULL DEFAULT '',
                    subsection_title TEXT NOT NULL DEFAULT '',
                    question_summary TEXT NOT NULL,
                    user_answer TEXT NOT NULL DEFAULT '',
                    correct_answer TEXT NOT NULL DEFAULT '',
                    reason_short TEXT NOT NULL DEFAULT '',
                    pdf_page INTEGER,
                    book_page INTEGER,
                    confidence TEXT NOT NULL DEFAULT 'FOUND',
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def upsert_course(self, display_name: str) -> CourseRecord:
        """Insert a course by slug or return the existing course record."""
        slug = slugify_turkish(display_name)
        if not slug:
            raise ValueError("Course name must contain at least one alphanumeric character.")
        now = _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO courses (slug, display_name, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(slug) DO NOTHING
                """,
                (slug, display_name.strip(), now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, slug, display_name, created_at FROM courses WHERE slug = ?",
                (slug,),
            ).fetchone()
            assert row is not None
            return CourseRecord(
                id=row["id"],
                slug=row["slug"],
                display_name=row["display_name"],
                created_at=row["created_at"],
            )

    def get_course_by_name_or_slug(self, name: str) -> CourseRecord | None:
        """Look up a course by exact display_name, slug, or slugified name."""
        slug = slugify_turkish(name)
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, slug, display_name, created_at
                FROM courses
                WHERE slug = ? OR display_name = ?
                LIMIT 1
                """,
                (slug, name.strip()),
            ).fetchone()
            if row is None:
                return None
            return CourseRecord(
                id=row["id"],
                slug=row["slug"],
                display_name=row["display_name"],
                created_at=row["created_at"],
            )

    def list_courses_with_units(self) -> list[CourseOverview]:
        """Return all courses with their indexed units and mistake counts."""
        with self.connect() as conn:
            course_rows = conn.execute(
                "SELECT id, slug, display_name, created_at FROM courses ORDER BY display_name ASC"
            ).fetchall()
            overviews: list[CourseOverview] = []
            for crow in course_rows:
                course = CourseRecord(
                    id=crow["id"],
                    slug=crow["slug"],
                    display_name=crow["display_name"],
                    created_at=crow["created_at"],
                )
                unit_rows = conn.execute(
                    """
                    SELECT id, course_id, unit_number, slug, display_name,
                           pdf_path, pdf_sha256, page_count, chunk_count, indexed_at
                    FROM units
                    WHERE course_id = ?
                    ORDER BY COALESCE(unit_number, 999999) ASC, slug ASC
                    """,
                    (course.id,),
                ).fetchall()
                units = [
                    UnitRecord(
                        id=urow["id"],
                        course_id=urow["course_id"],
                        unit_number=urow["unit_number"],
                        slug=urow["slug"],
                        display_name=urow["display_name"],
                        pdf_path=urow["pdf_path"],
                        pdf_sha256=urow["pdf_sha256"],
                        page_count=urow["page_count"],
                        chunk_count=urow["chunk_count"],
                        indexed_at=urow["indexed_at"],
                    )
                    for urow in unit_rows
                ]
                mistake_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM mistakes WHERE course_id = ?",
                    (course.id,),
                ).fetchone()
                mistake_count = int(mistake_row["cnt"]) if mistake_row else 0
                overviews.append(
                    CourseOverview(
                        course=course,
                        units=units,
                        mistake_count=mistake_count,
                    )
                )
            return overviews

    def _delete_unit_chunks(self, conn: sqlite3.Connection, unit_id: int) -> None:
        """Explicitly remove chunks_vec, chunks_fts, and chunks rows for a unit."""
        old_chunks = conn.execute(
            """
            SELECT id, section_title, subsection_title, content_tr, content_ascii
            FROM chunks
            WHERE unit_id = ?
            """,
            (unit_id,),
        ).fetchall()

        for row in old_chunks:
            chunk_id = row["id"]
            conn.execute("DELETE FROM chunks_vec WHERE chunk_id = ?", (chunk_id,))
            conn.execute(
                """
                INSERT INTO chunks_fts(
                    chunks_fts, rowid, section_title, subsection_title, content_tr, content_ascii
                )
                VALUES ('delete', ?, ?, ?, ?, ?)
                """,
                (
                    chunk_id,
                    row["section_title"],
                    row["subsection_title"],
                    row["content_tr"],
                    row["content_ascii"],
                ),
            )

        conn.execute("DELETE FROM chunks WHERE unit_id = ?", (unit_id,))

    def replace_unit_atomic(
        self,
        course_id: int,
        unit_data: UnitInsert,
        chunks: list[ChunkInsert],
        embeddings: list[list[float]],
    ) -> tuple[UnitRecord, bool]:
        """Atomically insert or overwrite a unit with its chunks, FTS5, and vec0 rows."""
        if len(chunks) != len(embeddings):
            raise ValueError(
                f"Chunk count ({len(chunks)}) does not match embedding count ({len(embeddings)})."
            )

        indexed_at = _utc_now_iso()
        with self.connect() as conn:
            try:
                conn.execute("BEGIN")
                existing = conn.execute(
                    "SELECT id FROM units WHERE course_id = ? AND slug = ?",
                    (course_id, unit_data.slug),
                ).fetchone()

                overwritten = existing is not None
                if existing is not None:
                    unit_id = int(existing["id"])
                    self._delete_unit_chunks(conn, unit_id)
                    conn.execute(
                        """
                        UPDATE units
                        SET unit_number = ?,
                            display_name = ?,
                            pdf_path = ?,
                            pdf_sha256 = ?,
                            page_count = ?,
                            chunk_count = ?,
                            indexed_at = ?
                        WHERE id = ?
                        """,
                        (
                            unit_data.unit_number,
                            unit_data.display_name,
                            unit_data.pdf_path,
                            unit_data.pdf_sha256,
                            unit_data.page_count,
                            len(chunks),
                            indexed_at,
                            unit_id,
                        ),
                    )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO units (
                            course_id, unit_number, slug, display_name,
                            pdf_path, pdf_sha256, page_count, chunk_count, indexed_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            course_id,
                            unit_data.unit_number,
                            unit_data.slug,
                            unit_data.display_name,
                            unit_data.pdf_path,
                            unit_data.pdf_sha256,
                            unit_data.page_count,
                            len(chunks),
                            indexed_at,
                        ),
                    )
                    assert cur.lastrowid is not None
                    unit_id = int(cur.lastrowid)

                for chunk, embedding in zip(chunks, embeddings, strict=True):
                    if len(embedding) != self.embedding_dim:
                        raise ValueError(
                            f"Expected embedding dim {self.embedding_dim}, got {len(embedding)}."
                        )
                    cur = conn.execute(
                        """
                        INSERT INTO chunks (
                            unit_id, course_id, chunk_index, section_title,
                            subsection_title, block_type, pdf_page, book_page,
                            content, content_tr, content_ascii
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            unit_id,
                            course_id,
                            chunk.chunk_index,
                            chunk.section_title,
                            chunk.subsection_title,
                            chunk.block_type,
                            chunk.pdf_page,
                            chunk.book_page,
                            chunk.content,
                            chunk.content_tr,
                            chunk.content_ascii,
                        ),
                    )
                    assert cur.lastrowid is not None
                    chunk_id = int(cur.lastrowid)

                    conn.execute(
                        """
                        INSERT INTO chunks_fts (
                            rowid, section_title, subsection_title, content_tr, content_ascii
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            chunk_id,
                            chunk.section_title,
                            chunk.subsection_title,
                            chunk.content_tr,
                            chunk.content_ascii,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO chunks_vec (chunk_id, embedding) VALUES (?, ?)",
                        (chunk_id, sqlite_vec.serialize_float32(embedding)),
                    )

                conn.commit()
                unit_record = UnitRecord(
                    id=unit_id,
                    course_id=course_id,
                    unit_number=unit_data.unit_number,
                    slug=unit_data.slug,
                    display_name=unit_data.display_name,
                    pdf_path=unit_data.pdf_path,
                    pdf_sha256=unit_data.pdf_sha256,
                    page_count=unit_data.page_count,
                    chunk_count=len(chunks),
                    indexed_at=indexed_at,
                )
                return unit_record, overwritten
            except Exception:
                conn.rollback()
                raise

    def delete_unit(self, course_slug: str, unit_slug: str) -> tuple[bool, str | None]:
        """Delete a unit and all its chunks, FTS5, and vec0 rows. Returns (deleted, pdf_path)."""
        with self.connect() as conn:
            try:
                conn.execute("BEGIN")
                row = conn.execute(
                    """
                    SELECT u.id, u.pdf_path
                    FROM units u
                    JOIN courses c ON c.id = u.course_id
                    WHERE c.slug = ? AND u.slug = ?
                    """,
                    (course_slug, unit_slug),
                ).fetchone()
                if row is None:
                    conn.rollback()
                    return False, None

                unit_id = int(row["id"])
                pdf_path = str(row["pdf_path"])
                self._delete_unit_chunks(conn, unit_id)
                conn.execute("DELETE FROM units WHERE id = ?", (unit_id,))
                conn.commit()
                return True, pdf_path
            except Exception:
                conn.rollback()
                raise

    def get_page_chunks(
        self, course_id: int, unit_id: int, pdf_page: int
    ) -> list[ChunkRecord]:
        """Return all chunks on a given PDF page ordered by chunk_index."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, unit_id, course_id, chunk_index, section_title,
                       subsection_title, block_type, pdf_page, book_page,
                       content, content_tr, content_ascii
                FROM chunks
                WHERE course_id = ? AND unit_id = ? AND pdf_page = ?
                ORDER BY chunk_index ASC
                """,
                (course_id, unit_id, pdf_page),
            ).fetchall()
            return [self._row_to_chunk(row) for row in rows]

    def vector_search(
        self,
        course_id: int,
        query_vec: list[float],
        top_k: int = 25,
        exclude_block_types: tuple[str, ...] = (),
    ) -> list[ScoredChunk]:
        """Run KNN cosine search across all indexed units of a course."""
        if top_k <= 0:
            return []

        with self.connect() as conn:
            count_row = conn.execute("SELECT COUNT(*) AS cnt FROM chunks_vec").fetchone()
            total_vec_count = int(count_row["cnt"]) if count_row else 0
            if total_vec_count == 0:
                return []

            k = min(total_vec_count, max(top_k * 8, 100))
            params: list[object] = [
                sqlite_vec.serialize_float32(query_vec),
                k,
                course_id,
            ]
            block_filter = ""
            if exclude_block_types:
                placeholders = ", ".join("?" for _ in exclude_block_types)
                block_filter = f" AND c.block_type NOT IN ({placeholders})"
                params.extend(exclude_block_types)
            params.append(top_k)

            rows = conn.execute(
                f"""
                SELECT v.distance,
                       c.id, c.unit_id, c.course_id, c.chunk_index, c.section_title,
                       c.subsection_title, c.block_type, c.pdf_page, c.book_page,
                       c.content, c.content_tr, c.content_ascii,
                       u.slug AS unit_slug, u.display_name AS unit_display_name,
                       u.unit_number, u.pdf_path
                FROM chunks_vec v
                JOIN chunks c ON c.id = v.chunk_id
                JOIN units u ON u.id = c.unit_id
                WHERE v.embedding MATCH ?
                  AND v.k = ?
                  AND c.course_id = ?
                  {block_filter}
                ORDER BY v.distance ASC
                LIMIT ?
                """,
                params,
            ).fetchall()

            return [
                ScoredChunk(
                    chunk=self._row_to_chunk(row),
                    unit_slug=row["unit_slug"],
                    unit_display_name=row["unit_display_name"],
                    unit_number=row["unit_number"],
                    pdf_path=row["pdf_path"],
                    score=1.0 - float(row["distance"]),
                    distance=float(row["distance"]),
                )
                for row in rows
            ]

    def fts_search(
        self,
        course_id: int,
        fts_query: str,
        top_k: int = 25,
        exclude_block_types: tuple[str, ...] = (),
    ) -> list[ScoredChunk]:
        """Run BM25 full-text search across all indexed units of a course."""
        if top_k <= 0 or not fts_query.strip():
            return []

        with self.connect() as conn:
            params: list[object] = [fts_query, course_id]
            block_filter = ""
            if exclude_block_types:
                placeholders = ", ".join("?" for _ in exclude_block_types)
                block_filter = f" AND c.block_type NOT IN ({placeholders})"
                params.extend(exclude_block_types)
            params.append(top_k)

            rows = conn.execute(
                f"""
                SELECT bm25(chunks_fts) AS bm25_rank,
                       c.id, c.unit_id, c.course_id, c.chunk_index, c.section_title,
                       c.subsection_title, c.block_type, c.pdf_page, c.book_page,
                       c.content, c.content_tr, c.content_ascii,
                       u.slug AS unit_slug, u.display_name AS unit_display_name,
                       u.unit_number, u.pdf_path
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN units u ON u.id = c.unit_id
                WHERE chunks_fts MATCH ?
                  AND c.course_id = ?
                  {block_filter}
                ORDER BY bm25_rank ASC
                LIMIT ?
                """,
                params,
            ).fetchall()

            return [
                ScoredChunk(
                    chunk=self._row_to_chunk(row),
                    unit_slug=row["unit_slug"],
                    unit_display_name=row["unit_display_name"],
                    unit_number=row["unit_number"],
                    pdf_path=row["pdf_path"],
                    score=-float(row["bm25_rank"]),
                    distance=None,
                )
                for row in rows
            ]

    @staticmethod
    def _row_to_chunk(row: sqlite3.Row) -> ChunkRecord:
        return ChunkRecord(
            id=int(row["id"]),
            unit_id=int(row["unit_id"]),
            course_id=int(row["course_id"]),
            chunk_index=int(row["chunk_index"]),
            section_title=str(row["section_title"]),
            subsection_title=str(row["subsection_title"]),
            block_type=str(row["block_type"]),
            pdf_page=int(row["pdf_page"]),
            book_page=int(row["book_page"]) if row["book_page"] is not None else None,
            content=str(row["content"]),
            content_tr=str(row["content_tr"]),
            content_ascii=str(row["content_ascii"]),
        )
