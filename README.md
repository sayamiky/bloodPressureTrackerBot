# blood_pressure_track_bot

Bot Telegram pencatat tekanan darah. Tulis hasil tensi ("120/80 72 pagi kiri")
atau kirim foto layar tensimeter, lalu bot menyimpannya ke Neon Postgres dan
memberi ringkasan harian, mingguan dan bulanan. Semua perhitungan "hari ini /
minggu / bulan" memakai zona waktu **WITA** (`Asia/Makassar`).

Stack: FastAPI (webhook) di Vercel · OpenAI vision + structured output (hanya
untuk foto) · SQLAlchemy async + asyncpg · Neon. Kerangka (webhook, keamanan,
dedupe, error log, sesi DB) mengikuti `expense_track_bot`.

> Kategori mengikuti acuan AHA dan **bukan saran medis**.

## Alur

```
Teks "120/80 72"  ─▶ webhook ─▶ cek secret, allowlist, rate limit, dedupe update_id
                  ─▶ parser regex (tanpa LLM) ─▶ validasi rentang
                  ─▶ langsung tersimpan + tombol [↩️ Batalkan]
                     (angka di luar rentang wajar → draft, harus dikonfirmasi)
Foto tensimeter   ─▶ kirim "⏳ Membaca tensimeter…"
                  ─▶ download foto ─▶ OpenAI vision (json_schema strict)
                  ─▶ validasi (bukan tensimeter / confidence rendah → minta foto ulang)
                  ─▶ simpan draft (pending) ─▶ edit pesan "⏳" jadi draft + tombol
                     [✅ Simpan] [❌ Batal] [✏️ Ubah]
Tombol            ─▶ callback_query ─▶ confirm / cancel / edit ─▶ edit pesan
/command          ─▶ tanpa OpenAI
```

Format teks yang dikenali (`app/services/parser.py`):

| Contoh | Hasil |
|---|---|
| `120/80` | sistolik/diastolik |
| `120/80 72`, `120/80 nadi 72`, `pulse: 72 bpm` | + nadi |
| `kiri` / `kanan` | lengan |
| `duduk` / `berdiri` / `berbaring` | posisi |
| `jam 07:30`, `07.30`, `kemarin` | waktu ukur (default: waktu pesan dikirim) |
| kata lain (`pagi`, `habis olahraga`) | catatan |

Caption foto dibaca dengan aturan yang sama (lengan, posisi, waktu, catatan).
Waktu ukur foto: jam di caption → jam di layar tensimeter (kalau masuk akal,
maks. 7 hari ke belakang) → waktu foto dikirim.

Validasi: sistolik 60–260, diastolik 30–160, nadi 30–220. Sistolik ≤ diastolik
selalu ditolak.

Kategori (`app/services/classify.py`): 🔵 Rendah (<90/<60) · 🟢 Normal (<120 & <80)
· 🟡 Meningkat (120–129 & <80) · 🟠 Tahap 1 (130–139 atau 80–89) · 🔴 Tahap 2
(≥140 atau ≥90) · 🚨 Krisis (>180 atau >120, dengan peringatan untuk ukur ulang
dan cari bantuan medis).

## Perintah

| Perintah | Fungsi |
|---|---|
| `/today` | Pengukuran hari ini + rata-rata |
| `/history kemarin`, `/history 2026-12-01` | Pengukuran tanggal lain |
| `/week` | 7 hari terakhir: rata-rata, tertinggi/terendah, pagi vs malam, jumlah per kategori |
| `/month`, `/month lalu`, `/month november`, `/month 2026-11` | Sama, per bulan |
| `/edit <id> 125/82 [70]` | Koreksi angka (juga untuk draft foto) |
| `/delete <id>` | Hapus pengukuran |
| `/export`, `/export 2026-11` | CSV satu bulan (untuk dibawa ke dokter) |
| `/logs` | 5 error terakhir |
| `/help` | Cara pakai |

## Setup lokal

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env      # lalu isi API_KEY, DATABASE_URL, TELEGRAM_*
python -m scripts.init_db   # buat tabel di Neon
pytest
uvicorn app.main:app --reload
```

Pakai **bot Telegram baru** (token dari @BotFather), database Neon baru (atau
minimal database terpisah), dan API key OpenAI terpisah dari expense_track_bot.

## Deploy

1. Push ke GitHub, import di Vercel.
2. Isi environment variables Vercel sesuai `.env.example`, dengan
   `ENVIRONMENT=production`, `DEBUG=false`, `DOCS_ENABLED=false`, dan
   `TELEGRAM_ALLOWED_CHAT_IDS` **wajib** diisi (app menolak jalan tanpa itu,
   karena ini data kesehatan).
3. Daftarkan webhook dan menu perintah:
   `python -m scripts.set_webhook https://<domain-vercel-kamu>`

## Struktur

```
app/
  api/routes/telegram.py     webhook: teks, foto, callback tombol
  services/parser.py         regex "120/80 72 pagi kiri" + validasi rentang
  services/classify.py       kategori AHA + peringatan krisis
  services/llm_client.py     prompt + JSON schema baca tensimeter
  services/reading_flow.py   teks/foto → tersimpan / draft
  services/reading_log.py    query DB + statistik periode
  services/callbacks.py      tombol inline
  services/commands.py       /today, /week, /month, /edit, /export, ...
  db/models.py               bp_readings, processed_updates, error_logs
scripts/                     init_db, set_webhook
samples/                     foto tensimeter untuk uji manual
tests/                       pytest (SQLite in-memory + stub Telegram/OpenAI)
```

## Tahap berikutnya

- Fase 2: grafik garis sistolik/diastolik di `/week` dan `/month`.
- Fase 3: pengingat harian (`/reminder 07:00 21:00`) via Vercel Cron, Alembic untuk migrasi.
