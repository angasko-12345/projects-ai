"""SQLite owner for remote MCP OAuth state (clients, codes, tokens).

Only sha256 hashes of secrets, codes, and tokens are ever stored. The
plaintext values exist only in the caller's memory at creation time.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .constants import REMOTE_TOKEN_TTL_SECONDS, SQLITE_BUSY_TIMEOUT_MS

_V1_STATEMENTS: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS oauth_clients (
    client_id TEXT PRIMARY KEY,
    client_secret_hash TEXT,
    client_name TEXT,
    redirect_uris TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS auth_codes (
    code_hash TEXT PRIMARY KEY,
    client_id TEXT,
    redirect_uri TEXT,
    code_challenge TEXT,
    scope TEXT,
    expires_at TEXT,
    used INTEGER NOT NULL DEFAULT 0
)
""",
    """
CREATE TABLE IF NOT EXISTS access_tokens (
    token_hash TEXT PRIMARY KEY,
    client_id TEXT,
    expires_at TEXT,
    created_at TEXT,
    scope TEXT
)
""",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _expiry(ttl_seconds: float) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=float(ttl_seconds))
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def hash_secret(plaintext: str) -> str:
    return hashlib.sha256(str(plaintext).encode("utf-8")).hexdigest()


class RemoteStore:
    """OAuth client/code/token persistence for the remote MCP server."""

    def __init__(self, db_path: str | Path = "agent-bridge-remote.db") -> None:
        self._path_text = (
            ":memory:"
            if str(db_path) == ":memory:"
            else str(Path(db_path).expanduser())
        )
        self._lock = threading.RLock()
        if self._path_text != ":memory:":
            Path(self._path_text).parent.mkdir(parents=True, exist_ok=True)
        try:
            self.connection = sqlite3.connect(
                self._path_text, timeout=30, check_same_thread=False, isolation_level=None
            )
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            self.connection.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
            self.connection.execute("PRAGMA synchronous = NORMAL")
            if self._path_text != ":memory:":
                self.connection.execute("PRAGMA journal_mode = WAL")
            self._migrate()
        except sqlite3.DatabaseError as error:
            raise sqlite3.DatabaseError(
                f"database at {self._path_text} is not readable ({error}); "
                "back up the file and inspect/restore"
            ) from error

    def _migrate(self) -> None:
        # Separate statements inside BEGIN IMMEDIATE; never executescript,
        # which would commit the pending transaction and defeat rollback.
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in _V1_STATEMENTS:
                self.connection.execute(statement)
            # Additive migration for pre-existing access_tokens tables:
            # CREATE IF NOT EXISTS does not add the scope column.
            columns = {
                str(row[1])
                for row in self.connection.execute(
                    "PRAGMA table_info(access_tokens)"
                ).fetchall()
            }
            if "scope" not in columns:
                self.connection.execute(
                    "ALTER TABLE access_tokens ADD COLUMN scope TEXT"
                )
            self.connection.execute("COMMIT")
        except BaseException:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def close(self) -> None:
        with self._lock:
            self.connection.close()

    @staticmethod
    def _client_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            uris = json.loads(row["redirect_uris"])
        except (TypeError, ValueError):
            uris = []
        return {
            "client_id": row["client_id"],
            "client_secret_hash": row["client_secret_hash"],
            "client_name": row["client_name"],
            "redirect_uris": uris if isinstance(uris, list) else [],
            "created_at": row["created_at"],
        }

    def create_client(
        self,
        name: str,
        redirect_uris: list[str],
        secret_hash_or_none: str | None,
    ) -> str:
        client_id = uuid.uuid4().hex
        with self._lock:
            self.connection.execute(
                "INSERT INTO oauth_clients(client_id, client_secret_hash, "
                "client_name, redirect_uris, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    client_id,
                    secret_hash_or_none,
                    str(name or ""),
                    json.dumps([str(uri) for uri in redirect_uris]),
                    _utc_now(),
                ),
            )
        return client_id

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT client_id, client_secret_hash, client_name, redirect_uris, "
                "created_at FROM oauth_clients WHERE client_id = ?",
                (str(client_id),),
            ).fetchone()
        return self._client_dict(row) if row else None

    def create_code(
        self,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scope: str | None = None,
        ttl_seconds: float = 600,
    ) -> str:
        plaintext = secrets.token_urlsafe(32)
        with self._lock:
            self.connection.execute(
                "INSERT INTO auth_codes(code_hash, client_id, redirect_uri, "
                "code_challenge, scope, expires_at, used) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    hash_secret(plaintext),
                    str(client_id),
                    str(redirect_uri),
                    str(code_challenge),
                    str(scope or ""),
                    _expiry(ttl_seconds),
                    0,
                ),
            )
        return plaintext

    def consume_code(self, code: str) -> dict[str, Any] | None:
        """Atomically mark a code used and return its row, or None."""
        if not code:
            return None
        code_hash = hash_secret(str(code))
        with self._lock:
            row = self.connection.execute(
                "SELECT code_hash, client_id, redirect_uri, code_challenge, scope, "
                "expires_at, used FROM auth_codes WHERE code_hash = ?",
                (code_hash,),
            ).fetchone()
            if row is None or int(row["used"] or 0):
                return None
            expires = _parse_time(row["expires_at"])
            if expires is None or expires <= datetime.now(timezone.utc):
                return None
            cursor = self.connection.execute(
                "UPDATE auth_codes SET used = 1 WHERE code_hash = ? AND used = 0",
                (code_hash,),
            )
            if cursor.rowcount == 0:
                return None
            consumed = self.connection.execute(
                "SELECT code_hash, client_id, redirect_uri, code_challenge, scope, "
                "expires_at, used FROM auth_codes WHERE code_hash = ?",
                (code_hash,),
            ).fetchone()
        return dict(consumed) if consumed else None

    def create_token(
        self,
        client_id: str,
        ttl_seconds: float = REMOTE_TOKEN_TTL_SECONDS,
        scope: str | None = None,
    ) -> str:
        plaintext = secrets.token_urlsafe(32)
        with self._lock:
            self.connection.execute(
                "INSERT INTO access_tokens(token_hash, client_id, expires_at, "
                "created_at, scope) VALUES (?, ?, ?, ?, ?)",
                (
                    hash_secret(plaintext),
                    str(client_id),
                    _expiry(ttl_seconds),
                    _utc_now(),
                    str(scope).strip()
                    if scope and str(scope).strip()
                    else "readonly",
                ),
            )
        return plaintext

    def revoke_all(self) -> None:
        """Delete every access token and authorization code."""
        with self._lock:
            self.connection.execute("DELETE FROM access_tokens")
            self.connection.execute("DELETE FROM auth_codes")

    def validate_token_full(
        self, plaintext: str
    ) -> tuple[str, str | None] | None:
        """Return ``(client_id, scope)`` for a valid token, or None.

        A null or empty stored scope is a legacy token; the scope check
        treats it as read-only. Newly minted tokens always record an
        explicit scope (read-only when none was requested).
        """
        if not plaintext:
            return None
        with self._lock:
            columns = {
                str(row[1])
                for row in self.connection.execute(
                    "PRAGMA table_info(access_tokens)"
                ).fetchall()
            }
            scope_expr = "scope" if "scope" in columns else "NULL"
            row = self.connection.execute(
                f"SELECT client_id, expires_at, {scope_expr} AS scope "
                "FROM access_tokens WHERE token_hash = ?",
                (hash_secret(str(plaintext)),),
            ).fetchone()
        if row is None:
            return None
        expires = _parse_time(row["expires_at"])
        if expires is None or expires <= datetime.now(timezone.utc):
            return None
        scope_value = row["scope"]
        return (
            str(row["client_id"]),
            str(scope_value) if scope_value else None,
        )

    def validate_token(self, plaintext: str) -> str | None:
        validated = self.validate_token_full(plaintext)
        return validated[0] if validated is not None else None


__all__ = ["RemoteStore", "hash_secret"]
