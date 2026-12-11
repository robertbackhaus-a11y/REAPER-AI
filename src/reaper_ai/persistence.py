# Copyright (c) 2026 Robert Backhaus

"""Small SQLite store for local conversation, run history, and recovery checkpoints."""

from __future__ import annotations

import json
import hashlib
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from decimal import Decimal
from typing import Any

from reaper_ai import pricing


class StorageError(RuntimeError):
    """A local database operation could not be completed."""


_MAX_EVENT_BYTES = 32_000
_CHECKPOINT_VERSION = 1
_PROJECT_MIGRATION_KEY = "project_core_v1"
_REPOSITORY_INDEX_MIGRATION_KEY = "repository_index_v1"
# L08: when per-call usage recording started; runs started earlier have no complete call records.
_PROVIDER_CALLS_MIGRATION_KEY = "provider_calls_v1"
# Unified usage of one provider call (providers.USAGE_KEYS); NULL means "not reported", never zero.
USAGE_COLUMNS = ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens", "reasoning_tokens",
                 "cache_creation_input_tokens", "cache_read_input_tokens", "cache_creation_short_input_tokens",
                 "cache_creation_long_input_tokens")
PROVIDER_CALL_STATUSES = ("started", "succeeded", "failed", "interrupted")
# L14: a call that ended without a recorded outcome has an unknown API consumption value (never zero).
_INTERRUPTED_COST = ("cost_status = CASE WHEN billing = 'api' THEN 'unknown' ELSE 'not_applicable' END, "
                     "cost_reason = CASE WHEN billing = 'api' THEN 'interrupted' ELSE billing END")
# Dimensions usage can be grouped by (L08); "task" is the project task whose conversation holds the run.
# v1.2.4 Phase C: cost reason of an API call the provider refused for billing reasons before any inference.
REJECTED_BEFORE_INFERENCE = "rejected_before_inference"
USAGE_DIMENSIONS = ("provider", "model", "auth", "billing", "run_id", "task_id")
_DEFAULT_MODEL = "qwen3.8-q5:latest"
_DEFAULT_MODEL_OPTIONS = {"temperature": 0.0, "top_p": 0.9, "top_k": 40, "num_ctx": 16_384}
# "coding" projects own a workspace; "chat" projects are general conversations
# without one. Existing projects all had a workspace and therefore stay "coding".
PROJECT_KINDS = ("coding", "chat")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_database_path() -> Path:
    """Return an application-data path, never a path in a target project."""
    configured = os.environ.get("REAPER_DATA_DIR")
    if configured:
        return Path(configured).expanduser() / "reaper-ai.sqlite3"
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "REAPER-AI" / "reaper-ai.sqlite3"
    return Path.home() / ".local" / "share" / "REAPER-AI" / "reaper-ai.sqlite3"


class Store:
    """One-file SQLite persistence for the local, single-user API."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_database_path()

    @contextmanager
    def _connect(self):
        connection: sqlite3.Connection | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            self._initialize(connection)
            yield connection
            connection.commit()
        except (OSError, sqlite3.Error) as exc:
            if connection is not None:
                connection.rollback()
            raise StorageError(f"SQLite store unavailable at {self.path}: {exc}") from exc
        except Exception:
            if connection is not None:
                connection.rollback()
            raise
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS projects (
                project_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                workspace TEXT NOT NULL,
                description TEXT,
                system_prompt TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT 'qwen3.8-q5:latest',
                temperature REAL NOT NULL DEFAULT 0.0,
                top_p REAL NOT NULL DEFAULT 0.9,
                top_k INTEGER NOT NULL DEFAULT 40,
                num_ctx INTEGER NOT NULL DEFAULT 16384,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                title TEXT NOT NULL,
                workspace TEXT,
                model TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                run_id TEXT,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                metadata_json TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS messages_conversation_created
                ON messages(conversation_id, id);
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
                workspace TEXT NOT NULL,
                model TEXT NOT NULL,
                task TEXT NOT NULL,
                timeout_seconds INTEGER NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                exit_code INTEGER,
                result_json TEXT
            );
            CREATE INDEX IF NOT EXISTS runs_conversation_started
                ON runs(conversation_id, started_at DESC);
            CREATE TABLE IF NOT EXISTS execution_events (
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                sequence INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS stage_results (
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                sequence INTEGER NOT NULL,
                stage TEXT NOT NULL,
                status TEXT,
                recorded_at TEXT NOT NULL,
                result_json TEXT NOT NULL,
                PRIMARY KEY (run_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
                format_version INTEGER NOT NULL,
                stage TEXT NOT NULL,
                next_stage TEXT NOT NULL,
                saved_at TEXT NOT NULL,
                state_json TEXT NOT NULL,
                stage_result_json TEXT NOT NULL,
                state_digest TEXT NOT NULL,
                valid INTEGER NOT NULL DEFAULT 1,
                invalid_reason TEXT
            );
            CREATE TABLE IF NOT EXISTS durable_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace TEXT,
                kind TEXT NOT NULL CHECK (kind IN ('user_decision', 'verified_result')),
                content TEXT NOT NULL,
                source_run_id TEXT REFERENCES runs(run_id) ON DELETE SET NULL,
                source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
                verification TEXT NOT NULL CHECK (verification IN ('user_confirmed', 'observed')),
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS durable_memory_scope_created
                ON durable_memory(workspace, created_at DESC);
            CREATE UNIQUE INDEX IF NOT EXISTS durable_memory_run_result
                ON durable_memory(source_run_id) WHERE kind = 'verified_result';
            CREATE TABLE IF NOT EXISTS project_index_state (
                project_id TEXT PRIMARY KEY REFERENCES projects(project_id) ON DELETE CASCADE,
                workspace TEXT NOT NULL,
                scanned_at TEXT NOT NULL,
                git_branch TEXT,
                git_head TEXT
            );
            CREATE TABLE IF NOT EXISTS project_index_files (
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                language TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                line_count INTEGER NOT NULL,
                modified_at TEXT NOT NULL,
                PRIMARY KEY (project_id, path)
            );
            CREATE TABLE IF NOT EXISTS project_index_symbols (
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                name TEXT NOT NULL,
                qualname TEXT NOT NULL,
                kind TEXT NOT NULL,
                signature TEXT,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                PRIMARY KEY (project_id, path, qualname, kind, start_line)
            );
            CREATE INDEX IF NOT EXISTS project_index_symbols_name
                ON project_index_symbols(project_id, name);
            CREATE TABLE IF NOT EXISTS project_index_imports (
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                path TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                module TEXT NOT NULL,
                imported_name TEXT NOT NULL DEFAULT '',
                local_module TEXT,
                line INTEGER NOT NULL,
                PRIMARY KEY (project_id, path, module, imported_name, line)
            );
            CREATE INDEX IF NOT EXISTS project_index_imports_path
                ON project_index_imports(project_id, path);
            CREATE TABLE IF NOT EXISTS project_tasks (
                task_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('open', 'running', 'completed', 'failed')),
                conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
                run_id TEXT,
                error TEXT,
                timeout_seconds INTEGER NOT NULL DEFAULT 660,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS project_tasks_order
                ON project_tasks(project_id, position);
            -- Global provider settings (L05): the default endpoint per provider. Never credentials.
            CREATE TABLE IF NOT EXISTS provider_settings (
                provider TEXT PRIMARY KEY,
                endpoint TEXT,
                updated_at TEXT NOT NULL
            );
            -- L08: one row per provider call, written by the engine when the call starts and once when it
            -- ends, so usage survives engine and API restarts and every recovery. The call_id key makes
            -- recording idempotent; a re-executed call after recovery is a new call with its own row.
            -- Token columns are NULL when the provider reported nothing. Never credentials or bodies.
            CREATE TABLE IF NOT EXISTS provider_calls (
                call_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                auth TEXT NOT NULL,
                billing TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'interrupted')),
                started_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms INTEGER,
                input_tokens INTEGER,
                output_tokens INTEGER,
                total_tokens INTEGER,
                cached_input_tokens INTEGER,
                reasoning_tokens INTEGER,
                cache_creation_input_tokens INTEGER,
                cache_read_input_tokens INTEGER,
                error_kind TEXT,
                error_code TEXT,
                error_status INTEGER,
                error_message TEXT
            );
            CREATE INDEX IF NOT EXISTS provider_calls_run ON provider_calls(run_id, started_at);
            -- L14: every change of a run or project budget, for traceability. Amounts are USD decimal strings.
            CREATE TABLE IF NOT EXISTS budget_changes (
                change_id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT,
                run_id TEXT,
                budget TEXT NOT NULL CHECK (budget IN ('project', 'run_default', 'run')),
                old_limit_usd TEXT,
                new_limit_usd TEXT,
                scope_since TEXT,
                changed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS budget_changes_project ON budget_changes(project_id, change_id);
            """
        )
        Store._add_column(connection, "conversations", "project_id", "TEXT")
        Store._add_column(connection, "runs", "project_id", "TEXT")
        Store._add_column(connection, "runs", "model_options_json", "TEXT")
        Store._add_column(connection, "runs", "project_system_prompt", "TEXT")
        Store._add_column(connection, "durable_memory", "project_id", "TEXT")
        # Selected global MCP server IDs only; definitions stay in mcp.json.
        Store._add_column(connection, "projects", "mcp_servers_json", "TEXT NOT NULL DEFAULT '[]'")
        Store._add_column(connection, "projects", "kind", "TEXT NOT NULL DEFAULT 'coding'")
        # Sequential task list: 'running' lets a finished task start the next open one.
        Store._add_column(connection, "projects", "task_queue_state", "TEXT NOT NULL DEFAULT 'stopped'")
        # Model provider (v1.2.0): existing projects and runs without one are Ollama. A NULL
        # endpoint means the provider default (Ollama: REAPER_OLLAMA_URL). Credentials are never stored.
        Store._add_column(connection, "projects", "provider", "TEXT NOT NULL DEFAULT 'ollama'")
        Store._add_column(connection, "projects", "provider_endpoint", "TEXT")
        Store._add_column(connection, "runs", "provider", "TEXT")
        Store._add_column(connection, "runs", "provider_endpoint", "TEXT")
        # Provider-specific model parameters (L03, e.g. OpenAI max_output_tokens); Ollama keeps
        # its decision options in the columns temperature, top_p, top_k, num_ctx.
        Store._add_column(connection, "projects", "provider_options_json", "TEXT NOT NULL DEFAULT '{}'")
        # Default run time budget of the project (L05); each run still records its own timeout.
        Store._add_column(connection, "projects", "run_timeout_seconds", "INTEGER NOT NULL DEFAULT 660")
        # OpenAI authentication method (L09): api_key or chatgpt. NULL means API key, so historical
        # OpenAI projects and runs keep API-key authentication; other providers have no choice.
        Store._add_column(connection, "projects", "provider_auth", "TEXT")
        Store._add_column(connection, "runs", "provider_auth", "TEXT")
        # ChatGPT account (ID-token subject) a plan-funded run is bound to; recovery requires it.
        Store._add_column(connection, "runs", "provider_account", "TEXT")
        # Non-secret provider registration (L09: Sign in with ChatGPT host ID, issued client ID,
        # account and granted scopes). Tokens are never stored here.
        Store._add_column(connection, "provider_settings", "settings_json", "TEXT")
        # L14 (additive): the cache-write split priced per lifetime, the price entry applied to the call
        # (snapshot; later price changes never alter it), the API consumption value as an exact USD decimal
        # string, its status (calculated, unknown, not_applicable; NULL = before L14 or still open), the reason
        # for an unknown value, and the estimated maximum reserved against an active budget.
        for column in ("cache_creation_short_input_tokens", "cache_creation_long_input_tokens"):
            Store._add_column(connection, "provider_calls", column, "INTEGER")
        for column in ("price_json", "cost_usd", "cost_status", "cost_reason", "reserved_usd"):
            Store._add_column(connection, "provider_calls", column, "TEXT")
        # L14 budgets in USD (NULL = disabled): the run budget each new run of the project receives, the
        # cumulative project budget and the start of its scope, and the budget recorded with each run.
        Store._add_column(connection, "projects", "run_budget_usd", "TEXT")
        Store._add_column(connection, "projects", "project_budget_usd", "TEXT")
        Store._add_column(connection, "projects", "project_budget_since", "TEXT")
        Store._add_column(connection, "runs", "budget_usd", "TEXT")
        connection.execute("CREATE INDEX IF NOT EXISTS conversations_project_updated ON conversations(project_id, updated_at DESC)")
        connection.execute("CREATE INDEX IF NOT EXISTS runs_project_started ON runs(project_id, started_at DESC)")
        connection.execute("CREATE INDEX IF NOT EXISTS durable_memory_project_created ON durable_memory(project_id, created_at DESC)")
        Store._migrate_project_core(connection)
        connection.execute("INSERT OR IGNORE INTO schema_meta(key, value) VALUES(?, ?)",
                           (_REPOSITORY_INDEX_MIGRATION_KEY, utc_now()))
        connection.execute("INSERT OR IGNORE INTO schema_meta(key, value) VALUES(?, ?)",
                           (_PROVIDER_CALLS_MIGRATION_KEY, utc_now()))

    @staticmethod
    def _add_column(connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @staticmethod
    def _migrate_project_core(connection: sqlite3.Connection) -> None:
        """Create one legacy project per historical workspace exactly once."""
        if connection.execute("SELECT 1 FROM schema_meta WHERE key = ?", (_PROJECT_MIGRATION_KEY,)).fetchone():
            return
        workspaces: set[str] = set()
        for table in ("conversations", "runs", "durable_memory"):
            rows = connection.execute(f"SELECT DISTINCT workspace FROM {table} WHERE workspace IS NOT NULL AND trim(workspace) <> ''").fetchall()
            workspaces.update(str(row["workspace"]) for row in rows)
        projects: dict[str, str] = {}
        now = utc_now()
        for workspace in sorted(workspaces, key=str.casefold):
            project_id = uuid.uuid4().hex
            name = Path(workspace).name or workspace
            connection.execute(
                "INSERT INTO projects(project_id, name, workspace, description, system_prompt, model, temperature, top_p, top_k, num_ctx, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?)",
                (project_id, name[:200], workspace, "Migrated legacy workspace", _DEFAULT_MODEL,
                 _DEFAULT_MODEL_OPTIONS["temperature"], _DEFAULT_MODEL_OPTIONS["top_p"],
                 _DEFAULT_MODEL_OPTIONS["top_k"], _DEFAULT_MODEL_OPTIONS["num_ctx"], now, now),
            )
            projects[workspace] = project_id
        for workspace, project_id in projects.items():
            connection.execute("UPDATE runs SET project_id = ? WHERE project_id IS NULL AND workspace = ?", (project_id, workspace))
            connection.execute("UPDATE durable_memory SET project_id = ? WHERE project_id IS NULL AND workspace = ?", (project_id, workspace))
        conversations = connection.execute("SELECT id, workspace FROM conversations WHERE project_id IS NULL").fetchall()
        for conversation in conversations:
            workspace = conversation["workspace"]
            if not isinstance(workspace, str) or workspace not in projects:
                continue
            run_rows = connection.execute("SELECT DISTINCT workspace FROM runs WHERE conversation_id = ?", (conversation["id"],)).fetchall()
            run_workspaces = {str(row["workspace"]) for row in run_rows}
            if not run_workspaces or run_workspaces == {workspace}:
                connection.execute("UPDATE conversations SET project_id = ? WHERE id = ?", (projects[workspace], conversation["id"]))
        connection.execute("INSERT INTO schema_meta(key, value) VALUES(?, ?)", (_PROJECT_MIGRATION_KEY, utc_now()))

    @staticmethod
    def _json(value: Any, *, limit: int | None = None) -> str:
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise StorageError(f"Record is not JSON serializable: {exc}") from exc
        if limit is not None and len(encoded.encode("utf-8")) > limit:
            marker = {"truncated": True, "reason": "event payload exceeded persistence limit"}
            encoded = json.dumps(marker, separators=(",", ":"))
        return encoded

    @staticmethod
    def _decoded(value: str | None) -> Any:
        if value is None:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {"unavailable": "Stored JSON could not be decoded"}

    @classmethod
    def _project(cls, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        project = dict(row)
        servers = cls._decoded(project.pop("mcp_servers_json", None))
        project["mcp_servers"] = [item for item in servers if isinstance(item, str)] if isinstance(servers, list) else []
        options = cls._decoded(project.pop("provider_options_json", None))
        project["provider_options"] = options if isinstance(options, dict) and "unavailable" not in options else {}
        project["kind"] = project.get("kind") if project.get("kind") in PROJECT_KINDS else "coding"
        # OpenAI projects without a method use an API key (L09); other providers have no choice.
        project["provider_auth"] = (project.get("provider_auth") or "api_key") if project.get("provider") == "openai" else None
        if project["kind"] == "chat":
            # The column is NOT NULL; a general chat project stores "" and exposes None.
            project["workspace"] = None
        return project

    def create_project(self, *, name: str, workspace: str, description: str | None = None,
                       system_prompt: str = "", model: str = _DEFAULT_MODEL,
                       temperature: float = _DEFAULT_MODEL_OPTIONS["temperature"],
                       top_p: float = _DEFAULT_MODEL_OPTIONS["top_p"],
                       top_k: int = _DEFAULT_MODEL_OPTIONS["top_k"],
                       num_ctx: int = _DEFAULT_MODEL_OPTIONS["num_ctx"],
                       mcp_servers: list[str] | None = None, kind: str = "coding",
                       provider: str = "ollama", provider_endpoint: str | None = None,
                       provider_options: dict | None = None, run_timeout_seconds: int = 660,
                       provider_auth: str | None = None) -> dict:
        if kind not in PROJECT_KINDS:
            raise StorageError(f"Unsupported project kind: {kind}")
        if kind == "coding" and not workspace:
            raise StorageError("A coding project requires a workspace")
        now = utc_now()
        project = {"project_id": uuid.uuid4().hex, "name": name.strip()[:200] or "Unnamed project",
                   "workspace": workspace if kind == "coding" else "", "kind": kind, "description": description, "system_prompt": system_prompt,
                   "model": model, "temperature": temperature, "top_p": top_p, "top_k": top_k,
                   "num_ctx": num_ctx, "mcp_servers_json": self._json(list(mcp_servers or [])),
                   "provider": provider, "provider_endpoint": provider_endpoint or None,
                   "provider_auth": provider_auth or None,
                   "provider_options_json": self._json(dict(provider_options or {})),
                   "run_timeout_seconds": run_timeout_seconds, "created_at": now, "updated_at": now}
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO projects(project_id, name, workspace, kind, description, system_prompt, model, temperature, top_p, top_k, num_ctx, mcp_servers_json, provider, provider_endpoint, provider_auth, provider_options_json, run_timeout_seconds, created_at, updated_at) "
                    "VALUES(:project_id, :name, :workspace, :kind, :description, :system_prompt, :model, :temperature, :top_p, :top_k, :num_ctx, :mcp_servers_json, :provider, :provider_endpoint, :provider_auth, :provider_options_json, :run_timeout_seconds, :created_at, :updated_at)",
                    project,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save project: {exc}") from exc
        project.pop("mcp_servers_json")
        project["mcp_servers"] = list(mcp_servers or [])
        project["provider_options"] = self._decoded(project.pop("provider_options_json"))
        project["provider_auth"] = (provider_auth or "api_key") if provider == "openai" else None
        if kind == "chat":
            project["workspace"] = None
        return project

    def get_project(self, project_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load project: {exc}") from exc
        return self._project(row)

    def list_projects(self) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT p.*, (SELECT COUNT(*) FROM conversations c WHERE c.project_id = p.project_id) AS conversation_count, "
                    "(SELECT COUNT(*) FROM runs r WHERE r.project_id = p.project_id) AS run_count "
                    "FROM projects p ORDER BY p.updated_at DESC"
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not list projects: {exc}") from exc
        return [self._project(row) for row in rows]

    def update_project(self, project_id: str, **changes: Any) -> dict | None:
        fields = {key: value for key, value in changes.items() if key in {
            "name", "workspace", "description", "system_prompt", "model", "temperature", "top_p", "top_k", "num_ctx",
            "provider", "run_timeout_seconds"
        } and value is not None}
        if changes.get("provider_endpoint") is not None:
            # An empty endpoint returns to the provider default.
            fields["provider_endpoint"] = changes["provider_endpoint"] or None
        if changes.get("provider_auth") is not None:
            # "" clears it (no choice for the provider, or API key).
            fields["provider_auth"] = changes["provider_auth"] or None
        if changes.get("mcp_servers") is not None:
            fields["mcp_servers_json"] = self._json(list(changes["mcp_servers"]))
        if changes.get("provider_options") is not None:
            fields["provider_options_json"] = self._json(dict(changes["provider_options"]))
        if not fields:
            return self.get_project(project_id)
        fields["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = :{key}" for key in fields)
        fields["project_id"] = project_id
        try:
            with self._connect() as connection:
                cursor = connection.execute(f"UPDATE projects SET {assignments} WHERE project_id = :project_id", fields)
                if cursor.rowcount != 1:
                    return None
                row = connection.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update project: {exc}") from exc
        return self._project(row)

    def provider_endpoints(self) -> dict[str, str]:
        """Globally configured default endpoints by provider (L05)."""
        try:
            with self._connect() as connection:
                rows = connection.execute("SELECT provider, endpoint FROM provider_settings").fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load provider settings: {exc}") from exc
        return {row["provider"]: row["endpoint"] for row in rows if row["endpoint"]}

    def set_provider_endpoint(self, provider: str, endpoint: str | None) -> None:
        """Set or (with None) clear a provider's global default endpoint."""
        try:
            with self._connect() as connection:
                if endpoint:
                    connection.execute(
                        "INSERT INTO provider_settings(provider, endpoint, updated_at) VALUES(?, ?, ?) "
                        "ON CONFLICT(provider) DO UPDATE SET endpoint = excluded.endpoint, updated_at = excluded.updated_at",
                        (provider, endpoint, utc_now()))
                else:
                    connection.execute("UPDATE provider_settings SET endpoint = NULL, updated_at = ? WHERE provider = ?",
                                       (utc_now(), provider))
                    connection.execute("DELETE FROM provider_settings WHERE provider = ? AND endpoint IS NULL "
                                       "AND settings_json IS NULL", (provider,))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save provider settings: {exc}") from exc

    def provider_registration(self, provider: str) -> dict:
        """Non-secret registration data of a provider (L09), or {}."""
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT settings_json FROM provider_settings WHERE provider = ?",
                                         (provider,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load provider settings: {exc}") from exc
        value = self._decoded(row["settings_json"]) if row is not None and row["settings_json"] else {}
        return value if isinstance(value, dict) else {}

    def set_provider_registration(self, provider: str, registration: dict) -> None:
        """Replace the non-secret registration data of a provider; never pass tokens here."""
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO provider_settings(provider, endpoint, updated_at, settings_json) VALUES(?, NULL, ?, ?) "
                    "ON CONFLICT(provider) DO UPDATE SET settings_json = excluded.settings_json, updated_at = excluded.updated_at",
                    (provider, utc_now(), self._json(dict(registration))))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save provider settings: {exc}") from exc

    def delete_project(self, project_id: str) -> bool:
        """Delete one project and its project-scoped history in one transaction."""
        try:
            with self._connect() as connection:
                # The project_id columns were added to existing history tables, so
                # they do not have foreign-key cascades. Delete only matching rows;
                # legacy rows without a project_id intentionally remain untouched.
                connection.execute("DELETE FROM durable_memory WHERE project_id = ?", (project_id,))
                connection.execute("DELETE FROM runs WHERE project_id = ?", (project_id,))
                connection.execute("DELETE FROM conversations WHERE project_id = ?", (project_id,))
                # Deleting the project cascades its repository-index rows through
                # the existing foreign keys. Runs cascade events, stage results,
                # and checkpoints through theirs.
                return connection.execute("DELETE FROM projects WHERE project_id = ?", (project_id,)).rowcount == 1
        except sqlite3.Error as exc:
            raise StorageError(f"Could not delete project: {exc}") from exc

    def index_files(self, project_id: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM project_index_files WHERE project_id = ? ORDER BY path", (project_id,)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load repository index files: {exc}") from exc
        return [dict(row) for row in rows]

    def list_index_files(self, project_id: str, *, query: str | None = None,
                         language: str | None = None, limit: int = 500) -> list[dict]:
        clauses = ["project_id = ?"]
        values: list[Any] = [project_id]
        if query:
            clauses.append("path LIKE ?")
            values.append(f"%{query}%")
        if language:
            clauses.append("language = ?")
            values.append(language)
        values.append(limit)
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    f"SELECT * FROM project_index_files WHERE {' AND '.join(clauses)} ORDER BY path LIMIT ?", values
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not query repository index files: {exc}") from exc
        return [dict(row) for row in rows]

    def replace_index_file(self, project_id: str, file_record: dict,
                           symbols: list[dict], imports: list[dict]) -> None:
        values = {"project_id": project_id, **file_record}
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO project_index_files(project_id, path, sha256, language, size_bytes, line_count, modified_at) "
                    "VALUES(:project_id, :path, :sha256, :language, :size_bytes, :line_count, :modified_at) "
                    "ON CONFLICT(project_id, path) DO UPDATE SET sha256=excluded.sha256, language=excluded.language, "
                    "size_bytes=excluded.size_bytes, line_count=excluded.line_count, modified_at=excluded.modified_at",
                    values,
                )
                connection.execute("DELETE FROM project_index_symbols WHERE project_id = ? AND path = ?",
                                   (project_id, file_record["path"]))
                connection.execute("DELETE FROM project_index_imports WHERE project_id = ? AND path = ?",
                                   (project_id, file_record["path"]))
                connection.executemany(
                    "INSERT INTO project_index_symbols(project_id, path, sha256, name, qualname, kind, signature, start_line, end_line) "
                    "VALUES(:project_id, :path, :sha256, :name, :qualname, :kind, :signature, :start_line, :end_line)",
                    [{"project_id": project_id, "path": file_record["path"], "sha256": file_record["sha256"], **item}
                     for item in symbols],
                )
                connection.executemany(
                    "INSERT INTO project_index_imports(project_id, path, sha256, module, imported_name, local_module, line) "
                    "VALUES(:project_id, :path, :sha256, :module, :imported_name, :local_module, :line)",
                    [{"project_id": project_id, "path": file_record["path"], "sha256": file_record["sha256"], **item}
                     for item in imports],
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update repository index file: {exc}") from exc

    def update_index_file_metadata(self, project_id: str, file_record: dict) -> None:
        try:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE project_index_files SET language=:language, size_bytes=:size_bytes, line_count=:line_count, "
                    "modified_at=:modified_at WHERE project_id=:project_id AND path=:path AND sha256=:sha256",
                    {"project_id": project_id, **file_record},
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update repository index metadata: {exc}") from exc

    def remove_index_paths(self, project_id: str, paths: list[str]) -> None:
        if not paths:
            return
        placeholders = ",".join("?" for _ in paths)
        try:
            with self._connect() as connection:
                for table in ("project_index_symbols", "project_index_imports", "project_index_files"):
                    connection.execute(f"DELETE FROM {table} WHERE project_id = ? AND path IN ({placeholders})",
                                       (project_id, *paths))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not remove repository index paths: {exc}") from exc

    def refresh_index_import_relations(self, project_id: str, modules: set[str]) -> None:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT path, module, imported_name, line FROM project_index_imports WHERE project_id = ?", (project_id,)
                ).fetchall()
                for row in rows:
                    module = row["module"]
                    imported_name = row["imported_name"]
                    candidates = [module]
                    if module.startswith("."):
                        level = len(module) - len(module.lstrip("."))
                        parent = list(Path(row["path"]).with_suffix("").parts[:-1])
                        base = parent[:max(0, len(parent) - level + 1)]
                        suffix = module[level:].split(".") if module[level:] else []
                        if suffix or imported_name:
                            candidates = [".".join([*base, *suffix, imported_name] if not suffix else [*base, *suffix])]
                    elif imported_name:
                        candidates.append(f"{module}.{imported_name}")
                    local_module = next((candidate for candidate in candidates if candidate in modules), None)
                    connection.execute(
                        "UPDATE project_index_imports SET local_module = ? WHERE project_id = ? AND path = ? "
                        "AND module = ? AND imported_name = ? AND line = ?",
                        (local_module, project_id, row["path"], module, imported_name, row["line"]),
                    )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update local import relations: {exc}") from exc

    def set_index_state(self, project_id: str, *, workspace: str, scanned_at: str,
                        git_branch: str | None, git_head: str | None) -> None:
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO project_index_state(project_id, workspace, scanned_at, git_branch, git_head) "
                    "VALUES(?, ?, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET workspace=excluded.workspace, "
                    "scanned_at=excluded.scanned_at, git_branch=excluded.git_branch, git_head=excluded.git_head",
                    (project_id, workspace, scanned_at, git_branch, git_head),
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save repository index state: {exc}") from exc

    def index_status(self, project_id: str) -> dict:
        try:
            with self._connect() as connection:
                state = connection.execute("SELECT * FROM project_index_state WHERE project_id = ?", (project_id,)).fetchone()
                counts = connection.execute(
                    "SELECT COUNT(*) AS file_count, SUM(language = 'python') AS python_file_count FROM project_index_files WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                symbol_count = connection.execute("SELECT COUNT(*) FROM project_index_symbols WHERE project_id = ?", (project_id,)).fetchone()[0]
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load repository index status: {exc}") from exc
        return {**(dict(state) if state else {}), "project_id": project_id, "file_count": counts["file_count"],
                "python_file_count": counts["python_file_count"] or 0, "symbol_count": symbol_count}

    def find_index_symbols(self, project_id: str, name: str, *, path: str | None = None,
                           limit: int = 100) -> list[dict]:
        clauses = ["project_id = ?", "(name LIKE ? OR qualname LIKE ?)"]
        values: list[Any] = [project_id, f"%{name}%", f"%{name}%"]
        if path:
            clauses.append("path = ?")
            values.append(path)
        values.append(limit)
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    f"SELECT * FROM project_index_symbols WHERE {' AND '.join(clauses)} "
                    "ORDER BY path, start_line LIMIT ?", values
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not query repository symbols: {exc}") from exc
        return [dict(row) for row in rows]

    def index_symbols_for_file(self, project_id: str, path: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM project_index_symbols WHERE project_id = ? AND path = ? ORDER BY start_line",
                    (project_id, path),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load file symbols: {exc}") from exc
        return [dict(row) for row in rows]

    def index_imports(self, project_id: str, path: str | None = None) -> list[dict]:
        try:
            with self._connect() as connection:
                if path is None:
                    rows = connection.execute("SELECT * FROM project_index_imports WHERE project_id = ? ORDER BY path, line", (project_id,)).fetchall()
                else:
                    rows = connection.execute("SELECT * FROM project_index_imports WHERE project_id = ? AND path = ? ORDER BY line", (project_id, path)).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load file imports: {exc}") from exc
        return [dict(row) for row in rows]

    def top_python_files_by_symbols(self, project_id: str, limit: int = 5) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT f.path AS path, COUNT(*) AS symbol_count "
                    "FROM project_index_files AS f "
                    "JOIN project_index_symbols AS s ON s.project_id = f.project_id AND s.path = f.path "
                    "WHERE f.project_id = ? AND f.language = 'python' "
                    "GROUP BY f.path "
                    "ORDER BY symbol_count DESC, f.path ASC LIMIT ?",
                    (project_id, limit),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not query top Python files by symbols: {exc}") from exc
        return [dict(row) for row in rows]

    def list_tasks(self, project_id: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM project_tasks WHERE project_id = ? ORDER BY position, created_at", (project_id,)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not list tasks: {exc}") from exc
        return [dict(row) for row in rows]

    def get_task(self, task_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM project_tasks WHERE task_id = ?", (task_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load task: {exc}") from exc
        return dict(row) if row else None

    def task_for_run(self, run_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM project_tasks WHERE run_id = ?", (run_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load task: {exc}") from exc
        return dict(row) if row else None

    def create_task(self, project_id: str, *, title: str, prompt: str, timeout: int = 660) -> dict:
        now = utc_now()
        task = {"task_id": uuid.uuid4().hex, "project_id": project_id, "title": title.strip()[:200] or prompt.strip()[:80],
                "prompt": prompt, "status": "open", "conversation_id": None, "run_id": None, "error": None,
                "timeout_seconds": timeout, "created_at": now, "updated_at": now}
        try:
            with self._connect() as connection:
                task["position"] = connection.execute(
                    "SELECT COALESCE(MAX(position), 0) + 1 FROM project_tasks WHERE project_id = ?", (project_id,)
                ).fetchone()[0]
                connection.execute(
                    "INSERT INTO project_tasks(task_id, project_id, position, title, prompt, status, conversation_id, run_id, error, timeout_seconds, created_at, updated_at) "
                    "VALUES(:task_id, :project_id, :position, :title, :prompt, :status, :conversation_id, :run_id, :error, :timeout_seconds, :created_at, :updated_at)",
                    task,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save task: {exc}") from exc
        return task

    def update_task(self, task_id: str, **changes: Any) -> dict | None:
        fields = {key: value for key, value in changes.items()
                  if key in {"title", "prompt", "status", "conversation_id", "run_id", "error", "timeout_seconds"}}
        fields["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = :{key}" for key in fields)
        fields["task_id"] = task_id
        try:
            with self._connect() as connection:
                connection.execute(f"UPDATE project_tasks SET {assignments} WHERE task_id = :task_id", fields)
                row = connection.execute("SELECT * FROM project_tasks WHERE task_id = ?", (task_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update task: {exc}") from exc
        return dict(row) if row else None

    def delete_task(self, task_id: str) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("DELETE FROM project_tasks WHERE task_id = ?", (task_id,)).rowcount == 1
        except sqlite3.Error as exc:
            raise StorageError(f"Could not delete task: {exc}") from exc

    def reorder_tasks(self, project_id: str, task_ids: list[str]) -> None:
        try:
            with self._connect() as connection:
                for position, task_id in enumerate(task_ids, start=1):
                    connection.execute("UPDATE project_tasks SET position = ? WHERE task_id = ? AND project_id = ?",
                                       (position, task_id, project_id))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not reorder tasks: {exc}") from exc

    def task_queue_state(self, project_id: str) -> str:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT task_queue_state FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load task queue state: {exc}") from exc
        return row["task_queue_state"] if row and row["task_queue_state"] == "running" else "stopped"

    def set_task_queue_state(self, project_id: str, state: str) -> None:
        try:
            with self._connect() as connection:
                connection.execute("UPDATE projects SET task_queue_state = ? WHERE project_id = ?", (state, project_id))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save task queue state: {exc}") from exc

    def interrupt_running_tasks(self) -> None:
        """On API startup a running task's process is gone: mark it failed and halt its queue."""
        try:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE project_tasks SET status = 'failed', error = 'API restarted while the task was running', "
                    "updated_at = ? WHERE status = 'running'", (utc_now(),)
                )
                connection.execute("UPDATE projects SET task_queue_state = 'stopped' WHERE task_queue_state = 'running'")
        except sqlite3.Error as exc:
            raise StorageError(f"Could not mark interrupted tasks: {exc}") from exc

    def create_conversation(
        self, *, workspace: str | None = None, model: str | None = None, title: str | None = None,
        project_id: str | None = None,
    ) -> dict:
        now = utc_now()
        conversation = {
            "id": uuid.uuid4().hex,
            "created_at": now,
            "updated_at": now,
            "title": (title or "New conversation").strip()[:200] or "New conversation",
            "workspace": workspace,
            "model": model,
            "project_id": project_id,
        }
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO conversations(id, created_at, updated_at, title, workspace, model, project_id) "
                    "VALUES(:id, :created_at, :updated_at, :title, :workspace, :model, :project_id)",
                    conversation,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save conversation: {exc}") from exc
        return conversation

    def get_conversation(self, conversation_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load conversation: {exc}") from exc
        return dict(row) if row else None

    def list_conversations(self, limit: int = 100, project_id: str | None = None,
                           legacy_only: bool = False) -> list[dict]:
        try:
            with self._connect() as connection:
                query = (
                    "SELECT c.*, "
                    "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count, "
                    "(SELECT COUNT(*) FROM runs r WHERE r.conversation_id = c.id) AS run_count "
                    "FROM conversations c "
                )
                parameters: tuple[Any, ...] = (limit,)
                if project_id is not None:
                    query += "WHERE c.project_id = ? "
                    parameters = (project_id, limit)
                    query += "ORDER BY c.updated_at DESC LIMIT ?"
                elif legacy_only:
                    query += "WHERE c.project_id IS NULL ORDER BY c.updated_at DESC LIMIT ?"
                else:
                    query += "ORDER BY c.updated_at DESC LIMIT ?"
                rows = connection.execute(query, parameters).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not list conversations: {exc}") from exc
        return [dict(row) for row in rows]

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete one conversation and the data owned exclusively by it."""
        try:
            with self._connect() as connection:
                exists = connection.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
                if exists is None:
                    return False
                # Durable memory without a conversation source is project/global
                # knowledge. Only remove facts tied exclusively to this chat.
                connection.execute("DELETE FROM durable_memory WHERE source_conversation_id = ?", (conversation_id,))
                # Child event, stage-result, and checkpoint rows cascade from runs.
                connection.execute("DELETE FROM runs WHERE conversation_id = ?", (conversation_id,))
                cursor = connection.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
                return cursor.rowcount == 1
        except sqlite3.Error as exc:
            raise StorageError(f"Could not delete conversation: {exc}") from exc

    def delete_conversations(self, project_id: str | None = None) -> int:
        """Delete all chats in one scope without touching project/global memory."""
        try:
            with self._connect() as connection:
                condition, parameters = ("project_id = ?", (project_id,)) if project_id is not None else ("1 = 1", ())
                rows = connection.execute(f"SELECT id FROM conversations WHERE {condition}", parameters).fetchall()
                conversation_ids = [row["id"] for row in rows]
                if not conversation_ids:
                    return 0
                placeholders = ",".join("?" for _ in conversation_ids)
                connection.execute(f"DELETE FROM durable_memory WHERE source_conversation_id IN ({placeholders})", conversation_ids)
                connection.execute(f"DELETE FROM runs WHERE conversation_id IN ({placeholders})", conversation_ids)
                cursor = connection.execute(f"DELETE FROM conversations WHERE id IN ({placeholders})", conversation_ids)
                return cursor.rowcount
        except sqlite3.Error as exc:
            raise StorageError(f"Could not delete conversations: {exc}") from exc

    def add_message(
        self, conversation_id: str, *, role: str, content: str, run_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        if role not in {"user", "assistant"}:
            raise StorageError(f"Unsupported message role: {role}")
        now = utc_now()
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "INSERT INTO messages(conversation_id, run_id, role, content, metadata_json, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    (conversation_id, run_id, role, content, self._json(metadata) if metadata else None, now),
                )
                if cursor.rowcount != 1:
                    raise StorageError("Could not save message")
                connection.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        except sqlite3.IntegrityError as exc:
            raise StorageError("Conversation does not exist") from exc
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save message: {exc}") from exc

    def get_conversation_detail(self, conversation_id: str) -> dict | None:
        conversation = self.get_conversation(conversation_id)
        if conversation is None:
            return None
        try:
            with self._connect() as connection:
                messages = connection.execute(
                    "SELECT id, run_id, role, content, metadata_json, created_at FROM messages "
                    "WHERE conversation_id = ? ORDER BY id",
                    (conversation_id,),
                ).fetchall()
                runs = connection.execute(
                    "SELECT * FROM runs WHERE conversation_id = ? ORDER BY started_at",
                    (conversation_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load conversation detail: {exc}") from exc
        conversation["messages"] = [
            {**dict(row), "metadata": self._decoded(row["metadata_json"])} for row in messages
        ]
        for message in conversation["messages"]:
            message.pop("metadata_json", None)
        conversation["runs"] = [self._run_from_row(row) for row in runs]
        return conversation

    def relevant_context(self, conversation_id: str, limit: int = 4) -> str:
        """Return bounded user intent and observed prior outcomes for one conversation.

        Assistant prose is deliberately not replayed. Only stored result metadata,
        which originates from the structured engine outcome, is eligible.
        """
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT role, content, metadata_json FROM messages WHERE conversation_id = ? "
                    "ORDER BY id DESC LIMIT ?", (conversation_id, limit)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load conversation context: {exc}") from exc
        lines: list[str] = []
        for row in reversed(rows):
            if row["role"] == "user":
                lines.append("Earlier user request: " + row["content"][:1_500])
                continue
            metadata = self._decoded(row["metadata_json"])
            if not isinstance(metadata, dict) or not isinstance(metadata.get("result"), dict):
                continue
            result = metadata["result"]
            status = metadata.get("status", result.get("status", "unknown"))
            changed = result.get("changed_files") if isinstance(result.get("changed_files"), list) else []
            checks = result.get("checks") if isinstance(result.get("checks"), list) else []
            lines.append(
                "Verified prior run: status=" + str(status)
                + "; changed_files=" + ", ".join(str(path) for path in changed[:20])
                + f"; recorded_checks={len(checks)}"
            )
        return "\n".join(lines)[:6_000]

    def add_memory(self, *, content: str, kind: str, workspace: str | None = None, project_id: str | None = None,
                   source_run_id: str | None = None, source_conversation_id: str | None = None,
                   verification: str) -> dict:
        if kind not in {"user_decision", "verified_result"}:
            raise StorageError(f"Unsupported durable-memory kind: {kind}")
        if verification not in {"user_confirmed", "observed"}:
            raise StorageError(f"Unsupported durable-memory verification: {verification}")
        item = {"workspace": workspace, "project_id": project_id, "kind": kind, "content": content.strip()[:2_000],
                "source_run_id": source_run_id, "source_conversation_id": source_conversation_id,
                "verification": verification, "created_at": utc_now()}
        if not item["content"]:
            raise StorageError("Durable-memory content is empty")
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "INSERT INTO durable_memory(workspace, project_id, kind, content, source_run_id, source_conversation_id, "
                    "verification, created_at) VALUES(:workspace, :project_id, :kind, :content, :source_run_id, "
                    ":source_conversation_id, :verification, :created_at)", item
                )
                item["id"] = cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise StorageError(f"Could not save durable memory: {exc}") from exc
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save durable memory: {exc}") from exc
        return item

    def remember_verified_result(self, run: dict) -> dict | None:
        """Promote only an observed completed result, never model-generated prose."""
        result = run.get("result")
        if run.get("status") != "completed" or not isinstance(result, dict):
            return None
        changed = result.get("changed_files") if isinstance(result.get("changed_files"), list) else []
        checks = result.get("checks") if isinstance(result.get("checks"), list) else []
        level = result.get("verification_level", "unknown")
        summary = (f"Observed completed run {run['run_id']}: verification={level}; "
                   f"changed_files={', '.join(str(path) for path in changed[:20]) or 'none'}; "
                   f"recorded_checks={len(checks)}.")
        try:
            return self.add_memory(workspace=run.get("workspace"), project_id=run.get("project_id"), kind="verified_result", content=summary,
                                   source_run_id=run["run_id"],
                                   source_conversation_id=run.get("conversation_id"), verification="observed")
        except StorageError as exc:
            if "UNIQUE constraint failed" in str(exc):
                return None
            raise

    def list_memory(self, workspace: str | None = None, limit: int = 20, project_id: str | None = None) -> list[dict]:
        try:
            with self._connect() as connection:
                if project_id is not None:
                    rows = connection.execute(
                        "SELECT * FROM durable_memory WHERE project_id = ? ORDER BY created_at DESC LIMIT ?", (project_id, limit)
                    ).fetchall()
                elif workspace is None:
                    rows = connection.execute(
                        "SELECT * FROM durable_memory ORDER BY created_at DESC LIMIT ?", (limit,)
                    ).fetchall()
                else:
                    rows = connection.execute(
                        "SELECT * FROM durable_memory WHERE workspace = ? OR workspace IS NULL "
                        "ORDER BY created_at DESC LIMIT ?", (workspace, limit)
                    ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load durable memory: {exc}") from exc
        return [dict(row) for row in rows]

    def _memory_scope(self, connection: sqlite3.Connection, memory_id: int, project_id: str | None) -> dict | None:
        """Return the entry only when it belongs to the project (or to no project for legacy chats)."""
        if project_id is None:
            row = connection.execute("SELECT * FROM durable_memory WHERE id = ? AND project_id IS NULL", (memory_id,)).fetchone()
        else:
            row = connection.execute("SELECT * FROM durable_memory WHERE id = ? AND project_id = ?",
                                     (memory_id, project_id)).fetchone()
        return dict(row) if row else None

    def update_memory(self, memory_id: int, content: str, project_id: str | None = None) -> dict | None:
        """Replace an entry's text. A user edit makes it a user-confirmed decision, even if it was observed."""
        content = content.strip()[:2_000]
        if not content:
            raise StorageError("Durable-memory content is empty")
        try:
            with self._connect() as connection:
                if not self._memory_scope(connection, memory_id, project_id):
                    return None
                connection.execute(
                    "UPDATE durable_memory SET content = ?, kind = 'user_decision', verification = 'user_confirmed' "
                    "WHERE id = ?", (content, memory_id)
                )
                return self._memory_scope(connection, memory_id, project_id)
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update durable memory: {exc}") from exc

    def delete_memory(self, memory_id: int, project_id: str | None = None) -> bool:
        try:
            with self._connect() as connection:
                if not self._memory_scope(connection, memory_id, project_id):
                    return False
                return connection.execute("DELETE FROM durable_memory WHERE id = ?", (memory_id,)).rowcount == 1
        except sqlite3.Error as exc:
            raise StorageError(f"Could not delete durable memory: {exc}") from exc

    def relevant_memory(self, workspace: str, limit: int = 6, project_id: str | None = None) -> str:
        lines = []
        for item in reversed(self.list_memory(workspace, limit, project_id)):
            label = "User-confirmed decision" if item["kind"] == "user_decision" else "Observed prior result"
            lines.append(f"{label}: {item['content']}")
        return "\n".join(lines)[:6_000]

    def create_run(self, entry: dict) -> None:
        values = {
            "run_id": entry["run_id"], "conversation_id": entry.get("conversation_id"),
            "project_id": entry.get("project_id"), "workspace": entry["workspace"], "model": entry["model"], "task": entry["task"],
            "model_options_json": self._json(entry.get("model_options")) if entry.get("model_options") is not None else None,
            "provider": entry.get("provider") or "ollama", "provider_endpoint": entry.get("provider_endpoint"),
            "provider_auth": entry.get("provider_auth"), "provider_account": entry.get("provider_account"),
            "project_system_prompt": entry.get("project_system_prompt"), "budget_usd": entry.get("budget_usd"),
            "timeout_seconds": entry.get("timeout", 660), "status": entry["status"],
            "started_at": entry["started_at"], "finished_at": entry.get("finished_at"),
            "exit_code": entry.get("exit_code"), "result_json": self._json(entry.get("result")) if entry.get("result") is not None else None,
        }
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO runs(run_id, conversation_id, project_id, workspace, model, model_options_json, provider, provider_endpoint, provider_auth, provider_account, project_system_prompt, budget_usd, task, timeout_seconds, status, "
                    "started_at, finished_at, exit_code, result_json) VALUES(:run_id, :conversation_id, :project_id, :workspace, "
                    ":model, :model_options_json, :provider, :provider_endpoint, :provider_auth, :provider_account, :project_system_prompt, :budget_usd, :task, :timeout_seconds, :status, :started_at, :finished_at, :exit_code, :result_json)",
                    values,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save run: {exc}") from exc

    def update_run_status(self, run_id: str, status: str) -> None:
        try:
            with self._connect() as connection:
                connection.execute("UPDATE runs SET status = ? WHERE run_id = ?", (status, run_id))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not update run status: {exc}") from exc

    def complete_run(self, run_id: str, *, status: str, finished_at: str, exit_code: int | None, result: Any) -> None:
        try:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE runs SET status = ?, finished_at = ?, exit_code = ?, result_json = ? WHERE run_id = ?",
                    (status, finished_at, exit_code, self._json(result) if result is not None else None, run_id),
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save completed run: {exc}") from exc

    def set_run_result(self, run_id: str, result: Any) -> None:
        try:
            with self._connect() as connection:
                connection.execute("UPDATE runs SET result_json = ? WHERE run_id = ?",
                                   (self._json(result) if result is not None else None, run_id))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save run result: {exc}") from exc

    def record_event(self, run_id: str, sequence: int, event: dict) -> None:
        kind = event.get("type") if isinstance(event.get("type"), str) else "unknown"
        stage = event.get("phase") if isinstance(event.get("phase"), str) else kind
        status = event.get("status") if isinstance(event.get("status"), str) else None
        now = utc_now()
        encoded = self._json(event, limit=_MAX_EVENT_BYTES)
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO execution_events(run_id, sequence, event_type, recorded_at, payload_json) "
                    "VALUES(?, ?, ?, ?, ?)", (run_id, sequence, kind, now, encoded),
                )
                connection.execute(
                    "INSERT OR REPLACE INTO stage_results(run_id, sequence, stage, status, recorded_at, result_json) "
                    "VALUES(?, ?, ?, ?, ?, ?)", (run_id, sequence, stage, status, now, encoded),
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save run event: {exc}") from exc

    def save_checkpoint(self, run_id: str, *, stage: str, next_stage: str, state: dict,
                        stage_result: dict) -> dict:
        """Atomically replace the one recoverable boundary for a run."""
        state_json = self._json(state)
        result_json = self._json(stage_result)
        digest = hashlib.sha256(state_json.encode("utf-8")).hexdigest()
        checkpoint = {"run_id": run_id, "format_version": _CHECKPOINT_VERSION, "stage": stage,
                      "next_stage": next_stage, "saved_at": utc_now(), "state_json": state_json,
                      "stage_result_json": result_json, "state_digest": digest}
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO checkpoints(run_id, format_version, stage, next_stage, saved_at, state_json, "
                    "stage_result_json, state_digest, valid, invalid_reason) VALUES(:run_id, :format_version, "
                    ":stage, :next_stage, :saved_at, :state_json, :stage_result_json, :state_digest, 1, NULL) "
                    "ON CONFLICT(run_id) DO UPDATE SET format_version=excluded.format_version, "
                    "stage=excluded.stage, next_stage=excluded.next_stage, saved_at=excluded.saved_at, "
                    "state_json=excluded.state_json, stage_result_json=excluded.stage_result_json, "
                    "state_digest=excluded.state_digest, valid=1, invalid_reason=NULL",
                    checkpoint,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save checkpoint: {exc}") from exc
        return {key: checkpoint[key] for key in ("run_id", "format_version", "stage", "next_stage", "saved_at")}

    def get_checkpoint(self, run_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM checkpoints WHERE run_id = ?", (run_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load checkpoint: {exc}") from exc
        if row is None:
            return None
        checkpoint = dict(row)
        if not checkpoint["valid"]:
            checkpoint["state"] = None
            checkpoint["stage_result"] = None
            return checkpoint
        if checkpoint["format_version"] != _CHECKPOINT_VERSION:
            self.invalidate_checkpoint(run_id, "Unsupported checkpoint format")
            checkpoint["valid"] = 0
            checkpoint["invalid_reason"] = "Unsupported checkpoint format"
            checkpoint["state"] = None
            checkpoint["stage_result"] = None
            return checkpoint
        digest = hashlib.sha256(checkpoint["state_json"].encode("utf-8")).hexdigest()
        if digest != checkpoint["state_digest"]:
            self.invalidate_checkpoint(run_id, "Checkpoint integrity check failed")
            checkpoint["valid"] = 0
            checkpoint["invalid_reason"] = "Checkpoint integrity check failed"
            checkpoint["state"] = None
            checkpoint["stage_result"] = None
            return checkpoint
        try:
            checkpoint["state"] = json.loads(checkpoint["state_json"])
            checkpoint["stage_result"] = json.loads(checkpoint["stage_result_json"])
        except json.JSONDecodeError:
            self.invalidate_checkpoint(run_id, "Checkpoint JSON is invalid")
            checkpoint["valid"] = 0
            checkpoint["invalid_reason"] = "Checkpoint JSON is invalid"
            checkpoint["state"] = None
            checkpoint["stage_result"] = None
        return checkpoint

    def invalidate_checkpoint(self, run_id: str, reason: str) -> None:
        try:
            with self._connect() as connection:
                connection.execute("UPDATE checkpoints SET valid = 0, invalid_reason = ? WHERE run_id = ?",
                                   (reason[:500], run_id))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not invalidate checkpoint: {exc}") from exc

    def interrupt_active_runs(self) -> list[str]:
        """Mark stale in-progress rows on API startup; never start them again."""
        now = utc_now()
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT run_id FROM runs WHERE status IN ('running', 'cancelling')"
                ).fetchall()
                ids = [row["run_id"] for row in rows]
                connection.execute(
                    "UPDATE runs SET status = 'interrupted', finished_at = ?, "
                    "result_json = COALESCE(result_json, ?) WHERE status IN ('running', 'cancelling')",
                    (now, self._json({"status": "interrupted", "reason": "API restarted before terminal result"})),
                )
                # Calls of the stopped processes ended without a recorded outcome.
                connection.execute(
                    f"UPDATE provider_calls SET status = 'interrupted', finished_at = ?, {_INTERRUPTED_COST} "
                    f"WHERE status = 'started' AND run_id IN ({', '.join('?' for _ in ids)})", (now, *ids),
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not mark interrupted runs: {exc}") from exc
        return ids

    def resume_run(self, run_id: str) -> None:
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "UPDATE runs SET status = 'running', finished_at = NULL, exit_code = NULL, result_json = NULL "
                    "WHERE run_id = ?", (run_id,)
                )
                if cursor.rowcount != 1:
                    raise StorageError("Run does not exist")
        except sqlite3.Error as exc:
            raise StorageError(f"Could not mark run for recovery: {exc}") from exc

    @classmethod
    def _run_from_row(cls, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["timeout"] = item.pop("timeout_seconds")
        item["result"] = cls._decoded(item.pop("result_json"))
        item["model_options"] = cls._decoded(item.pop("model_options_json", None))
        # Historical runs recorded no provider; they ran on Ollama.
        item["provider"] = item.get("provider") or "ollama"
        item.setdefault("provider_endpoint", None)
        # Historical OpenAI runs recorded no authentication method; they used an API key.
        if item["provider"] == "openai":
            item["provider_auth"] = item.get("provider_auth") or "api_key"
        elif item["provider"] != "openai_compatible":
            # L15: local OpenAI-compatible runs keep their recorded mode (none or bearer_token).
            item["provider_auth"] = None
        return item

    def get_run(self, run_id: str) -> dict | None:
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load run: {exc}") from exc
        return self._run_from_row(row) if row else None

    def conversation_runs(self, conversation_id: str) -> list[dict]:
        """Run ids and status of one conversation, oldest first, without results."""
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT run_id, status, started_at, finished_at FROM runs WHERE conversation_id = ? "
                    "ORDER BY started_at, rowid", (conversation_id,)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not list conversation runs: {exc}") from exc
        return [dict(row) for row in rows]

    def list_events(self, run_id: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT sequence, event_type, payload_json FROM execution_events WHERE run_id = ? ORDER BY sequence",
                    (run_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load run events: {exc}") from exc
        return [{"sequence": row["sequence"], "event_type": row["event_type"], "payload": self._decoded(row["payload_json"])} for row in rows]

    def last_event_sequence(self, run_id: str) -> int:
        """Return the highest stored event sequence of a run, or 0 if it has none."""
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT COALESCE(MAX(sequence), 0) AS last FROM execution_events WHERE run_id = ?", (run_id,),
                ).fetchone()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load run events: {exc}") from exc
        return int(row["last"])

    # L08 usage accounting -------------------------------------------------------------------

    def start_provider_call(self, call: dict) -> None:
        """Record a provider call when it starts; a repeated record of the same call_id changes nothing."""
        values = {key: call.get(key) for key in ("call_id", "run_id", "provider", "model", "auth", "billing")}
        values["started_at"] = call.get("started_at") or utc_now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO provider_calls(call_id, run_id, provider, model, auth, billing, status, "
                    "started_at) VALUES(:call_id, :run_id, :provider, :model, :auth, :billing, 'started', :started_at)",
                    values,
                )
        except sqlite3.Error as exc:
            raise StorageError(f"Could not record provider call: {exc}") from exc

    def finish_provider_call(self, call_id: str, *, status: str, duration_ms: int | None,
                             usage: dict | None, error: dict | None = None) -> dict | None:
        """Record a call's outcome exactly once; a later record of the same call is ignored (no double count).

        L14: the API consumption value is calculated from the reported usage and the price snapshot stored
        when the call started. Returns the cost record, or None when the outcome was already recorded.
        """
        if status not in ("succeeded", "failed"):
            raise StorageError(f"Invalid provider call status: {status}")
        usage = usage if isinstance(usage, dict) else {}
        error = error if isinstance(error, dict) else {}
        values = {key: usage.get(key) if isinstance(usage.get(key), int) and not isinstance(usage.get(key), bool)
                  and usage.get(key) >= 0 else None for key in USAGE_COLUMNS}
        values.update(call_id=call_id, status=status, finished_at=utc_now(), duration_ms=duration_ms,
                      error_kind=error.get("kind"), error_code=error.get("code"), error_status=error.get("status_code"),
                      # Already redacted by ProviderError; bounded, never a raw response body.
                      error_message=str(error["message"])[:500] if error.get("message") else None)
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT provider, billing, price_json FROM provider_calls "
                                         "WHERE call_id = ? AND status = 'started'", (call_id,)).fetchone()
                if row is None:
                    return None
                cost = pricing.call_cost(row["provider"], row["billing"], values, self._decoded(row["price_json"]))
                if (row["billing"] == "api" and error.get("rejected_before_inference") is True
                        and all(values[key] is None for key in USAGE_COLUMNS)):
                    # v1.2.4 Phase C: a documented billing refusal (no credit, spend or usage limit) admitted no
                    # inference. The call keeps its error and its reservation amount for the record; its cost is
                    # not applicable and the reservation no longer counts against budgets (budget_spend).
                    cost = {"status": "not_applicable", "cost_usd": None, "reason": REJECTED_BEFORE_INFERENCE}
                values.update(cost_status=cost["status"], cost_usd=cost["cost_usd"], cost_reason=cost["reason"])
                assignments = ", ".join(f"{key} = :{key}" for key in values if key != "call_id")
                cursor = connection.execute(
                    f"UPDATE provider_calls SET {assignments} WHERE call_id = :call_id AND status = 'started'", values)
        except sqlite3.Error as exc:
            raise StorageError(f"Could not record provider call result: {exc}") from exc
        return cost if cursor.rowcount == 1 else None

    def interrupt_provider_calls(self, run_id: str) -> int:
        """After a run's process ended: its calls still 'started' never finished (cancel, kill, crash)."""
        try:
            with self._connect() as connection:
                return connection.execute(
                    f"UPDATE provider_calls SET status = 'interrupted', finished_at = ?, {_INTERRUPTED_COST} "
                    "WHERE run_id = ? AND status = 'started'", (utc_now(), run_id)).rowcount
        except sqlite3.Error as exc:
            raise StorageError(f"Could not close provider calls: {exc}") from exc

    # L14 cost and budget management -----------------------------------------------------------

    @staticmethod
    def _budget_limits(connection: sqlite3.Connection, run_id: str) -> dict:
        row = connection.execute(
            "SELECT r.budget_usd, r.project_id, p.project_budget_usd, p.project_budget_since FROM runs AS r "
            "LEFT JOIN projects AS p ON p.project_id = r.project_id WHERE r.run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise StorageError("Run does not exist")
        return dict(row)

    @staticmethod
    def _scope_calls(connection: sqlite3.Connection, scope: str, key: str, since: str | None = None) -> list[dict]:
        if scope == "run":
            rows = connection.execute("SELECT * FROM provider_calls WHERE run_id = ?", (key,)).fetchall()
        else:
            rows = connection.execute(
                "SELECT c.* FROM provider_calls AS c JOIN runs AS r ON r.run_id = c.run_id "
                "WHERE r.project_id = ? AND c.started_at >= ?", (key, since or "")).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _budget_scope(limit: str | None, calls: list[dict], since: str | None = None) -> dict:
        """What a budget has used: calculated values, open reservations, and the reserved estimate of calls
        whose value stayed unknown (failed without usage, interrupted). A paid call of unknown value without
        a reservation makes the budget impossible to evaluate safely (``unbounded_calls``)."""
        spend = budget_spend(calls)
        used = spend["calculated"] + spend["reserved_open"] + spend["reserved_uncertain"]
        result = {"limit_usd": limit, "active": limit is not None, "since": since,
                  "calculated_usd": pricing.format_amount(spend["calculated"]),
                  "reserved_open_usd": pricing.format_amount(spend["reserved_open"]),
                  "reserved_uncertain_usd": pricing.format_amount(spend["reserved_uncertain"]),
                  "used_usd": pricing.format_amount(used), "unknown_calls": spend["unknown_calls"],
                  "unbounded_calls": spend["unbounded_calls"], "remaining_usd": None}
        if limit is not None:
            result["remaining_usd"] = pricing.format_amount(Decimal(limit) - used)
        return result

    def reserve_provider_call(self, call: dict, *, price: dict | None, estimate: dict | None) -> dict:
        """Check the run and project budgets and record the starting call in one atomic transaction.

        ``BEGIN IMMEDIATE`` takes SQLite's write lock before reading, so concurrent engine processes (parallel
        runs of one project) check and reserve one after another and never both claim the same remaining
        budget. The transaction ends before the network call. A refused call is not recorded: it never
        reached the provider. Without an active budget, or for local and plan billing, the call is recorded
        as before (L08), with its price snapshot.
        """
        values = {key: call.get(key) for key in ("call_id", "run_id", "provider", "model", "auth", "billing")}
        values["started_at"] = call.get("started_at") or utc_now()
        values["price_json"] = self._json(price) if price is not None else None
        values["cost_status"] = None if values["billing"] == "api" else "not_applicable"
        values["cost_reason"] = None if values["billing"] == "api" else values["billing"]
        values["reserved_usd"] = None
        decision: dict[str, Any] = {"allowed": True, "reason": None, "message": None}
        try:
            with self._connect() as connection:
                connection.commit()
                connection.execute("BEGIN IMMEDIATE")
                limits = self._budget_limits(connection, values["run_id"])
                run_scope = self._budget_scope(limits["budget_usd"], self._scope_calls(connection, "run", values["run_id"]))
                project_scope = None
                if limits["project_id"]:
                    project_scope = self._budget_scope(
                        limits["project_budget_usd"],
                        self._scope_calls(connection, "project", limits["project_id"], limits["project_budget_since"])
                        if limits["project_budget_usd"] is not None else [], limits["project_budget_since"])
                decision.update(run=run_scope, project=project_scope, estimate=estimate)
                active = [(name, scope) for name, scope in (("run", run_scope), ("project", project_scope))
                          if scope is not None and scope["active"]]
                if values["billing"] == "api" and active:
                    refusal = _budget_refusal(active, estimate, values["model"])
                    if refusal is not None:
                        decision.update(allowed=False, **refusal)
                        return decision
                    values["reserved_usd"] = estimate["estimate_usd"]
                connection.execute(
                    "INSERT OR IGNORE INTO provider_calls(call_id, run_id, provider, model, auth, billing, status, "
                    "started_at, price_json, cost_status, cost_reason, reserved_usd) VALUES(:call_id, :run_id, "
                    ":provider, :model, :auth, :billing, 'started', :started_at, :price_json, :cost_status, "
                    ":cost_reason, :reserved_usd)", values)
        except sqlite3.Error as exc:
            raise StorageError(f"Could not check the budget or record the provider call: {exc}") from exc
        decision["reserved_usd"] = values["reserved_usd"]
        return decision

    def budget_status(self, *, run_id: str | None = None, project_id: str | None = None) -> dict:
        """The budgets of a run (and its project) or of a project, with what they have used so far."""
        try:
            with self._connect() as connection:
                if run_id is not None:
                    limits = self._budget_limits(connection, run_id)
                    project_id = limits["project_id"]
                    run_scope = self._budget_scope(limits["budget_usd"], self._scope_calls(connection, "run", run_id))
                else:
                    run_scope = None
                project = connection.execute(
                    "SELECT run_budget_usd, project_budget_usd, project_budget_since FROM projects WHERE project_id = ?",
                    (project_id,)).fetchone() if project_id else None
                project_scope = None
                if project is not None:
                    limit, since = project["project_budget_usd"], project["project_budget_since"]
                    calls = self._scope_calls(connection, "project", project_id, since) if limit is not None else []
                    project_scope = {**self._budget_scope(limit, calls, since),
                                     "run_budget_default_usd": project["run_budget_usd"]}
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load budgets: {exc}") from exc
        return {"currency": pricing.CURRENCY, "run": run_scope, "project": project_scope,
                "estimates_only": True}

    def set_project_budget(self, project_id: str, *, run_budget_usd: str | None,
                           project_budget_usd: str | None) -> dict:
        """Set or disable the default run budget and the project budget, recording every change.

        Enabling the project budget starts its scope now: earlier costs stay visible but are not counted.
        Changing an enabled limit keeps the scope; disabling it ends the scope. Nothing resets automatically.
        """
        now = utc_now()
        try:
            with self._connect() as connection:
                connection.commit()
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT run_budget_usd, project_budget_usd, project_budget_since "
                                         "FROM projects WHERE project_id = ?", (project_id,)).fetchone()
                if row is None:
                    raise StorageError("Project does not exist")
                since = row["project_budget_since"]
                if project_budget_usd is None:
                    since = None
                elif row["project_budget_usd"] is None:
                    since = now
                connection.execute("UPDATE projects SET run_budget_usd = ?, project_budget_usd = ?, "
                                   "project_budget_since = ? WHERE project_id = ?",
                                   (run_budget_usd, project_budget_usd, since, project_id))
                for budget, old, new in (("run_default", row["run_budget_usd"], run_budget_usd),
                                         ("project", row["project_budget_usd"], project_budget_usd)):
                    if old != new or (budget == "project" and since != row["project_budget_since"]):
                        connection.execute(
                            "INSERT INTO budget_changes(project_id, budget, old_limit_usd, new_limit_usd, scope_since, "
                            "changed_at) VALUES(?, ?, ?, ?, ?, ?)",
                            (project_id, budget, old, new, since if budget == "project" else None, now))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save budget: {exc}") from exc
        return {"run_budget_usd": run_budget_usd, "project_budget_usd": project_budget_usd,
                "project_budget_since": since}

    def set_run_budget(self, run_id: str, budget_usd: str | None) -> None:
        """Adjust or disable one run's budget (e.g. before resuming a run stopped by its budget)."""
        try:
            with self._connect() as connection:
                row = connection.execute("SELECT budget_usd, project_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                if row is None:
                    raise StorageError("Run does not exist")
                connection.execute("UPDATE runs SET budget_usd = ? WHERE run_id = ?", (budget_usd, run_id))
                if row["budget_usd"] != budget_usd:
                    connection.execute(
                        "INSERT INTO budget_changes(project_id, run_id, budget, old_limit_usd, new_limit_usd, changed_at) "
                        "VALUES(?, ?, 'run', ?, ?, ?)", (row["project_id"], run_id, row["budget_usd"], budget_usd, utc_now()))
        except sqlite3.Error as exc:
            raise StorageError(f"Could not save run budget: {exc}") from exc

    def list_budget_changes(self, project_id: str, limit: int = 50) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute("SELECT * FROM budget_changes WHERE project_id = ? ORDER BY change_id DESC "
                                          "LIMIT ?", (project_id, limit)).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load budget changes: {exc}") from exc
        return [dict(row) for row in rows]

    def list_provider_calls(self, run_id: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute("SELECT * FROM provider_calls WHERE run_id = ? ORDER BY started_at, rowid",
                                          (run_id,)).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load provider calls: {exc}") from exc
        return [dict(row) for row in rows]

    def usage_summary(self, *, run_id: str | None = None, project_id: str | None = None,
                      task_id: str | None = None, group_by: tuple[str, ...] = ()) -> dict:
        """Aggregated provider usage of one run, one task (all its attempts), or one project.

        Only recorded values are summed. ``reported_calls`` tells for how many calls a value was
        reported; ``complete`` is false when any call lacks input or output tokens, when calls are
        still open or interrupted, or when a run started before per-call recording (``legacy_runs``),
        so a known sum is never mistaken for the whole usage.
        """
        unknown = [dimension for dimension in group_by if dimension not in USAGE_DIMENSIONS]
        if unknown or sum(value is not None for value in (run_id, project_id, task_id)) != 1:
            raise StorageError("Usage summary needs exactly one of run_id, project_id, task_id and known dimensions")
        task_join = ("LEFT JOIN project_tasks AS t ON t.conversation_id = r.conversation_id "
                     "AND r.conversation_id IS NOT NULL")
        if run_id is not None:
            where, params = "r.run_id = ?", (run_id,)
        elif task_id is not None:
            where, params = "t.task_id = ?", (task_id,)
        else:
            where, params = "r.project_id = ?", (project_id,)
        try:
            with self._connect() as connection:
                since = connection.execute("SELECT value FROM schema_meta WHERE key = ?",
                                           (_PROVIDER_CALLS_MIGRATION_KEY,)).fetchone()["value"]
                runs = connection.execute(f"SELECT r.run_id, r.started_at, r.provider, r.provider_auth FROM runs AS r "
                                          f"{task_join} WHERE {where}", params).fetchall()
                calls = connection.execute(
                    f"SELECT c.*, t.task_id FROM provider_calls AS c JOIN runs AS r ON r.run_id = c.run_id "
                    f"{task_join} WHERE {where} ORDER BY c.started_at, c.rowid", params).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load usage: {exc}") from exc
        calls = [dict(row) for row in calls]
        summary = summarize_calls(calls)
        legacy = sorted(row["run_id"] for row in runs if row["started_at"] < since)
        summary["runs"] = len(runs)
        summary["legacy_runs"] = len(legacy)
        if legacy:
            summary["complete"] = False
        # A cloud API run from before per-call recording has costs that were never recorded: the cost sum
        # must not claim to be complete (local and ChatGPT-plan runs have no API costs).
        legacy_paid = sum(row["started_at"] < since and row["provider"] in ("openai", "anthropic")
                          and row["provider_auth"] != "chatgpt" for row in runs)
        if legacy_paid:
            cost = summary["cost"]
            cost.update(legacy_api_runs=legacy_paid, complete=False,
                        status="incomplete" if cost["calculated_calls"] else "unknown")
        groups: dict[tuple, list[dict]] = {}
        for call in calls:
            groups.setdefault(tuple(call.get(dimension) for dimension in group_by), []).append(call)
        if group_by:
            summary["groups"] = [{"key": dict(zip(group_by, key)), **summarize_calls(items)}
                                 for key, items in groups.items()]
        summary["recorded_since"] = since
        return summary

    def list_stage_results(self, run_id: str) -> list[dict]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT sequence, stage, status, recorded_at, result_json FROM stage_results "
                    "WHERE run_id = ? ORDER BY sequence", (run_id,)
                ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"Could not load stage results: {exc}") from exc
        return [{**dict(row), "result": self._decoded(row["result_json"])} for row in rows]


def summarize_calls(calls: list[dict]) -> dict:
    """Sum the recorded usage of provider calls without turning an unreported value into zero (L08)."""
    statuses = {status: sum(call.get("status") == status for call in calls) for status in PROVIDER_CALL_STATUSES}
    tokens: dict[str, int | None] = {}
    reported: dict[str, int] = {}
    for key in USAGE_COLUMNS:
        values = [call[key] for call in calls if isinstance(call.get(key), int)]
        tokens[key] = sum(values) if values else None
        reported[key] = len(values)
    with_usage = sum(isinstance(call.get("input_tokens"), int) and isinstance(call.get("output_tokens"), int)
                     for call in calls)
    durations = [call["duration_ms"] for call in calls if isinstance(call.get("duration_ms"), int)]
    errors: dict[str, int] = {}
    for call in calls:
        if call.get("error_kind"):
            errors[call["error_kind"]] = errors.get(call["error_kind"], 0) + 1
    return {"calls": len(calls), "succeeded": statuses["succeeded"], "failed": statuses["failed"],
            "interrupted": statuses["interrupted"], "in_progress": statuses["started"],
            "tokens": tokens, "reported_calls": reported, "calls_without_usage": len(calls) - with_usage,
            "complete": with_usage == len(calls) and not statuses["started"] and not statuses["interrupted"],
            "duration_seconds": round(sum(durations) / 1000, 3) if durations else None,
            "error_kinds": errors, "cost": summarize_costs(calls)}


def summarize_costs(calls: list[dict]) -> dict:
    """The API consumption value of provider calls (L14): only calculated values are summed.

    ``unknown_calls`` (API calls whose value cannot be determined: no price, missing usage, interrupted, or
    recorded before L14 without a price snapshot) are counted, never valued as zero, and make the sum
    incomplete. Local and plan calls are ``not_applicable_calls``: no external API fees.
    """
    total, calculated, unknown, not_applicable, open_calls = Decimal(0), 0, 0, 0, 0
    reasons: dict[str, int] = {}
    for call in calls:
        status = call.get("cost_status")
        if status == "calculated":
            calculated += 1
            total += Decimal(call["cost_usd"])
        elif status == "not_applicable" or (status is None and call.get("billing") in ("local", "chatgpt_plan")):
            not_applicable += 1
        elif status is None and call.get("status") == "started":
            open_calls += 1
        else:
            unknown += 1
            reason = call.get("cost_reason") or "no_price_snapshot"
            reasons[reason] = reasons.get(reason, 0) + 1
    spend = budget_spend(calls)
    return {"currency": pricing.CURRENCY, "calculated_usd": pricing.format_amount(total) if calculated else None,
            "calculated_calls": calculated, "unknown_calls": unknown, "not_applicable_calls": not_applicable,
            "open_calls": open_calls, "unknown_reasons": reasons,
            "reserved_open_usd": pricing.format_amount(spend["reserved_open"]) if spend["reserved_open"] else None,
            "reserved_uncertain_usd": (pricing.format_amount(spend["reserved_uncertain"])
                                       if spend["reserved_uncertain"] else None),
            "complete": unknown == 0 and open_calls == 0,
            "status": ("not_applicable" if calls and not_applicable == len(calls) else
                       "calculated" if calculated and unknown == 0 and open_calls == 0 else
                       "incomplete" if calculated else "unknown" if unknown or open_calls else "none")}


def budget_spend(calls: list[dict]) -> dict:
    """What API calls count against a budget: calculated values, the reservations of open calls, and the
    reserved estimate of calls whose value stayed unknown (never zero, never silently released)."""
    spend = {"calculated": Decimal(0), "reserved_open": Decimal(0), "reserved_uncertain": Decimal(0),
             "unknown_calls": 0, "unbounded_calls": 0}
    for call in calls:
        if call.get("billing") != "api":
            continue
        if call.get("cost_reason") == REJECTED_BEFORE_INFERENCE:
            # Released reservation: the provider refused the request for billing reasons before inference.
            continue
        if call.get("cost_status") == "calculated":
            spend["calculated"] += Decimal(call["cost_usd"])
            continue
        reserved = Decimal(call["reserved_usd"]) if call.get("reserved_usd") else None
        if call.get("status") != "started":
            spend["unknown_calls"] += 1
        if reserved is None:
            spend["unbounded_calls"] += 1
        else:
            spend["reserved_open" if call.get("status") == "started" else "reserved_uncertain"] += reserved
    return spend


def _budget_refusal(active: list[tuple[str, dict]], estimate: dict | None, model: str) -> dict | None:
    """Why a paid call may not start under the active budgets, or None when every budget allows it."""
    names = {"run": "Run-Budget", "project": "Projektbudget"}
    if not estimate or estimate.get("estimate_usd") is None:
        reason = (estimate or {}).get("reason") or "no_estimate"
        message = {"no_price": f"Kein lokal hinterlegter Preis für das Modell {model}: die Kosten sind nicht bewertbar.",
                   "max_output_unknown": "Keine maximale Output-Token-Anzahl festgelegt (OpenAI: max_output_tokens): "
                                         "die maximalen Kosten des Aufrufs sind nicht abschätzbar."}.get(
            reason, "Die maximalen Kosten des Aufrufs sind nicht abschätzbar.")
        return {"reason": f"estimate_{reason}", "scope": active[0][0], "message": message}
    for name, scope in active:
        if scope["unbounded_calls"]:
            return {"reason": "uncertain_costs", "scope": name,
                    "message": f"{names[name]}: {scope['unbounded_calls']} frühere(r) API-Aufruf(e) ohne bewertbare "
                               "Kosten und ohne Reservierung; das Budget ist nicht sicher bewertbar."}
        if Decimal(scope["used_usd"]) + Decimal(estimate["estimate_usd"]) > Decimal(scope["limit_usd"]):
            return {"reason": "budget_exhausted", "scope": name,
                    "message": f"{names[name]} von {scope['limit_usd']} USD reicht nicht: verbraucht oder reserviert "
                               f"{scope['used_usd']} USD, geschätztes Maximum des nächsten Aufrufs "
                               f"{estimate['estimate_usd']} USD."}
    return None


def run_result_usage(summary: dict, process_usage: dict | None = None) -> dict:
    """The run-wide usage stored in a run's result (all processes, recoveries included).

    Keeps the flat keys of earlier results (model_calls, input_tokens, ...) for the GUI and
    history; token keys are present only when at least one call reported them.
    """
    usage = {key: value for key, value in (process_usage or {}).items()
             if key in ("elapsed_seconds", "billing", "provider", "model", "auth")}
    usage.update(model_calls=summary["calls"], succeeded_calls=summary["succeeded"], failed_calls=summary["failed"],
                 interrupted_calls=summary["interrupted"] + summary["in_progress"],
                 calls_without_usage=summary["calls_without_usage"], usage_complete=summary["complete"],
                 call_duration_seconds=summary["duration_seconds"], scope="run")
    if summary.get("legacy_runs"):
        usage["legacy"] = True
    for key, value in summary["tokens"].items():
        if value is not None:
            usage[key] = value
    usage["cost"] = summary["cost"]
    return usage
