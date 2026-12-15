# Random Forest tuning: solar production

Experiment only, December 15, 2026. No deployment, new features, README changes, or refresh changes.

Four expanding-window validation folds, one for each quarter of 2025, selected the lowest pooled daylight hourly MAE. Every fit used only earlier timestamps. The selected settings were fit through December 31, 2025 and compared with the same two references on 4,353 measured daylight hours during January–November 2026. No 2026 scores were used to choose settings within a family. Treat the comparison between families as retrospective, not a new untouched test. Weather inputs are the snapshot supplied to the dashboard, not guaranteed as-of historical forecasts. March 10 had no readings, so March is omitted from headline monthly metrics and spring bias, not imputed as zero.

| Model | 2026 daylight MAE (kWh) | Mean monthly absolute error (kWh) | Monthly total bias |
|---|---:|---:|---:|
| Published | 1.953 | 387.7 | -17.9% |
| Untuned full-history forest | 1.858 | 283.4 | -4.9% |
| Tuned forest | 1.685 | 272.2 | -4.4% |

## 2025 settings comparison

| Settings ID | Pooled daylight MAE | Q1 / Q2 / Q3 / Q4 MAE |
|---|---:|---|
| depth8_leaf8 | 1.768 | 2.004 / 2.371 / 1.294 / 1.322 |
| depth8_leaf3 | 1.775 | 2.023 / 2.372 / 1.292 / 1.338 |
| depth14_leaf8 | 1.783 | 2.011 / 2.416 / 1.287 / 1.332 |
| depth14_leaf3 | 1.811 | 2.048 / 2.453 / 1.291 / 1.373 |
| retrained | 1.858 | 2.067 / 2.501 / 1.365 / 1.412 |

Selected parameters: `{"max_depth":8,"min_samples_leaf":8}`. 2026 seasonal bias: `{"DJF":-1.5,"MAM":-25.3,"JJA":-1.2,"SON":13.5}` percent. Winter includes January and February; spring excludes March; December is outside the comparison.

Run from the repository root with pandas, NumPy, scikit-learn 1.8.0:

```bash
python scripts/solar_model_comparison.py rf bi_solar_dashboard_final_csv.csv /tmp/solar-rf-comparison.json
```

Input CSV SHA-256: `ad03124c94602b8a20cf25c939e09aeda6614a41a77d072afc96fbc74fad1dd7`
