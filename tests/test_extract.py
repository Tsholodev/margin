import unittest
from datetime import date
from pathlib import Path

from margin.extract import parse_note

TODAY = date(2026, 12, 17)
ROOT = Path(__file__).resolve().parents[1]


def load(name: str) -> str:
    return (ROOT / "samples" / name).read_text(encoding="utf-8")


def actions(name: str) -> list[dict]:
    return parse_note(load(name), today=TODAY)["actions"]


def by_owner(items: list[dict], owner: str) -> dict:
    found = [item for item in items if item["owner"] == owner]
    if len(found) != 1:
        raise AssertionError(f"expected one action for {owner}, got {found}")
    return found[0]


class ExtractTests(unittest.TestCase):
    def test_anchor_day_is_thursday(self):
        self.assertEqual(TODAY.weekday(), 3)

    def test_northwind_actions(self):
        note = parse_note(load("01-northwind-standup.md"), today=TODAY)
        self.assertEqual(note["project"], "Northwind app")
        items = note["actions"]
        self.assertEqual(len(items), 4)

        priya = by_owner(items, "Priya")
        self.assertEqual(priya["text"], "Send the revised flow to design")
        self.assertEqual(priya["due"], "2026-12-18")

        jordan = by_owner(items, "Jordan")
        self.assertEqual(jordan["text"], "Update the analytics events")
        self.assertEqual(jordan["due"], "2026-12-17")

        mine = by_owner(items, "me")
        self.assertEqual(mine["text"], "Book a call with the pilot customer")
        self.assertEqual(mine["due"], "2026-12-22")

        maya = by_owner(items, "Maya")
        self.assertEqual(maya["text"], "Chase Legal")
        self.assertEqual(maya["due"], "2026-12-21")
        self.assertTrue(maya["urgent"])

        blob = " ".join(item["text"].lower() for item in items)
        self.assertNotIn("company-size", blob)
        self.assertNotIn("onboarding", blob)
        self.assertNotIn("support volume", blob)
        self.assertIn("cut", note["summary"].lower())

    def test_voice_note_actions(self):
        note = parse_note(load("02-history-voice-note.md"), today=TODAY)
        self.assertEqual(note["project"], "History essay")
        items = note["actions"]
        self.assertEqual(len(items), 4)
        blob = " ".join(item["text"].lower() for item in items)
        self.assertNotIn("remember a few", blob)
        self.assertNotIn("1957", " ".join(item["due"] or "" for item in items))

        pull = next(item for item in items if "council minutes" in item["text"].lower())
        self.assertEqual(pull["owner"], "me")
        self.assertEqual(pull["due"], "2027-01-04")
        self.assertIn("1957", pull["text"])

        email = next(item for item in items if "okonkwo" in item["text"].lower())
        self.assertEqual(email["owner"], "me")
        self.assertEqual(email["due"], "2026-12-21")

        draft = next(item for item in items if "amir" in item["text"].lower())
        self.assertEqual(draft["text"], "Read Amir's draft")
        self.assertEqual(draft["due"], "2026-12-20")

        book = next(item for item in items if "library" in item["text"].lower())
        self.assertEqual(book["text"], "Return the library book")
        self.assertEqual(book["due"], "2026-12-20")
        self.assertIn("ward", note["summary"].lower())

    def test_harbour_actions(self):
        note = parse_note(load("03-harbour-kickoff.md"), today=TODAY)
        self.assertEqual(note["project"], "Harbour & Co.")
        items = note["actions"]
        self.assertEqual(len(items), 6)

        chris = by_owner(items, "Chris")
        self.assertEqual(chris["text"], "Send brand guidelines and the logo pack")
        self.assertEqual(chris["due"], "2026-12-23")

        deon = by_owner(items, "Deon")
        self.assertIn("workshop", deon["text"].lower())
        self.assertEqual(deon["due"], "2027-01-11")

        samira = by_owner(items, "Samira")
        self.assertEqual(samira["text"], "Draft the sitemap")
        self.assertEqual(samira["due"], "2027-01-08")

        lina = by_owner(items, "Lina")
        self.assertEqual(lina["text"], "Share the proposal PDF")
        self.assertEqual(lina["due"], "2026-12-18")

        launch = next(item for item in items if item["owner"] is None and "launch" in item["text"].lower())
        self.assertEqual(launch["due"], "2027-03-06")
        self.assertTrue(launch["urgent"])

        budget = next(item for item in items if "revisit" in item["text"].lower())
        self.assertIsNone(budget["owner"])
        self.assertEqual(budget["due"], "2027-01-31")

        blob = " ".join(item["text"].lower() for item in items)
        self.assertNotIn("palette", blob)
        self.assertNotIn("neon", blob)
        summary = note["summary"].lower()
        self.assertTrue("palette" in summary or "warm" in summary or "march" in summary)

    def test_summary_is_shorter_than_the_note(self):
        for name in (
            "01-northwind-standup.md",
            "02-history-voice-note.md",
            "03-harbour-kickoff.md",
        ):
            body = load(name)
            note = parse_note(body, today=TODAY)
            self.assertTrue(note["summary"])
            self.assertLess(len(note["summary"]), len(body))
            self.assertEqual(note["engine"], "local")


if __name__ == "__main__":
    unittest.main()
