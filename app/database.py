"""Persistência das análises em SQLite."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AnalysisStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS repositories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    owner TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL,
                    UNIQUE(source_type, source_url)
                );
                CREATE TABLE IF NOT EXISTS analysis_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    repository_id INTEGER NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
                    branch TEXT NOT NULL DEFAULT '',
                    commit_sha TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    markdown TEXT NOT NULL,
                    openapi_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_analysis_source_commit
                    ON analysis_runs(repository_id, commit_sha);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def find_cached(self, source: dict[str, Any]) -> dict[str, Any] | None:
        if not source.get("commit_sha"):
            return None
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT a.*, r.source_type, r.source_url, r.owner, r.name
                FROM analysis_runs a
                JOIN repositories r ON r.id = a.repository_id
                WHERE r.source_type = ? AND r.source_url = ? AND a.commit_sha = ?
                ORDER BY a.id DESC LIMIT 1
                """,
                (source.get("type"), source.get("url"), source.get("commit_sha")),
            ).fetchone()
        return self._row(row) if row else None

    def save(
        self,
        source: dict[str, Any],
        summary: dict[str, Any],
        markdown: str,
        openapi: dict[str, Any],
        warnings: list[str],
    ) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO repositories(source_type, source_url, owner, name)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source_type, source_url) DO UPDATE SET
                    owner = excluded.owner, name = excluded.name
                """,
                (
                    source.get("type", "github"),
                    source.get("url", ""),
                    source.get("owner", ""),
                    source.get("repository", "repositorio"),
                ),
            )
            repository_id = connection.execute(
                "SELECT id FROM repositories WHERE source_type = ? AND source_url = ?",
                (source.get("type", "github"), source.get("url", "")),
            ).fetchone()[0]
            cursor = connection.execute(
                """
                INSERT INTO analysis_runs(
                    repository_id, branch, commit_sha, status, created_at,
                    summary_json, markdown, openapi_json, warnings_json
                ) VALUES (?, ?, ?, 'completed', ?, ?, ?, ?, ?)
                """,
                (
                    repository_id,
                    source.get("branch", ""),
                    source.get("commit_sha", ""),
                    datetime.now(timezone.utc).isoformat(),
                    json.dumps(summary, ensure_ascii=False),
                    markdown,
                    json.dumps(openapi, ensure_ascii=False),
                    json.dumps(warnings, ensure_ascii=False),
                ),
            )
            analysis_id = int(cursor.lastrowid)
        result = self.get(analysis_id)
        assert result is not None
        return result

    def get(self, analysis_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT a.*, r.source_type, r.source_url, r.owner, r.name
                FROM analysis_runs a
                JOIN repositories r ON r.id = a.repository_id
                WHERE a.id = ?
                """,
                (analysis_id,),
            ).fetchone()
        return self._row(row) if row else None

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT a.id, a.branch, a.commit_sha, a.status, a.created_at,
                       r.source_type, r.source_url, r.owner, r.name
                FROM analysis_runs a
                JOIN repositories r ON r.id = a.repository_id
                ORDER BY a.id DESC LIMIT ?
                """,
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete(self, analysis_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM analysis_runs WHERE id = ?", (analysis_id,))
            return cursor.rowcount > 0

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "source": {
                "type": row["source_type"],
                "url": row["source_url"],
                "owner": row["owner"],
                "repository": row["name"],
                "branch": row["branch"],
                "commit_sha": row["commit_sha"],
            },
            "summary": json.loads(row["summary_json"]),
            "markdown": row["markdown"],
            "openapi": json.loads(row["openapi_json"]),
            "warnings": json.loads(row["warnings_json"]),
        }
