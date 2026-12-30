"""SQLite ledger. The database file lives in data/ and is not committed."""

from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timezone
from pathlib import Path

from margin.brief import names_from

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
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
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as con:
            con.executescript(SCHEMA)

    def add_note(self, interpreted: dict, body: str) -> dict:
        created = _now()
        with self._lock, self._connect() as con:
            cursor = con.execute(
                """
                INSERT INTO notes (title, body, summary, project, engine, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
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
        return self.get_note(note_id)

    def list_notes(self) -> list[dict]:
        with self._lock, self._connect() as con:
            rows = con.execute(
                """
                SELECT n.*,
                  (SELECT COUNT(*) FROM actions a WHERE a.note_id = n.id AND a.status = 'open') AS open_count
                FROM notes n
                ORDER BY n.id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_note(self, note_id: int) -> dict | None:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
            if row is None:
                return None
            actions = con.execute(
                "SELECT * FROM actions WHERE note_id = ? ORDER BY id",
                (note_id,),
            ).fetchall()
        note = dict(row)
        note["actions"] = [_action_dict(item) for item in actions]
        return note

    def delete_note(self, note_id: int) -> bool:
        with self._lock, self._connect() as con:
            cursor = con.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        return cursor.rowcount > 0

    def all_actions(self) -> list[dict]:
        with self._lock, self._connect() as con:
            rows = con.execute(
                """
                SELECT a.*, n.title AS note_title
                FROM actions a
                JOIN notes n ON n.id = a.note_id
                ORDER BY a.id
                """
            ).fetchall()
        return [_action_dict(row) for row in rows]

    def create_action(
        self,
        note_id: int,
        text: str,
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
            note = con.execute("SELECT project FROM notes WHERE id = ?", (note_id,)).fetchone()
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
        return self._action_by_id(action_id)

    def update_action(self, action_id: int, fields: dict) -> dict | None:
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
            return self._action_by_id(action_id)
        assignments = ", ".join(f"{column} = ?" for column in allowed)
        values = list(allowed.values()) + [action_id]
        with self._lock, self._connect() as con:
            con.execute(f"UPDATE actions SET {assignments} WHERE id = ?", values)
        return self._action_by_id(action_id)

    def delete_action(self, action_id: int) -> bool:
        with self._lock, self._connect() as con:
            cursor = con.execute("DELETE FROM actions WHERE id = ?", (action_id,))
        return cursor.rowcount > 0

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        return row["value"]

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._connect() as con:
            con.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def my_names(self) -> set[str]:
        return names_from(self.get_setting("your_name", ""))

    def _action_by_id(self, action_id: int) -> dict | None:
        for action in self.all_actions():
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
