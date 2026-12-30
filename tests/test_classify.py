import pytest

from app.services.classify import classify


@pytest.mark.parametrize(
    "systolic, diastolic, key",
    [
        (85, 55, "low"),
        (115, 75, "normal"),
        (119, 79, "normal"),
        (125, 78, "elevated"),
        (125, 82, "stage1"),
        (132, 70, "stage1"),
        (140, 85, "stage2"),
        (128, 95, "stage2"),
        (181, 100, "crisis"),
        (150, 121, "crisis"),
    ],
)
def test_classify(systolic, diastolic, key):
    assert classify(systolic, diastolic).key == key
