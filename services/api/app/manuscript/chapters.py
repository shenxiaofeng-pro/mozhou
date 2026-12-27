from sqlite3 import Connection

from app.models import (
    ChapterStatus,
    ChapterVersionSource,
    CreateChapterRequest,
    RollingChapterPlanContent,
)
from app.review.repository import ReviewRepository


def insert_chapter(
    connection: Connection,
    *,
    chapter_id: str,
    project_id: str,
    volume_id: str,
    volume_number: int,
    chapter_number: int,
    title: str,
    timestamp: str,
    brief: CreateChapterRequest | RollingChapterPlanContent | None = None,
    content: str = "",
    source_id: str | None = None,
    sort_key: int | None = None,
) -> None:
    """Create a directory entry and its first canonical version in one transaction."""
    if sort_key is None:
        sort_key = int(
            connection.execute(
                "SELECT COALESCE(MAX(sort_key), 0) + 1024 FROM chapters "
                "WHERE volume_id = ? AND deleted_at IS NULL",
                (volume_id,),
            ).fetchone()[0]
        )
    connection.execute(
        """
        INSERT INTO chapters (
            id, project_id, volume_id, volume_number, chapter_number,
            sort_key, title, content, reader_promise, opening_hook,
            state_change, emotional_payoff, ending_cliffhanger,
            status, revision, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            chapter_id,
            project_id,
            volume_id,
            volume_number,
            chapter_number,
            sort_key,
            title,
            content,
            brief.reader_promise if brief else "",
            brief.opening_hook if brief else "",
            brief.state_change if brief else "",
            brief.emotional_payoff if brief else "",
            brief.ending_cliffhanger if brief else "",
            ChapterStatus.DRAFTED.value if content.strip() else ChapterStatus.PLANNED.value,
            timestamp,
        ),
    )
    ReviewRepository.append_chapter_version(
        connection,
        chapter_id=chapter_id,
        chapter_revision=0,
        content=content,
        source=ChapterVersionSource.INITIAL,
        source_id=source_id,
        created_at=timestamp,
    )
