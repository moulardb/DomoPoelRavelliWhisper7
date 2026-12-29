from __future__ import annotations

import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.pellets import (
    POWER_RATES_KG_H,
    SACK_KG,
    accumulate_usage,
    build_pellet_report,
    month_periods,
    season_bounds,
    season_year_for,
)


class PelletTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tz = ZoneInfo("Europe/Paris")
        self.start, self.end = season_bounds(2026, self.tz)
        self.periods = month_periods(2026, self.tz)

    def sample(
        self,
        identifier: int,
        captured_at: str,
        status: str = "working",
        power: int | None = 2,
        alarm_code: int | None = 0,
        alarm_text: str = "",
    ) -> dict:
        return {
            "id": identifier,
            "captured_at": captured_at,
            "status": status,
            "power": power,
            "alarm_code": alarm_code,
            "alarm_text": alarm_text,
        }

    def accumulate(self, samples: list[dict], now: str, max_gap: float = 300):
        return accumulate_usage(
            samples,
            self.periods,
            self.start,
            self.end,
            datetime.fromisoformat(now),
            max_gap,
        )

    def test_season_runs_from_september_to_august(self) -> None:
        self.assertEqual(self.start.isoformat(), "2026-08-31T22:00:00+00:00")
        self.assertEqual(self.end.isoformat(), "2027-08-31T22:00:00+00:00")
        self.assertEqual(len(self.periods), 12)
        self.assertEqual(self.periods[0].key, "2026-09")
        self.assertEqual(self.periods[0].label, "Septembre 2026")
        self.assertEqual(self.periods[-1].key, "2027-08")
        self.assertEqual(self.periods[-1].label, "Août 2027")
        self.assertEqual(
            season_year_for(datetime(2027, 8, 31, 12, tzinfo=timezone.utc), self.tz),
            2026,
        )
        self.assertEqual(
            season_year_for(datetime(2027, 9, 1, 12, tzinfo=timezone.utc), self.tz),
            2027,
        )

    def test_official_rates_are_interpolated_over_five_levels(self) -> None:
        self.assertEqual(SACK_KG, 15.0)
        self.assertEqual(
            POWER_RATES_KG_H,
            {1: 0.94, 2: 1.0775, 3: 1.215, 4: 1.3525, 5: 1.49},
        )

    def test_five_minute_samples_estimate_time_kg_and_sacks(self) -> None:
        accumulators = self.accumulate(
            [
                self.sample(1, "2026-09-01T00:00:00+00:00", power=1),
                self.sample(2, "2026-09-01T00:05:00+00:00", power=1),
                self.sample(3, "2026-09-01T00:10:00+00:00", status="off", power=None),
            ],
            "2026-09-01T00:10:00+00:00",
        )
        september = accumulators["2026-09"]
        self.assertEqual(september.operating_seconds, 600)
        self.assertAlmostEqual(september.estimated_kg, 0.94 * 600 / 3600)
        self.assertAlmostEqual(september.as_dict()["theoretical_sacks"], 0.0104, places=4)
        self.assertEqual(september.unestimated_seconds, 0)

    def test_non_consuming_states_and_alarms_are_excluded(self) -> None:
        accumulators = self.accumulate(
            [
                self.sample(1, "2026-09-01T00:00:00+00:00", status="waiting_start"),
                self.sample(2, "2026-09-01T00:05:00+00:00", status="final_cleaning"),
                self.sample(3, "2026-09-01T00:10:00+00:00", status="eco_stop"),
                self.sample(4, "2026-09-01T00:15:00+00:00", power=99),
                self.sample(5, "2026-09-01T00:20:00+00:00", alarm_code=7),
                self.sample(6, "2026-09-01T00:25:00+00:00", alarm_text="AL7"),
                self.sample(7, "2026-09-01T00:30:00+00:00", status="off", power=None),
            ],
            "2026-09-01T00:30:00+00:00",
        )
        september = accumulators["2026-09"]
        self.assertEqual(september.operating_seconds, 0)
        self.assertEqual(september.estimated_kg, 0)
        self.assertEqual(september.unestimated_seconds, 300)

    def test_long_gap_is_capped_and_reported(self) -> None:
        accumulators = self.accumulate(
            [
                self.sample(1, "2026-09-01T00:00:00+00:00", power=3),
                self.sample(2, "2026-09-01T01:00:00+00:00", status="off", power=None),
            ],
            "2026-09-01T01:00:00+00:00",
        )
        september = accumulators["2026-09"]
        self.assertEqual(september.operating_seconds, 300)
        self.assertEqual(september.unestimated_seconds, 3300)
        self.assertAlmostEqual(september.estimated_kg, 1.215 * 300 / 3600)

    def test_interval_is_split_at_local_month_boundary(self) -> None:
        accumulators = self.accumulate(
            [
                self.sample(1, "2026-09-30T21:59:00+00:00"),
                self.sample(2, "2026-09-30T22:01:00+00:00", status="off", power=None),
            ],
            "2026-09-30T22:01:00+00:00",
        )
        self.assertEqual(accumulators["2026-09"].operating_seconds, 60)
        self.assertEqual(accumulators["2026-10"].operating_seconds, 60)
        self.assertAlmostEqual(
            accumulators["2026-09"].estimated_kg,
            accumulators["2026-10"].estimated_kg,
        )

    def test_report_includes_available_seasons_and_total(self) -> None:
        samples = [
            self.sample(1, "2026-09-01T00:00:00+00:00", power=5),
            self.sample(2, "2026-09-01T00:05:00+00:00", status="off", power=None),
        ]

        class FakeDatabase:
            def list_pellet_measurements(self, start: str, end: str) -> list[dict]:
                return samples

            def pellet_measurement_range(self) -> tuple[str, str]:
                return ("2025-10-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00")

        report = build_pellet_report(
            FakeDatabase(),
            self.tz,
            30,
            now=datetime(2026, 12, 23, 12, tzinfo=timezone.utc),
        )
        self.assertEqual(report["season"], 2026)
        self.assertEqual(report["season_label"], "2026-2027")
        self.assertEqual(report["available_seasons"], [2025, 2026])
        self.assertEqual(report["sack_kg"], 15.0)
        self.assertEqual(report["max_gap_seconds"], 300)
        self.assertEqual(len(report["months"]), 12)
        self.assertEqual(report["total"]["operating_seconds"], 300)
        self.assertAlmostEqual(report["total"]["estimated_kg"], 1.49 * 300 / 3600, places=4)
        self.assertAlmostEqual(report["total"]["theoretical_sacks"], 0.0083, places=4)

    def test_invalid_season_is_refused(self) -> None:
        for season in (1999, 2101, "2026"):
            with self.subTest(season=season):
                with self.assertRaisesRegex(ValueError, "season must be"):
                    season_bounds(season, self.tz)


if __name__ == "__main__":
    unittest.main()
