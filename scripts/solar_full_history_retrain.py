"""Fit one isolated full-history challenger. Does not update dashboard artifacts."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor

FEATURES = [
    "month", "day_of_month", "hour", "is_daylight", "solar_angle",
    "solar_azimuth", "global_tilted_irradiance", "solar_day_count",
    "Estimated_Area_Solar_Production",
]
SETTINGS = dict(n_estimators=100, criterion="squared_error", max_depth=None,
                min_samples_split=2, min_samples_leaf=1, max_features=1.0,
                bootstrap=True, random_state=42)
START, CUT, END = "2024-01-08", "2026-01-01", "2026-12-01"
ID = "date_timestamp"
ACTUAL = "Production"
OLD = "predicted_value"
LABEL = "Estimated_Production_Label"


def run(csv):
    columns = set(FEATURES) - {"month", "hour"}
    df = pd.read_csv(csv, usecols=sorted(columns | {ID, ACTUAL, OLD, LABEL}))
    df[ID] = pd.to_datetime(df[ID], format="mixed", errors="raise")
    df = df.loc[df[ID].ge(START) & df[ID].lt(END)].sort_values(ID).set_index(ID)
    if not df.index.is_unique:
        raise ValueError("Duplicate wall-clock timestamps; resolve explicitly before fitting")
    df["month"] = df.index.month
    df["hour"] = df.index.hour
    measured = df[LABEL].eq("Actual") & df[ACTUAL].notna()
    train = df.loc[(df.index < CUT) & measured & df.is_daylight.eq(1)].copy()
    test = df.loc[(df.index >= CUT) & measured].copy()
    if train.empty or test.empty or not train.index.max() < test.index.min():
        raise ValueError("Empty or overlapping train/test windows")
    if not np.isfinite(train[FEATURES + [ACTUAL]].to_numpy(float)).all():
        raise ValueError("Non-finite training inputs")
    if not np.isfinite(test[FEATURES + [ACTUAL, OLD]].to_numpy(float)).all():
        raise ValueError("Missing predictions, features, or readings on scored hours")
    # One fit only. Freeze settings before opening the final holdout.
    model = RandomForestRegressor(**SETTINGS, n_jobs=-1)
    model.fit(train[FEATURES], train[ACTUAL])
    test["candidate"] = np.where(test.is_daylight.eq(0), 0, model.predict(test[FEATURES]))
    # A monthly calendar baseline for each month with complete coverage,
    # adjusting for the expected Central Time spring-forward hour.
    # March's absent day is flagged and excluded from headline monthly scores.
    month = test.index.to_period("M")
    monthly = test.groupby(month)[[ACTUAL, OLD, "candidate"]].sum()
    prev = df.loc[(df.index.year == 2025) & measured]
    baseline = prev.groupby(prev.index.month)[ACTUAL].sum()
    monthly["last_year"] = monthly.index.month.map(baseline)
    monthly["hours"] = test.groupby(month).size()
    expected = pd.date_range(CUT, END, freq="h", inclusive="left")
    expected = expected[~expected.isin(pd.DatetimeIndex(["2026-03-08 02:00:00"]))]
    absent = expected.difference(test.index)
    monthly["coverage_complete"] = ~monthly.index.isin(absent.to_period("M"))
    # Source uses 24 local-hour labels on fall-back days; scoring preserves
    # its representation rather than inventing a second measurement.
    complete = monthly.loc[monthly.coverage_complete]
    scores = {}
    for name in (OLD, "candidate", "last_year"):
        e = complete[name] - complete[ACTUAL]
        scores[name] = dict(monthly_mae_kwh=float(e.abs().mean()),
                            monthly_bias_pct=float(100 * e.sum() / complete[ACTUAL].sum()))
        if name in test.columns:
            scores[name]["hourly_mae_kwh"] = float((test[name] - test[ACTUAL]).abs().mean())
    return model, monthly, dict(
        sklearn=sklearn.__version__, training_daylight_rows=len(train),
        test_measured_hours=len(test), excluded_missing_hours=len(absent),
        complete_months=len(complete), scores=scores,
        window=dict(train_start=START, train_end_exclusive=CUT, test_end_exclusive=END),
        notes=["March totals are measured-hours only; March is excluded from monthly headline scores.",
               "Last-year baseline is evaluated on monthly totals only.",
               "Published predictions are taken directly from the input CSV; no legacy pickle is executed."],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path,
                        help="A new directory for branch experiment outputs")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    model, monthly, report = run(args.csv)
    monthly.to_csv(args.output_dir / "monthly_comparison.csv")
    (args.output_dir / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    import joblib
    joblib.dump(model, args.output_dir / "candidate_not_for_deployment.joblib", compress=3)
    print(monthly.round(1).to_string())
    print(json.dumps(report, indent=2))
