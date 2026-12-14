import unittest
from datetime import datetime, timedelta, UTC

import pandas as pd
from scripts.solaredge_v2 import bounds, hourly_rows, splice, METRICS


class SolarEdgeV2Tests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 11, 1, 6, tzinfo=UTC)
        self.end = self.start + timedelta(hours=2)
        self.payload = {
            "resolution": "HOUR", "meters": {"fixture-meter": {
                metric: {"unit": "WH", "values": [
                    {"timestamp": self.start.isoformat(), "value": 10},
                    {"timestamp": self.end.isoformat(), "value": 90},
                    {"timestamp": (self.start + timedelta(hours=1)).isoformat(), "value": 11},
                ]} for metric in METRICS
            }},
        }
        self.old = pd.DataFrame({
            "date": ["2026-10-30 23:00:00"] * 4,
            "meter_type": list(METRICS.values()),
            "value": [1, 2, 3, 4],
        })

    def test_hour_window_is_exclusive_and_fall_back_keeps_energy(self):
        entries = hourly_rows(self.payload, self.start, self.end)
        self.assertEqual(len(entries), 8)
        out = splice(self.old, entries)
        self.assertEqual(len(out), 8)   # Two 01:00 UTC-offset variants become one local 01:00.
        self.assertFalse(out.duplicated(["date", "meter_type"]).any())
        self.assertEqual(out.loc[out.date == "2026-11-01 01:00:00", "value"].tolist(), [21] * 4)

    def test_missing_metric_does_not_fill_with_estimates(self):
        del self.payload["meters"]["fixture-meter"]["productionEnergy"]
        with self.assertRaisesRegex(ValueError, "exactly one productionEnergy"):
            hourly_rows(self.payload, self.start, self.end)

    def test_wrong_units_rejected(self):
        self.payload["meters"]["fixture-meter"]["importEnergy"]["unit"] = "KW"
        with self.assertRaisesRegex(ValueError, "not in watt-hours"):
            hourly_rows(self.payload, self.start, self.end)

    def test_missing_interval_rejected(self):
        self.payload["meters"]["fixture-meter"]["importEnergy"]["values"].pop(0)
        with self.assertRaisesRegex(ValueError, "provided 1 of 2"):
            hourly_rows(self.payload, self.start, self.end)

    def test_duplicate_interval_rejected(self):
        v = self.payload["meters"]["fixture-meter"]["importEnergy"]["values"]
        v.append(dict(v[0]))
        with self.assertRaisesRegex(ValueError, "repeated"):
            hourly_rows(self.payload, self.start, self.end)

    def test_scoped_meter_selection(self):
        self.payload["meters"]["another-meter"] = {
            "productionEnergy": self.payload["meters"]["fixture-meter"]["productionEnergy"]
        }
        with self.assertRaisesRegex(ValueError, "exactly one"):
            hourly_rows(self.payload, self.start, self.end)
        self.assertEqual(len(hourly_rows(self.payload, self.start, self.end,
                                        {"productionEnergy": "fixture-meter"})), 8)

    def test_real_cutoff_and_three_day_lag(self):
        start, end = bounds(self.old, datetime(2026, 12, 14, 15, tzinfo=UTC))
        self.assertEqual(start.isoformat(), "2026-10-31T05:00:00+00:00")
        self.assertEqual(end.isoformat(), "2026-12-12T06:00:00+00:00")

    def test_different_meter_cutoffs_rejected(self):
        self.old.loc[0, "date"] = "2026-10-29 23:00:00"
        with self.assertRaisesRegex(ValueError, "uneven meter cutoffs"):
            bounds(self.old)


if __name__ == "__main__":
    unittest.main()
