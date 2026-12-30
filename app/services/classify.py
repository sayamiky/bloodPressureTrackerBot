"""Blood pressure categories, following the American Heart Association.

This is a reference label, not a diagnosis: every reply that shows a
category also says the bot is not medical advice.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    emoji: str


LOW = Category("low", "Rendah", "🔵")
NORMAL = Category("normal", "Normal", "🟢")
ELEVATED = Category("elevated", "Meningkat", "🟡")
STAGE_1 = Category("stage1", "Hipertensi tahap 1", "🟠")
STAGE_2 = Category("stage2", "Hipertensi tahap 2", "🔴")
CRISIS = Category("crisis", "Krisis hipertensi", "🚨")

# Worst first; used to order category counts in summaries.
ALL_CATEGORIES = [CRISIS, STAGE_2, STAGE_1, ELEVATED, NORMAL, LOW]

DISCLAIMER = "ℹ️ Kategori hanya acuan (AHA), bukan saran medis. Konsultasikan hasilmu dengan dokter."
CRISIS_WARNING = (
    "🚨 Tekanan darah sangat tinggi (di atas 180/120). Istirahat 5 menit lalu ukur ulang. "
    "Kalau tetap setinggi ini, atau ada nyeri dada, sesak napas, nyeri punggung, lemah/kebas, "
    "gangguan penglihatan, atau sulit bicara, segera ke IGD / hubungi 119."
)


def classify(systolic: int, diastolic: int) -> Category:
    """The AHA category; the higher of the two numbers decides."""
    if systolic > 180 or diastolic > 120:
        return CRISIS
    if systolic >= 140 or diastolic >= 90:
        return STAGE_2
    if systolic >= 130 or diastolic >= 80:
        return STAGE_1
    if systolic >= 120:
        return ELEVATED
    if systolic < 90 or diastolic < 60:
        return LOW
    return NORMAL


def category_line(systolic: int, diastolic: int) -> str:
    category = classify(systolic, diastolic)
    return f"{category.emoji} {category.label}"
