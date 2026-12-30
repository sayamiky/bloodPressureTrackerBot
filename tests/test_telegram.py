"""End-to-end tests for the Telegram webhook with stubbed Telegram + OpenAI."""

import asyncio
import json
from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.routes.telegram import TELEGRAM_SECRET_HEADER, get_llm_client, get_telegram_client
from app.core.config import Settings, get_settings
from app.core.security import reset_rate_limiter
from app.db.models import BpReading, ErrorLog
from app.db.session import get_db_sessionmaker
from app.main import app
from app.services.llm_client import LLMClient
from app.services.telegram import TelegramClient

WEBHOOK_URL = f"{get_settings().api_v1_prefix}/telegram/webhook"
SECRET = "webhook-secret"
CHAT = 42
# 2026-12-29 08:15 WITA
SENT_AT = int(datetime(2026, 12, 29, 0, 15, tzinfo=timezone.utc).timestamp())

MONITOR_JSON = {
    "is_bp_monitor": True,
    "systolic": 132,
    "diastolic": 86,
    "pulse": 74,
    "device_datetime": "2026-12-29T08:10",
    "irregular_heartbeat": False,
    "confidence": 0.93,
    "reason_if_unreadable": None,
}


def llm_body(content: dict) -> dict:
    return {"model": "test-model", "choices": [{"message": {"role": "assistant", "content": json.dumps(content)}}]}


def make_settings(**overrides) -> Settings:
    defaults = {
        "api_key": "test-key",
        "model": "test-model",
        "telegram_bot_token": "test-bot-token",
        "telegram_webhook_secret": SECRET,
        # Explicit, so real values in a developer's .env never leak in.
        "database_url": "",
        "telegram_allowed_chat_ids": "",
    }
    return Settings(**{**defaults, **overrides})


class FakeTelegram:
    """Records every Bot API call and answers like Telegram would."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/file/bot" in url:
            return httpx.Response(200, content=b"\xff\xd8\xfffake-jpeg")
        method = url.rsplit("/", 1)[-1]
        is_json = request.headers.get("content-type", "").startswith("application/json")
        body = json.loads(request.content) if is_json else {}
        self.calls.append((method, body))
        if method == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/x.jpg"}})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 500}})

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    def last(self, method: str) -> dict:
        return [body for name, body in self.calls if name == method][-1]


class FakeLLM:
    def __init__(self, content: dict | None = None, status: int = 200) -> None:
        self.content = content or MONITOR_JSON
        self.status = status
        self.requests: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "upstream down"}})
        return httpx.Response(200, json=llm_body(self.content))


def use_webhook(settings, llm: FakeLLM, tg: FakeTelegram, sessionmaker) -> None:
    reset_rate_limiter()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_client] = lambda: LLMClient(settings, transport=httpx.MockTransport(llm.handler))
    app.dependency_overrides[get_telegram_client] = lambda: TelegramClient(
        settings, transport=httpx.MockTransport(tg.handler)
    )
    app.dependency_overrides[get_db_sessionmaker] = lambda: sessionmaker


def teardown_function() -> None:
    app.dependency_overrides.clear()
    reset_rate_limiter()


def post(client: TestClient, update: dict, secret: str = SECRET):
    return client.post(WEBHOOK_URL, json=update, headers={TELEGRAM_SECRET_HEADER: secret})


def text_update(update_id: int, text: str) -> dict:
    return {"update_id": update_id, "message": {"message_id": 10, "date": SENT_AT, "chat": {"id": CHAT}, "text": text}}


def photo_update(update_id: int = 1, caption: str | None = None) -> dict:
    message = {
        "message_id": 10,
        "date": SENT_AT,
        "chat": {"id": CHAT},
        "photo": [{"file_id": "small", "width": 90}, {"file_id": "large", "width": 1280}],
    }
    if caption:
        message["caption"] = caption
    return {"update_id": update_id, "message": message}


def callback_update(update_id: int, data: str) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {"id": "cb1", "data": data, "message": {"message_id": 500, "chat": {"id": CHAT}}},
    }


def rows(db_sessionmaker, model=BpReading) -> list:
    async def run():
        async with db_sessionmaker() as session:
            return list((await session.execute(select(model).order_by(model.id))).scalars())

    return asyncio.run(run())


def test_rejects_wrong_secret(db_sessionmaker):
    use_webhook(make_settings(), FakeLLM(), FakeTelegram(), db_sessionmaker)
    with TestClient(app) as client:
        assert post(client, text_update(1, "120/80"), secret="nope").status_code == 401


def test_text_reading_is_saved_without_llm(db_sessionmaker):
    llm, tg = FakeLLM(), FakeTelegram()
    use_webhook(make_settings(), llm, tg, db_sessionmaker)
    with TestClient(app) as client:
        assert post(client, text_update(1, "135/85 72 pagi kiri duduk")).status_code == 200

    assert llm.requests == []
    [reading] = rows(db_sessionmaker)
    assert (reading.systolic, reading.diastolic, reading.pulse) == (135, 85, 72)
    assert (reading.arm, reading.position, reading.note) == ("left", "sit", "pagi")
    assert reading.status == "confirmed" and reading.source == "text"
    sent = tg.last("sendMessage")
    assert "Tercatat #1" in sent["text"]
    assert "Hipertensi tahap 1" in sent["text"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "cancel:1"


def test_undo_deletes_text_reading(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "120/80"))
        post(client, callback_update(2, "cancel:1"))
    assert rows(db_sessionmaker) == []
    assert "dibatalkan dan dihapus" in tg.last("editMessageText")["text"]


def test_out_of_range_text_becomes_draft(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "290/80 70"))
    [reading] = rows(db_sessionmaker)
    assert reading.status == "pending"
    assert "confirm:1" in json.dumps(tg.last("sendMessage")["reply_markup"])


def test_swapped_numbers_are_rejected(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "80/120"))
    assert rows(db_sessionmaker) == []
    assert "harus lebih besar" in tg.last("sendMessage")["text"]


def test_unparsed_text_gets_hint(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "halo"))
    assert "Tulis hasil tensi" in tg.last("sendMessage")["text"]


def test_photo_becomes_draft_then_saved(db_sessionmaker):
    llm, tg = FakeLLM(), FakeTelegram()
    use_webhook(make_settings(), llm, tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, photo_update(1, caption="lengan kanan"))

        [reading] = rows(db_sessionmaker)
        assert reading.status == "pending" and reading.source == "photo"
        assert (reading.systolic, reading.diastolic, reading.pulse) == (132, 86, 74)
        assert reading.arm == "right"
        assert reading.telegram_file_id == "large"
        assert reading.raw_llm_json["confidence"] == 0.93
        # Device time 08:10 WITA is plausible, so it wins over the sent time (08:15).
        assert reading.measured_at.replace(tzinfo=timezone.utc) == datetime(2026, 12, 29, 0, 10, tzinfo=timezone.utc)

        assert tg.methods()[:3] == ["sendMessage", "getFile", "editMessageText"]
        assert tg.calls[0][1]["text"] == "⏳ Membaca tensimeter…"
        draft = tg.last("editMessageText")
        assert "draft #1" in draft["text"]
        buttons = json.dumps(draft["reply_markup"])
        assert all(f"{a}:1" in buttons for a in ("confirm", "cancel", "edit"))
        # The image was sent to the model at high detail with the strict schema.
        request = llm.requests[0]
        assert request["response_format"]["json_schema"]["strict"] is True
        assert request["messages"][1]["content"][1]["image_url"]["detail"] == "high"

        post(client, callback_update(2, "confirm:1"))
    [reading] = rows(db_sessionmaker)
    assert reading.status == "confirmed"
    assert "Tercatat #1" in tg.last("editMessageText")["text"]


def test_photo_edit_button_shows_instructions(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, photo_update(1))
        post(client, callback_update(2, "edit:1"))
    edited = tg.last("editMessageText")
    assert "/edit 1 125/82 70" in edited["text"]
    assert "confirm:1" in json.dumps(edited["reply_markup"])


def test_implausible_device_time_falls_back_to_sent_time(db_sessionmaker):
    llm = FakeLLM({**MONITOR_JSON, "device_datetime": "2000-01-01T00:00"})
    use_webhook(make_settings(), llm, FakeTelegram(), db_sessionmaker)
    with TestClient(app) as client:
        post(client, photo_update(1))
    [reading] = rows(db_sessionmaker)
    assert reading.measured_at.replace(tzinfo=timezone.utc).timestamp() == SENT_AT


def test_blurry_photo_is_not_saved(db_sessionmaker):
    llm = FakeLLM({**MONITOR_JSON, "confidence": 0.3, "reason_if_unreadable": "layar buram"})
    tg = FakeTelegram()
    use_webhook(make_settings(), llm, tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, photo_update(1))
    assert rows(db_sessionmaker) == []
    text = tg.last("editMessageText")["text"]
    assert "foto ulang" in text and "layar buram" in text


def test_non_monitor_photo(db_sessionmaker):
    llm = FakeLLM({**MONITOR_JSON, "is_bp_monitor": False, "systolic": None, "diastolic": None, "pulse": None})
    tg = FakeTelegram()
    use_webhook(make_settings(), llm, tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, photo_update(1))
    assert rows(db_sessionmaker) == []
    assert "bukan layar tensimeter" in tg.last("editMessageText")["text"]


def test_llm_failure_is_logged_and_placeholder_replaced(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(status=500), tg, db_sessionmaker)
    with TestClient(app) as client:
        assert post(client, photo_update(1)).status_code == 200
    assert "sibuk" in tg.last("editMessageText")["text"]
    [entry] = rows(db_sessionmaker, ErrorLog)
    assert entry.error_type == "LLMClientError"


def test_duplicate_update_is_ignored(db_sessionmaker):
    use_webhook(make_settings(), FakeLLM(), FakeTelegram(), db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(7, "120/80"))
        post(client, text_update(7, "120/80"))
    assert len(rows(db_sessionmaker)) == 1


def test_allowlist_ignores_other_chats(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(telegram_allowed_chat_ids="999"), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "120/80"))
    assert rows(db_sessionmaker) == [] and tg.calls == []


def test_crisis_reading_warns(db_sessionmaker):
    tg = FakeTelegram()
    use_webhook(make_settings(), FakeLLM(), tg, db_sessionmaker)
    with TestClient(app) as client:
        post(client, text_update(1, "185/110 90"))
    assert "119" in tg.last("sendMessage")["text"]


def test_production_requires_allowlist():
    import pytest

    from app.main import verify_production_hardening

    settings = make_settings(environment="production", debug=False, docs_enabled=False)
    with pytest.raises(RuntimeError, match="TELEGRAM_ALLOWED_CHAT_IDS"):
        verify_production_hardening(settings)
    verify_production_hardening(make_settings(environment="production", debug=False, docs_enabled=False,
                                              telegram_allowed_chat_ids="42"))
