"""Database access for readings: create, confirm, edit, delete, report."""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BpReading
from app.services.classify import ALL_CATEGORIES, classify

PENDING = "pending"
CONFIRMED = "confirmed"

# Local hours that count as a morning or an evening reading in summaries.
MORNING_HOURS = range(4, 12)
EVENING_HOURS = range(17, 24)


def as_utc(moment: datetime) -> datetime:
    """Stored timestamps are UTC; a driver that drops the offset (SQLite)
    hands them back naive."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def local_day_bounds(start: date, end: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """UTC [from, to) covering local days ``start``..``end`` inclusive."""
    lower = datetime.combine(start, time.min, tz).astimezone(timezone.utc)
    upper = datetime.combine(end + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    return lower, upper


async def create_reading(
    session: AsyncSession,
    chat_id: int,
    *,
    measured_at: datetime,
    systolic: int,
    diastolic: int,
    pulse: int | None,
    source: str,
    status: str,
    arm: str | None = None,
    position: str | None = None,
    irregular_heartbeat: bool = False,
    note: str | None = None,
    telegram_file_id: str | None = None,
    raw_llm_json: dict | None = None,
    confidence: float | None = None,
) -> BpReading:
    reading = BpReading(
        chat_id=chat_id,
        measured_at=as_utc(measured_at),
        systolic=systolic,
        diastolic=diastolic,
        pulse=pulse,
        arm=arm,
        position=position,
        irregular_heartbeat=irregular_heartbeat,
        note=note,
        source=source,
        status=status,
        telegram_file_id=telegram_file_id,
        raw_llm_json=raw_llm_json,
        confidence=confidence,
    )
    session.add(reading)
    await session.commit()
    return reading


async def get_reading(session: AsyncSession, chat_id: int, reading_id: int) -> BpReading | None:
    """A reading, only if it belongs to ``chat_id`` — never another chat's."""
    result = await session.execute(
        select(BpReading).where(BpReading.id == reading_id, BpReading.chat_id == chat_id)
    )
    return result.scalar_one_or_none()


async def confirm_reading(session: AsyncSession, chat_id: int, reading_id: int) -> BpReading | None:
    """Mark a draft as confirmed. Idempotent."""
    reading = await get_reading(session, chat_id, reading_id)
    if reading is None:
        return None
    reading.status = CONFIRMED
    await session.commit()
    return reading


async def update_values(
    session: AsyncSession, chat_id: int, reading_id: int, systolic: int, diastolic: int, pulse: int | None
) -> BpReading | None:
    """Correct the numbers. A pulse of None keeps the one already stored."""
    reading = await get_reading(session, chat_id, reading_id)
    if reading is None:
        return None
    reading.systolic = systolic
    reading.diastolic = diastolic
    if pulse is not None:
        reading.pulse = pulse
    await session.commit()
    return reading


async def delete_reading(session: AsyncSession, chat_id: int, reading_id: int) -> BpReading | None:
    """Delete and return the reading, or None when it does not exist."""
    reading = await get_reading(session, chat_id, reading_id)
    if reading is None:
        return None
    await session.delete(reading)
    await session.commit()
    return reading


async def list_readings(
    session: AsyncSession, chat_id: int, start: date, end: date, tz: ZoneInfo
) -> list[BpReading]:
    """Confirmed readings measured on local days ``start``..``end``, oldest first."""
    lower, upper = local_day_bounds(start, end, tz)
    result = await session.execute(
        select(BpReading)
        .where(
            BpReading.chat_id == chat_id,
            BpReading.status == CONFIRMED,
            BpReading.measured_at >= lower,
            BpReading.measured_at < upper,
        )
        .order_by(BpReading.measured_at, BpReading.id)
    )
    return list(result.scalars())


@dataclass
class Average:
    count: int = 0
    systolic: int = 0
    diastolic: int = 0
    pulse: int | None = None


@dataclass
class PeriodStats:
    count: int
    average: Average
    highest: BpReading | None = None
    lowest: BpReading | None = None
    morning: Average = field(default_factory=Average)
    evening: Average = field(default_factory=Average)
    # (category, count), worst category first, only categories that occur.
    by_category: list[tuple[object, int]] = field(default_factory=list)


def _average(readings: list[BpReading]) -> Average:
    if not readings:
        return Average()
    pulses = [r.pulse for r in readings if r.pulse is not None]
    return Average(
        count=len(readings),
        systolic=round(sum(r.systolic for r in readings) / len(readings)),
        diastolic=round(sum(r.diastolic for r in readings) / len(readings)),
        pulse=round(sum(pulses) / len(pulses)) if pulses else None,
    )


def compute_stats(readings: list[BpReading], tz: ZoneInfo) -> PeriodStats:
    """Averages, extremes, morning vs evening and category counts.

    Computed in Python: one person's readings for a month are a few dozen
    rows, and this keeps SQLite (tests) and Postgres behaving the same.
    """
    if not readings:
        return PeriodStats(count=0, average=Average())

    def hour(reading: BpReading) -> int:
        return as_utc(reading.measured_at).astimezone(tz).hour

    counts: dict[str, int] = {}
    for reading in readings:
        key = classify(reading.systolic, reading.diastolic).key
        counts[key] = counts.get(key, 0) + 1

    def severity(reading: BpReading) -> tuple[int, int]:
        return (reading.systolic, reading.diastolic)

    return PeriodStats(
        count=len(readings),
        average=_average(readings),
        highest=max(readings, key=severity),
        lowest=min(readings, key=severity),
        morning=_average([r for r in readings if hour(r) in MORNING_HOURS]),
        evening=_average([r for r in readings if hour(r) in EVENING_HOURS]),
        by_category=[(category, counts[category.key]) for category in ALL_CATEGORIES if category.key in counts],
    )
