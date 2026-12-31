from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


PERIODS = {"day", "week", "month", "year"}
RETENTION_BUCKET_MINUTES = 5


def period_bounds(period: str, tz: ZoneInfo, now: datetime | None = None) -> tuple[str, str]:
    if period not in PERIODS:
        raise ValueError("period must be day, week, month or year")
    current = (now or datetime.now(timezone.utc)).astimezone(tz)
    if period == "day":
        start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif period == "week":
        start = (current - timedelta(days=current.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end = start + timedelta(days=7)
    elif period == "month":
        start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = (start + timedelta(days=32)).replace(day=1)
    else:
        start = current.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        end = start.replace(year=start.year + 1)
    return (
        start.astimezone(timezone.utc).isoformat(),
        end.astimezone(timezone.utc).isoformat(),
    )


CSV_FIELDS = [
    "id",
    "captured_at",
    "ambient_temperature",
    "setpoint",
    "status_code",
    "status",
    "power",
    "alarm_code",
    "alarm_text",
    "flame",
]


def measurements_csv(measurements: list[dict[str, Any]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    ordered = sorted(
        measurements,
        key=lambda item: (item["captured_at"], item.get("id", 0)),
    )
    for measurement in ordered:
        writer.writerow({field: measurement.get(field) for field in CSV_FIELDS})
    return output.getvalue().encode("utf-8-sig")
