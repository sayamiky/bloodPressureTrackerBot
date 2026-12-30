"""Turn a typed message or a monitor photo into a saved reading or a draft."""

from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.schemas.reading import MonitorReading
from app.services import reading_log
from app.services.formatting import format_draft, format_reading, format_saved
from app.services.keyboards import draft_keyboard, saved_keyboard
from app.services.parser import ReadingDetails, is_impossible, parse_details, parse_reading, range_problems
from app.services.replies import BotReply

TEXT_HINT = (
    "Tulis hasil tensi seperti ini:\n"
    "• 120/80\n"
    "• 120/80 72 (dengan nadi)\n"
    "• 135/85 nadi 70 pagi kiri duduk\n"
    "• 128/82 68 jam 07:30 kemarin\n"
    "• 29 des 120/80 72 jam 07:00 (tanggal lain)\n\n"
    "Atau kirim foto layar tensimeter. Ketik /help untuk daftar perintah."
)
SWAPPED = (
    "Sistolik (angka atas) harus lebih besar dari diastolik (angka bawah). "
    "Cek lagi ya, misalnya 120/80."
)
NOT_A_MONITOR = (
    "Foto ini sepertinya bukan layar tensimeter. Kirim foto layar tensimeter "
    "yang menampilkan angka SYS, DIA dan PULSE, atau tulis hasilnya (mis. 120/80 72)."
)
UNREADABLE = (
    "Angka di layar tensimeter kurang jelas terbaca{reason}. Coba foto ulang: "
    "dekatkan kamera, hindari pantulan cahaya, dan pastikan seluruh layar terlihat. "
    "Atau tulis saja hasilnya, mis. 120/80 72."
)

BAD_DATE = "Tanggalnya tidak valid atau belum terjadi. Contoh: 29 des 120/80 72 atau 29/12/2026 120/80."

# A date/time shown on the monitor is trusted only within this window
# around the moment the photo was sent; monitors with an unset clock often
# show 2000-01-01 or similar.
DEVICE_TIME_MAX_AGE = timedelta(days=7)
DEVICE_TIME_MAX_AHEAD = timedelta(minutes=10)
CLOCK_MAX_AHEAD = timedelta(minutes=5)


def sent_time(message_date: int | None, tz: ZoneInfo) -> datetime:
    """When the message was sent, in local time (now if Telegram gave no date)."""
    if message_date:
        return datetime.fromtimestamp(message_date, timezone.utc).astimezone(tz)
    return datetime.now(timezone.utc).astimezone(tz)


def resolve_measured_at(details: ReadingDetails, base: datetime) -> datetime | None:
    """Apply a date / "jam 07:30" / "kemarin" from the message to the sent time.

    A named time later than now means the user meant yesterday at that hour.
    None means the named date does not exist or is in the future.
    """
    if details.day is not None:
        return _on_date(details, base)
    moment = base
    if details.clock is not None:
        moment = base.replace(hour=details.clock.hour, minute=details.clock.minute, second=0, microsecond=0)
        if details.yesterday:
            moment -= timedelta(days=1)
        elif moment > base + CLOCK_MAX_AHEAD:
            moment -= timedelta(days=1)
    elif details.yesterday:
        moment = base - timedelta(days=1)
    return moment


def _on_date(details: ReadingDetails, base: datetime) -> datetime | None:
    """The named date, at the named time or else the time of day it was sent."""
    day, month, year = details.day
    clock = details.clock or base.time()
    try:
        moment = datetime.combine(date(year or base.year, month, day), clock, base.tzinfo)
        # Without a year, "30 des" typed in early January means last December.
        if year is None and moment - base > timedelta(days=180):
            moment = moment.replace(year=base.year - 1)
    except ValueError:
        return None
    return moment if moment.date() <= base.date() else None


def device_time(raw: str | None, base: datetime) -> datetime | None:
    """The monitor's own timestamp, if it is shown and plausible."""
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=base.tzinfo)
    if base - DEVICE_TIME_MAX_AGE <= parsed <= base + DEVICE_TIME_MAX_AHEAD:
        return parsed
    return None


async def handle_text(
    db_sessionmaker: Callable[[], AsyncSession],
    settings: Settings,
    chat_id: int,
    text: str,
    message_date: int | None = None,
) -> BotReply:
    """Save a typed reading straight away, with an undo button.

    Numbers outside the plausible range become a draft the user must confirm.
    """
    parsed = parse_reading(text)
    if parsed is None:
        return BotReply(TEXT_HINT)
    if is_impossible(parsed.systolic, parsed.diastolic):
        return BotReply(SWAPPED)

    tz = settings.tz
    measured_at = resolve_measured_at(parsed.details, sent_time(message_date, tz))
    if measured_at is None:
        return BotReply(BAD_DATE)
    problems = range_problems(parsed.systolic, parsed.diastolic, parsed.pulse)
    async with db_sessionmaker() as session:
        reading = await reading_log.create_reading(
            session,
            chat_id,
            measured_at=measured_at,
            systolic=parsed.systolic,
            diastolic=parsed.diastolic,
            pulse=parsed.pulse,
            arm=parsed.details.arm,
            position=parsed.details.position,
            note=parsed.details.note,
            source="text",
            status=reading_log.PENDING if problems else reading_log.CONFIRMED,
        )
    if problems:
        text = format_reading(reading, f"⚠️ Angka tidak biasa (draft #{reading.id}). Yakin benar?", tz, problems)
        return BotReply(text, draft_keyboard(reading.id))
    return BotReply(format_saved(reading, tz), saved_keyboard(reading.id))


async def handle_photo(
    db_sessionmaker: Callable[[], AsyncSession],
    settings: Settings,
    chat_id: int,
    result: MonitorReading,
    raw_llm_json: dict,
    *,
    telegram_file_id: str,
    caption: str | None = None,
    message_date: int | None = None,
) -> BotReply:
    """A monitor photo always becomes a pending draft, never a saved reading."""
    if not result.is_bp_monitor:
        return BotReply(NOT_A_MONITOR)
    if (
        result.systolic is None
        or result.diastolic is None
        or result.confidence < settings.min_photo_confidence
    ):
        reason = f" ({result.reason_if_unreadable.strip()})" if result.reason_if_unreadable else ""
        return BotReply(UNREADABLE.format(reason=reason))
    if is_impossible(result.systolic, result.diastolic):
        return BotReply(UNREADABLE.format(reason=" (sistolik terbaca tidak lebih besar dari diastolik)"))

    tz = settings.tz
    base = sent_time(message_date, tz)
    details = parse_details(caption or "")
    if details.clock is not None or details.yesterday or details.day is not None:
        measured_at = resolve_measured_at(details, base)
        if measured_at is None:
            return BotReply(BAD_DATE)
    else:
        measured_at = device_time(result.device_datetime, base) or base

    warnings = range_problems(result.systolic, result.diastolic, result.pulse)
    async with db_sessionmaker() as session:
        reading = await reading_log.create_reading(
            session,
            chat_id,
            measured_at=measured_at,
            systolic=result.systolic,
            diastolic=result.diastolic,
            pulse=result.pulse,
            arm=details.arm,
            position=details.position,
            irregular_heartbeat=result.irregular_heartbeat,
            note=details.note,
            source="photo",
            status=reading_log.PENDING,
            telegram_file_id=telegram_file_id,
            raw_llm_json=raw_llm_json,
            confidence=result.confidence,
        )
    return BotReply(format_draft(reading, tz, warnings), draft_keyboard(reading.id))
