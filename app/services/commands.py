"""Slash commands. These never call the LLM."""

import csv
import io
from collections.abc import Callable
from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.services import error_log, reading_log
from app.services.callbacks import render_reading
from app.services.chart import render_chart
from app.services.classify import classify
from app.services.formatting import format_day, format_stats, to_local
from app.services.parser import ARM_LABELS, POSITION_LABELS, is_impossible, parse_reading, range_problems
from app.services.periods import MONTHS_ID, month_label, month_range, parse_month, today_local
from app.services.replies import BotReply

# Registered with Telegram's setMyCommands (scripts/set_webhook.py).
BOT_COMMANDS: list[tuple[str, str]] = [
    ("today", "Pengukuran hari ini"),
    ("history", "Pengukuran tanggal lain: /history kemarin, /history 2026-12-01"),
    ("week", "Ringkasan 7 hari terakhir"),
    ("month", "Ringkasan bulan ini; /month lalu atau /month 2026-11"),
    ("edit", "Koreksi angka: /edit <id> 125/82 70"),
    ("delete", "Hapus pengukuran: /delete <id>"),
    ("export", "Kirim CSV satu bulan (untuk dokter)"),
    ("help", "Cara pakai bot"),
]

HELP_TEXT = (
    "🩺 Bot pencatat tekanan darah\n\n"
    "Cara mencatat:\n"
    "• Tulis hasilnya, misalnya: 120/80, 120/80 72, 135/85 nadi 70 pagi kiri duduk\n"
    "  Bisa tambah jam atau kemarin: 128/82 68 jam 07:30 kemarin\n"
    "  Atau tanggal: 29 des 120/80 72 (juga 29/12/2026)\n"
    "• Atau kirim foto layar tensimeter → cek draft → tekan ✅ Simpan\n"
    "  Caption foto ikut dibaca, misalnya: pagi, lengan kiri\n\n"
    "Perintah:\n"
    "/today — pengukuran hari ini\n"
    "/history kemarin atau /history 2026-12-01 — tanggal lain\n"
    "/week — rata-rata, tertinggi/terendah, pagi vs malam, 7 hari terakhir, plus grafik\n"
    "/month — sama, untuk bulan ini (/month lalu, /month november, /month 2026-11)\n"
    "/edit <id> <sistolik>/<diastolik> [nadi] — koreksi angka, contoh: /edit 12 125/82 70\n"
    "/delete <id> — hapus pengukuran, contoh: /delete 12\n"
    "/export — CSV bulan ini untuk dibawa ke dokter (/export 2026-11 untuk bulan lain)\n"
    "/logs — error terakhir (buat debug)\n\n"
    "Kategori mengikuti acuan AHA dan bukan saran medis."
)

HISTORY_USAGE = "Format: /history [kemarin | YYYY-MM-DD]\nContoh: /history 2026-12-01"
EDIT_USAGE = "Format: /edit <id> <sistolik>/<diastolik> [nadi]\nContoh: /edit 12 125/82 70\nNomor id ada di /today atau /history."
DELETE_USAGE = "Format: /delete <id>\nContoh: /delete 12\nNomor id ada di /today atau /history."
MONTH_FORMATS = "lalu | nama bulan [tahun] | YYYY-MM"
MONTH_USAGE = f"Format: /month [{MONTH_FORMATS}]\nContoh: /month lalu, /month november, /month 2026-11"
EXPORT_USAGE = f"Format: /export [{MONTH_FORMATS}]\nContoh: /export lalu, /export 2026-11"
NOT_FOUND = "Pengukuran tidak ditemukan. Cek nomornya di /today atau /history."


def parse_command(text: str) -> tuple[str, list[str]]:
    """Split "/cmd@BotName arg1 arg2" into ("/cmd", ["arg1", "arg2"])."""
    parts = text.strip().split()
    command = parts[0].split("@")[0].lower()
    return command, parts[1:]


def _reading_id(raw: str) -> int | None:
    raw = raw.lstrip("#")
    return int(raw) if raw.isdigit() else None


async def handle_command(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, text: str
) -> BotReply:
    """Route a "/..." message to its handler; unknown commands get the help text."""
    command, args = parse_command(text)
    today = today_local(settings.tz)

    if command in ("/start", "/help"):
        return BotReply(HELP_TEXT)
    if command == "/today":
        return await _day_reply(db_sessionmaker, settings, chat_id, today)
    if command == "/history":
        return await _handle_history(db_sessionmaker, settings, chat_id, args, today)
    if command == "/week":
        start = today - timedelta(days=6)
        return await _stats_reply(db_sessionmaker, settings, chat_id, start, today, "7 hari terakhir")
    if command == "/month":
        first_day = parse_month(args, today)
        if first_day is None:
            return BotReply(MONTH_USAGE)
        start, end = month_range(first_day)
        return await _stats_reply(db_sessionmaker, settings, chat_id, start, end, month_label(first_day, today))
    if command == "/edit":
        return await _handle_edit(db_sessionmaker, settings, chat_id, args)
    if command == "/delete":
        return await _handle_delete(db_sessionmaker, chat_id, args)
    if command == "/export":
        return await _handle_export(db_sessionmaker, settings, chat_id, args, today)
    if command == "/logs":
        return await _handle_logs(db_sessionmaker, settings)
    return BotReply("Perintah tidak dikenal.\n\n" + HELP_TEXT)


async def _day_reply(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, day: date
) -> BotReply:
    async with db_sessionmaker() as session:
        readings = await reading_log.list_readings(session, chat_id, day, day, settings.tz)
    return BotReply(format_day(readings, day, settings.tz))


async def _handle_history(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, args: list[str], today: date
) -> BotReply:
    if not args:
        day = today
    elif len(args) == 1 and args[0].lower() in ("yesterday", "kemarin", "kemaren"):
        day = today - timedelta(days=1)
    elif len(args) == 1:
        try:
            day = date.fromisoformat(args[0])
        except ValueError:
            return BotReply(HISTORY_USAGE)
    else:
        return BotReply(HISTORY_USAGE)
    return await _day_reply(db_sessionmaker, settings, chat_id, day)


async def _stats_reply(
    db_sessionmaker: Callable[[], AsyncSession],
    settings: Settings,
    chat_id: int,
    start: date,
    end: date,
    label: str,
) -> BotReply:
    async with db_sessionmaker() as session:
        readings = await reading_log.list_readings(session, chat_id, start, end, settings.tz)
    stats = reading_log.compute_stats(readings, settings.tz)
    photo = render_chart(readings, stats, start, end, settings.tz) if readings else None
    return BotReply(format_stats(stats, label, settings.tz), photo=photo)


async def _handle_edit(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, args: list[str]
) -> BotReply:
    reading_id = _reading_id(args[0]) if args else None
    parsed = parse_reading(" ".join(args[1:])) if len(args) >= 2 else None
    if reading_id is None or parsed is None:
        return BotReply(EDIT_USAGE)
    if is_impossible(parsed.systolic, parsed.diastolic):
        return BotReply("Sistolik harus lebih besar dari diastolik.\n\n" + EDIT_USAGE)
    problems = range_problems(parsed.systolic, parsed.diastolic, parsed.pulse)
    if problems:
        return BotReply("\n".join(problems) + "\n\n" + EDIT_USAGE)

    async with db_sessionmaker() as session:
        reading = await reading_log.update_values(
            session, chat_id, reading_id, parsed.systolic, parsed.diastolic, parsed.pulse
        )
    if reading is None:
        return BotReply(NOT_FOUND)
    text, markup = render_reading(reading, settings)
    return BotReply("✏️ Diperbarui.\n\n" + text, reply_markup=markup)


async def _handle_delete(
    db_sessionmaker: Callable[[], AsyncSession], chat_id: int, args: list[str]
) -> BotReply:
    reading_id = _reading_id(args[0]) if len(args) == 1 else None
    if reading_id is None:
        return BotReply(DELETE_USAGE)
    async with db_sessionmaker() as session:
        deleted = await reading_log.delete_reading(session, chat_id, reading_id)
    if deleted is None:
        return BotReply(NOT_FOUND)
    return BotReply(f"🗑️ Pengukuran #{reading_id} dihapus.")


async def _handle_export(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, args: list[str], today: date
) -> BotReply:
    month_day = parse_month(args, today)
    if month_day is None:
        return BotReply(EXPORT_USAGE)

    start, end = month_range(month_day)
    async with db_sessionmaker() as session:
        readings = await reading_log.list_readings(session, chat_id, start, end, settings.tz)

    label = f"{MONTHS_ID[start.month - 1]} {start.year}"
    if not readings:
        return BotReply(f"Belum ada pengukuran di {label}.")

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "tanggal", "jam", "sistolik", "diastolik", "nadi", "kategori",
         "lengan", "posisi", "detak_tidak_teratur", "catatan", "sumber"]
    )
    for reading in readings:
        local = to_local(reading.measured_at, settings.tz)
        writer.writerow([
            reading.id, local.date().isoformat(), f"{local:%H:%M}", reading.systolic, reading.diastolic,
            reading.pulse if reading.pulse is not None else "",
            classify(reading.systolic, reading.diastolic).label,
            ARM_LABELS.get(reading.arm, "") if reading.arm else "",
            POSITION_LABELS.get(reading.position, "") if reading.position else "",
            "ya" if reading.irregular_heartbeat else "", reading.note or "", reading.source,
        ])

    stats = reading_log.compute_stats(readings, settings.tz)
    # utf-8-sig so Excel opens notes with accents/emoji correctly.
    content = buffer.getvalue().encode("utf-8-sig")
    return BotReply(
        f"📎 Export {label}: {len(readings)} pengukuran, rata-rata "
        f"{stats.average.systolic}/{stats.average.diastolic}.",
        document=(f"tekanan-darah-{start:%Y-%m}.csv", content),
    )


async def _handle_logs(db_sessionmaker: Callable[[], AsyncSession], settings: Settings) -> BotReply:
    async with db_sessionmaker() as session:
        errors = await error_log.get_recent_errors(session, limit=5)
    if not errors:
        return BotReply("Belum ada error yang tercatat.")
    lines = ["5 error terakhir:"]
    for entry in errors:
        local_time = to_local(entry.created_at, settings.tz)
        lines.append(f"- [{local_time:%d/%m %H:%M}] {entry.error_type} (chat {entry.chat_id}): {entry.message}")
    return BotReply("\n".join(lines))
