"""Turn readings into the Indonesian text the bot sends.

Replies are plain text (no parse_mode), so notes never need escaping.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.services.classify import CRISIS, DISCLAIMER, CRISIS_WARNING, category_line, classify
from app.services.parser import ARM_LABELS, POSITION_LABELS
from app.services.periods import format_long_date
from app.services.reading_log import Average, PeriodStats, as_utc

# Telegram rejects messages over 4096 characters; leave some headroom.
MAX_MESSAGE_CHARS = 4000


def to_local(moment: datetime, tz: ZoneInfo) -> datetime:
    return as_utc(moment).astimezone(tz)


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split on line boundaries so each chunk fits in one Telegram message."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            chunks.append(current)
            current = line[:limit]
        else:
            current = candidate[:limit]
    if current or not chunks:
        chunks.append(current)
    return chunks


def bp_text(systolic: int, diastolic: int, pulse: int | None) -> str:
    """"120/80 mmHg · nadi 72"."""
    text = f"{systolic}/{diastolic} mmHg"
    if pulse is not None:
        text += f" · nadi {pulse}"
    return text


def _extras(reading) -> list[str]:
    parts = []
    if reading.arm:
        parts.append(ARM_LABELS.get(reading.arm, reading.arm))
    if reading.position:
        parts.append(POSITION_LABELS.get(reading.position, reading.position))
    return parts


def format_reading(reading, heading: str, tz: ZoneInfo, warnings: list[str] | None = None) -> str:
    """A reading with its category; used for drafts and saved readings."""
    local = to_local(reading.measured_at, tz)
    lines = [
        heading,
        "",
        f"🩺 {bp_text(reading.systolic, reading.diastolic, reading.pulse)}",
        f"{category_line(reading.systolic, reading.diastolic)}",
        f"🕒 {format_long_date(local.date())}, {local:%H:%M}",
    ]
    extras = _extras(reading)
    if extras:
        lines.append("💪 " + ", ".join(extras))
    if reading.irregular_heartbeat:
        lines.append("💓 Tensimeter menandai detak jantung tidak teratur")
    if reading.note:
        lines.append(f"📝 {reading.note}")
    if warnings:
        lines.append("")
        lines.extend(f"⚠️ {warning}" for warning in warnings)
    if classify(reading.systolic, reading.diastolic) is CRISIS:
        lines.extend(["", CRISIS_WARNING])
    return "\n".join(lines)


def format_draft(reading, tz: ZoneInfo, warnings: list[str] | None = None) -> str:
    return format_reading(reading, f"📷 Hasil baca tensimeter (draft #{reading.id}). Cek dulu:", tz, warnings) + (
        "\n\nTekan ✅ Simpan kalau sudah benar, atau ✏️ Ubah kalau angkanya salah."
    )


def format_saved(reading, tz: ZoneInfo) -> str:
    return format_reading(reading, f"✅ Tercatat #{reading.id}", tz)


def edit_instructions(reading_id: int) -> str:
    return (
        f"✏️ Ketik angka yang benar dengan perintah:\n/edit {reading_id} <sistolik>/<diastolik> [nadi]\n"
        f"Contoh: /edit {reading_id} 125/82 70"
    )


def format_day(readings: list, day: date, tz: ZoneInfo) -> str:
    """/today and /history: every confirmed reading on ``day``."""
    heading = f"📋 Tekanan darah — {format_long_date(day)}"
    if not readings:
        return f"{heading}\n\nBelum ada pengukuran di tanggal ini."
    lines = [heading, ""]
    for reading in readings:
        local = to_local(reading.measured_at, tz)
        category = classify(reading.systolic, reading.diastolic)
        line = f"#{reading.id}  {local:%H:%M}  {bp_text(reading.systolic, reading.diastolic, reading.pulse)} {category.emoji}"
        extras = _extras(reading)
        if extras:
            line += f" ({', '.join(extras)})"
        if reading.note:
            line += f" — {reading.note}"
        lines.append(line)
    if len(readings) > 1:
        sys_avg = round(sum(r.systolic for r in readings) / len(readings))
        dia_avg = round(sum(r.diastolic for r in readings) / len(readings))
        lines.extend(["", f"Rata-rata: {sys_avg}/{dia_avg} ({len(readings)} pengukuran)"])
    return "\n".join(lines)


def _average_line(label: str, average: Average) -> str:
    if average.count == 0:
        return f"{label}: -"
    return f"{label}: {bp_text(average.systolic, average.diastolic, average.pulse)} ({average.count}x)"


def format_stats(stats: PeriodStats, label: str, tz: ZoneInfo) -> str:
    """/week and /month."""
    heading = f"📊 Tekanan darah — {label}"
    if stats.count == 0:
        return f"{heading}\n\nBelum ada pengukuran."
    avg = stats.average
    lines = [
        heading,
        "",
        _average_line("Rata-rata", avg),
        f"Kategori rata-rata: {category_line(avg.systolic, avg.diastolic)}",
    ]
    for title, reading in (("Tertinggi", stats.highest), ("Terendah", stats.lowest)):
        local = to_local(reading.measured_at, tz)
        lines.append(f"{title}: {reading.systolic}/{reading.diastolic} ({local:%d/%m %H:%M}, #{reading.id})")
    lines.extend(
        [
            "",
            _average_line("🌅 Pagi (04–12)", stats.morning),
            _average_line("🌙 Malam (17–24)", stats.evening),
            "",
            "Jumlah per kategori:",
        ]
    )
    lines.extend(f"{category.emoji} {category.label}: {count}" for category, count in stats.by_category)
    lines.extend(["", DISCLAIMER])
    return "\n".join(lines)
