from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, Integer, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BpReading(Base):
    """One blood pressure measurement.

    A photo starts as status="pending" until the user taps Simpan; a typed
    reading is saved as "confirmed" straight away. Reports only count
    confirmed rows. Timestamps are stored in UTC.
    """

    __tablename__ = "bp_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Telegram chat id; group chat ids are negative, hence BigInteger.
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    # When the measurement was taken (not when it was logged).
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    systolic: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    diastolic: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    pulse: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # "left" / "right", or None when not mentioned.
    arm: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # "sit" / "stand" / "lie", or None when not mentioned.
    position: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # The monitor showed its irregular-heartbeat symbol.
    irregular_heartbeat: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "photo" or "text".
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    # "pending" or "confirmed".
    status: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    # The photo stays on Telegram's servers; its file_id is enough to fetch it again.
    telegram_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # What the model actually returned, for debugging and prompt tuning.
    raw_llm_json: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ProcessedUpdate(Base):
    """Telegram update ids already handled.

    Telegram re-sends an update when the webhook is slow to answer; without
    this table a retried photo would be logged twice.
    """

    __tablename__ = "processed_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ErrorLog(Base):
    """A failure the webhook caught, so it is visible from /logs."""

    __tablename__ = "error_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, index=True, nullable=True)
    error_type: Mapped[str] = mapped_column(String(100), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
