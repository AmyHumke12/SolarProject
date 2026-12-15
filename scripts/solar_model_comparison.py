"""Compare a bounded set of solar challengers. Read-only input; no deployment."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor

from solar_full_history_retrain import FEATURES, SETTINGS, START, CUT, END

COL = "date_timestamp"
Y = "Production"
PUBLISHED = "predicted_value"
LABEL = "Estimated_Production_Label"
FOLDS = [
    ("2025-01-01", "2025-04-01"), ("2025-04-01", "2025-07-01"),
    ("2025-07-01", "2025-10-01"), ("2025-10-01", "2026-01-01"),
]
RF = [
    ("retrained", {}),
    ("depth8_leaf3", {"max_depth": 8, "min_samples_leaf": 3}),
    ("depth8_leaf8", {"max_depth": 8, "min_samples_leaf": 8}),
    ("depth14_leaf3", {"max_depth": 14, "min_samples_leaf": 3}),
    ("depth14_leaf8", {"max_depth": 14, "min_samples_leaf": 8}),
]
XGB = [
    ("depth3_300", {"max_depth": 3, "n_estimators": 300, "learning_rate": 0.05}),
    ("depth5_300", {"max_depth": 5, "n_estimators": 300, "learning_rate": 0.05}),
    ("depth3_600", {"max_depth": 3, "n_estimators": 600, "learning_rate": 0.025}),
    ("depth5_600", {"max_depth": 5, "n_estimators": 600, "learning_rate": 0.025}),
]


def assemble(csv):
    cols = set(FEATURES) - {"month", "hour"}
    df = pd.read_csv(csv, usecols=sorted(cols | {COL, Y, PUBLISHED, LABEL}))
    df[COL] = pd.to_datetime(df[COL], format="mixed", errors="raise")
    df = df.loc[df[COL].ge(START) & df[COL].lt(END)].sort_values(COL).set_index(COL)
    if not df.index.is_unique:
        raise ValueError("Duplicate timestamps")
    df["month"] = df.index.month
    df["hour"] = df.index.hour
    df = df.loc[df[LABEL].eq("Actual") & df[Y].notna()].copy()
    if not np.isfinite(df[FEATURES + [Y, PUBLISHED]].to_numpy(float)).all():
        raise ValueError("Non-finite feature, measurement, or legacy prediction")
    return df


def estimator(family, params):
    if family == "rf":
        return RandomForestRegressor(**(SETTINGS | params), n_jobs=4)
    from xgboost import XGBRegressor
    return XGBRegressor(objective="reg:squarederror", tree_method="hist",
                        random_state=42, n_jobs=4, verbosity=0, **params)


def fit(family, params, frame):
    day = frame.loc[frame.is_daylight.eq(1)]
    return estimator(family, params).fit(day[FEATURES], day[Y])


def predict(model, frame):
    return np.where(frame.is_daylight.eq(1), model.predict(frame[FEATURES]), 0.0)


def score(pred, dates, truth, daylight):
    error = pred - truth
    m = pd.DataFrame({"actual": truth, "predicted": pred}, index=dates).groupby(dates.to_period("M")).sum()
    # March 2026 is missing a full day, so omit from headline monthly figures.
    complete = m.loc[m.index != pd.Period("2026-03", freq="M")]
    bias = {}
    for name, mons in [("DJF",[12,1,2]),("MAM",[3,4,5]),("JJA",[6,7,8]),("SON",[9,10,11])]:
        g = complete.loc[complete.index.month.isin(mons)]
        bias[name] = float(100 * (g.predicted.sum()-g.actual.sum()) / g.actual.sum())
    return dict(daylight_mae=float(np.abs(error[daylight]).mean()),
                all_hour_mae=float(np.abs(error).mean()),
                monthly_mae=float((complete.predicted-complete.actual).abs().mean()),
                monthly_bias_pct=float(100*(complete.predicted.sum()-complete.actual.sum())/complete.actual.sum()),
                seasonal_bias_pct=bias)


def compare(csv, family):
    data = assemble(csv)
    grid = RF if family == "rf" else XGB
    cv = []
    for name, settings in grid:
        abs_sum = 0.0
        n = 0
        by_quarter = []
        for left, right in FOLDS:
            train = data[data.index < left]
            val = data[(data.index >= left) & (data.index < right) & data.is_daylight.eq(1)]
            if not train.index.max() < val.index.min():
                raise ValueError("Bad time split")
            err = np.abs(fit(family, settings, train).predict(val[FEATURES]) - val[Y].to_numpy())
            abs_sum += err.sum()
            n += len(err)
            by_quarter.append(float(err.mean()))
        cv.append(dict(name=name, params=settings, daylight_mae=float(abs_sum/n),
                       rows=n, quarterly_mae=by_quarter))
    cv.sort(key=lambda x: x["daylight_mae"])
    chosen = cv[0]  # No 2026 scores used for choosing settings.
    print("2025 CV:", json.dumps(cv), flush=True)
    train, test = data[data.index < CUT], data[data.index >= CUT]
    day = test.is_daylight.eq(1).to_numpy()
    models = {
        "published": test[PUBLISHED].to_numpy(),
        "retrained_rf": predict(fit("rf", {}, train), test),
        "challenger": predict(fit(family, chosen["params"], train), test),
    }
    scores = {k: score(v,test.index,test[Y].to_numpy(),day) for k,v in models.items()}
    versions = {"scikit-learn": sklearn.__version__}
    if family == "xgb":
        import xgboost
        versions["xgboost"] = xgboost.__version__
    with open(csv, "rb") as f:
        snapshot = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(family=family, versions=versions, input_csv_sha256=snapshot,
                chosen=chosen, cv=cv, evaluation=scores,
                holdout_rows=len(test), holdout_daylight_rows=int(day.sum()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("family", choices=["rf", "xgb"])
    p.add_argument("csv", type=Path)
    p.add_argument("metrics", type=Path)
    a = p.parse_args()
    report = compare(a.csv, a.family)
    serialized = json.dumps(report, indent=2) + "\n"
    with a.metrics.open("x") as f:
        f.write(serialized)
    print(serialized)
