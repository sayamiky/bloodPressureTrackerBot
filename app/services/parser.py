"""Parse typed readings such as "120/80 72 pagi kiri" without any LLM.

Blood pressure is written in a very regular way, so a regex is fast, free
and predictable. The same detail parser also reads photo captions
("pagi, lengan kiri") to fill in arm, position, time and a note.
"""

import re
from dataclasses import dataclass, field
from datetime import time

# Hard limits: anything outside these is almost certainly a typo or a
# misread display, and is never saved without the user confirming it.
SYSTOLIC_RANGE = (60, 260)
DIASTOLIC_RANGE = (30, 160)
PULSE_RANGE = (30, 220)

ARM_LABELS = {"left": "lengan kiri", "right": "lengan kanan"}
POSITION_LABELS = {"sit": "duduk", "stand": "berdiri", "lie": "berbaring"}

_BP_RE = re.compile(r"(?<!\d)(\d{2,3})\s*[/\\]\s*(\d{2,3})(?!\d)")
_PULSE_RE = re.compile(
    r"^[\s,;:-]*(?:(?:nadi|pulse|pul|hr|bpm|n)\s*[:=]?\s*)?(\d{2,3})(?!\d)(?:\s*bpm\b)?",
    re.IGNORECASE,
)
_LABELLED_PULSE_RE = re.compile(r"\b(?:nadi|pulse|pul|hr)\s*[:=]?\s*(\d{2,3})\b(?:\s*bpm\b)?", re.IGNORECASE)
_TIME_RE = re.compile(r"\b(?:jam|pukul|pkl)?\s*([01]?\d|2[0-3])[:.]([0-5]\d)\b", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-zA-Z]+")

_ARM_WORDS = {"kiri": "left", "left": "left", "kanan": "right", "right": "right"}
_POSITION_WORDS = {
    "duduk": "sit", "sit": "sit", "sitting": "sit",
    "berdiri": "stand", "stand": "stand", "standing": "stand",
    "berbaring": "lie", "baring": "lie", "rebahan": "lie", "lie": "lie", "lying": "lie",
}
_YESTERDAY_WORDS = {"kemarin", "kemaren", "yesterday"}
# Words that only connect the parts above and carry no meaning on their own.
_FILLER_WORDS = {"lengan", "tangan", "arm", "posisi", "sambil", "jam", "pukul", "pkl", "tensi", "td", "bp"}


@dataclass
class ReadingDetails:
    """Everything besides the numbers that a message can say about a reading."""

    arm: str | None = None
    position: str | None = None
    # Time of day the user named ("jam 07:30"); None means "when sent".
    clock: time | None = None
    yesterday: bool = False
    note: str | None = None


@dataclass
class ParsedReading:
    systolic: int
    diastolic: int
    pulse: int | None
    details: ReadingDetails = field(default_factory=ReadingDetails)


def parse_reading(text: str) -> ParsedReading | None:
    """Find "SYS/DIA [pulse]" in ``text``; None when there is no reading."""
    match = _BP_RE.search(text)
    if match is None:
        return None
    systolic, diastolic = int(match.group(1)), int(match.group(2))

    before, after = text[: match.start()], text[match.end() :]
    pulse = None
    pulse_match = _PULSE_RE.match(after)
    if pulse_match and not _looks_like_time(after, pulse_match):
        pulse = int(pulse_match.group(1))
        after = after[pulse_match.end() :]
    else:
        labelled = _LABELLED_PULSE_RE.search(before + " " + after)
        if labelled:
            pulse = int(labelled.group(1))
            rest = before + " " + after
            before, after = rest[: labelled.start()], rest[labelled.end() :]

    return ParsedReading(systolic, diastolic, pulse, parse_details(f"{before} {after}"))


def _looks_like_time(after: str, pulse_match: re.Match) -> bool:
    """"120/80 07:30" — the number after the reading is an hour, not a pulse."""
    return after[pulse_match.end() : pulse_match.end() + 1] in (":", ".") and _TIME_RE.match(
        after[pulse_match.start(1) :]
    ) is not None


def parse_details(text: str) -> ReadingDetails:
    """Arm, position, time and a free-text note from the rest of a message."""
    details = ReadingDetails()
    time_match = _TIME_RE.search(text)
    if time_match:
        details.clock = time(int(time_match.group(1)), int(time_match.group(2)))
        text = text[: time_match.start()] + " " + text[time_match.end() :]

    kept: list[str] = []
    for token in text.split():
        word = token.strip(",.;:!?()").lower()
        if word in _ARM_WORDS and details.arm is None:
            details.arm = _ARM_WORDS[word]
        elif word in _POSITION_WORDS and details.position is None:
            details.position = _POSITION_WORDS[word]
        elif word in _YESTERDAY_WORDS:
            details.yesterday = True
        elif word in _FILLER_WORDS:
            continue
        elif _WORD_RE.search(token):
            kept.append(token.strip(",;"))
    note = " ".join(kept).strip(" ,.;-")
    details.note = note or None
    return details


def range_problems(systolic: int, diastolic: int, pulse: int | None) -> list[str]:
    """Why these numbers look implausible; empty when they look fine."""
    problems: list[str] = []
    if not SYSTOLIC_RANGE[0] <= systolic <= SYSTOLIC_RANGE[1]:
        problems.append(f"Sistolik {systolic} di luar rentang wajar ({SYSTOLIC_RANGE[0]}–{SYSTOLIC_RANGE[1]}).")
    if not DIASTOLIC_RANGE[0] <= diastolic <= DIASTOLIC_RANGE[1]:
        problems.append(f"Diastolik {diastolic} di luar rentang wajar ({DIASTOLIC_RANGE[0]}–{DIASTOLIC_RANGE[1]}).")
    if pulse is not None and not PULSE_RANGE[0] <= pulse <= PULSE_RANGE[1]:
        problems.append(f"Nadi {pulse} di luar rentang wajar ({PULSE_RANGE[0]}–{PULSE_RANGE[1]}).")
    return problems


def is_impossible(systolic: int, diastolic: int) -> bool:
    """Systolic is always above diastolic; otherwise the numbers are swapped or wrong."""
    return systolic <= diastolic
