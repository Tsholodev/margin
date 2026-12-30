"""Margin, a local desk for messy notes.

Run: python app.py
Then open the URL it prints. Nothing is sent off the machine unless you
set MARGIN_API_KEY.
"""

from __future__ import annotations

import json
import os
from http import HTTPStatus
from datetime import date
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

from margin.ask import answer
from margin.brief import brief_for, explain, rank
from margin.extract import parse_note
from margin.llm import answer_with_model, configured, parse_with_model
from margin.store import Store

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "margin.db"
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "5050"))


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def interpret(text: str, title: str = "", today: date | None = None) -> dict:
    today = today or date.today()
    local = parse_note(text, title, today)
    if not configured():
        return local
    try:
        remote = parse_with_model(text, title or local["title"], today)
    except Exception:
        remote = None
    if not remote:
        local["engine"] = "local, model did not answer"
        return local
    remote["title"] = title.strip() or local["title"]
    if not remote.get("project"):
        remote["project"] = local["project"]
    for action in remote["actions"]:
        action["project"] = remote["project"]
    remote["engine"] = "model"
    return remote


def ledger_payload(store: Store, today: date | None = None) -> dict:
    today = today or date.today()
    names = store.my_names()
    rows = store.all_actions()
    open_rows = rank([row for row in rows if row["status"] == "open"], today, names)
    done = [row for row in rows if row["status"] == "done"]
    dismissed = [row for row in rows if row["status"] == "dismissed"]
    projects = sorted({row["project"] for row in rows if row.get("project")})
    focus_ids = set(brief_for(open_rows)["focus"])
    for row in open_rows:
        row["focus"] = row["id"] in focus_ids
    return {
        "today": today.isoformat(),
        "your_name": store.get_setting("your_name", ""),
        "engine": "model" if configured() else "local",
        "brief": brief_for(open_rows),
        "open": open_rows,
        "done": done,
        "dismissed": dismissed,
        "projects": projects,
    }


def ask_payload(store: Store, question: str) -> dict:
    notes = store.list_notes()
    full_notes = []
    for note in notes:
        loaded = store.get_note(note["id"])
        if loaded:
            full_notes.append(loaded)
    actions = store.all_actions()
    local = answer(question, full_notes, actions)
    if configured() and (local["quotes"] or local["actions"]):
        try:
            prose = answer_with_model(question, local["quotes"], local["actions"])
        except Exception:
            prose = None
        if prose:
            local["lead"] = prose
            local["engine"] = "model"
            return local
    local["engine"] = "local"
    return local


def load_samples() -> list[dict]:
    samples = []
    folder = ROOT / "samples"
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title = next((line.strip() for line in text.splitlines() if line.strip()), path.stem)
        samples.append({"id": path.stem, "title": title[:80], "text": text})
    return samples


def database_path() -> Path:
    configured_path = os.environ.get("MARGIN_DB_PATH")
    if configured_path:
        return Path(configured_path)
    data_dir = os.environ.get("MARGIN_DATA_DIR")
    return Path(data_dir) / "margin.db" if data_dir else DATA


class MarginApplication:
    def __init__(self, store: Store):
        self.store = store

    def __call__(self, environ: dict, start_response) -> list[bytes]:
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/").rstrip("/") or "/"
        try:
            body = self._body(environ) if method == "POST" else {}
            status, content_type, data = self._route(method, path, body)
        except OverflowError:
            status, content_type, data = _json_response(400, {"error": "That note is too long"})
        except ValueError:
            status, content_type, data = _json_response(400, {"error": "Could not read that request"})
        phrase = HTTPStatus(status).phrase
        start_response(
            f"{status} {phrase}",
            [("Content-Type", content_type), ("Content-Length", str(len(data)))],
        )
        return [data]

    def _body(self, environ: dict) -> dict:
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError as exc:
            raise ValueError("Invalid content length") from exc
        if length < 0:
            raise ValueError("Invalid content length")
        if length > 100_000:
            raise OverflowError("That note is too long")
        raw = environ["wsgi.input"].read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Could not read that request") from exc
        if not isinstance(data, dict):
            raise ValueError("Could not read that request")
        return data

    def _route(self, method: str, path: str, body: dict) -> tuple[int, str, bytes]:
        if method == "GET" and path == "/":
            return _file_response(ROOT / "templates" / "index.html", "text/html; charset=utf-8")
        if method == "GET" and path.startswith("/static/"):
            root = (ROOT / "static").resolve()
            target = (root / path[len("/static/") :]).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                return _json_response(404, {"error": "Not found"})
            kind = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}.get(
                target.suffix, "text/plain; charset=utf-8"
            )
            return _file_response(target, kind)
        if method == "GET" and path == "/healthz":
            return _json_response(200, {"ok": True})
        if method == "GET" and path == "/api/samples":
            return _json_response(200, {"samples": load_samples()})
        if method == "GET" and path == "/api/ledger":
            return _json_response(200, ledger_payload(self.store))
        if method == "GET" and path == "/api/notes":
            return _json_response(200, {"notes": self.store.list_notes()})
        if method == "GET" and path.startswith("/api/notes/"):
            note = self.store.get_note(_int_id(path))
            if note is None:
                return _json_response(404, {"error": "No note with that id"})
            return _json_response(200, note)
        if method == "GET" and path == "/api/settings":
            return _json_response(
                200,
                {
                    "your_name": self.store.get_setting("your_name", ""),
                    "engine": "model" if configured() else "local",
                },
            )
        if method == "POST" and path == "/api/settings":
            self.store.set_setting("your_name", str(body.get("your_name") or "").strip()[:80])
            return _json_response(200, {"your_name": self.store.get_setting("your_name", "")})
        if method == "POST" and path == "/api/parse":
            text = str(body.get("text") or "")
            if not text.strip():
                return _json_response(400, {"error": "Paste a note first"})
            return _json_response(200, interpret(text, str(body.get("title") or "")))
        if method == "POST" and path == "/api/notes":
            text = str(body.get("text") or "")
            if not text.strip():
                return _json_response(400, {"error": "Paste a note first"})
            title = str(body.get("title") or "")
            saved = self.store.add_note(interpret(text, title), text.strip())
            return _json_response(200, saved)
        if method == "POST" and path == "/api/notes/delete":
            if not self.store.delete_note(int(body.get("id") or 0)):
                return _json_response(404, {"error": "No note with that id"})
            return _json_response(200, {"ok": True})
        if method == "POST" and path == "/api/actions":
            action = self.store.create_action(
                body.get("note_id"),
                body.get("text"),
                body.get("owner"),
                body.get("due"),
                body.get("urgent", False),
            )
            if action is None:
                return _json_response(404, {"error": "No note with that id"})
            action.update(explain(action, date.today(), self.store.my_names()))
            return _json_response(200, action)
        if method == "POST" and path.startswith("/api/actions/"):
            updated = self.store.update_action(_int_id(path), body)
            if updated is None:
                return _json_response(404, {"error": "No action with that id"})
            updated.update(explain(updated, date.today(), self.store.my_names()))
            return _json_response(200, updated)
        if method == "DELETE" and path.startswith("/api/actions/"):
            if not self.store.delete_action(_int_id(path)):
                return _json_response(404, {"error": "No action with that id"})
            return _json_response(200, {"ok": True})
        if method == "POST" and path == "/api/ask":
            question = str(body.get("question") or "").strip()
            if not question:
                return _json_response(400, {"error": "Ask a question first"})
            return _json_response(200, ask_payload(self.store, question))
        return _json_response(404, {"error": "Not found"})


class _ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _QuietRequestHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return


def create_application(db_path: str | Path | None = None) -> MarginApplication:
    return MarginApplication(Store(db_path or database_path()))


def create_server(db_path: str | Path, host: str = HOST, port: int = PORT):
    return make_server(
        host,
        port,
        create_application(db_path),
        server_class=_ThreadingWSGIServer,
        handler_class=_QuietRequestHandler,
    )


def _json_response(status: int, payload: dict) -> tuple[int, str, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, "application/json; charset=utf-8", data


def _file_response(path: Path, content_type: str) -> tuple[int, str, bytes]:
    return 200, content_type, path.read_bytes()


def _int_id(path: str) -> int:
    return int(path.rstrip("/").split("/")[-1])


def main() -> None:
    load_env()
    data_path = database_path()
    host = os.environ.get("HOST", HOST)
    server = create_server(data_path, host, PORT)
    print(f"Margin is running at http://{host}:{PORT}")
    print(f"Keep this window open. Notes are stored in {data_path}.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
