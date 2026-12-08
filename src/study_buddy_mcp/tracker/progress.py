"""Mistake tracking and study progress reporting module."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from study_buddy_mcp.config import Settings
from study_buddy_mcp.ingestion.turkish_text import ascii_fold_turkish, slugify_turkish
from study_buddy_mcp.retrieval.store import StudyBuddyStore


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_topic(section_title: str, subsection_title: str) -> tuple[str, str]:
    return (
        ascii_fold_turkish(section_title).strip(),
        ascii_fold_turkish(subsection_title).strip(),
    )


class MistakeLogResult(BaseModel):
    mistake_id: int
    course_name: str
    unit_name: str
    section_title: str
    subsection_title: str
    topic_mistake_count: int
    unit_mistake_count: int
    is_recurring_weakness: bool
    warning_message: str = ""
    created_at: str


class CourseProgressSummary(BaseModel):
    course_name: str
    course_slug: str
    indexed_units: list[str] = Field(default_factory=list)
    mistake_count: int = 0


class WeakTopicEntry(BaseModel):
    course_name: str
    unit_name: str
    section_title: str
    subsection_title: str
    mistake_count: int
    last_mistake_at: str


class WeakUnitEntry(BaseModel):
    course_name: str
    unit_name: str
    mistake_count: int
    last_mistake_at: str


class RecentMistakeEntry(BaseModel):
    id: int
    course_name: str
    unit_name: str
    section_title: str
    subsection_title: str
    question_summary: str
    user_answer: str
    correct_answer: str
    reason_short: str
    pdf_page: int | None
    book_page: int | None
    confidence: str
    created_at: str


class ProgressReport(BaseModel):
    courses_summary: list[CourseProgressSummary] = Field(default_factory=list)
    weak_topics: list[WeakTopicEntry] = Field(default_factory=list)
    weak_units: list[WeakUnitEntry] = Field(default_factory=list)
    recent_mistakes: list[RecentMistakeEntry] = Field(default_factory=list)


def log_mistake(
    store: StudyBuddyStore,
    settings: Settings,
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
) -> MistakeLogResult:
    """Record an analyzed wrong answer and compute recurring weakness telemetry."""
    course = store.get_course_by_name_or_slug(course_name)
    if course is None:
        course = store.upsert_course(course_name)

    unit_slug = slugify_turkish(unit_name) if unit_name else ""
    created_at = _utc_now_iso()

    with store.connect() as conn:
        unit_row = None
        if unit_slug or unit_name.strip():
            unit_row = conn.execute(
                """
                SELECT id, display_name
                FROM units
                WHERE course_id = ? AND (slug = ? OR display_name = ?)
                LIMIT 1
                """,
                (course.id, unit_slug, unit_name.strip()),
            ).fetchone()

        unit_id = int(unit_row["id"]) if unit_row is not None else None
        resolved_unit_name = str(unit_row["display_name"]) if unit_row is not None else unit_name.strip()

        cur = conn.execute(
            """
            INSERT INTO mistakes (
                course_id, unit_id, section_title, subsection_title,
                question_summary, user_answer, correct_answer, reason_short,
                pdf_page, book_page, confidence, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                course.id,
                unit_id,
                section_title.strip(),
                subsection_title.strip(),
                question_summary.strip(),
                user_answer.strip(),
                correct_answer.strip(),
                reason_short.strip(),
                pdf_page,
                book_page,
                confidence.strip() or "FOUND",
                created_at,
            ),
        )
        assert cur.lastrowid is not None
        mistake_id = int(cur.lastrowid)
        conn.commit()

        target_topic = _normalize_topic(section_title, subsection_title)
        topic_mistake_count = 0
        if target_topic != ("", ""):
            rows = conn.execute(
                "SELECT section_title, subsection_title FROM mistakes WHERE course_id = ?",
                (course.id,),
            ).fetchall()
            topic_mistake_count = sum(
                1
                for r in rows
                if _normalize_topic(str(r["section_title"]), str(r["subsection_title"]))
                == target_topic
            )

        unit_mistake_count = 0
        if unit_id is not None:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM mistakes WHERE course_id = ? AND unit_id = ?",
                (course.id, unit_id),
            ).fetchone()
            unit_mistake_count = int(cnt_row["cnt"]) if cnt_row else 0

    topic_triggered = topic_mistake_count >= settings.repeat_topic_threshold
    unit_triggered = unit_mistake_count >= settings.repeat_unit_threshold
    is_recurring = topic_triggered or unit_triggered

    warning_message = ""
    if topic_triggered:
        topic_label = subsection_title.strip() or section_title.strip()
        warning_message = (
            f"Bu konuda {topic_mistake_count}. yanlışın ({topic_label}) — tekrar etmeni öneririm."
        )
    elif unit_triggered:
        unit_label = resolved_unit_name or "bu ünite"
        warning_message = (
            f"Bu ünitede {unit_mistake_count}. yanlışın ({unit_label}) — üniteyi tekrar etmeni öneririm."
        )

    return MistakeLogResult(
        mistake_id=mistake_id,
        course_name=course.display_name,
        unit_name=resolved_unit_name,
        section_title=section_title.strip(),
        subsection_title=subsection_title.strip(),
        topic_mistake_count=topic_mistake_count,
        unit_mistake_count=unit_mistake_count,
        is_recurring_weakness=is_recurring,
        warning_message=warning_message,
        created_at=created_at,
    )


def get_progress_report(
    store: StudyBuddyStore,
    course_name: str | None = None,
    days: int | None = None,
) -> ProgressReport:
    """Aggregate study progress, weak topics, weak units, and recent mistakes."""
    overviews = store.list_courses_with_units()

    target_course_id: int | None = None
    if course_name:
        course = store.get_course_by_name_or_slug(course_name)
        if course is None:
            return ProgressReport()
        target_course_id = course.id
        overviews = [o for o in overviews if o.course.id == target_course_id]

    cutoff_iso: str | None = None
    if days is not None:
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    where_clauses: list[str] = []
    params: list[object] = []
    if target_course_id is not None:
        where_clauses.append("m.course_id = ?")
        params.append(target_course_id)
    if cutoff_iso is not None:
        where_clauses.append("m.created_at >= ?")
        params.append(cutoff_iso)

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    with store.connect() as conn:
        mistake_rows = conn.execute(
            f"""
            SELECT m.id,
                   m.course_id,
                   c.display_name AS course_name,
                   COALESCE(u.display_name, '') AS unit_name,
                   m.section_title,
                   m.subsection_title,
                   m.question_summary,
                   m.user_answer,
                   m.correct_answer,
                   m.reason_short,
                   m.pdf_page,
                   m.book_page,
                   m.confidence,
                   m.created_at
            FROM mistakes m
            JOIN courses c ON c.id = m.course_id
            LEFT JOIN units u ON u.id = m.unit_id
            {where_sql}
            ORDER BY m.created_at DESC, m.id DESC
            """,
            params,
        ).fetchall()

    course_mistake_counts: dict[int, int] = {}
    topic_groups: dict[tuple[int, str, str], dict[str, object]] = {}
    unit_groups: dict[tuple[int, str], dict[str, object]] = {}

    for row in mistake_rows:
        cid = int(row["course_id"])
        cname = str(row["course_name"])
        uname = str(row["unit_name"])
        sec = str(row["section_title"])
        sub = str(row["subsection_title"])
        created = str(row["created_at"])

        course_mistake_counts[cid] = course_mistake_counts.get(cid, 0) + 1

        norm_sec, norm_sub = _normalize_topic(sec, sub)
        tkey = (cid, norm_sec, norm_sub)
        if tkey not in topic_groups:
            topic_groups[tkey] = {
                "course_name": cname,
                "unit_name": uname,
                "section_title": sec,
                "subsection_title": sub,
                "mistake_count": 1,
                "last_mistake_at": created,
            }
        else:
            topic_groups[tkey]["mistake_count"] = int(topic_groups[tkey]["mistake_count"]) + 1
            if created > str(topic_groups[tkey]["last_mistake_at"]):
                topic_groups[tkey]["last_mistake_at"] = created

        if uname:
            ukey = (cid, uname)
            if ukey not in unit_groups:
                unit_groups[ukey] = {
                    "course_name": cname,
                    "unit_name": uname,
                    "mistake_count": 1,
                    "last_mistake_at": created,
                }
            else:
                unit_groups[ukey]["mistake_count"] = int(unit_groups[ukey]["mistake_count"]) + 1
                if created > str(unit_groups[ukey]["last_mistake_at"]):
                    unit_groups[ukey]["last_mistake_at"] = created

    courses_summary = [
        CourseProgressSummary(
            course_name=o.course.display_name,
            course_slug=o.course.slug,
            indexed_units=[u.display_name for u in o.units],
            mistake_count=course_mistake_counts.get(o.course.id, 0),
        )
        for o in overviews
    ]

    weak_topics = [
        WeakTopicEntry(**entry)  # type: ignore[arg-type]
        for entry in sorted(
            topic_groups.values(),
            key=lambda e: (int(e["mistake_count"]), str(e["last_mistake_at"])),
            reverse=True,
        )
    ]

    weak_units = [
        WeakUnitEntry(**entry)  # type: ignore[arg-type]
        for entry in sorted(
            unit_groups.values(),
            key=lambda e: (int(e["mistake_count"]), str(e["last_mistake_at"])),
            reverse=True,
        )
    ]

    recent_mistakes = [
        RecentMistakeEntry(
            id=int(r["id"]),
            course_name=str(r["course_name"]),
            unit_name=str(r["unit_name"]),
            section_title=str(r["section_title"]),
            subsection_title=str(r["subsection_title"]),
            question_summary=str(r["question_summary"]),
            user_answer=str(r["user_answer"]),
            correct_answer=str(r["correct_answer"]),
            reason_short=str(r["reason_short"]),
            pdf_page=int(r["pdf_page"]) if r["pdf_page"] is not None else None,
            book_page=int(r["book_page"]) if r["book_page"] is not None else None,
            confidence=str(r["confidence"]),
            created_at=str(r["created_at"]),
        )
        for r in mistake_rows[:10]
    ]

    return ProgressReport(
        courses_summary=courses_summary,
        weak_topics=weak_topics,
        weak_units=weak_units,
        recent_mistakes=recent_mistakes,
    )
