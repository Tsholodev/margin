"""Read a messy note into a short summary and a list of actions.

The reader is deterministic and stays on the machine. Dates are resolved
against a supplied "today", so "Friday" means the Friday of the week the
note is read, not a date baked into the text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

ACTION_VERBS = {
    "send",
    "update",
    "book",
    "chase",
    "draft",
    "share",
    "email",
    "pull",
    "read",
    "return",
    "call",
    "schedule",
    "review",
    "write",
    "finish",
    "prepare",
    "confirm",
    "ask",
    "ship",
    "fix",
    "check",
    "submit",
    "ping",
    "revisit",
    "follow",
    "complete",
    "revise",
    "upload",
    "publish",
    "outline",
    "renew",
    "introduce",
}

NOT_NAMES = set(WEEKDAYS) | set(MONTHS) | {
    "action",
    "actions",
    "blocked",
    "please",
    "today",
    "tomorrow",
    "project",
    "notes",
    "note",
    "decisions",
    "decision",
    "attendees",
    "parking",
    "general",
    "also",
    "and",
    "the",
    "this",
    "that",
    "can",
    "hard",
    "sprint",
    "kickoff",
    "site",
    "budget",
    "palette",
    "blocked",
}

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "to", "of", "in", "on", "for",
    "with", "at", "by", "from", "is", "are", "was", "were", "be", "been", "it",
    "this", "that", "these", "those", "i", "we", "you", "he", "she", "they",
    "me", "my", "our", "your", "so", "as", "about", "into", "over", "before",
    "after", "than", "then", "just", "um", "uh", "ok", "okay", "also", "not",
    "no", "yes", "do", "did", "does", "have", "has", "had", "will", "would",
    "can", "could", "should", "what", "when", "where", "who", "why", "how",
    "which", "there", "their", "them", "its", "it's", "that's", "i'm", "i'll",
}

NAME = r"[A-Z][a-z]+(?:\s[A-Z][a-z]+)?"
WEEKDAY_WORD = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
MONTH_WORD = "|".join(sorted(MONTHS, key=len, reverse=True))

SECTIONS = {
    "decision": "decision",
    "decisions": "decision",
    "action": "action",
    "actions": "action",
    "action items": "action",
    "next steps": "action",
    "parking lot": "later",
    "later": "later",
    "notes": "notes",
    "fyi": "notes",
}

GENERIC_TITLE = ("check-in", "standup", "kickoff", "voice note", "transcript")


@dataclass
class Action:
    text: str
    owner: str | None
    due: str | None
    project: str
    urgent: bool
    owner_explicit: bool
    source: str

    def public(self) -> dict:
        return {
            "text": self.text,
            "owner": self.owner,
            "due": self.due,
            "project": self.project,
            "urgent": self.urgent,
            "source": self.source,
        }


def parse_note(text: str, title: str = "", today: date | None = None) -> dict:
    today = today or date.today()
    body = (text or "").strip()
    if not body:
        return {
            "title": (title or "").strip(),
            "project": "General",
            "summary": "",
            "actions": [],
            "engine": "local",
        }
    project = infer_project(title, body)
    actions = extract_actions(body, project, today)
    return {
        "title": (title or "").strip() or opening_title(body),
        "project": project,
        "summary": summarize(body),
        "actions": [item.public() for item in actions],
        "engine": "local",
    }


def infer_project(title: str, text: str) -> str:
    raw = (title or "").strip()
    if not raw:
        for line in text.splitlines():
            if line.strip():
                raw = line.strip()
                break
    if not raw:
        return "General"
    parts = re.split(r"\s+[—–-]\s+", raw, maxsplit=1)
    if len(parts) == 2:
        left, right = parts[0].strip(), parts[1].strip()
        if _title_is_generic(right) and not _title_is_generic(left):
            raw = left
        else:
            raw = right
    raw = re.sub(r"\b(rebrand|standup|kickoff|notes|meeting|transcript)\b", "", raw, flags=re.I)
    raw = re.sub(r"\s{2,}", " ", raw).strip(" -—")
    return raw or "General"


def opening_title(text: str) -> str:
    for line in text.splitlines():
        clean = line.strip()
        if clean:
            return clean[:80]
    return "Untitled note"


def extract_actions(text: str, project: str, today: date) -> list[Action]:
    first_person = bool(
        re.search(
            r"\b(I'll|I will|I would|I should|I need to|I have to|I told|this is me)\b|\(me\)",
            text,
        )
    )
    actions: list[Action] = []
    seen: set[str] = set()
    section = "notes"
    carry_urgent = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            carry_urgent = False
            continue
        header = _section_name(line)
        if header:
            section = header
            continue
        if _is_meta_line(line):
            continue

        chunks = [_strip_bullet(line)] if _is_bullet(line) else _sentences(_strip_bullet(line))
        for chunk in chunks:
            marker = chunk.strip().rstrip(".")
            if re.fullmatch(r"(hard date|asap|urgent|blocker)", marker, flags=re.I):
                if actions:
                    actions[-1].urgent = True
                continue
            if re.match(r"^that(?:'s| is)\s+due\b|^(deadline|due date)\b", chunk, re.I):
                found = extract_due(chunk, today)
                if found and actions and actions[-1].due is None:
                    actions[-1].due = found.isoformat()
                continue
            if re.match(r"^no owner\b", chunk, re.I):
                if actions and not actions[-1].owner_explicit:
                    actions[-1].owner = None
                continue
            if re.match(r"^blocked\b", chunk, re.I):
                carry_urgent = True
                continue

            built = _parse_chunk(chunk, section, first_person, today, project)
            if built is None:
                continue
            if carry_urgent:
                built.urgent = True
                carry_urgent = False
            key = re.sub(r"[^a-z0-9]+", " ", built.text.lower()).strip()
            if not key or key in seen:
                continue
            seen.add(key)
            actions.append(built)
    return actions


def extract_due(text: str, today: date) -> date | None:
    """Pick the deadline in a sentence, ignoring historical dates."""
    week_of = re.search(
        rf"\bweek of\s+(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_WORD})\b",
        text,
        re.I,
    )
    if week_of and not _source_date(text, week_of.start()):
        return _roll_month_day(today, MONTHS[week_of.group(2).lower()], int(week_of.group(1)))

    of_month = re.search(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+of\s+({MONTH_WORD})\b",
        text,
        re.I,
    )
    if of_month and not _source_date(text, of_month.start()):
        return _roll_month_day(today, MONTHS[of_month.group(2).lower()], int(of_month.group(1)))

    lead_weekday = re.search(
        rf"\b(?:by|before|on|due)\s+(?P<next>next\s+)?(?P<day>{WEEKDAY_WORD})\b",
        text,
        re.I,
    )
    if lead_weekday:
        return _weekday(today, WEEKDAYS[lead_weekday.group("day").lower()], bool(lead_weekday.group("next")))

    next_day = re.search(rf"\bnext\s+({WEEKDAY_WORD})\b", text, re.I)
    if next_day:
        return _weekday(today, WEEKDAYS[next_day.group(1).lower()], True)

    if re.search(r"\btomorrow\b", text, re.I):
        return today + timedelta(days=1)
    if re.search(r"\b(today|tonight|eod|end of day|close of business|cob)\b", text, re.I):
        return today
    if re.search(r"\bthis weekend\b", text, re.I):
        return today + timedelta(days=(6 - today.weekday()) % 7)
    if re.search(r"\bnext week\b", text, re.I):
        monday = today - timedelta(days=today.weekday())
        return monday + timedelta(days=7)
    if re.search(r"\b(end of (?:the )?week|eow)\b", text, re.I):
        return _weekday(today, 4, today.weekday() > 4)

    in_month = re.search(rf"\bin\s+({MONTH_WORD})\b", text, re.I)
    if in_month and not _source_date(text, in_month.start()):
        return _end_of_coming_month(today, MONTHS[in_month.group(1).lower()])

    numeric = re.search(
        rf"\b(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m>{MONTH_WORD})|(?P<m2>{MONTH_WORD})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?)"
        rf"(?:,?\s+(?P<y>\d{{4}}))?\b",
        text,
        re.I,
    )
    if numeric and not _source_date(text, numeric.start()):
        month_word = (numeric.group("m") or numeric.group("m2")).lower()
        day = int(numeric.group("d") or numeric.group("d2"))
        year = int(numeric.group("y")) if numeric.group("y") else None
        # "March 1957" has no day; a 4-digit token must not be read as one.
        if year is None and re.search(rf"\b{month_word}\s+\d{{4}}\b", text, re.I):
            if not re.search(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{month_word}\b", text, re.I):
                year = None
        if year:
            try:
                return date(year, MONTHS[month_word], day)
            except ValueError:
                return None
        return _roll_month_day(today, MONTHS[month_word], day)

    # A month named only with a year ("from March 1957") is a period, not a deadline.
    if re.search(rf"\b({MONTH_WORD})\s+\d{{4}}\b", text, re.I):
        pass

    ordinal = re.search(
        r"\b(?:on|by|due)\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b|\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b",
        text,
        re.I,
    )
    if ordinal:
        day = int(ordinal.group(1) or ordinal.group(2))
        return _roll_day_of_month(today, day)
    return None


def summarize(text: str) -> str:
    sentences = []
    skipped_heading = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not skipped_heading:
            skipped_heading = True
            if len(line.split()) <= 12:
                continue
        if _section_name(line) or _is_meta_line(line):
            continue
        chunks = _sentences(_strip_bullet(line))
        for chunk in chunks:
            words = chunk.split()
            if len(words) < 4:
                continue
            if re.match(r"^(no action|no owner|also noted|that(?:'s| is)\s+due|deadline)\b", chunk, re.I):
                continue
            if re.search(r"\b(um|uh|ok so|this is me)\b", chunk, re.I):
                continue
            sentences.append(chunk.strip())
    if not sentences:
        return ""

    scored: list[tuple[float, int, str]] = []
    bags = [_content_words(sentence) for sentence in sentences]
    for index, sentence in enumerate(sentences):
        score = 0.0
        length = len(sentence.split())
        if 8 <= length <= 32:
            score += 2
        if re.search(r"\b(agreed|decided|decision|argument|because|hard date)\b", sentence, re.I):
            score += 4
        if re.search(r"\d", sentence):
            score += 1.2
        if re.match(r"^(also noted|blocked)\b", sentence, re.I):
            score -= 2
        if re.search(r"\b(um|uh|ok so|this is me)\b", sentence, re.I):
            score -= 5
        if _looks_like_task_line(sentence):
            score -= 1.6
        for other in bags:
            if other is bags[index]:
                continue
            score += 0.35 * len(bags[index] & other)
        scored.append((score, index, sentence))

    # Actions are listed on their own. The summary should say what the note decided.
    narrative = [item for item in scored if not _looks_like_task_line(item[2])]
    scored = narrative or scored
    scored.sort(key=lambda item: (-item[0], item[1]))
    picked: list[tuple[int, str]] = []
    for _score, index, sentence in scored:
        if len(picked) == 2:
            break
        if any(_similar(sentence, chosen) for _, chosen in picked):
            continue
        picked.append((index, sentence))
    picked.sort(key=lambda item: item[0])
    return " ".join(sentence for _, sentence in picked)


def _parse_chunk(chunk: str, section: str, first_person: bool, today: date, project: str) -> Action | None:
    # "Also email Sam" is an imperative. The filler word is not the verb.
    original = chunk.strip()
    sentence = re.sub(r"^(?:and|also|please)\b[, ]*", "", original, flags=re.I).strip()
    if len(sentence.split()) < 3:
        return None
    if re.match(r"^(also noted|no action|fyi|status)\b", sentence, re.I):
        return None
    milestone = _is_milestone(sentence, today)
    if (_is_decision(sentence) or section == "decision") and not milestone:
        return None

    owner, task, explicit = _split_owner(sentence)
    if milestone and owner is None:
        thing = re.match(r"^(?P<thing>.+?)\s+launches?\b", sentence, re.I)
        task = f"{thing.group('thing').strip()} launch" if thing else sentence
        explicit = False
    elif owner is None and re.match(r"don'?t forget\b", sentence, re.I):
        owner = "me" if first_person else None
        explicit = False
        task = re.sub(r"^don'?t forget\s+(?:to\s+)?", "", sentence, flags=re.I)
        book = re.match(r"(?P<what>(?:the\s+)?.+?)\s+is due\b", task, re.I)
        if book and re.search(r"\bbook\b", book.group("what"), re.I):
            task = "Return " + book.group("what").strip()
    elif owner is None and _leading_verb(sentence) and section in {"action", "later", "notes"}:
        owner = "me" if first_person else None
        explicit = False
        task = sentence
    elif owner is None and not milestone:
        return None

    if task is None:
        return None
    if re.search(r"\bremember\s+(a few|some|this|that)\b", task, re.I):
        return None
    if not milestone and not explicit and not _leading_verb(task) and not re.match(r"don'?t forget\b", sentence, re.I):
        if not _leading_verb(sentence):
            return None

    due = extract_due(sentence, today)
    cleaned = _clean_task(task)
    if len(cleaned.split()) < 2 and not milestone:
        cleaned = _tidy(task)
    urgent = bool(re.search(r"\b(asap|urgent|blocker|blocked|critical|hard date|eod)\b", sentence, re.I))
    return Action(
        text=cleaned,
        owner=owner,
        due=due.isoformat() if due else None,
        project=project,
        urgent=urgent or milestone and bool(re.search(r"hard date", sentence, re.I)),
        owner_explicit=explicit,
        source=original,
    )


def _split_owner(sentence: str) -> tuple[str | None, str | None, bool]:
    text = re.sub(r"^(and|also|please)\b[, ]*", "", sentence.strip(), flags=re.I).strip()
    told = re.match(rf"^I told\s+(?P<who>{NAME})\s+I would\s+(?P<task>.+)$", text)
    if told:
        task = re.sub(r"\b(his|her|their)\b", f"{told.group('who')}'s", told.group("task"), count=1)
        return "me", task, True

    patterns = [
        rf"^Can you\s+\((?P<owner>{NAME})\)\s+(?P<task>.+)$",
        rf"^(?P<owner>I)'ll\s+(?P<task>.+)$",
        rf"^(?P<owner>I)\s+(?:will|would|should|need to|have to|must)\s+(?P<task>.+)$",
        rf"^(?P<owner>{NAME})\s+will\s+(?P<task>.+)$",
        rf"^(?P<owner>{NAME})\s+needs to\s+(?P<task>.+)$",
        rf"^(?P<owner>{NAME})\s+to\s+(?P<task>.+)$",
        rf"^(?P<owner>{NAME}):\s*(?P<task>.+)$",
    ]
    for pattern in patterns:
        match = re.match(pattern, text)
        if not match:
            continue
        owner = match.group("owner")
        task = match.group("task")
        if owner == "I":
            owner = "me"
        elif owner.lower() in NOT_NAMES:
            continue
        if pattern.endswith(r"(?P<task>.+)$") and ":\\s*" in pattern and not _leading_verb(task):
            continue
        return owner, task, True
    return None, None, False


def _clean_task(task: str) -> str:
    text = task.strip().rstrip(".")
    text = re.sub(
        rf",?\s*\b(?:ideally\s+)?(?:by|before|on|due)\s+(?:next\s+|this\s+)?(?:the\s+)?"
        rf"(?:{WEEKDAY_WORD}|tomorrow|today|tonight|{MONTH_WORD}|\d{{1,2}}(?:st|nd|rd|th)?)"
        rf"(?:'s)?(?:\s+\w+){{0,4}}",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(rf"\s+\bnext\s+(?:{WEEKDAY_WORD})\b", "", text, flags=re.I)
    text = re.sub(r"\s+\b(tomorrow|today|tonight|this weekend|next week)\b", "", text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;.-")
    return _tidy(text)


def _tidy(task: str) -> str:
    text = re.sub(r"\s+", " ", task).strip(" .,-;")
    if not text:
        return text
    return text[0].upper() + text[1:]


def _leading_verb(text: str) -> bool:
    words = re.findall(r"[A-Za-z']+", text.lower())
    return bool(words) and words[0] in ACTION_VERBS


def _is_milestone(sentence: str, today: date) -> bool:
    if not re.search(r"\b(launches|launch|go-live|goes live)\b", sentence, re.I):
        return False
    return extract_due(sentence, today) is not None


def _is_decision(sentence: str) -> bool:
    return bool(re.search(r"\b(we agreed|we decided|agreed to|decided to)\b", sentence, re.I))


def _looks_like_task_line(sentence: str) -> bool:
    sentence = re.sub(r"^(?:and|also|please)\b[, ]*", "", sentence.strip(), flags=re.I).strip()
    if re.match(r"don'?t forget\b", sentence, re.I):
        return True
    if _split_owner(sentence)[0]:
        return True
    return _leading_verb(sentence)


def _similar(left: str, right: str) -> bool:
    a = _content_words(left)
    b = _content_words(right)
    if not a or not b:
        return False
    return len(a & b) / len(a | b) > 0.6


def _content_words(sentence: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z']+", sentence.lower())
        if word not in STOPWORDS and len(word) > 2
    }


def _section_name(line: str) -> str | None:
    label = re.sub(r"[:\-—]+$", "", _strip_bullet(line).strip()).strip().lower()
    return SECTIONS.get(label)


def _is_meta_line(line: str) -> bool:
    stripped = _strip_bullet(line).strip()
    if re.match(r"^attendees?\b", stripped, re.I):
        return True
    return bool(re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3,9}", stripped))


def _is_bullet(line: str) -> bool:
    return bool(re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", line))


def _strip_bullet(line: str) -> str:
    return re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()


def _sentences(line: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“I])", line.strip())
    return [part.strip() for part in parts if part.strip()]


def _title_is_generic(value: str) -> bool:
    low = value.lower().strip()
    return any(bit in low for bit in GENERIC_TITLE)


def _source_date(text: str, start: int) -> bool:
    prefix = text[max(0, start - 16) : start].lower()
    return bool(re.search(r"\b(from|since|during|circa)\s+$", prefix))


def _weekday(today: date, weekday: int, next_week: bool) -> date:
    if next_week:
        monday = today - timedelta(days=today.weekday())
        return monday + timedelta(days=7 + weekday)
    ahead = (weekday - today.weekday()) % 7
    return today + timedelta(days=ahead)


def _roll_month_day(today: date, month: int, day: int) -> date | None:
    year = today.year
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    if found < today:
        try:
            return date(year + 1, month, day)
        except ValueError:
            return None
    return found


def _roll_day_of_month(today: date, day: int) -> date | None:
    year, month = today.year, today.month
    for _ in range(3):
        last = _month_end(year, month).day
        if 1 <= day <= last:
            found = date(year, month, day)
            if found >= today:
                return found
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return None


def _end_of_coming_month(today: date, month: int) -> date:
    year = today.year + (1 if month < today.month else 0)
    end = _month_end(year, month)
    if end < today:
        end = _month_end(year + 1, month)
    return end


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    raw = Path(sys.argv[1]).read_text(encoding="utf-8")
    anchor = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else date.today()
    print(json.dumps(parse_note(raw, today=anchor), indent=2, ensure_ascii=False))
