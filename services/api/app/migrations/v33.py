import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4


def _repair_directory(connection: sqlite3.Connection, timestamp: str) -> None:
    # The legacy expansion path used 1 for every chapter, even when its
    # rolling plan referenced a different volume in the same project.
    connection.execute(
        """
        UPDATE chapters AS c SET volume_number = v.volume_number
        FROM rolling_chapter_plans r JOIN volume_plans v
          ON v.id = r.volume_plan_id AND v.project_id = r.project_id
        WHERE c.volume_id IS NULL AND c.project_id = r.project_id
          AND c.chapter_number = r.chapter_number AND c.volume_number != v.volume_number
        """
    )
    missing = connection.execute(
        """
        SELECT DISTINCT c.project_id, c.volume_number, json_extract(p.content_json, '$.title')
        FROM chapters c
        LEFT JOIN manuscript_volumes v
          ON v.project_id = c.project_id AND v.volume_number = c.volume_number
        LEFT JOIN volume_plans p
          ON p.project_id = c.project_id AND p.volume_number = c.volume_number
        WHERE c.volume_id IS NULL AND v.id IS NULL
        ORDER BY c.project_id, c.volume_number
        """
    ).fetchall()
    for project_id, number, title in missing:
        connection.execute(
            """
            INSERT INTO manuscript_volumes (
                id, project_id, volume_number, title, sort_key, revision, created_at, updated_at
            )
            SELECT ?, ?, ?, ?, COALESCE(MAX(sort_key), 0) + 1024, 0, ?, ?
            FROM manuscript_volumes WHERE project_id = ?
            """,
            (
                str(uuid4()),
                project_id,
                number,
                title or f"第{number}卷",
                timestamp,
                timestamp,
                project_id,
            ),
        )
    connection.execute(
        """
        UPDATE chapters SET volume_id = (
            SELECT id FROM manuscript_volumes v
            WHERE v.project_id = chapters.project_id AND v.volume_number = chapters.volume_number
        ) WHERE volume_id IS NULL
        """
    )
    # Keep the relative order of manually moved chapters. Use the chapter number
    # only for rows that never received a directory position.
    connection.execute(
        """
        WITH damaged AS (
            SELECT volume_id FROM chapters
            WHERE deleted_at IS NULL GROUP BY volume_id
            HAVING MIN(sort_key) <= 0 OR COUNT(*) != COUNT(DISTINCT sort_key)
        ), positions AS MATERIALIZED (
            SELECT id, 1024 * ROW_NUMBER() OVER (
                PARTITION BY volume_id
                ORDER BY CASE WHEN sort_key > 0 THEN sort_key ELSE chapter_number * 1024 END,
                         chapter_number
            ) AS position
            FROM chapters WHERE deleted_at IS NULL AND volume_id IN (SELECT volume_id FROM damaged)
        )
        UPDATE chapters SET sort_key = positions.position FROM positions
        WHERE chapters.id = positions.id AND chapters.sort_key != positions.position
        """
    )
    connection.execute(
        "UPDATE chapters SET sort_key = chapter_number * 1024 "
        "WHERE deleted_at IS NOT NULL AND sort_key <= 0"
    )


def _repair_versions(connection: sqlite3.Connection) -> None:
    # As in v14, snapshot the current manuscript only where no canonical history
    # exists. Never replace an author's save or approval with a synthetic version.
    rows = connection.execute(
        """
        SELECT c.id, c.revision, c.content, c.updated_at FROM chapters c
        WHERE NOT EXISTS (
            SELECT 1 FROM chapter_versions v WHERE v.chapter_id = c.id AND v.is_candidate = 0
        )
        """
    )
    for chapter_id, revision, content, updated_at in rows:
        connection.execute(
            """
            INSERT INTO chapter_versions (
                id, chapter_id, version_number, chapter_revision, content,
                content_sha256, source, is_candidate, created_at
            )
            SELECT ?, ?, COALESCE(MAX(version_number), 0) + 1, ?, ?, ?, 'initial', 0, ?
            FROM chapter_versions WHERE chapter_id = ?
            """,
            (
                str(uuid4()),
                chapter_id,
                revision,
                content,
                sha256(content.encode()).hexdigest(),
                updated_at,
                chapter_id,
            ),
        )


def upgrade(connection: sqlite3.Connection, _schema: str) -> None:
    timestamp = datetime.now(UTC).isoformat()
    columns = {row[1] for row in connection.execute("PRAGMA table_info(chapters)")}
    # Early text-only databases have no project ownership or directory columns.
    if {"project_id", "volume_number", "chapter_number", "revision", "updated_at"} <= columns:
        # Only the isolated staging copy is open. Keep all write guards installed
        # and restore the exact trash markers in the same transaction before publish.
        trash = connection.execute(
            """
            DELETE FROM project_trash WHERE project_id IN (
                SELECT project_id FROM chapters c
                WHERE volume_id IS NULL OR sort_key <= 0 OR NOT EXISTS (
                    SELECT 1 FROM chapter_versions v WHERE v.chapter_id = c.id AND v.is_candidate = 0
                )
                UNION
                SELECT project_id FROM chapters WHERE deleted_at IS NULL
                GROUP BY project_id, volume_id, sort_key HAVING COUNT(*) > 1
                UNION
                SELECT p.project_id FROM writing_pattern_adaptation_proposals p
                JOIN jobs j ON j.id = p.job_id WHERE p.result_state = 'pending'
                  AND j.state IN ('failed', 'cancelled', 'interrupted')
            ) RETURNING rowid, project_id, trashed_at, trash_token
            """
        ).fetchall()
        _repair_directory(connection, timestamp)
        _repair_versions(connection)
        # Old workers could leave a proposal pending after its job terminated.
        connection.execute(
            """
            UPDATE writing_pattern_adaptation_proposals AS p
            SET result_state = 'invalid', stale_reason = 'generation_stopped', updated_at = ?
            FROM jobs j WHERE j.id = p.job_id AND p.result_state = 'pending'
                AND j.state IN ('failed', 'cancelled', 'interrupted')
            """,
            (timestamp,),
        )
        connection.executemany(
            "INSERT INTO project_trash(rowid, project_id, trashed_at, trash_token) "
            "VALUES (?, ?, ?, ?)",
            trash,
        )
    connection.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
        (33, "repair_manuscript_chapters", timestamp),
    )
