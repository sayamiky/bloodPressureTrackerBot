import asyncio
import csv
import io
from datetime import datetime, timedelta

from app.core.config import Settings
from app.services import reading_log
from app.services.commands import handle_command
from app.services.periods import today_local

CHAT = 42
SETTINGS = Settings(database_url="", telegram_allowed_chat_ids="")
TZ = SETTINGS.tz


def run(coro):
    return asyncio.run(coro)


def add(db_sessionmaker, systolic, diastolic, pulse=None, *, hour=8, days_ago=0, status=reading_log.CONFIRMED, chat=CHAT):
    today = today_local(TZ)
    local = datetime(today.year, today.month, today.day, hour, 0, tzinfo=TZ) - timedelta(days=days_ago)

    async def go():
        async with db_sessionmaker() as session:
            return await reading_log.create_reading(
                session, chat, measured_at=local, systolic=systolic, diastolic=diastolic, pulse=pulse,
                source="text", status=status,
            )

    return run(go())


def command(db_sessionmaker, text):
    return run(handle_command(db_sessionmaker, SETTINGS, CHAT, text))


def test_today_lists_only_confirmed_own_readings(db_sessionmaker):
    add(db_sessionmaker, 120, 80, 70, hour=7)
    add(db_sessionmaker, 130, 84, hour=20)
    add(db_sessionmaker, 150, 95, status=reading_log.PENDING)
    add(db_sessionmaker, 150, 95, chat=7)
    add(db_sessionmaker, 110, 70, days_ago=1)
    reply = command(db_sessionmaker, "/today")
    assert "#1  07:00  120/80 mmHg · nadi 70" in reply.text
    assert "#2  20:00  130/84 mmHg" in reply.text
    assert "150/95" not in reply.text
    assert "Rata-rata: 125/82 (2 pengukuran)" in reply.text


def test_history_yesterday(db_sessionmaker):
    add(db_sessionmaker, 110, 70, days_ago=1)
    assert "110/70" in command(db_sessionmaker, "/history kemarin").text
    assert "Format" in command(db_sessionmaker, "/history besok lusa").text


def test_week_stats(db_sessionmaker):
    add(db_sessionmaker, 120, 80, 70, hour=7)
    add(db_sessionmaker, 140, 90, 80, hour=21, days_ago=1)
    add(db_sessionmaker, 200, 100, days_ago=10)
    text = command(db_sessionmaker, "/week").text
    assert "Rata-rata: 130/85 mmHg · nadi 75 (2x)" in text
    assert "Tertinggi: 140/90" in text
    assert "Pagi (04–12): 120/80" in text
    assert "Malam (17–24): 140/90" in text
    assert "Hipertensi tahap 2: 1" in text
    assert "bukan saran medis" in text


def test_month_usage_and_empty(db_sessionmaker):
    assert "Belum ada pengukuran" in command(db_sessionmaker, "/month").text
    assert "Format" in command(db_sessionmaker, "/month xyz").text


def test_edit_and_delete(db_sessionmaker):
    add(db_sessionmaker, 120, 80, 70)
    reply = command(db_sessionmaker, "/edit 1 125/82")
    assert "125/82 mmHg · nadi 70" in reply.text
    assert "nadi 66" in command(db_sessionmaker, "/edit #1 125/82 66").text
    assert "lebih besar" in command(db_sessionmaker, "/edit 1 80/120").text
    assert "tidak ditemukan" in command(db_sessionmaker, "/edit 9 120/80").text
    assert "dihapus" in command(db_sessionmaker, "/delete 1").text
    assert "tidak ditemukan" in command(db_sessionmaker, "/delete 1").text


def test_export_csv(db_sessionmaker):
    add(db_sessionmaker, 120, 80, 70)
    reply = command(db_sessionmaker, "/export")
    assert reply.document is not None
    name, content = reply.document
    assert name.startswith("tekanan-darah-") and name.endswith(".csv")
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    assert rows[0][:6] == ["id", "tanggal", "jam", "sistolik", "diastolik", "nadi"]
    assert rows[1][3:7] == ["120", "80", "70", "Hipertensi tahap 1"]


def test_help_and_unknown(db_sessionmaker):
    assert "tekanan darah" in command(db_sessionmaker, "/start").text
    assert "tidak dikenal" in command(db_sessionmaker, "/foo").text


def test_week_and_month_attach_a_chart(db_sessionmaker):
    assert command(db_sessionmaker, "/week").photo is None
    add(db_sessionmaker, 135, 85, 72)
    add(db_sessionmaker, 122, 78, None, days_ago=1)
    for text in ("/week", "/month"):
        assert command(db_sessionmaker, text).photo.startswith(b"\x89PNG")
