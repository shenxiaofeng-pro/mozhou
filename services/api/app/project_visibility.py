"""Project ownership and database-enforced recycle-bin write isolation.

Only ownership (direct project_id, or CASCADE parentage) is followed. Provenance
SET NULL links do not make global source material belong to an author project.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

if TYPE_CHECKING:
    from app.database import Database

TRASH_ERROR = "project_trashed"
TRASH_MESSAGE = "作品已在回收站，请先恢复作品后继续操作"


def identifier(value: str) -> str:
    if re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", value) is None:
        raise ValueError("Invalid database schema identifier")
    return f'"{value}"'


@dataclass(frozen=True)
class Ownership:
    column: str
    parent_table: str | None = None
    parent_column: str = "id"
    parent: Ownership | None = None

    def expression(self, alias: str = "row", depth: int = 0) -> str:
        value = f"{identifier(alias)}.{identifier(self.column)}"
        if self.parent_table is None or self.parent is None:
            return value
        parent_alias = f"owner_{depth}"
        return (
            f"(SELECT {self.parent.expression(parent_alias, depth + 1)} "
            f"FROM {identifier(self.parent_table)} AS {identifier(parent_alias)} "
            f"WHERE {identifier(parent_alias)}.{identifier(self.parent_column)}={value})"
        )


_ownership_cache: dict[tuple[tuple[str, str], ...], dict[str, Ownership]] = {}


def project_ownership(connection: sqlite3.Connection) -> dict[str, Ownership]:
    schema = tuple(
        (str(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
        )
    )
    if schema in _ownership_cache:
        return _ownership_cache[schema].copy()
    owners: dict[str, Ownership] = {}
    foreign_keys: dict[str, list[sqlite3.Row]] = {}
    for table, _sql in schema:
        if table == "project_trash" or table.startswith("sqlite_"):
            continue
        columns = {
            str(row[1]) for row in connection.execute(f"PRAGMA table_info({identifier(table)})")
        }
        if table == "projects":
            owners[table] = Ownership("id")
        elif "project_id" in columns:
            owners[table] = Ownership("project_id")
        foreign_keys[table] = list(
            connection.execute(f"PRAGMA foreign_key_list({identifier(table)})")
        )
    while True:
        added: dict[str, Ownership] = {}
        for table, keys in foreign_keys.items():
            if table in owners:
                continue
            for key in keys:
                parent_table, column, parent_column, on_delete = (
                    str(key[2]),
                    str(key[3]),
                    str(key[4]),
                    str(key[6]),
                )
                if on_delete == "CASCADE" and parent_table in owners:
                    added[table] = Ownership(
                        column, parent_table, parent_column, owners[parent_table]
                    )
                    break
        if not added:
            break
        owners.update(added)
    # The cache contains schema metadata only, never novel text or project IDs.
    if len(_ownership_cache) >= 16:
        _ownership_cache.clear()
    _ownership_cache[schema] = owners
    return owners.copy()


def owned_tables(connection: sqlite3.Connection) -> dict[str, str]:
    return {table: owner.expression() for table, owner in project_ownership(connection).items()}


def visible_project_clause(connection: sqlite3.Connection) -> str:
    """Allow readback while constructing pre-v32 migration/restore fixtures.

    A current-version database missing its trash table is corruption, never an
    instruction to silently expose projects. Normal startup migrates first.
    """
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_trash'"
    ).fetchone() is not None:
        return "NOT EXISTS (SELECT 1 FROM project_trash WHERE project_id=projects.id)"
    if connection.execute("PRAGMA user_version").fetchone()[0] >= 32:
        raise sqlite3.OperationalError("no such table: project_trash")
    return "1=1"


def install_project_trash_write_guards(connection: sqlite3.Connection) -> None:
    for table, owner in project_ownership(connection).items():
        for operation, aliases in (
            ("INSERT", ("NEW",)),
            ("UPDATE", ("OLD", "NEW")),
            ("DELETE", ("OLD",)),
        ):
            conditions = " OR ".join(
                f"EXISTS (SELECT 1 FROM project_trash WHERE project_id={owner.expression(alias)})"
                for alias in aliases
            )
            connection.execute(
                f"CREATE TRIGGER {identifier(f'project_trash_{table}_{operation.lower()}')} "
                f"BEFORE {operation} ON {identifier(table)} WHEN {conditions} "
                f"BEGIN SELECT RAISE(ABORT, '{TRASH_ERROR}'); END"
            )


def _resource_ids(value: object) -> set[str]:
    result: set[str] = set()
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            for key, item in current.items():
                if isinstance(key, str) and key.endswith("_ids") and isinstance(item, list):
                    for resource_id in item:
                        try:
                            result.add(str(UUID(str(resource_id))))
                        except ValueError:
                            pass
                if isinstance(item, (dict, list)):
                    pending.append(item)
                elif isinstance(key, str) and (key == "id" or key.endswith("_id")):
                    try:
                        result.add(str(UUID(str(item))))
                    except ValueError:
                        pass
        elif isinstance(current, list):
            pending.extend(current)
    return result


def _reject_trashed_resources(database: Database, resource_ids: set[str]) -> None:
    if not resource_ids:
        return
    with database.connect() as connection:
        if connection.execute("SELECT 1 FROM project_trash LIMIT 1").fetchone() is None:
            return
        owners = project_ownership(connection)
        for offset in range(0, len(resource_ids), 100):
            batch = sorted(resource_ids)[offset : offset + 100]
            placeholders = ",".join("?" for _ in batch)
            for table, owner in owners.items():
                columns = {
                    str(row[1])
                    for row in connection.execute(f"PRAGMA table_info({identifier(table)})")
                }
                if "id" not in columns:
                    continue
                if (
                    connection.execute(
                        f"SELECT 1 FROM {identifier(table)} AS row "
                        f"WHERE row.id IN ({placeholders}) AND EXISTS "
                        f"(SELECT 1 FROM project_trash WHERE project_id={owner.expression()}) LIMIT 1",
                        batch,
                    ).fetchone()
                    is not None
                ):
                    raise HTTPException(status_code=409, detail=TRASH_MESSAGE)


async def require_visible_project(request: Request) -> None:
    """Resolve child-resource ownership after routing, including body/query IDs.

    Archive import deliberately creates a new project and is not an operation on
    IDs contained in an old archive. Database triggers remain the write barrier.
    """
    route = str(getattr(request.scope.get("route"), "path", ""))
    if (
        not route.startswith("/api/")
        or route.startswith("/api/project-trash")
        or route in {"/api/projects/{project_id}/trash", "/api/projects/{project_id}/trash-impact"}
        or route == "/api/project-imports"
    ):
        return
    resource_ids = _resource_ids(dict(request.path_params))
    resource_ids.update(_resource_ids(dict(request.query_params)))
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and (
        request.headers.get("content-type", "").split(";")[0] == "application/json"
    ):
        try:
            resource_ids.update(_resource_ids(await request.json()))
        except json.JSONDecodeError, UnicodeDecodeError:
            # Existing request validation produces the normal sanitized 422.
            pass
    await run_in_threadpool(
        _reject_trashed_resources, request.app.state.repository.database, resource_ids
    )
