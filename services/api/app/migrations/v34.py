import sqlite3
from datetime import UTC, datetime

from app.canon_reconciliation.schema import (
    AUTHOR_PREFERENCE_CANDIDATES_SQL,
    CANON_DELTA_CANDIDATES_SQL,
)


def upgrade(connection: sqlite3.Connection, _schema: str) -> None:
    """Rebuild the two CHECK constraints on the isolated migration copy."""
    connection.commit()
    connection.execute("PRAGMA foreign_keys=OFF")
    try:
        with connection:
            connection.execute("BEGIN")
            for table, definition in (
                ("canon_delta_candidates", CANON_DELTA_CANDIDATES_SQL),
                ("author_preference_candidates", AUTHOR_PREFERENCE_CANDIDATES_SQL),
            ):
                current = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if "'skipped'" in current[0]:
                    continue  # New databases already use the current definitions.
                # Restore indexes and the trash guards after copying even trashed rows.
                objects = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE tbl_name=? "
                    "AND type IN ('index', 'trigger') AND sql IS NOT NULL",
                    (table,),
                ).fetchall()
                connection.execute(f"CREATE TEMP TABLE saved AS SELECT rowid, * FROM {table}")
                connection.execute(f"DROP TABLE {table}")
                connection.execute(definition)
                columns = [r[1] for r in connection.execute(f"PRAGMA table_info({table})")]
                connection.execute(
                    f"INSERT INTO {table}(rowid, {', '.join(columns)}) SELECT * FROM saved"
                )
                connection.execute("DROP TABLE temp.saved")
                for (sql,) in objects:
                    connection.execute(sql)
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("v34 candidate migration failed")
            connection.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (34, "skippable_chapter_feedback", datetime.now(UTC).isoformat()),
            )
    finally:
        connection.execute("PRAGMA foreign_keys=ON")
