import json
import os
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
from margin.brief import rank
from margin.extract import parse_note
from margin.llm import _iso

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
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(error.exception.code, 400)
                self.assertEqual(json.loads(error.exception.read()), {"error": "Could not read that request"})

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
                    headers={"Content-Type": "application/json"},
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

    def _request(self, path, payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read().decode("utf-8")
        if path == "/":
            return body
        return json.loads(body)

    def _delete(self, path):
        request = urllib.request.Request(self.base + path, method="DELETE")
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
