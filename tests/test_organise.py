import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.pop("MARGIN_API_KEY", None)

from app import PORT, create_server, database_path, main
from margin.ask import answer
from margin.auth import AuthService, hash_password, verify_password
from margin.brief import rank
from margin.extract import parse_note
from margin.llm import _iso
from margin.store import Store

TODAY = date(2026, 12, 17)
ROOT = Path(__file__).resolve().parents[1]


def load(name: str) -> str:
    return (ROOT / "samples" / name).read_text(encoding="utf-8")


class RankAndAskTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.notes = []
        for index, name in enumerate(
            (
                "01-northwind-standup.md",
                "02-history-voice-note.md",
                "03-harbour-kickoff.md",
            ),
            start=1,
        ):
            body = load(name)
            note = parse_note(body, today=TODAY)
            self.notes.append({"id": index, "title": note["title"], "body": body, "summary": note["summary"]})
            for action in note["actions"]:
                self.rows.append({**action, "status": "open", "note_id": index})

    def test_due_today_outranks_my_later_work(self):
        ranked = rank(self.rows, TODAY, {"me", "i", "lina"})
        self.assertEqual(ranked[0]["owner"], "Jordan")
        self.assertEqual(ranked[0]["due"], "2026-12-17")
        self.assertTrue(any(row["owner"] == "Lina" and row["yours"] for row in ranked))
        self.assertTrue(any(row["owner"] == "Priya" and row["waiting"] for row in ranked))
        self.assertGreater(ranked[0]["score"], next(row["score"] for row in ranked if row["owner"] == "Lina"))
        priya = next(row["score"] for row in ranked if row["owner"] == "Priya")
        soon_personal = next(row["score"] for row in ranked if "Amir" in row["text"])
        self.assertGreater(priya, soon_personal)

    def test_questions_quote_the_notes(self):
        legal = answer("who is chasing legal", self.notes, self.rows)
        self.assertTrue(any(item["owner"] == "Maya" for item in legal["actions"]))
        self.assertTrue(legal["quotes"])

        book = answer("when is the library book due", self.notes, self.rows)
        self.assertTrue(any("library" in item["text"].lower() for item in book["actions"]))
        self.assertEqual(next(item["due"] for item in book["actions"] if "library" in item["text"].lower()), "2026-12-20")

        empty = answer("what is the office wifi password", self.notes, self.rows)
        self.assertEqual(empty["quotes"], [])
        self.assertEqual(empty["actions"], [])

    def test_model_due_date_must_be_a_real_iso_date(self):
        self.assertTrue(_iso("2026-02-28"))
        self.assertFalse(_iso("2026-02-31"))
        self.assertFalse(_iso("2026-2-03"))


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / "margin.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_password_hash_and_verification(self):
        encoded = hash_password("a-long-password-for-tests")
        self.assertNotIn("a-long-password-for-tests", encoded)
        self.assertTrue(verify_password("a-long-password-for-tests", encoded))
        self.assertFalse(verify_password("incorrect-password", encoded))

    def test_registration_persists_and_login_logout_need_no_email(self):
        service = AuthService(self.store)
        password = "a-secure-test-password"
        with patch.dict(os.environ, {}, clear=True):
            service.register("owner@example.test", password, "test-ip")
            stored = self.store.get_user_by_email("owner@example.test")
            self.assertIsNotNone(stored)
            self.assertNotEqual(stored["password_hash"], password)
            self.assertTrue(verify_password(password, stored["password_hash"]))
            self.assertEqual(
                Store(self.store.path).get_user_by_email("owner@example.test")["password_hash"],
                stored["password_hash"],
            )
            self.assertIsNone(stored["verified_at"])

            service.register("owner@example.test", "another-secure-password", "test-ip")
            self.assertEqual(
                self.store.get_user_by_email("owner@example.test")["password_hash"],
                stored["password_hash"],
            )

            _, csrf, cookie = service.login(
                "owner@example.test", password, "login-ip", True
            )
            cookie_header = cookie.split(";", 1)[0]
            session, token = service.session(cookie_header)
            self.assertIsNotNone(session)
            self.assertTrue(cookie.endswith("Secure"))
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)
            self.assertTrue(service.csrf_valid(session, csrf))

            logout_cookie = service.logout(token, True)
            self.assertIn("Max-Age=0", logout_cookie)
            self.assertIsNone(service.session(cookie_header)[0])

    def test_expired_session_is_rejected(self):
        service = AuthService(self.store)
        password = "a-secure-test-password"
        service.register("owner@example.test", password, "register-ip")
        _, _, cookie = service.login("owner@example.test", password, "login-ip", False)
        cookie_header = cookie.split(";", 1)[0]
        _, token = service.session(cookie_header)
        self.assertIsNotNone(token)
        with self.store._connect() as con:
            con.execute(
                "UPDATE sessions SET expires_at = ? WHERE token_hash = ?",
                ("2000-01-01T00:00:00+00:00", hashlib.sha256(token.encode()).hexdigest()),
            )
        self.assertIsNone(service.session(cookie_header)[0])

    def test_existing_unowned_notes_remain_unassigned_after_migration(self):
        path = Path(self.tmp.name) / "legacy.db"
        with sqlite3.connect(path) as con:
            con.execute(
                """
                CREATE TABLE notes (
                  id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
                  summary TEXT NOT NULL, project TEXT NOT NULL, engine TEXT NOT NULL,
                  created_at TEXT NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE TABLE actions (
                  id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                  text TEXT NOT NULL, owner TEXT, due TEXT, project TEXT,
                  urgent INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open',
                  source TEXT, created_at TEXT NOT NULL
                )
                """
            )
            con.execute(
                "INSERT INTO notes VALUES (1, 'Legacy', 'old note', '', 'General', 'local', '2026-01-01')"
            )
            con.execute(
                "INSERT INTO actions (note_id, text, project, created_at) VALUES (1, 'Legacy action', 'General', '2026-01-01')"
            )
        migrated = Store(path)
        user_id = migrated.create_user("new@example.test", hash_password("a-secure-test-password"))
        row = migrated.get_note(1, user_id)
        self.assertIsNone(row)
        self.assertEqual(migrated.all_actions(user_id), [])
        with sqlite3.connect(path) as con:
            self.assertIsNone(con.execute("SELECT user_id FROM notes WHERE id = 1").fetchone()[0])
            self.assertEqual(con.execute("SELECT COUNT(*) FROM notes").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 1)


class ServerTests(unittest.TestCase):
    def setUp(self):
        class FixedDate(date):
            @classmethod
            def today(cls):
                return TODAY

        self.date_patcher = patch("app.date", FixedDate)
        self.date_patcher.start()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.httpd = create_server(Path(self.tmp.name) / "margin.db", "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.app = self.httpd.get_app()
        self.user_id = self.app.store.create_user(
            "owner@example.test", hash_password("a-secure-test-password")
        )
        _, self.csrf, cookie = self.app.auth.login(
            "owner@example.test", "a-secure-test-password", "127.0.0.1", False
        )
        self.credentials = {"cookie": cookie.split(";", 1)[0], "csrf": self.csrf}
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()
        self.date_patcher.stop()

    def test_save_rank_done_and_ask(self):
        page = self._request("/")
        self.assertIn("Margin", page)
        self.assertIn("Your private workspace", page)
        self.assertIn("Notes and actions are scoped to your account", page)
        self.assertNotIn("shared public demo", page.lower())
        self.assertNotIn("visitors can see", page.lower())

        saved = self._request(
            "/api/notes",
            {"title": "", "text": load("01-northwind-standup.md")},
        )
        self.assertEqual(len(saved["actions"]), 4)
        self.assertIn("cut", saved["summary"].lower())

        ledger = self._request("/api/ledger")
        self.assertEqual(ledger["open"][0]["owner"], "Jordan")
        self.assertIn("due today", ledger["brief"]["headline"].lower())

        done = self._request(f"/api/actions/{ledger['open'][0]['id']}", {"status": "done"})
        self.assertEqual(done["status"], "done")
        ledger = self._request("/api/ledger")
        self.assertEqual(len(ledger["done"]), 1)
        self.assertNotEqual(ledger["open"][0]["owner"], "Jordan")

        self._request("/api/notes", {"text": load("02-history-voice-note.md")})
        found = self._request("/api/ask", {"question": "when is the library book due"})
        self.assertTrue(any("library" in item["text"].lower() for item in found["actions"]))
        self.assertEqual(found["engine"], "local")

    def test_add_to_ledger_saves_the_preview_actions_for_the_signed_in_user(self):
        text = load("01-northwind-standup.md")
        preview = self._request("/api/parse", {"title": "", "text": text})
        self.assertTrue(preview["actions"])

        with patch("app.interpret", side_effect=AssertionError("note was parsed again")):
            saved = self._request(
                "/api/notes",
                {
                    "title": "",
                    "text": text,
                    "interpretation": preview,
                },
            )

        self.assertEqual(len(saved["actions"]), len(preview["actions"]))
        for expected, actual in zip(preview["actions"], saved["actions"]):
            for field in ("text", "owner", "due", "project", "urgent", "source"):
                self.assertEqual(actual[field], expected[field])

        with self.app.store._connect() as con:
            note_owner = con.execute(
                "SELECT user_id FROM notes WHERE id = ?", (saved["id"],)
            ).fetchone()["user_id"]
        self.assertEqual(note_owner, self.user_id)

        ledger = self._request("/api/ledger")
        ledger_ids = {action["id"] for action in ledger["open"]}
        self.assertTrue({action["id"] for action in saved["actions"]}.issubset(ledger_ids))

    def test_health_endpoint_and_invalid_due_date(self):
        health = self._request("/healthz")
        self.assertEqual(health, {"ok": True})

        saved = self._request("/api/notes", {"text": load("01-northwind-standup.md")})
        action_id = saved["actions"][0]["id"]
        for update in ({"due": "2026-99-99"}, {"status": ["done"]}):
            with self.subTest(update=update):
                request = urllib.request.Request(
                    self.base + f"/api/actions/{action_id}",
                    data=json.dumps(update).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": self.credentials["cookie"],
                        "X-CSRF-Token": self.credentials["csrf"],
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(error.exception.code, 400)
                self.assertEqual(json.loads(error.exception.read()), {"error": "Could not read that request"})

    def test_api_requires_authentication_and_csrf(self):
        with self.assertRaises(urllib.error.HTTPError) as unauthenticated:
            self._request("/api/ledger", credentials=None)
        self.assertEqual(unauthenticated.exception.code, 401)

        with self.assertRaises(urllib.error.HTTPError) as missing_csrf:
            self._request("/api/settings", {"your_name": "Ari"}, csrf=False)
        self.assertEqual(missing_csrf.exception.code, 403)

    def test_registration_login_logout_without_email_service(self):
        password = "a-secure-registration-password"
        registered = self._request(
            "/api/auth/register",
            {"email": "new@example.test", "password": password},
            credentials=None,
        )
        self.assertEqual(registered["message"], "Account is ready. You can now sign in.")
        user = self.app.store.get_user_by_email("new@example.test")
        self.assertIsNotNone(user)
        self.assertTrue(verify_password(password, user["password_hash"]))
        self.assertIsNone(user["verified_at"])

        request = urllib.request.Request(
            self.base + "/api/auth/login",
            data=json.dumps(
                {"email": "new@example.test", "password": password}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            login = json.loads(response.read().decode("utf-8"))
            cookie = response.headers["Set-Cookie"]
        self.assertTrue(login["authenticated"])

        session_request = urllib.request.Request(
            self.base + "/api/auth/session",
            headers={"Cookie": cookie.split(";", 1)[0]},
        )
        with urllib.request.urlopen(session_request, timeout=5) as response:
            session = json.loads(response.read().decode("utf-8"))
        self.assertTrue(session["authenticated"])

        logout_request = urllib.request.Request(
            self.base + "/api/auth/logout",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie.split(";", 1)[0],
                "X-CSRF-Token": session["csrf_token"],
            },
        )
        with urllib.request.urlopen(logout_request, timeout=5) as response:
            logout_cookie = response.headers["Set-Cookie"]
        self.assertIn("Max-Age=0", logout_cookie)

        with urllib.request.urlopen(session_request, timeout=5) as response:
            session = json.loads(response.read().decode("utf-8"))
        self.assertFalse(session["authenticated"])
        with self.assertRaises(urllib.error.HTTPError) as denied:
            self._request("/api/ledger", credentials=None)
        self.assertEqual(denied.exception.code, 401)

    def test_login_endpoint_sets_session_cookie_and_bootstraps_csrf(self):
        request = urllib.request.Request(
            self.base + "/api/auth/login",
            data=json.dumps(
                {"email": "owner@example.test", "password": "a-secure-test-password"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            login = json.loads(response.read().decode("utf-8"))
            cookie = response.headers["Set-Cookie"]
        self.assertTrue(login["authenticated"])
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertNotIn("Secure", cookie)

        session_request = urllib.request.Request(
            self.base + "/api/auth/session",
            headers={"Cookie": cookie.split(";", 1)[0]},
        )
        with urllib.request.urlopen(session_request, timeout=5) as response:
            session = json.loads(response.read().decode("utf-8"))
        self.assertTrue(session["authenticated"])
        self.assertTrue(session["csrf_token"])

    def test_notes_actions_and_settings_are_isolated_between_users(self):
        note = self._request("/api/notes", {"text": load("01-northwind-standup.md")})
        action_id = note["actions"][0]["id"]
        second_id = self.app.store.create_user(
            "second@example.test", hash_password("another-secure-password")
        )
        _, second_csrf, second_cookie = self.app.auth.login(
            "second@example.test", "another-secure-password", "127.0.0.2", False
        )
        other = {"cookie": second_cookie.split(";", 1)[0], "csrf": second_csrf}

        self._request("/api/settings", {"your_name": "Ari"})
        self.assertEqual(self._request("/api/settings", credentials=other)["your_name"], "")
        self.assertEqual(self._request("/api/notes", credentials=other)["notes"], [])
        self.assertEqual(self._request("/api/ledger", credentials=other)["open"], [])
        for path, payload in (
            (f"/api/notes/{note['id']}", None),
            (f"/api/actions/{action_id}", {"status": "done"}),
        ):
            with self.subTest(path=path):
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    self._request(path, payload, credentials=other)
                self.assertEqual(denied.exception.code, 404)

    def test_action_create_edit_complete_reopen_and_delete(self):
        note = self._request("/api/notes", {"text": load("01-northwind-standup.md")})
        for invalid in (
            {"note_id": note["id"], "text": "   "},
            {"note_id": note["id"], "text": "Action", "due": "2026-02-31"},
        ):
            with self.subTest(invalid=invalid):
                request = urllib.request.Request(
                    self.base + "/api/actions",
                    data=json.dumps(invalid).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Cookie": self.credentials["cookie"],
                        "X-CSRF-Token": self.credentials["csrf"],
                    },
                )
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(error.exception.code, 400)

        action = self._request(
            "/api/actions",
            {
                "note_id": note["id"],
                "text": "Prepare the demo",
                "owner": "Lina",
                "due": "2026-12-20",
                "urgent": True,
            },
        )
        self.assertEqual(action["text"], "Prepare the demo")
        self.assertEqual(action["owner"], "Lina")
        self.assertEqual(action["due"], "2026-12-20")
        self.assertTrue(action["urgent"])

        edited = self._request(
            f"/api/actions/{action['id']}",
            {"text": "Prepare the customer demo", "owner": "Lina", "due": "2026-12-21"},
        )
        self.assertEqual(edited["text"], "Prepare the customer demo")
        self.assertEqual(edited["due"], "2026-12-21")

        completed = self._request(f"/api/actions/{action['id']}", {"status": "done"})
        self.assertEqual(completed["status"], "done")
        reopened = self._request(f"/api/actions/{action['id']}", {"status": "open"})
        self.assertEqual(reopened["status"], "open")
        dismissed = self._request(f"/api/actions/{action['id']}", {"status": "dismissed"})
        self.assertEqual(dismissed["status"], "dismissed")
        ledger = self._request("/api/ledger")
        self.assertIn(action["id"], [row["id"] for row in ledger["dismissed"]])
        reopened = self._request(f"/api/actions/{action['id']}", {"status": "open"})
        self.assertEqual(reopened["status"], "open")

        self.assertEqual(self._delete(f"/api/actions/{action['id']}"), {"ok": True})
        ledger = self._request("/api/ledger")
        self.assertNotIn(action["id"], [row["id"] for row in ledger["open"]])
        self.assertIsNotNone(self._request(f"/api/notes/{note['id']}"))

        with self.assertRaises(urllib.error.HTTPError) as error:
            self._delete(f"/api/actions/{action['id']}")
        self.assertEqual(error.exception.code, 404)

    def test_main_binds_to_configured_host(self):
        with patch.dict(os.environ, {"HOST": "0.0.0.0"}):
            with patch("app.create_server") as create:
                create.return_value.serve_forever.side_effect = KeyboardInterrupt
                main()
        create.assert_called_once_with(database_path(), "0.0.0.0", PORT)

    def _request(self, path, payload=None, credentials="default", csrf=True):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        credentials = self.credentials if credentials == "default" else credentials
        if credentials:
            headers["Cookie"] = credentials["cookie"]
            if csrf:
                headers["X-CSRF-Token"] = credentials["csrf"]
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read().decode("utf-8")
        if path == "/":
            return body
        return json.loads(body)

    def _delete(self, path):
        request = urllib.request.Request(
            self.base + path,
            method="DELETE",
            headers={
                "Cookie": self.credentials["cookie"],
                "X-CSRF-Token": self.credentials["csrf"],
            },
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
