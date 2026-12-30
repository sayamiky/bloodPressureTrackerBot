"""Inline keyboards and the callback_data they carry.

callback_data formats (Telegram caps them at 64 bytes):
    confirm:<id>    save a draft
    cancel:<id>     discard a draft / undo a saved reading
    edit:<id>       show how to correct the numbers
"""


def _button(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def draft_keyboard(reading_id: int) -> dict:
    return {
        "inline_keyboard": [
            [_button("✅ Simpan", f"confirm:{reading_id}"), _button("❌ Batal", f"cancel:{reading_id}")],
            [_button("✏️ Ubah", f"edit:{reading_id}")],
        ]
    }


def saved_keyboard(reading_id: int) -> dict:
    """The undo button under a reading that was saved straight away."""
    return {"inline_keyboard": [[_button("↩️ Batalkan", f"cancel:{reading_id}")]]}


def parse_callback(data: str) -> tuple[str, int] | None:
    """"confirm:12" -> ("confirm", 12); None for anything malformed."""
    parts = data.split(":")
    if len(parts) != 2:
        return None
    try:
        return parts[0], int(parts[1])
    except ValueError:
        return None
