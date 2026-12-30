"""Persistent SQLite state store for MACQAS (strictly CR_09-compliant: zero raw source/tokens)."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

DISALLOWED_PERSIST_KEYS = frozenset(
    {
        "raw_files",
        "file_contents",
        "rendered_diff",
        "patch",
        "github_access_token",
        "llm_api_key",
        "github_token",
        "github_webhook_secret",
    }
)


def _assert_no_forbidden_keys(payload: dict[str, Any]) -> None:
    """Defense-in-depth CR_09/CR_06 guard ensuring raw diffs/source/secrets are never persisted."""
    for key in DISALLOWED_PERSIST_KEYS:
        if key in payload and payload[key]:
            raise ValueError(f"Refusing to persist forbidden sensitive/raw field '{key}' (CR_09).")


class SQLiteStateStore:
    """Thread-safe SQLite backend persisting sanitized repo profiles, scrubbed audits, and webhook logs."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @property
    def db_path(self) -> str:
        return self._db_path

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS initialized_repos (
                    repo_key TEXT NOT NULL,
                    branch TEXT NOT NULL,
                    repo_full_name TEXT NOT NULL,
                    initialized_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (repo_key, branch)
                );

                CREATE TABLE IF NOT EXISTS consensus_audits (
                    audit_id TEXT PRIMARY KEY,
                    repo_key TEXT NOT NULL,
                    pr_number INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audits_repo_created
                    ON consensus_audits (repo_key, created_at DESC);

                CREATE TABLE IF NOT EXISTS webhook_events (
                    event_id TEXT PRIMARY KEY,
                    repo_key TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_time
                    ON webhook_events (timestamp DESC);

                CREATE TABLE IF NOT EXISTS benchmark_runs (
                    run_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    target_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_benchmarks_created
                    ON benchmark_runs (created_at DESC);
                """
            )
            self._conn.commit()

    def upsert_repo_profile(
        self,
        repo_full_name: str,
        branch: str,
        initialized_at: str,
        payload: dict[str, Any],
    ) -> None:
        _assert_no_forbidden_keys(payload)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO initialized_repos (repo_key, branch, repo_full_name, initialized_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(repo_key, branch) DO UPDATE SET
                    repo_full_name = excluded.repo_full_name,
                    initialized_at = excluded.initialized_at,
                    payload_json = excluded.payload_json
                """,
                (
                    repo_full_name.lower(),
                    branch,
                    repo_full_name,
                    initialized_at,
                    json.dumps(payload),
                ),
            )
            self._conn.commit()

    def get_repo_profile(
        self,
        repo_full_name: str,
        branch: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            if branch:
                row = self._conn.execute(
                    "SELECT payload_json FROM initialized_repos WHERE repo_key = ? AND branch = ?",
                    (repo_full_name.lower(), branch),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT payload_json FROM initialized_repos
                    WHERE repo_key = ?
                    ORDER BY initialized_at DESC
                    LIMIT 1
                    """,
                    (repo_full_name.lower(),),
                ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def list_repo_profiles(self, repo_full_name: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if repo_full_name:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM initialized_repos
                    WHERE repo_key = ?
                    ORDER BY initialized_at DESC
                    """,
                    (repo_full_name.lower(),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload_json FROM initialized_repos ORDER BY initialized_at DESC"
                ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def delete_repo_profile(
        self,
        repo_full_name: str,
        branch: str | None = None,
    ) -> int:
        with self._lock:
            if branch:
                cur = self._conn.execute(
                    "DELETE FROM initialized_repos WHERE repo_key = ? AND branch = ?",
                    (repo_full_name.lower(), branch),
                )
            else:
                cur = self._conn.execute(
                    "DELETE FROM initialized_repos WHERE repo_key = ?",
                    (repo_full_name.lower(),),
                )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def upsert_audit(
        self,
        audit_id: str,
        repo_full_name: str,
        pr_number: int,
        created_at: str,
        payload: dict[str, Any],
    ) -> None:
        _assert_no_forbidden_keys(payload)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO consensus_audits (audit_id, repo_key, pr_number, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(audit_id) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (
                    audit_id,
                    repo_full_name.lower(),
                    pr_number,
                    created_at,
                    json.dumps(payload),
                ),
            )
            self._conn.commit()

    def get_audit(self, audit_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM consensus_audits WHERE audit_id = ?",
                (audit_id,),
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def list_audits(
        self,
        limit: int = 200,
        repo_full_name: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if repo_full_name:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM consensus_audits
                    WHERE repo_key = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (repo_full_name.lower(), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM consensus_audits
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def insert_webhook_event(
        self,
        event_id: str,
        repo_full_name: str,
        timestamp: str,
        payload: dict[str, Any],
        max_events: int = 200,
    ) -> None:
        _assert_no_forbidden_keys(payload)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO webhook_events (event_id, repo_key, timestamp, payload_json)
                VALUES (?, ?, ?, ?)
                """,
                (event_id, repo_full_name.lower(), timestamp, json.dumps(payload)),
            )
            self._conn.execute(
                """
                DELETE FROM webhook_events WHERE event_id NOT IN (
                    SELECT event_id FROM webhook_events ORDER BY timestamp DESC LIMIT ?
                )
                """,
                (max_events,),
            )
            self._conn.commit()

    def list_webhook_events(
        self,
        limit: int = 50,
        repo_full_name: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if repo_full_name:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM webhook_events
                    WHERE repo_key = ?
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (repo_full_name.lower(), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT payload_json FROM webhook_events
                    ORDER BY timestamp DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def upsert_benchmark_run(
        self,
        run_id: str,
        mode: str,
        repo_full_name: str,
        created_at: str,
        payload: dict[str, Any],
    ) -> None:
        _assert_no_forbidden_keys(payload)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO benchmark_runs (run_id, mode, target_key, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (
                    run_id,
                    mode,
                    repo_full_name.lower(),
                    created_at,
                    json.dumps(payload),
                ),
            )
            self._conn.commit()

    def get_benchmark_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM benchmark_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            return json.loads(row["payload_json"]) if row else None

    def list_benchmark_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT payload_json FROM benchmark_runs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
