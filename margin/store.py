"""SQLite ledger. The database file lives in data/ and is not committed."""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

from margin.brief import names_from

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  verified_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_tokens (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  purpose TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_user_purpose ON auth_tokens(user_id, purpose);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  csrf_hash TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS user_settings (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS auth_rate_limits (
  bucket TEXT PRIMARY KEY,
  window_started INTEGER NOT NULL,
  attempts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  summary TEXT NOT NULL,
  project TEXT NOT NULL,
  engine TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY,
  note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  text TEXT NOT NULL,
  owner TEXT,
  due TEXT,
  project TEXT,
  urgent INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open',
  source TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as con:
            con.executescript(SCHEMA)
            columns = {row["name"] for row in con.execute("PRAGMA table_info(notes)")}
            if "user_id" not in columns:
                con.execute(
                    "ALTER TABLE notes ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"
                )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_notes_user_created ON notes(user_id, created_at DESC)"
            )
            con.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (1, ?)",
                (_now(),),
            )

    def create_user(self, email: str, password_hash: str) -> int:
        with self._lock, self._connect() as con:
            cursor = con.execute(
                "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?)",
                (email, password_hash, _now()),
            )
            return cursor.lastrowid

    def get_user_by_email(self, email: str) -> dict | None:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None

    def verify_user(self, user_id: int) -> None:
        with self._lock, self._connect() as con:
            con.execute("UPDATE users SET verified_at = ? WHERE id = ?", (_now(), user_id))

    def update_password(self, user_id: int, password_hash: str) -> None:
        with self._lock, self._connect() as con:
            con.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))
            con.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def create_auth_token(
        self, user_id: int, token_hash: str, purpose: str, expires_at: str
    ) -> None:
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM auth_tokens WHERE user_id = ? AND purpose = ?", (user_id, purpose))
            con.execute(
                """
                INSERT INTO auth_tokens (token_hash, user_id, purpose, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token_hash, user_id, purpose, expires_at, _now()),
            )

    def consume_auth_token(self, token_hash: str, purpose: str) -> int | None:
        with self._lock, self._connect() as con:
            row = con.execute(
                "SELECT user_id, expires_at FROM auth_tokens WHERE token_hash = ? AND purpose = ?",
                (token_hash, purpose),
            ).fetchone()
            con.execute("DELETE FROM auth_tokens WHERE token_hash = ?", (token_hash,))
        if row is None or row["expires_at"] <= _now():
            return None
        return row["user_id"]

    def create_session(
        self, user_id: int, token_hash: str, csrf_hash: str, expires_at: str
    ) -> None:
        with self._lock, self._connect() as con:
            con.execute(
                """
                INSERT INTO sessions (token_hash, csrf_hash, user_id, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token_hash, csrf_hash, user_id, expires_at, _now()),
            )

    def update_session_csrf(self, token_hash: str, csrf_hash: str) -> None:
        with self._lock, self._connect() as con:
            con.execute(
                "UPDATE sessions SET csrf_hash = ? WHERE token_hash = ?",
                (csrf_hash, token_hash),
            )

    def get_session(self, token_hash: str) -> dict | None:
        with self._lock, self._connect() as con:
            row = con.execute(
                """
                SELECT s.user_id, s.csrf_hash, s.expires_at, u.email
                FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND u.verified_at IS NOT NULL
                """,
                (token_hash,),
            ).fetchone()
            if row is not None and row["expires_at"] <= _now():
                con.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                return None
        return dict(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def allow_auth_attempt(self, bucket: str, limit: int, window_seconds: int) -> bool:
        now = int(time.time())
        with self._lock, self._connect() as con:
            row = con.execute(
                "SELECT window_started, attempts FROM auth_rate_limits WHERE bucket = ?",
                (bucket,),
            ).fetchone()
            if row is None or now - row["window_started"] >= window_seconds:
                con.execute(
                    """
                    INSERT INTO auth_rate_limits (bucket, window_started, attempts)
                    VALUES (?, ?, 1)
                    ON CONFLICT(bucket) DO UPDATE SET
                      window_started = excluded.window_started,
                      attempts = excluded.attempts
                    """,
                    (bucket, now),
                )
                return True
            if row["attempts"] >= limit:
                return False
            con.execute(
                "UPDATE auth_rate_limits SET attempts = attempts + 1 WHERE bucket = ?",
                (bucket,),
            )
            return True

    def add_note(self, interpreted: dict, body: str, user_id: int) -> dict:
        created = _now()
        with self._lock, self._connect() as con:
            cursor = con.execute(
                """
                INSERT INTO notes (user_id, title, body, summary, project, engine, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    interpreted.get("title") or "Untitled note",
                    body,
                    interpreted.get("summary") or "",
                    interpreted.get("project") or "General",
                    interpreted.get("engine") or "local",
                    created,
                ),
            )
            note_id = cursor.lastrowid
            for action in interpreted.get("actions") or []:
                con.execute(
                    """
                    INSERT INTO actions
                      (note_id, text, owner, due, project, urgent, status, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)
                    """,
                    (
                        note_id,
                        action.get("text") or "",
                        action.get("owner"),
                        action.get("due"),
                        action.get("project") or interpreted.get("project") or "General",
                        1 if action.get("urgent") else 0,
                        action.get("source") or action.get("text") or "",
                        created,
                    ),
                )
        return self.get_note(note_id, user_id)

    def list_notes(self, user_id: int) -> list[dict]:
        with self._lock, self._connect() as con:
            rows = con.execute(
                """
                SELECT n.*,
                  (SELECT COUNT(*) FROM actions a WHERE a.note_id = n.id AND a.status = 'open') AS open_count
                FROM notes n WHERE n.user_id = ?
                ORDER BY n.id DESC
                """,
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_note(self, note_id: int, user_id: int) -> dict | None:
        with self._lock, self._connect() as con:
            row = con.execute(
                "SELECT * FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            ).fetchone()
            if row is None:
                return None
            actions = con.execute(
                "SELECT * FROM actions WHERE note_id = ? ORDER BY id",
                (note_id,),
            ).fetchall()
        note = dict(row)
        note["actions"] = [_action_dict(item) for item in actions]
        return note

    def delete_note(self, note_id: int, user_id: int) -> bool:
        with self._lock, self._connect() as con:
            cursor = con.execute(
                "DELETE FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            )
        return cursor.rowcount > 0

    def all_actions(self, user_id: int) -> list[dict]:
        with self._lock, self._connect() as con:
            rows = con.execute(
                """
                SELECT a.*, n.title AS note_title
                FROM actions a
                JOIN notes n ON n.id = a.note_id
                WHERE n.user_id = ?
                ORDER BY a.id
                """,
                (user_id,),
            ).fetchall()
        return [_action_dict(row) for row in rows]

    def create_action(
        self,
        note_id: int,
        text: str,
        user_id: int,
        owner: str | None = None,
        due: str | None = None,
        urgent: bool = False,
    ) -> dict | None:
        note_id = _positive_int(note_id, "Invalid note")
        text = _action_text(text)
        owner = _owner(owner)
        due = _due_date(due)
        if not isinstance(urgent, bool):
            raise ValueError("Invalid action priority")

        created = _now()
        with self._lock, self._connect() as con:
            note = con.execute(
                "SELECT project FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            ).fetchone()
            if note is None:
                return None
            cursor = con.execute(
                """
                INSERT INTO actions
                  (note_id, text, owner, due, project, urgent, status, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', 'Manually added', ?)
                """,
                (note_id, text, owner, due, note["project"], int(urgent), created),
            )
            action_id = cursor.lastrowid
        return self._action_by_id(action_id, user_id)

    def update_action(self, action_id: int, fields: dict, user_id: int) -> dict | None:
        allowed = {}
        if "text" in fields:
            allowed["text"] = _action_text(fields["text"])
        if "status" in fields:
            status = fields["status"]
            if not isinstance(status, str) or status not in {"open", "done", "dismissed"}:
                raise ValueError("Invalid action status")
            allowed["status"] = status
        if "owner" in fields:
            allowed["owner"] = _owner(fields["owner"])
        if "due" in fields:
            allowed["due"] = _due_date(fields["due"])
        if "urgent" in fields:
            urgent = fields["urgent"]
            if not isinstance(urgent, bool):
                raise ValueError("Invalid action priority")
            allowed["urgent"] = int(urgent)
        if not allowed:
            return self._action_by_id(action_id, user_id)
        assignments = ", ".join(f"{column} = ?" for column in allowed)
        values = list(allowed.values()) + [action_id, user_id]
        with self._lock, self._connect() as con:
            con.execute(
                f"""
                UPDATE actions SET {assignments}
                WHERE id = ? AND note_id IN (SELECT id FROM notes WHERE user_id = ?)
                """,
                values,
            )
        return self._action_by_id(action_id, user_id)

    def delete_action(self, action_id: int, user_id: int) -> bool:
        with self._lock, self._connect() as con:
            cursor = con.execute(
                """
                DELETE FROM actions
                WHERE id = ? AND note_id IN (SELECT id FROM notes WHERE user_id = ?)
                """,
                (action_id, user_id),
            )
        return cursor.rowcount > 0

    def get_setting(self, key: str, default: str = "", user_id: int | None = None) -> str:
        if user_id is not None:
            with self._lock, self._connect() as con:
                row = con.execute(
                    "SELECT value FROM user_settings WHERE user_id = ? AND key = ?",
                    (user_id, key),
                ).fetchone()
            return row["value"] if row is not None else default
        with self._lock, self._connect() as con:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        return row["value"]

    def set_setting(self, key: str, value: str, user_id: int | None = None) -> None:
        with self._lock, self._connect() as con:
            if user_id is not None:
                con.execute(
                    """
                    INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)
                    ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value
                    """,
                    (user_id, key, value),
                )
                return
            con.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def my_names(self, user_id: int | None = None) -> set[str]:
        return names_from(self.get_setting("your_name", "", user_id))

    def _action_by_id(self, action_id: int, user_id: int) -> dict | None:
        for action in self.all_actions(user_id):
            if action["id"] == action_id:
                return action
        return None

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con


def _action_dict(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["urgent"] = bool(item.get("urgent"))
    return item


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _action_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 500:
        raise ValueError("Action text must be between 1 and 500 characters")
    return value.strip()


def _owner(value: object) -> str | None:
    if value in ("", None):
        return None
    if not isinstance(value, str) or len(value.strip()) > 80:
        raise ValueError("Action owner must be 80 characters or fewer")
    return value.strip() or None


def _due_date(value: object) -> str | None:
    if value in ("", None):
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid due date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Invalid due date") from exc
    if parsed.isoformat() != value:
        raise ValueError("Invalid due date")
    return parsed.isoformat()


def _positive_int(value: object, message: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(message)
    return value
