from datetime import UTC, datetime
from sqlite3 import Connection

from app.project_trash.schema import PROJECT_TRASH_SCHEMA_SQL
from app.project_visibility import install_project_trash_write_guards


def upgrade(connection: Connection, _schema: str) -> None:
    """Keep novel contents in place while adding an explicit trash lifecycle."""

    connection.executescript(PROJECT_TRASH_SCHEMA_SQL)
    install_project_trash_write_guards(connection)
    connection.execute(
        "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
        (32, "project_trash", datetime.now(UTC).isoformat()),
    )
