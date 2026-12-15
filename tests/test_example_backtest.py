import unittest
from datetime import datetime

from examples.backtest import chronological_split, evaluate, sample_readings


class ExampleBacktestTests(unittest.TestCase):
    def test_cutoff_is_exclusive_for_training(self):
        rows = sample_readings()
        cutoff = datetime(2026, 2, 15, 10)
        train, test = chronological_split(rows, cutoff)
        self.assertEqual(max(row.timestamp for row in train).year, 2025)
        self.assertEqual(min(row.timestamp for row in test), cutoff)
        self.assertEqual(len(train) + len(test), len(rows))

    def test_known_synthetic_scores(self):
        train, test = chronological_split(sample_readings(), datetime(2026, 1, 1))
        scores = evaluate(train, test)
        self.assertEqual((len(train), len(test)), (36, 18))
        self.assertAlmostEqual(scores["Same hour last year"], 1.796444444)
        self.assertLess(scores["Irradiance model"], scores["Same hour last year"])


if __name__ == "__main__":
    unittest.main()
