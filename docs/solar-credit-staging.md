# Solar credit forecast: staging comparison

**December 15, 2026.** No deployment, merge, Tableau change or scheduled run.

The two scenarios use the same measured data through December 12 at 11 p.m. Central, estimated household consumption, rates, billing periods, and original ledger code. Only future solar production differs. The legacy staging run reproduced the published workbook data's billing-period balances, shortfalls, and modeled costs.

| Bill closes | Current model: kWh left | Retrained model: kWh left |
|---|---:|---:|
| Jan. 3, 2027 | 1,699.46 | 1,870.77 |
| Jan. 31 | 422.69 | 951.09 |
| Feb. 28 | 148.53 | 583.57 |
| Mar. 31 | 0.00 | 489.60 |
| May 2 (model's April bill end) | 0.00 | 7.43 |

The current model first ends a billing period at zero in March. It forecasts **460.42 kWh uncovered / $64.43 in incremental modeled energy cost** through the April bill. The retrained model shows **no uncovered kWh and about 7.43 kWh left**. This is effectively a toss-up at the reset, not a reliable cushion or a utility bill estimate. Both runs leave the starting credit balance and existing ledger rules unchanged; the test does not certify the utility's rollover policy.

## Prior winter check (2026)

Start from January 1, 2026 at 11 p.m. Central, and use measured household consumption in both simulations to isolate production error. The retrained model had not seen the 2026 readings. Both baselines reproduce the measured ledger before the cutoff. Actual credits never ran out at bill close during the four scored periods. The current model first predicted depletion at the March 1 close, whereas the retrained model correctly indicated no depletion in these periods. Average bill-close balance error improved from **419.66 to 171.41 kWh**, but the challenger still projected about **10.29 kWh** versus **579.99 kWh** measured at the April 30 close. The March 10 measurement gap is shared by all three runs. This is a production-only historical comparison, not a full as-of backtest of household consumption.

## Reproduce

From the branch root, using the same input snapshot and a new output directory:

```bash
python scripts/solar_full_history_retrain.py bi_solar_dashboard_final_csv.csv --output-dir /tmp/solar-credit-review
python scripts/solar_credit_staging.py bi_solar_dashboard_final_csv.csv /tmp/solar-credit-review/candidate_not_for_deployment.joblib
```

Only load the candidate file generated locally by the prior command. The comparison prints aggregate results and does not write back to GitHub, Drive, Tableau, or the source CSV.
