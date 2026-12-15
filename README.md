# Solar Production Forecasting & Dashboard

I built a pipeline that turns hourly rooftop solar readings and utility data into a production forecast and a Tableau dashboard. The project started with a practical question: **What is my solar system actually producing and saving, and how far can the data take me in forecasting it?**

**Result:** Retraining on a longer history and tuning the Random Forest lowered average daylight hourly error from **1.95 to 1.69 kWh** (about **14%**) and monthly error from **388 to 272 kWh** (about **30%**) versus the previous production model. I tuned on earlier periods and compared the candidates on the same measured hours from January through November 2026. These are retrospective results, not a claim about live weather-forecast accuracy.

[Live Tableau dashboard](https://public.tableau.com/views/SolarDashboardAll/Prediction) · [Model comparison and evaluation](#model-comparisons-december-2026) · [Pipeline and troubleshooting guide](#start-here-what-moves-where)

[![Historical actual and predicted solar production and forecast errors, shown in Tableau](docs/solar-dashboard-preview.jpg)](https://public.tableau.com/views/SolarDashboardAll/Prediction)

*Historical production chart from the public dashboard. The evaluation table below reports the newer backtest.*

### Try a short backtest

From the repository root, run this with Python 3.10 or newer:

```bash
python examples/backtest.py
```

The example fits a small irradiance model on earlier **synthetic** readings, compares it with a same-hour-last-year baseline, and scores both on identical held-out hours. It needs no accounts, credentials, downloads, or third-party packages and does not run the production model. [Read the example](examples/backtest.py) or [see the test cases](tests/test_example_backtest.py).

## Operating guide

[Check today’s refresh](#how-to-tell-if-it-worked) · [Troubleshoot](#troubleshooting-find-the-first-step-that-did-not-happen) · [Find a file](#file-map-what-to-open) · [Project background](#about-the-project)

## Start here: what moves where

This project turns **recorded SolarEdge energy readings** and **ComEd electricity data** into a dashboard about solar performance, bills, savings, and estimated payback. It also makes a forecast. A forecast is a prediction, not proof that the latest readings arrived.

~~~text
SolarEdge → verified hourly readings → GitHub solar cache ┐
                                                          ├→ notebook → dashboard CSV on GitHub → same CSV in Google Drive
ComEd exports → configured electricity workbook ──────────┘

Tableau Public → published dashboard using an extract
                 Check that extract separately; the Drive upload does not prove it refreshed.
~~~

Think of the **cache** as a saved copy of readings the project has already checked. The dashboard can use that copy even if SolarEdge is offline. That means a green dashboard run can still contain older solar readings.

### When things run

All scheduled times below are **Central time (America/Chicago)**, including after daylight-saving changes. GitHub may start a scheduled job late. Check its actual run time in Actions.

| When | What happens |
| --- | --- |
| **Daily at 6:17 a.m.** | [SolarEdge V2](https://github.com/AmyHumke12/SolarProject/actions/workflows/solaredge_v2.yml) gets authorized, checks for missing complete days, validates the readings, and publishes only a changed, verified solar cache. |
| **After new solar readings are published** | SolarEdge V2 asks [Daily Refresh](https://github.com/AmyHumke12/SolarProject/actions/workflows/daily_update.yml) to run. This is automatic and happens after the cache is on GitHub. If the cache didn't change, it doesn't send this request. |
| **Daily at 7:43 a.m.** | Independent **Daily Refresh** fallback. It reads the newest available solar cache and the configured ComEd source, rebuilds and checks the CSV, and updates the existing Drive file. This runs even when SolarEdge is delayed or unavailable. |
| **When the owner imports new ComEd data** | Add the new utility export to the configured electricity workbook. The next Daily Refresh picks it up. To check it now, run **Daily Refresh** once after the workbook is ready. |

SolarEdge intentionally runs **three calendar days behind**. For example, a Dec. 16 run should normally include readings through **Dec. 13 at 11 p.m. Central**. It processes up to three missing complete days per run and stops rather than publish incomplete data. A long outage may take several successful runs to catch up. The ComEd cutoff depends on what the utility has provided and what has been imported; it is not controlled by the three-day SolarEdge rule.

### How to tell if it worked

1. Open [SolarEdge V2 in GitHub Actions](https://github.com/AmyHumke12/SolarProject/actions/workflows/solaredge_v2.yml). Find the newest run on **main**. Check whether it says **Scheduled** or **Manually run**, and whether it is queued, green, or red. A green manual run does not prove the clock started it automatically.
2. Open the job. In **Validate and backfill SolarEdge V2**, look for `SolarEdge: verified … new readings through … Central`. If it says no additional complete days were due, compare the date with the three-day rule. In **Publish validated SolarEdge cache only**, check that the publish step succeeded when there were new readings.
3. Open [Daily Refresh in GitHub Actions](https://github.com/AmyHumke12/SolarProject/actions/workflows/daily_update.yml). If new solar readings were published, look for a run **after** the solar publish that was triggered by `repository_dispatch`. A scheduled fallback or a run triggered by a code change is not evidence that the SolarEdge-to-dashboard handoff worked.
4. In the **update-data** job, check **Generate and validate dashboard CSV**, **Publish validated data to GitHub**, and **Refresh existing Google Drive CSV**. Look for `Dashboard CSV verified: actual costs through …`. That date is for **actual ComEd costs**, not SolarEdge.
5. In the [dashboard CSV](bi_solar_dashboard_final_csv.csv), use the latest `date_timestamp` for which **Consumption**, **FeedIn**, **Purchased**, and **Production** are all filled in to check the last complete SolarEdge hour. If GitHub says the file is too large to preview, download a copy, open it in a spreadsheet, filter out blanks in those four columns, and sort the timestamp newest first. Do not use the last date in the file or a filled-in forecast value. At spring and fall clock changes, local-day hour counts can differ.
6. In Drive, look for the existing file with the same name in the configured folder. A green upload step means it was updated in place. If the [public dashboard](https://amyhumke.com/portfolio.html) still looks old, check the actual data date shown in Tableau with its filters set to include recent dates. A new GitHub CSV, a new Drive modified date, and a new Tableau extract are three different checks.

## Troubleshooting: find the first step that did not happen

Start at the top and stop at the first problem. Keep the **run link**, the expected date, and the last verified date. If a job is still queued or in progress, wait and check again before starting another copy.

| What you see | What to do |
| --- | --- |
| No SolarEdge run appears for today's schedule | Check the actual clock time, then look again in the workflow run history. If there is no row, there is no job log to inspect: GitHub did not show a start. A repository maintainer can check that the workflow is enabled and exists on the default branch (`main`). Use a manual run on `main` once if you need to catch up, and use the next scheduled run to verify the clock. [GitHub's scheduling notes](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) explain possible delays or dropped starts. |
| SolarEdge says there are no additional complete days due | Check the three-day rule and the last observed SolarEdge hour. Usually there is nothing to fix. If the cache is older than expected, check if the provider has a full day available before trying again. Do not force today or yesterday into the output. |
| SolarEdge authentication fails | Find the failed step. A failure in **Google authentication** points to the GitHub-to-Google connection or secret permissions. A SolarEdge response such as `invalid_client` or `invalid_grant` points to app configuration or authorization. A maintainer should follow the [SolarEdge setup guide](SOLAREDGE_V2_SETUP.md), not add keys to a notebook or share them in a screenshot. |
| Validation reports missing hours, an unmatched meter, or incomplete data | The job stopped on purpose. Compare the affected dates with what the provider shows and review the approved meter mapping privately. Do not change the CSV, guess the meter, or bypass the validation to make the run green. |
| SolarEdge validates readings but GitHub rejects the publish | Check whether the cache commit reached `main`. The two writers are designed to run one at a time and check out current `main` when their job starts. After other writers finish, start one **fresh** SolarEdge run on `main`. Do not force-push. Re-running an old job can use an old workflow definition. |
| SolarEdge cache published, but there is no dashboard run after it | Check the SolarEdge **Publish** step for an error sending the handoff. If the cache is present, run **Daily Refresh** once; do not download the same solar days again just to regenerate the dashboard. Check the GitHub CSV and existing Drive upload after the dashboard run. |
| ComEd costs stopped advancing but SolarEdge did not | Check the actual-cost cutoff in the Daily Refresh log, then check the latest dates in the configured ComEd workbook. Compare export coverage with what is already there. Add only the missing utility intervals, keep the existing table layout, then run Daily Refresh and recheck the log. A forecast cost is not an actual bill or utility reading. |
| The notebook fails or the CSV header changes | Find the failing cell number in **Generate and validate dashboard CSV**. Check the matching cell in the notebook and test on a separate branch. Confirm the input is available and the output uses the original column names and order; a broken run should not publish a new CSV. |
| GitHub CSV is up to date but the Drive upload step is red | Check that the configured folder contains **exactly one** existing CSV of that name and that the authorized Drive service account can update it. Fix the folder/file or permissions through the owner, then run Daily Refresh. Do not create a second CSV or make the folder public as a workaround. |
| GitHub and Drive are up to date but Tableau is stale | Check the workbook's extract/data source and dashboard filters. The repo does not republish Tableau. The Tableau owner should refresh or republish the intended extract separately and check the published view's actual last date. |

**How to start one manual run:** Go to **Actions** → select **SolarEdge V2** (get solar readings) or **Daily Refresh** (rebuild and upload the dashboard CSV) → **Run workflow** → select **main** → **Run workflow**. If you don’t see the button, ask a repository maintainer. Both workflows may publish the existing approved data outputs, so do this only on the project you are authorized to maintain. A newer code change requires a fresh run, not **Re-run jobs** on an old version.

### If ComEd is the part that needs new data

1. Read the last **actual cost** date in the previous Daily Refresh log. Write it down.
2. In the configured electricity workbook, check the most recent **utility interval**. If it already extends beyond the reported dashboard cutoff, investigate the dashboard run or workbook connection before importing again.
3. If the workbook really is missing intervals, export the missing dates from the utility and keep the original export privately. Make a backup of the workbook before editing. Compare interval timestamps to the rows already there and add only missing rows to the existing input table; keep its headers and interval format. Do not replace the Google Drive dashboard-output CSV with the utility export.
4. Run **Daily Refresh** once. Compare the new actual-cost date with the date you wrote down, then check that the existing Drive CSV updated. If it did not, do not keep re-importing the same export; follow the first failing step above.

## File map: what to open

| File or group | What it does |
| --- | --- |
| [`.github/workflows/solaredge_v2.yml`](.github/workflows/solaredge_v2.yml) | The solar clock, checks, private Cloud authentication, validated cache publish, and handoff to Daily Refresh. |
| [`.github/workflows/daily_update.yml`](.github/workflows/daily_update.yml) | The fallback clock and the handoff receiver. Runs the dashboard notebook, validates the CSV, publishes it, and updates the existing Drive copy. Also supports manual runs and runs on relevant dashboard-code changes. |
| [`scripts/solaredge_v2.py`](scripts/solaredge_v2.py) and [`tests/test_solaredge_v2.py`](tests/test_solaredge_v2.py) | The daily data-fetch and validation code and its tests. The script keeps the private token/meter mapping separate from the public readings and refuses incomplete days. |
| [`scripts/solaredge_authorize.py`](scripts/solaredge_authorize.py) and [`SOLAREDGE_V2_SETUP.md`](SOLAREDGE_V2_SETUP.md) | Owner-only one-time authorization or recovery, including calibration against a local comparison export. Not steps you need to repeat for every refresh. |
| [`bi_solaredge_data.pkl`](bi_solaredge_data.pkl) | Published verified hourly SolarEdge cache. This is an input to the dashboard, not the dashboard itself. |
| Configured ComEd workbook and `bi_electric_*.pkl` | The workbook is the utility input. The notebook reads the workbook and uses saved electricity data as part of the processing. Inspect the notebook and actual-cost cutoff rather than relying on a cache filename or old timestamp. |
| [`BI_Solar_Production_Prediction.ipynb`](BI_Solar_Production_Prediction.ipynb) and [`scripts/update_data.py`](scripts/update_data.py) | The notebook does the analysis; the runner executes it through the cell tagged `solar-dashboard-export`, verifies a fresh file and unchanged CSV columns, and prints the verified actual-cost cutoff. |
| [`bi_solar_dashboard_final_csv.csv`](bi_solar_dashboard_final_csv.csv) and [`scripts/gdrive_upload.py`](scripts/gdrive_upload.py) | The published dashboard data and the Drive uploader. The uploader changes the contents of the one existing matching Drive file without changing its link or sharing. |
| [`setup.sh`](setup.sh) and [`requirements.txt`](requirements.txt) | Install the Python dependencies for the dashboard workflow. The SolarEdge job pins its own Python packages in its workflow. |
| [`app.py`](app.py), older `IPTV_*.ipynb` notebooks, model/data `.pkl` files, and the notebook HTML export | A Streamlit viewer, research notebooks, and saved model or intermediate outputs. These are useful background; the live publishing workflow starts from the two Actions files above. The historical `last_update.txt` is not a daily status check. |

### Safe maintenance

- The repository and its Actions logs are public. Keep **credential values, tokens, OAuth callback URLs with codes, private comparison exports, site/meter/device IDs, service-account key files, and private Drive links/IDs** out of the README, commits, issues, chat, and screenshots. Use the authorized secret stores and the owner-only setup guide.
- Keep raw utility exports private unless the owner has approved publishing them. The workflow should publish only the established cache and dashboard output, not new private columns or debug files. Do not load pickle files from untrusted sources.
- Test changes to code and logic on a separate branch using fixtures. For the SolarEdge unit tests from the repository root, run `python -m unittest discover -s tests -p test_solaredge_v2.py`. Do not flip production secrets, billing, sharing, or publish settings for a test.
- To roll back an automation change, revert the specific code change on `main` with a normal reviewed commit. Keep verified data publications and never force-push the branch. Recheck the run history, the actual data cutoffs, and the existing Drive upload afterward.

---

*The original project notes below describe the research background. Use the runbook above for the current publishing routine.*

## **About the Project**
This is a **hobby project** that started after I had **solar panels installed on 1/8/2024**. The process of deciding whether solar was a good investment was **far more confusing than it should have been**. Different states, electric companies, and incentives **all impact the actual value of a solar system**, and unfortunately, **not every company provides accurate projections**. 

For example, one company I met with **overestimated my electric costs over time**, making the investment look much better than it really was. Given the **high cost of solar panels**, I wanted to build something to **cut through the marketing noise and see the real numbers**.

This project has two main goals:
1. **Determine the real payoff period for my system** based on actual energy production and cost data.
2. **Explore whether solar energy production can be accurately modeled** (as a data scientist, I found this an interesting challenge).

---

## **Work in Progress**
This is an **ongoing project** with several **incomplete or exploratory components**:
- The live model uses irradiance. Other archived weather fields, such as cloud cover and snow, are not direct model inputs.
- The notebooks **could be cleaned up**—there's some unnecessary processing left in place.
- The tuned Random Forest went live on December 15, 2026. Experiment branches retain the reproducible comparisons.

---

## **Project Features**

### **📡 Data Collection & Processing**
- **SolarEdge Data**  
  - **Production, consumption, net usage, and feed-in data** collected hourly.  
  - Historical solar energy data aligned with **billing cycles**.  

- **Weather & Environmental Data**  
  - Pulled from **Open-Meteo** (temperature, cloud cover, wind speed, irradiance).  
  - The model uses global tilted irradiance (sunlight on the plane of the panels). The other archived weather fields are not direct inputs.  

- **General Solar Production Estimates**  
  - Includes **regional solar production trends** from additional data sources.  
  - Merged with actual solar production data for comparative modeling.  

- **Billing & Electric Usage Data**  
  - Extracted from **electric company billing records**.  
  - Computes **real cost per kWh**, factoring in **excess credits and net metering rules**.
    
- **Solar Positioning**  
  - **Solar angle & azimuth** for tracking the sun’s movement over time.  
  - **Global tilted irradiance** to estimate sunlight intensity on solar panels.  
  - **Solar day count** (days from solstice) to account for **seasonal variations**.  


---

### **🔧 Data Cleaning & Transformation**
- Converting solar & electric company data into a **consistent format**.
- Handling **missing data, time zones, and inconsistencies**.
- Computing **net energy usage, excess credits, and cost per kWh**.

### **📊 Modeling & Forecasting**
- Using a **tuned Random Forest** to predict future solar production. The notebook model-loading cell selects the frozen `models/solar_rf_tuned_2026.pkl.gz` artifact for both interactive and scheduled runs. If the artifact is missing, the run stops rather than falling back to the old model. The previous artifact is retained for historical comparisons. The daily job reruns prediction; it does not retrain.
- Extending historical trends to **forecast through 2034**.
- For future dates beyond the weather archive, the notebook uses each weather field's historical median for the same month, day, and hour, with an overall median fallback when that combination is missing. It calculates solar geometry for the date and does not pull a live weather forecast for this step.
- A future short-range forecast could refresh the input data and predictions without retraining the model each day. That would be a separate experiment, evaluated with historical forecasts available at the time, not hindsight weather.

#### Run locally without publishing

Use a disposable checkout: the notebook writes the dashboard CSV and intermediate files into that folder. From the repository root on a Bash shell with Python 3.12 and an activated virtual environment:

```bash
bash setup.sh
export SOLAR_USE_CACHED_INPUTS=1
# Optional: use a locally saved ComEd workbook instead of reading from Drive.
# export SOLAR_ELECTRICITY_XLSX=/absolute/path/to/electricity-fixture.xlsx
python scripts/update_data.py
```

The command writes and checks a **local** CSV. It does not push to GitHub, upload to Drive, or republish Tableau. Inspect the last verified actual-cost date in the output. To use Jupyter instead, start it in the same repository root and run through the cell tagged `solar-dashboard-export`. Keep `SOLAR_USE_CACHED_INPUTS=1` to skip the notebook's SolarEdge fetch; the ComEd override does not disable weather requests. The model choice and predictions are independent of the estimated-rate simulation, which can still vary between runs.

#### Model comparisons (December 2026)

| Model | Daylight hourly MAE | Monthly MAE |
|---|---:|---:|
| Previous production model | 1.95 kWh | 388 kWh |
| [Full-history Random Forest, untuned](https://github.com/AmyHumke12/SolarProject/blob/experiments/solar-full-history-retrain/docs/solar-full-history-retrain.md) | 1.86 kWh | 283 kWh |
| [Tuned Random Forest](https://github.com/AmyHumke12/SolarProject/blob/experiments/solar-rf-tuning/docs/solar-model-comparison.md) | **1.69 kWh** | **272 kWh** |
| [XGBoost](https://github.com/AmyHumke12/SolarProject/blob/experiments/solar-xgboost/docs/solar-model-comparison.md) | 1.71 kWh | 276 kWh |

Lower MAE is better. Candidate models used the same nine inputs. The two tuning experiments selected settings on rolling 2025 folds, then compared final fits trained through 2025 on the same January–November 2026 measured hours. March is excluded from monthly scores because one day was missing. The tuned forest led this retrospective comparison and is now used for the daily refresh. Check its fixed settings against newly arriving readings. The comparison does not establish live weather forecast accuracy.

The untuned model also has a separate [staged credit-ledger comparison](https://github.com/AmyHumke12/SolarProject/blob/experiments/solar-full-history-retrain/docs/solar-credit-staging.md), which is not the basis for ranking production models.

### **📈 Dashboard Integration**
- Generating **summaries & visualizations** for tracking system performance.
- Displaying **payoff timeline estimates**.

---

## **Current Dependencies**
The project relies on:
```plaintext
astral, pandasql, openmeteo-requests, requests-cache, retry-requests, numpy, pandas, sqlalchemy, python-dateutil, pytz, requests, attrs, cattrs, platformdirs, url-normalize, urllib3, certifi
```
