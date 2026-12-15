# XGBoost comparison: solar production

Experiment only, December 15, 2026. No deployment, new features, README changes, or refresh changes.

Four expanding-window validation folds, one for each quarter of 2025, selected the lowest pooled daylight hourly MAE. Every fit used only earlier timestamps. The selected settings were fit through December 31, 2025 and compared with the same two references on 4,353 measured daylight hours during January–November 2026. No 2026 scores were used to choose settings within a family. Treat the comparison between families as retrospective, not a new untouched test. Weather inputs are the snapshot supplied to the dashboard, not guaranteed as-of historical forecasts. March 10 had no readings, so March is omitted from headline monthly metrics and spring bias, not imputed as zero.

| Model | 2026 daylight MAE (kWh) | Mean monthly absolute error (kWh) | Monthly total bias |
|---|---:|---:|---:|
| Published | 1.953 | 387.7 | -17.9% |
| Untuned full-history forest | 1.858 | 283.4 | -4.9% |
| XGBoost | 1.713 | 275.8 | -4.4% |

## 2025 settings comparison

| Settings ID | Pooled daylight MAE | Q1 / Q2 / Q3 / Q4 MAE |
|---|---:|---|
| depth3_600 | 1.799 | 2.066 / 2.363 / 1.357 / 1.333 |
| depth3_300 | 1.809 | 2.071 / 2.389 / 1.362 / 1.331 |
| depth5_600 | 1.825 | 2.065 / 2.440 / 1.363 / 1.343 |
| depth5_300 | 1.832 | 2.064 / 2.455 / 1.366 / 1.354 |

Selected parameters: `{"max_depth":3,"n_estimators":600,"learning_rate":0.025}`. 2026 seasonal bias: `{"DJF":-1.7,"MAM":-25,"JJA":-1.6,"SON":14}` percent. Winter includes January and February; spring excludes March; December is outside the comparison.

Run from the repository root with pandas, NumPy, scikit-learn 1.8.0 and XGBoost 3.1.2:

```bash
python scripts/solar_model_comparison.py xgb bi_solar_dashboard_final_csv.csv /tmp/solar-xgb-comparison.json
```

Input CSV SHA-256: `ad03124c94602b8a20cf25c939e09aeda6614a41a77d072afc96fbc74fad1dd7`
