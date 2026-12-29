from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .history import RETENTION_BUCKET_MINUTES


SACK_KG = 15.0
SEASON_START_MONTH = 9
SEASON_START_DAY = 1
POWER_RATES_KG_H = {
    1: 0.94,
    2: 1.0775,
    3: 1.215,
    4: 1.3525,
    5: 1.49,
}
CONSUMING_STATUSES = ("ignition", "flame_present", "working")
MONTH_NAMES = {
    1: "Janvier",
    2: "Février",
    3: "Mars",
    4: "Avril",
    5: "Mai",
    6: "Juin",
    7: "Juillet",
    8: "Août",
    9: "Septembre",
    10: "Octobre",
    11: "Novembre",
    12: "Décembre",
}


@dataclass(slots=True)
class UsageAccumulator:
    operating_seconds: float = 0.0
    estimated_kg: float = 0.0
    unestimated_seconds: float = 0.0

    def as_dict(self) -> dict[str, int | float]:
        return {
            "operating_seconds": round(self.operating_seconds),
            "estimated_kg": round(self.estimated_kg, 4),
            "theoretical_sacks": round(self.estimated_kg / SACK_KG, 4),
            "unestimated_seconds": round(self.unestimated_seconds),
        }


@dataclass(frozen=True, slots=True)
class MonthPeriod:
    key: str
    label: str
    start: datetime
    end: datetime


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse(value: str) -> datetime:
    return _utc(datetime.fromisoformat(value))


def _iso(value: datetime) -> str:
    return _utc(value).isoformat()


def season_bounds(year: int, tz: ZoneInfo) -> tuple[datetime, datetime]:
    if type(year) is not int or not 2000 <= year <= 2100:
        raise ValueError("season must be an integer between 2000 and 2100")
    start = datetime(year, SEASON_START_MONTH, SEASON_START_DAY, tzinfo=tz)
    end = datetime(year + 1, SEASON_START_MONTH, SEASON_START_DAY, tzinfo=tz)
    return _utc(start), _utc(end)


def season_year_for(value: datetime, tz: ZoneInfo) -> int:
    local = _utc(value).astimezone(tz)
    if (local.month, local.day) >= (SEASON_START_MONTH, SEASON_START_DAY):
        return local.year
    return local.year - 1


def month_periods(year: int, tz: ZoneInfo) -> list[MonthPeriod]:
    periods = []
    for offset in range(12):
        month = (SEASON_START_MONTH - 1 + offset) % 12 + 1
        current_year = year + (1 if month < SEASON_START_MONTH else 0)
        start = datetime(current_year, month, 1, tzinfo=tz)
        if month == 12:
            end = datetime(current_year + 1, 1, 1, tzinfo=tz)
        else:
            end = datetime(current_year, month + 1, 1, tzinfo=tz)
        periods.append(
            MonthPeriod(
                key=f"{current_year}-{month:02d}",
                label=f"{MONTH_NAMES[month]} {current_year}",
                start=_utc(start),
                end=_utc(end),
            )
        )
    return periods


def _consuming(sample: dict[str, Any]) -> bool:
    alarm_text = str(sample.get("alarm_text") or "").strip()
    return (
        sample.get("status") in CONSUMING_STATUSES
        and not sample.get("alarm_code")
        and not alarm_text
    )


def _rate(sample: dict[str, Any]) -> float | None:
    power = sample.get("power")
    if type(power) is not int:
        return None
    return POWER_RATES_KG_H.get(power)


def _segment_parts(
    start: datetime,
    end: datetime,
    periods: list[MonthPeriod],
):
    for period in periods:
        segment_start = max(start, period.start)
        segment_end = min(end, period.end)
        if segment_start < segment_end:
            yield period.key, (segment_end - segment_start).total_seconds()


def _add_estimated(
    accumulators: dict[str, UsageAccumulator],
    periods: list[MonthPeriod],
    start: datetime,
    end: datetime,
    rate: float,
) -> None:
    for key, seconds in _segment_parts(start, end, periods):
        accumulator = accumulators[key]
        accumulator.operating_seconds += seconds
        accumulator.estimated_kg += seconds / 3600 * rate


def _add_unestimated(
    accumulators: dict[str, UsageAccumulator],
    periods: list[MonthPeriod],
    start: datetime,
    end: datetime,
) -> None:
    for key, seconds in _segment_parts(start, end, periods):
        accumulators[key].unestimated_seconds += seconds


def accumulate_usage(
    samples: list[dict[str, Any]],
    periods: list[MonthPeriod],
    season_start: datetime,
    season_end: datetime,
    now: datetime,
    max_gap_seconds: float,
) -> dict[str, UsageAccumulator]:
    accumulators = {period.key: UsageAccumulator() for period in periods}
    effective_end = min(_utc(season_end), _utc(now))
    if effective_end <= _utc(season_start):
        return accumulators
    parsed = sorted(
        ((_parse(sample["captured_at"]), sample) for sample in samples),
        key=lambda item: (item[0], int(item[1].get("id") or 0)),
    )
    for index, (captured_at, sample) in enumerate(parsed):
        if captured_at >= effective_end:
            continue
        next_captured = (
            parsed[index + 1][0] if index + 1 < len(parsed) else effective_end
        )
        raw_start = max(captured_at, _utc(season_start))
        raw_end = min(next_captured, effective_end)
        if raw_end <= raw_start or not _consuming(sample):
            continue
        counted_end = min(
            raw_end,
            captured_at + timedelta(seconds=max_gap_seconds),
        )
        rate = _rate(sample)
        if rate is None:
            _add_unestimated(accumulators, periods, raw_start, raw_end)
            continue
        if counted_end > raw_start:
            _add_estimated(accumulators, periods, raw_start, counted_end, rate)
        unestimated_start = max(raw_start, counted_end)
        if raw_end > unestimated_start:
            _add_unestimated(accumulators, periods, unestimated_start, raw_end)
    return accumulators


def _available_seasons(
    bounds: tuple[str | None, str | None],
    current: datetime,
    tz: ZoneInfo,
    selected: int,
) -> list[int]:
    first_value, last_value = bounds
    current_season = season_year_for(current, tz)
    if not first_value or not last_value:
        return sorted({current_season, selected})
    first = season_year_for(_parse(first_value), tz)
    last = max(season_year_for(_parse(last_value), tz), current_season)
    lower = min(first, last)
    upper = max(first, last)
    return sorted(set(range(lower, upper + 1)) | {selected})


def build_pellet_report(
    database: Any,
    tz: ZoneInfo,
    poll_interval: float,
    season_year: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _utc(now or datetime.now(timezone.utc))
    selected = (
        season_year_for(current, tz) if season_year is None else season_year
    )
    season_start, season_end = season_bounds(selected, tz)
    periods = month_periods(selected, tz)
    samples = database.list_pellet_measurements(_iso(season_start), _iso(season_end))
    max_gap_seconds = max(RETENTION_BUCKET_MINUTES * 60, poll_interval * 2)
    accumulators = accumulate_usage(
        samples,
        periods,
        season_start,
        season_end,
        current,
        max_gap_seconds,
    )
    total = UsageAccumulator()
    for accumulator in accumulators.values():
        total.operating_seconds += accumulator.operating_seconds
        total.estimated_kg += accumulator.estimated_kg
        total.unestimated_seconds += accumulator.unestimated_seconds
    months = []
    for period in periods:
        months.append(
            {
                "key": period.key,
                "label": period.label,
                "start": _iso(period.start),
                "end": _iso(period.end),
                **accumulators[period.key].as_dict(),
            }
        )
    return {
        "season": selected,
        "season_label": f"{selected}-{selected + 1}",
        "season_start": _iso(season_start),
        "season_end": _iso(season_end),
        "available_seasons": _available_seasons(
            database.pellet_measurement_range(), current, tz, selected
        ),
        "generated_at": _iso(current),
        "sack_kg": SACK_KG,
        "power_rates_kg_h": {
            str(level): rate for level, rate in POWER_RATES_KG_H.items()
        },
        "consuming_statuses": list(CONSUMING_STATUSES),
        "max_gap_seconds": max_gap_seconds,
        "months": months,
        "total": total.as_dict(),
    }
