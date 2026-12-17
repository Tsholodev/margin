"""Answer a question by quoting saved notes. Nothing is invented."""

from __future__ import annotations

import re

from margin.extract import _sentences

STOP = {
    "a", "an", "the", "and", "or", "but", "if", "to", "of", "in", "on", "for",
    "with", "at", "by", "from", "is", "are", "was", "were", "be", "it", "this",
    "that", "i", "we", "you", "me", "my", "our", "so", "as", "about", "what",
    "when", "where", "who", "why", "how", "which", "did", "does", "do", "have",
    "has", "will", "would", "can", "could", "should", "there", "their", "them",
    "into", "over", "after", "before", "just", "any", "all", "not",
}


def answer(question: str, notes: list[dict], actions: list[dict]) -> dict:
    terms = _terms(question)
    if not terms:
        return {
            "lead": "Ask about a person, a project, or a phrase you remember writing down.",
            "quotes": [],
            "actions": [],
        }

    quotes = []
    for note in notes:
        for sentence in _sentences(note.get("body") or ""):
            if len(sentence.split()) < 4:
                continue
            overlap = _overlap(terms, _terms(sentence))
            if not overlap:
                continue
            quotes.append(
                {
                    "note_id": note.get("id"),
                    "title": note.get("title") or "Note",
                    "text": sentence.strip(),
                    "score": overlap,
                }
            )
    quotes.sort(key=lambda item: (-item["score"], item["text"]))
    quotes = _unique_quotes(quotes)[:3]

    matched = []
    for action in actions:
        if action.get("status") == "dismissed":
            continue
        haystack = " ".join(
            str(action.get(key) or "") for key in ("text", "owner", "source", "project")
        )
        overlap = _overlap(terms, _terms(haystack))
        if not overlap:
            continue
        matched.append({**action, "score": overlap})
    matched.sort(key=lambda item: (-item["score"], item.get("text") or ""))
    matched = matched[:4]
    for action in matched:
        action.pop("score", None)

    if quotes:
        lead = "Closest lines in your notes."
    elif matched:
        lead = "No sentence matched. These actions did."
    else:
        lead = "Nothing in the ledger matches that."
    return {"lead": lead, "quotes": quotes, "actions": matched}


def _terms(text: str) -> set[str]:
    found = set()
    for word in re.findall(r"[a-z']+", (text or "").lower()):
        if word in STOP or len(word) < 3:
            continue
        found.add(_stem(word))
    return found


def _overlap(left: set[str], right: set[str]) -> int:
    count = 0
    for word in left:
        if any(
            word == other or (len(word) >= 4 and len(other) >= 4 and (word.startswith(other) or other.startswith(word)))
            for other in right
        ):
            count += 1
    return count


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _unique_quotes(quotes: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for quote in quotes:
        key = quote["text"].lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(quote)
    return unique
