# Full-history Random Forest challenger (December 15, 2026)

**Experimental only.** No change to the deployed model, the dashboard, or refresh workflows.

One fit used verified SolarEdge production as the target, the existing nine feature names and nighttime zero rule, and the forest hyperparameters found in the actual artifact loaded by the production notebook: `first_rf_model_no_corrected_estimate.pkl` (100 trees, unrestricted depth, all candidate features per split, random seed 42). These are not the 150-tree tuned settings reported by the old dashboard card. The legacy artifact was inspected without executing the pickle. Its baseline predictions come from the published CSV.

- **Training:** January 8, 2024 through December 31, 2025, 9,289 measured daylight rows. Calendar month and hour are derived from the existing Central Time wall-clock timestamp; calendar year is not a model input.
- **Final holdout:** January through November 2026, 7,991 measured hours. Full hourly timestamps and exclusive end boundaries keep years and windows distinct.
- **Coverage note:** The dataset omits March 10, 2026. March is included on measured hours in hourly metrics but excluded from headline monthly metrics. The normal spring-forward hour is not counted as missing. The local timestamp convention supplies a single label for the fall repeated hour.
- **Monthly baseline:** Each month’s measured 2025 total, applied to the same calendar month in 2026. The hourly baseline comparison is between the two models only.
- **One fit, no tuning:** The goal was to isolate the effect of training on the broader seasonal history. The holdout was not used for fitting or settings selection.

| Comparison | Monthly MAE (kWh, 10 months) | Overall monthly bias | Hourly MAE (kWh) |
|---|---:|---:|---:|
| Existing published predictions | 387.65 | -17.92% | 1.064 |
| Full-history challenger | 283.36 | -4.86% | 1.012 |
| Same month last year | 318.25 | -4.59% | — |

The challenger improves average monthly error by 26.9% versus the published model and 11.0% versus the seasonal baseline. It still missed April and June by roughly 570 and 696 kWh, respectively, and overshot September by about 504 kWh. **Keep it in staging until it is tested through the billing and credit forecast.** This run did not test the date at which credits run out. A later production export should also use the runtime's pinned scikit-learn version; this exploratory fit used 1.8.0.

## Reproduce

Run from the repository root with Python, pandas, NumPy, scikit-learn 1.8.0 and joblib:

```bash
python scripts/solar_full_history_retrain.py bi_solar_dashboard_final_csv.csv --output-dir /tmp/solar-retrain-review
```

The directory must be new. It receives the monthly comparison, JSON metrics and a candidate model explicitly marked not for deployment. No credential, hourly output file or serialized model is added to the public repository.

Input Git blob (CSV) and legacy model SHA-256:
```
e413a48e80e301c91fa57895f4c2eed7839b1e38
2924d335a5cda8644c501aef7670fd07cb65ecd92bf4bd15c0d0eb62e1005157  /tmp/solar-legacy.pkl
```
