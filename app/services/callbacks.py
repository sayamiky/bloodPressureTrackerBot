"""Inline-button taps: save or discard a draft, undo, and how to correct."""

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import BpReading
from app.services import reading_log
from app.services.formatting import edit_instructions, format_draft, format_saved
from app.services.keyboards import draft_keyboard, parse_callback, saved_keyboard
from app.services.replies import CallbackOutcome

NOT_FOUND = "Pengukuran tidak ditemukan (mungkin sudah dihapus)."


async def handle_callback(
    db_sessionmaker: Callable[[], AsyncSession], settings: Settings, chat_id: int, data: str
) -> CallbackOutcome:
    parsed = parse_callback(data)
    if parsed is None:
        return CallbackOutcome(toast="Tombol tidak dikenal.")
    action, reading_id = parsed

    async with db_sessionmaker() as session:
        if action == "cancel":
            reading = await reading_log.delete_reading(session, chat_id, reading_id)
            if reading is None:
                return CallbackOutcome(toast=NOT_FOUND)
            text = (
                f"❌ Draft #{reading_id} dibatalkan, tidak disimpan."
                if reading.status == reading_log.PENDING
                else f"↩️ Pengukuran #{reading_id} ({reading.systolic}/{reading.diastolic}) dibatalkan dan dihapus."
            )
            return CallbackOutcome(toast="Dibatalkan", text=text)

        if action == "confirm":
            reading = await reading_log.confirm_reading(session, chat_id, reading_id)
            if reading is None:
                return CallbackOutcome(toast=NOT_FOUND)
            return CallbackOutcome(
                toast="Tersimpan ✅", text=format_saved(reading, settings.tz), reply_markup=saved_keyboard(reading.id)
            )

        if action == "edit":
            reading = await reading_log.get_reading(session, chat_id, reading_id)
            if reading is None:
                return CallbackOutcome(toast=NOT_FOUND)
            text, markup = render_reading(reading, settings)
            return CallbackOutcome(text=f"{text}\n\n{edit_instructions(reading_id)}", reply_markup=markup)

    return CallbackOutcome(toast="Tombol tidak dikenal.")


def render_reading(reading: BpReading, settings: Settings) -> tuple[str, dict]:
    """The message text and buttons for a reading in its current state."""
    if reading.status == reading_log.PENDING:
        return format_draft(reading, settings.tz), draft_keyboard(reading.id)
    return format_saved(reading, settings.tz), saved_keyboard(reading.id)
