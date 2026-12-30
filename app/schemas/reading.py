"""What the vision model returns for a photo of a blood pressure monitor."""

from pydantic import BaseModel, Field


class MonitorReading(BaseModel):
    """Structured-output result of reading a monitor's display."""

    is_bp_monitor: bool
    systolic: int | None = None
    diastolic: int | None = None
    pulse: int | None = None
    # "YYYY-MM-DDTHH:MM" when the display shows a date/time, else None.
    device_datetime: str | None = None
    irregular_heartbeat: bool = False
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason_if_unreadable: str | None = None
