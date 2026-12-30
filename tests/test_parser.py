from datetime import time

import pytest

from app.services.parser import is_impossible, parse_details, parse_reading, range_problems


@pytest.mark.parametrize(
    "text, expected",
    [
        ("120/80", (120, 80, None)),
        ("120/80 72", (120, 80, 72)),
        ("120 / 80", (120, 80, None)),
        ("tensi 135/85 nadi 70", (135, 85, 70)),
        ("135/85, pulse: 70 bpm", (135, 85, 70)),
        ("nadi 66 tensi 118/76", (118, 76, 66)),
        ("pagi ini 142/91 88 kiri", (142, 91, 88)),
        ("120/80 07:30", (120, 80, None)),
    ],
)
def test_parse_numbers(text, expected):
    parsed = parse_reading(text)
    assert parsed is not None
    assert (parsed.systolic, parsed.diastolic, parsed.pulse) == expected


@pytest.mark.parametrize("text", ["halo", "berapa rata-rata minggu ini", "1/2", "tgl 12/2026"])
def test_no_reading(text):
    assert parse_reading(text) is None


def test_details():
    parsed = parse_reading("135/85 70 pagi lengan kiri duduk habis olahraga")
    d = parsed.details
    assert d.arm == "left"
    assert d.position == "sit"
    assert d.note == "pagi habis olahraga"
    assert d.clock is None and not d.yesterday


def test_time_and_yesterday():
    parsed = parse_reading("128/82 68 jam 07.30 kemarin kanan")
    d = parsed.details
    assert parsed.pulse == 68
    assert d.clock == time(7, 30)
    assert d.yesterday
    assert d.arm == "right"
    assert d.note is None


def test_caption_details():
    d = parse_details("pagi, lengan kiri")
    assert d.arm == "left"
    assert d.note == "pagi"


def test_range_checks():
    assert range_problems(120, 80, 72) == []
    assert len(range_problems(300, 80, 10)) == 2
    assert is_impossible(80, 120)
    assert not is_impossible(120, 80)
