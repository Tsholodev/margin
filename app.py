"""Margin, a local desk for messy notes.

Run: python app.py
Then open the URL it prints. Nothing is sent off the machine unless you
set MARGIN_API_KEY.
"""

from __future__ import annotations

import json
import os
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from margin.ask import answer
from margin.brief import brief_for, explain, rank
from margin.extract import parse_note
from margin.llm import answer_with_model, configured, parse_with_model
from margin.store import Store

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "margin.db"
HOST = "127.0.0.1"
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


def create_server(db_path: str | Path, host: str = HOST, port: int = PORT) -> ThreadingHTTPServer:
    store = Store(db_path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def log_message(self, fmt: str, *args) -> None:
            return

        def _route(self, method: str) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                if method == "GET" and path == "/":
                    self._file(ROOT / "templates" / "index.html", "text/html; charset=utf-8")
                    return
                if method == "GET" and path.startswith("/static/"):
                    self._static(path)
                    return
                if method == "GET" and path == "/api/samples":
                    self._json({"samples": load_samples()})
                    return
                if method == "GET" and path == "/api/ledger":
                    self._json(ledger_payload(store))
                    return
                if method == "GET" and path == "/api/notes":
                    self._json({"notes": store.list_notes()})
                    return
                if method == "GET" and path.startswith("/api/notes/"):
                    note = store.get_note(_int_id(path))
                    if note is None:
                        self._error(404, "No note with that id")
                        return
                    self._json(note)
                    return
                if method == "GET" and path == "/api/settings":
                    self._json({"your_name": store.get_setting("your_name", ""), "engine": "model" if configured() else "local"})
                    return
                if method == "POST" and path == "/api/settings":
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    store.set_setting("your_name", str(body.get("your_name") or "").strip()[:80])
                    self._json({"your_name": store.get_setting("your_name", "")})
                    return
                if method == "POST" and path == "/api/parse":
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    text = str(body.get("text") or "")
                    if not text.strip():
                        self._error(400, "Paste a note first")
                        return
                    self._json(interpret(text, str(body.get("title") or "")))
                    return
                if method == "POST" and path == "/api/notes":
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    text = str(body.get("text") or "")
                    if not text.strip():
                        self._error(400, "Paste a note first")
                        return
                    title = str(body.get("title") or "")
                    saved = store.add_note(interpret(text, title), text.strip())
                    self._json(saved)
                    return
                if method == "POST" and path == "/api/notes/delete":
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    if not store.delete_note(int(body.get("id") or 0)):
                        self._error(404, "No note with that id")
                        return
                    self._json({"ok": True})
                    return
                if method == "POST" and path.startswith("/api/actions/"):
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    updated = store.update_action(_int_id(path), body)
                    if updated is None:
                        self._error(404, "No action with that id")
                        return
                    names = store.my_names()
                    updated.update(explain(updated, date.today(), names))
                    self._json(updated)
                    return
                if method == "POST" and path == "/api/ask":
                    body, error = self._body()
                    if error:
                        self._error(400, error)
                        return
                    question = str(body.get("question") or "").strip()
                    if not question:
                        self._error(400, "Ask a question first")
                        return
                    self._json(ask_payload(store, question))
                    return
                self._error(404, "Not found")
            except (ValueError, KeyError):
                self._error(400, "Could not read that request")

        def _body(self) -> tuple[dict, str | None]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 100_000:
                return {}, "That note is too long"
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}, None
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {}, "Could not read that request"
            if not isinstance(data, dict):
                return {}, "Could not read that request"
            return data, None

        def _static(self, path: str) -> None:
            root = (ROOT / "static").resolve()
            target = (root / path[len("/static/") :]).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self._error(404, "Not found")
                return
            kind = "text/plain; charset=utf-8"
            if target.suffix == ".css":
                kind = "text/css; charset=utf-8"
            elif target.suffix == ".js":
                kind = "text/javascript; charset=utf-8"
            self._file(target, kind)

        def _file(self, path: Path, content_type: str) -> None:
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _error(self, status: int, message: str) -> None:
            data = json.dumps({"error": message}).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return ThreadingHTTPServer((host, port), Handler)


def _int_id(path: str) -> int:
    return int(path.rstrip("/").split("/")[-1])


def main() -> None:
    load_env()
    server = create_server(DATA, HOST, PORT)
    print(f"Margin is running at http://{HOST}:{PORT}")
    print("Keep this window open. Notes stay in data/margin.db on this machine.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
