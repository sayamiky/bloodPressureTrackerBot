"""PNG trend chart for /week and /month, drawn with Pillow.

One point per day (the average), with a vertical line from the lowest to the
highest reading when a day has several. Pulse has its own panel because it is
not measured in mmHg.
"""

import io
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from app.db.models import BpReading
from app.services.periods import MONTHS_ID_SHORT
from app.services.reading_log import Average, PeriodStats, as_utc

WIDTH, HEIGHT = 1200, 900
LEFT, RIGHT = 90, WIDTH - 70

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
MUTED = "#52514e"
GRID = "#e4e3df"
THRESHOLD = "#8a8984"
SYSTOLIC = "#2a78d6"
DIASTOLIC = "#008300"
PULSE = "#52514e"

# AHA stage 1 starts at 130/80.
THRESHOLDS = (130, 80)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _average_text(name: str, average: Average) -> str:
    if not average.count:
        return f"{name}: -"
    return f"{name}: {average.systolic}/{average.diastolic} ({average.count}x)"


def _short(day: date) -> str:
    return f"{day.day} {MONTHS_ID_SHORT[day.month - 1]}"


def render_chart(
    readings: list[BpReading], stats: PeriodStats, start: date, end: date, tz: ZoneInfo
) -> bytes:
    """Draw the period ``start``..``end``; ``readings`` must not be empty."""
    days: dict[date, list[BpReading]] = {}
    for reading in readings:
        days.setdefault(as_utc(reading.measured_at).astimezone(tz).date(), []).append(reading)

    image = Image.new("RGB", (WIDTH, HEIGHT), SURFACE)
    draw = ImageDraw.Draw(image)

    title = f"Tekanan darah  |  {_short(start)} {start.year} - {_short(end)} {end.year}"
    draw.text((LEFT - 50, 28), title, fill=INK, font=_font(34))
    summary = "    ".join(
        [
            _average_text("Rata-rata", stats.average),
            _average_text("Pagi", stats.morning),
            _average_text("Malam", stats.evening),
        ]
    )
    draw.text((LEFT - 50, 80), summary, fill=INK, font=_font(24))

    x = LEFT - 50
    for label, color in (("Sistolik", SYSTOLIC), ("Diastolik", DIASTOLIC)):
        draw.ellipse((x, 127, x + 14, 141), fill=color)
        draw.text((x + 22, 134), label, fill=MUTED, font=_font(22), anchor="lm")
        x += 160
    draw.text((x, 134), "putus-putus = batas 130/80 (AHA)", fill=MUTED, font=_font(22), anchor="lm")

    total = (end - start).days + 1
    step = (RIGHT - LEFT) / total

    def at_x(day: date) -> float:
        return LEFT + ((day - start).days + 0.5) * step

    def panel(top: int, bottom: int, series: list[tuple[str, str]], extra: tuple[int, ...]) -> None:
        values = [
            getattr(r, name) for r in readings for name, _ in series if getattr(r, name) is not None
        ]
        low = (min([*values, *extra]) - 5) // 10 * 10
        high = -(-(max([*values, *extra]) + 8) // 10) * 10

        def at_y(value: float) -> float:
            return bottom - (value - low) / (high - low) * (bottom - top)

        gap = 10 if high - low <= 60 else 20
        for value in range(low, high + 1, gap):
            draw.line((LEFT, at_y(value), RIGHT, at_y(value)), fill=GRID, width=1)
            draw.text((LEFT - 12, at_y(value)), str(value), fill=MUTED, font=_font(20), anchor="rm")
        for value in extra:
            for dash in range(LEFT, RIGHT, 18):
                draw.line((dash, at_y(value), min(dash + 10, RIGHT), at_y(value)), fill=THRESHOLD, width=2)
            draw.text((RIGHT + 10, at_y(value)), str(value), fill=MUTED, font=_font(20), anchor="lm")

        for name, color in series:
            points = []
            for day in sorted(days):
                found = [getattr(r, name) for r in days[day] if getattr(r, name) is not None]
                if found:
                    points.append((day, round(sum(found) / len(found)), min(found), max(found)))
            line = [(at_x(day), at_y(mean)) for day, mean, _, _ in points]
            if len(line) > 1:
                draw.line(line, fill=color, width=3, joint="curve")
            peak = max((mean for _, mean, _, _ in points), default=0)
            for index, (day, mean, least, most) in enumerate(points):
                cx, cy = at_x(day), at_y(mean)
                if least != most:
                    draw.line((cx, at_y(least), cx, at_y(most)), fill=color, width=2)
                draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=SURFACE)
                draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=color)
                # A week has room for every value; a month only the peak and the latest.
                if total <= 7 or index == len(points) - 1 or mean == peak:
                    draw.text((cx + 8, cy - 10), str(mean), fill=INK, font=_font(20), anchor="ls")

    has_pulse = any(r.pulse is not None for r in readings)
    bottom = 590 if has_pulse else 800
    panel(175, bottom, [("systolic", SYSTOLIC), ("diastolic", DIASTOLIC)], THRESHOLDS)
    if has_pulse:
        draw.text((LEFT - 50, 625), "Nadi (bpm)", fill=INK, font=_font(24))
        panel(670, 800, [("pulse", PULSE)], ())
        bottom = 800

    every = 1 if total <= 10 else 5
    for offset in range(0, total, every):
        day = start + timedelta(days=offset)
        draw.text((at_x(day), bottom + 22), _short(day), fill=MUTED, font=_font(20), anchor="mm")

    footer = "Titik = rata-rata harian, garis tegak = terendah-tertinggi. Pengukuran mandiri di rumah."
    draw.text((LEFT - 50, HEIGHT - 34), footer, fill=MUTED, font=_font(20))

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
