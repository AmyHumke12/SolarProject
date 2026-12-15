"""Credential-free example of a chronological solar forecast backtest.

The readings are synthetic. This illustrates the evaluation design, not the
production Random Forest or its published results. Uses only the standard library.
"""

from dataclasses import dataclass
from datetime import datetime
from statistics import mean


@dataclass(frozen=True)
class Reading:
    timestamp: datetime
    forecast_irradiance: float  # simulated input available at prediction time
    actual_kwh: float


def sample_readings():
    """Six sampled days per year, with three daylight hours per day."""
    readings = []
    for year in (2024, 2025, 2026):
        for month, sun in enumerate((390, 520, 650, 740, 720, 610), start=2):
            for hour, daylight in zip((10, 12, 14), (0.72, 1.0, 0.83)):
                # Simulate varying cloud cover and small independent measurement error.
                cloud = (0.48, 0.74, 0.95)[(year + month + hour) % 3]
                irradiance = sun * daylight * cloud
                noise = ((year + month * hour) % 7 - 3) * 0.08
                readings.append(
                    Reading(datetime(year, month, 15, hour), irradiance,
                            round(0.011 * irradiance + noise, 3))
                )
    return readings


def chronological_split(readings, cutoff):
    """Keep every reading on or after the cutoff out of model fitting."""
    train = [row for row in readings if row.timestamp < cutoff]
    test = [row for row in readings if row.timestamp >= cutoff]
    if not train or not test:
        raise ValueError("The cutoff must leave both training and test data")
    return train, test


def fit_scale(train):
    """Fit the slope of a zero-intercept model on past observations only."""
    numerator = sum(row.forecast_irradiance * row.actual_kwh for row in train)
    denominator = sum(row.forecast_irradiance ** 2 for row in train)
    return numerator / denominator


def evaluate(train, test):
    """Compare both forecast methods on exactly the same test hours."""
    coefficient = fit_scale(train)
    history = {row.timestamp: row.actual_kwh for row in train}
    # Sample dates deliberately exclude February 29, so each prior date exists.
    baseline = [
        history[row.timestamp.replace(year=row.timestamp.year - 1)] for row in test
    ]
    forecast = [coefficient * row.forecast_irradiance for row in test]
    actual = [row.actual_kwh for row in test]
    return {
        "Same hour last year": mean(abs(a - p) for a, p in zip(actual, baseline)),
        "Irradiance model": mean(abs(a - p) for a, p in zip(actual, forecast)),
    }


def main():
    cutoff = datetime(2026, 1, 1)
    train, test = chronological_split(sample_readings(), cutoff)
    print("Synthetic example, not production results")
    print(f"Train: {len(train)} daylight hours before {cutoff.date()}")
    print(f"Test:  {len(test)} daylight hours on or after {cutoff.date()}")
    print("Daylight hourly MAE (kWh, lower is better):")
    for name, error in evaluate(train, test).items():
        print(f"  {name:<20} {error:.3f}")


if __name__ == "__main__":
    main()
