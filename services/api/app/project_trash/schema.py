PROJECT_TRASH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS project_trash (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    trashed_at TEXT NOT NULL,
    trash_token TEXT NOT NULL UNIQUE CHECK(length(trash_token) = 36)
);
CREATE INDEX IF NOT EXISTS idx_project_trash_created
ON project_trash(trashed_at DESC, project_id);
"""
