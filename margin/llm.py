"""Optional OpenAI-compatible reader. Unused unless MARGIN_API_KEY is set."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import date


def configured() -> bool:
    return bool(os.environ.get("MARGIN_API_KEY", "").strip())


def parse_with_model(text: str, title: str, today: date) -> dict | None:
    system = (
        "You turn messy notes into JSON and nothing else. "
        "Keys: summary (string, one or two sentences), project (short string), "
        "actions (list of {text, owner, due, urgent}). "
        "owner is a name, \"me\" when the writer owns it, or null. "
        "due is YYYY-MM-DD or null. Resolve weekdays against the given today. "
        "A month and year in the past with no deadline word is not a due date. "
        "Decisions are not actions unless someone still has to do something. "
        "Do not invent tasks that are not in the note."
    )
    user = f"Today is {today.isoformat()}.\nTitle: {title or '(none)'}\n\n{text}"
    payload = _chat(system, user)
    if not payload:
        return None
    actions = []
    for item in payload.get("actions") or []:
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        due = item.get("due")
        if due in ("", "null", None):
            due = None
        elif not _iso(str(due)):
            due = None
        owner = item.get("owner")
        if owner in ("", "null", None):
            owner = None
        else:
            owner = str(owner).strip()
            if owner.lower() == "i":
                owner = "me"
        actions.append(
            {
                "text": str(item["text"]).strip(),
                "owner": owner,
                "due": due,
                "project": str(payload.get("project") or "General").strip() or "General",
                "urgent": bool(item.get("urgent")),
                "source": str(item["text"]).strip(),
            }
        )
    summary = str(payload.get("summary") or "").strip()
    if not summary:
        return None
    return {
        "title": title.strip() or "Untitled note",
        "project": str(payload.get("project") or "General").strip() or "General",
        "summary": summary,
        "actions": actions,
        "engine": "model",
    }


def answer_with_model(question: str, quotes: list[dict], actions: list[dict]) -> str | None:
    system = (
        "Answer only from the notes and actions provided. "
        "If they do not contain the answer, say so. Do not add facts. "
        "Reply with a short paragraph."
    )
    user = json.dumps({"question": question, "quotes": quotes, "actions": actions}, ensure_ascii=False)
    raw = _raw_chat(system, user)
    if not raw:
        return None
    return raw.strip()[:800] or None


def _chat(system: str, user: str) -> dict | None:
    raw = _raw_chat(system, user)
    if not raw:
        return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _raw_chat(system: str, user: str) -> str | None:
    key = os.environ.get("MARGIN_API_KEY", "").strip()
    if not key:
        return None
    base = os.environ.get("MARGIN_API_BASE", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("MARGIN_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError):
        return None
    try:
        return payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None


def _iso(value: str) -> bool:
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False
