"""Rank open actions by how soon they are, whose they are, and whether they block something."""

from __future__ import annotations

from datetime import date


def names_from(raw: str) -> set[str]:
    names = {"me", "i"}
    for part in (raw or "").replace("/", ",").split(","):
        cleaned = part.strip().lower()
        if not cleaned:
            continue
        names.add(cleaned)
        names.add(cleaned.split()[0])
    return names


def rank(actions: list[dict], today: date, my_names: set[str]) -> list[dict]:
    ranked = []
    for action in actions:
        if action.get("status", "open") != "open":
            continue
        ranked.append({**action, **explain(action, today, my_names)})
    ranked.sort(key=lambda row: (-row["score"], row.get("due") or "9999-99-99", row["text"]))
    return ranked


def brief_for(ranked: list[dict]) -> dict:
    if not ranked:
        return {
            "headline": "Nothing open. Paste a note when something lands on you.",
            "focus": [],
        }
    top = ranked[0]
    when = {
        "overdue": "overdue",
        "today": "due today",
        "week": "due this week",
        "later": "not due soon",
        "none": "undated",
    }[top["pile"]]
    if top["yours"]:
        whose = "Yours"
    elif top.get("owner"):
        whose = f"With {top['owner']}"
    else:
        whose = "No owner"
    rest = len(ranked) - 1
    tail = ""
    if rest:
        tail = f" {rest} other open item{'s' if rest != 1 else ''} follow."
    return {
        "headline": f"{whose}: {top['text']}. It is {when}.{tail}",
        "focus": [top["id"] for top in ranked[:3] if top.get("id") is not None],
    }


def explain(action: dict, today: date, my_names: set[str]) -> dict:
    reasons: list[str] = []
    score = 10
    owner = (action.get("owner") or "").strip() or None
    yours = _is_yours(owner, my_names)
    waiting = bool(owner) and not yours
    due = date.fromisoformat(action["due"]) if action.get("due") else None
    pile = "none"

    if due:
        delta = (due - today).days
        if delta < 0:
            pile = "overdue"
            score += 70
            reasons.append("Overdue" if delta == -1 else f"Overdue by {-delta} days")
        elif delta == 0:
            pile = "today"
            score += 64
            reasons.append("Due today")
        elif delta == 1:
            pile = "week"
            score += 48
            reasons.append("Due tomorrow")
        elif delta <= 3:
            pile = "week"
            score += 28
            reasons.append(f"Due in {delta} days")
        elif delta <= 7:
            pile = "week"
            score += 16
            reasons.append("Due this week")
        elif delta <= 30:
            pile = "later"
            score += 8
            reasons.append("Due later")
        else:
            pile = "later"
            score += 3
            reasons.append("Due later")
    else:
        score += 2
        reasons.append("No date")

    if yours:
        score += 8
        reasons.append("Yours")
    elif waiting:
        score -= 6
        reasons.append(f"Waiting on {owner}")
    else:
        score += 3
        reasons.append("No owner")

    if action.get("urgent"):
        soon = due is None or (due - today).days <= 14
        if soon:
            score += 18
            reasons.append("Flagged urgent")
        else:
            score += 5
            reasons.append("Hard date, not soon")

    return {
        "score": score,
        "reason": " · ".join(reasons),
        "yours": yours,
        "waiting": waiting,
        "pile": pile,
    }


def _is_yours(owner: str | None, my_names: set[str]) -> bool:
    if not owner:
        return False
    lowered = owner.lower()
    if lowered in my_names or lowered.split()[0] in my_names:
        return True
    return False
