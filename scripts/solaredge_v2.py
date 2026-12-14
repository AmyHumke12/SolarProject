"""Backfill exact hourly SolarEdge V2 meter readings into the existing cache."""
import argparse
from datetime import UTC, datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import subprocess
from shutil import which
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

API = "https://monitoringapi.solaredge.com/v2"
HOUR = timedelta(hours=1)
METRICS = {
    "productionEnergy": "Production",
    "consumptionEnergy": "Consumption",
    "importEnergy": "Purchased",
    "exportEnergy": "FeedIn",
}
COLS = ["date", "meter_type", "value"]
SITE_ZONE = ZoneInfo("America/Chicago")
DAY = timedelta(days=1)


def call(method, path, **kwargs):
    for attempt in range(4):
        try:
            res = requests.request(method, API + path, timeout=60, allow_redirects=False, **kwargs)
        except requests.RequestException as e:
            # Never expose a response URL, bearer token, or credentials in a CI log.
            if method == "POST" or attempt == 3:
                raise RuntimeError(f"SolarEdge connection failed ({type(e).__name__})") from None
            time.sleep(5 * (attempt + 1))
            continue
        if res.status_code == 200:
            try:
                return res.json()
            except ValueError:
                raise RuntimeError("SolarEdge returned non-JSON data") from None
        if method == "GET" and res.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            retry = res.headers.get("Retry-After", "")
            time.sleep(min(75, int(retry)) if retry.isdigit() else 7 * (attempt + 1))
            continue
        raise RuntimeError(f"SolarEdge V2 {method} failed (HTTP {res.status_code})")
    raise RuntimeError("SolarEdge V2 request exhausted retries")


def secret_args():
    project = os.environ.get("SOLAREDGE_GCP_PROJECT", "")
    name = os.environ.get("SOLAREDGE_GCP_TOKEN_SECRET", "")
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project) or not re.fullmatch(r"[\w-]+", name):
        raise RuntimeError("Set the private Secret Manager project and secret name")
    return name, "--project=" + project


def gcloud(args, payload=None):
    try:
        proc = subprocess.run(
            [which("gcloud") or which("gcloud.cmd") or "gcloud", "secrets", "versions", *args, "--quiet"],
            input=payload, text=True, capture_output=True, check=False, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Private SolarEdge token store is unavailable") from None
    if proc.returncode:
        raise RuntimeError("Private SolarEdge token store rejected the operation")
    return proc.stdout


def save_token_state(state):
    name, project = secret_args()
    gcloud(["add", name, project, "--data-file=-"], json.dumps(state))


def trim_token_history(keep=2):
    """Bound the number of billable token versions before refreshing."""
    name, project = secret_args()
    versions = json.loads(gcloud(["list", name, project, "--format=json(name,state)"]))
    active = []
    for item in versions:
        if item.get("state") in {"ENABLED", "DISABLED"}:
            match = re.search(r"/secrets/" + re.escape(name) + r"/versions/([1-9][0-9]*)$", item.get("name", ""))
            if not match:
                raise RuntimeError("Private token version metadata failed validation")
            active.append(int(match[1]))
    for version in sorted(set(active), reverse=True)[keep:]:
        gcloud(["destroy", str(version), project, "--secret=" + name])


def meter_mapping(value):
    if not isinstance(value, dict) or set(value) - set(METRICS):
        raise ValueError("Invalid SolarEdge meter mapping")
    out = {}
    for metric, ids in value.items():
        ids = [ids] if isinstance(ids, str) else ids
        max_count = 2 if metric == "productionEnergy" else 1
        if not isinstance(ids, list) or not 1 <= len(ids) <= max_count:
            raise ValueError("Invalid SolarEdge meter mapping")
        if any(not isinstance(serial, str) or not serial or len(serial) > 200 for serial in ids):
            raise ValueError("Invalid SolarEdge meter mapping")
        if len(set(ids)) != len(ids):
            raise ValueError("Invalid SolarEdge meter mapping")
        out[metric] = set(ids)
    return out


def refresh():
    name, project = secret_args()
    try:
        state = json.loads(gcloud(["access", "latest", project, "--secret=" + name]))
    except ValueError:
        raise RuntimeError("Stored SolarEdge authorization is not valid JSON") from None
    client_id, secret = os.environ.get("SOLAREDGE_V2_CLIENT_ID"), os.environ.get("SOLAREDGE_V2_CLIENT_SECRET")
    if not client_id or not secret or not state.get("refresh_token"):
        raise RuntimeError("SolarEdge V2 homeowner consent and app credentials are required")
    site_id = str(state.get("site_id", ""))
    mapping = state.get("meter_mapping", {})
    meter_mapping(mapping)
    if not re.fullmatch(r"[0-9]+", site_id):
        raise RuntimeError("Missing or invalid authorized SolarEdge site")
    trim_token_history()
    tokens = call("POST", "/oauth2/token", json={
        "grant_type": "refresh_token", "client_id": client_id,
        "client_secret": secret, "refresh_token": state["refresh_token"],
    })
    if not tokens.get("refresh_token") or not tokens.get("access_token"):
        raise RuntimeError("SolarEdge refresh response lacked new credentials")
    # Refresh tokens rotate. Save to the restricted store immediately, even if data fetch later fails.
    save_token_state({"site_id": site_id, "refresh_token": tokens["refresh_token"], "meter_mapping": mapping})
    return site_id, tokens["access_token"], mapping


def hourly_rows(payload, start, end, selected=None):
    if payload.get("resolution") != "HOUR" or not isinstance(payload.get("meters"), dict):
        raise ValueError("SolarEdge response did not contain HOUR meter telemetry")
    selected = meter_mapping(selected or {})
    expected = {start + i * HOUR for i in range(int((end - start) / HOUR))}
    rows = []
    for metric, kind in METRICS.items():
        required = selected.get(metric)
        found = {
            serial: reading[metric] for serial, reading in payload["meters"].items()
            if metric in reading and reading[metric].get("values")
            and (required is None or serial in required)
        }
        if required is not None and set(found) != required:
            raise ValueError(f"SolarEdge required meter series missing for {metric}; cache not replaced")
        if required is None and len(found) != 1:
            raise ValueError(f"SolarEdge must provide exactly one {metric} series; check its meter mapping")
        totals = {dt: 0 for dt in expected}
        for readings in found.values():
            if readings.get("unit", "").upper() != "WH":
                raise ValueError(f"SolarEdge {metric} was not in watt-hours")
            by_hour = {}
            for pt in readings["values"]:
                dt = datetime.fromisoformat(pt["timestamp"].replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    raise ValueError("SolarEdge returned a timestamp without a time zone")
                dt = dt.astimezone(UTC)
                if not start <= dt < end:
                    continue
                if dt not in expected or dt in by_hour:
                    raise ValueError(f"SolarEdge returned repeated or unaligned hours in {metric}")
                value = pt.get("value")
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise ValueError(f"SolarEdge returned an invalid or missing watt-hour value in {metric}")
                by_hour[dt] = value
            if set(by_hour) != expected:
                raise ValueError(f"SolarEdge provided {len(by_hour)} of {len(expected)} hours in {metric}; cache not replaced")
            for dt, value in by_hour.items():
                totals[dt] += value
        rows.extend((dt, kind, totals[dt]) for dt in sorted(totals))
    return rows


def bounds(old, now=None):
    old = old.assign(dt=pd.to_datetime(old.date, errors="raise"))
    last = old.groupby("meter_type").dt.max().reindex(METRICS.values())
    if last.isna().any() or last.nunique() != 1:
        raise ValueError("SolarEdge cache has uneven meter cutoffs; review before filling")
    local_last = last.iloc[0].to_pydatetime()
    # A completed local date avoids an ambiguous restart in the repeated fall-back hour.
    if (local_last.hour, local_last.minute, local_last.second) != (23, 0, 0):
        raise ValueError("SolarEdge cache ends partway through a local day; review before filling")
    start = datetime.combine(local_last.date() + DAY, datetime.min.time(), SITE_ZONE).astimezone(UTC)
    today = (now or datetime.now(SITE_ZONE)).astimezone(SITE_ZONE).date()
    # Match the earlier feed's three-day data lag. End is exclusive.
    end = datetime.combine(today - 2 * DAY, datetime.min.time(), SITE_ZONE).astimezone(UTC)
    return start, end


def splice(old, new):
    incoming = pd.DataFrame(new, columns=COLS)
    # Preserve projected billing totals on the fall-back day: combine the repeated hour
    # into one local timestamp, the shape the existing dashboard expects.
    incoming["date"] = pd.to_datetime(incoming.date, utc=True).dt.tz_convert(SITE_ZONE).dt.strftime("%Y-%m-%d %H:%M:%S")
    incoming = incoming.groupby(["date", "meter_type"], as_index=False).value.sum()
    old = old.copy()
    old["date"] = pd.to_datetime(old.date).dt.strftime("%Y-%m-%d %H:%M:%S")
    if incoming.date.min() <= old.date.max():
        raise ValueError("SolarEdge backfill overlaps the existing cache")
    result = pd.concat([old[COLS], incoming], ignore_index=True)
    if result.tail(len(incoming)).duplicated(["date", "meter_type"]).any():
        raise ValueError("Duplicate SolarEdge timestamp")
    return result.sort_values(["date", "meter_type"]).reset_index(drop=True)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--cache", type=Path, default=Path("bi_solaredge_data.pkl"))
    args.add_argument("--write", action="store_true", help="Replace only the local validated cache")
    opts = args.parse_args()
    old = pd.read_pickle(opts.cache)
    start, end = bounds(old)
    # Limit a run to a few complete local days to stay within CI credential lifetime.
    if start < end:
        cap_day = start.astimezone(SITE_ZONE).date() + 3 * DAY
        end = min(end, datetime.combine(cap_day, datetime.min.time(), SITE_ZONE).astimezone(UTC))
    site, access_token, selected = refresh()
    if start >= end:
        print("SolarEdge: no additional complete days due.")
        return
    rows = []
    cur = start
    while cur < end:
        stop = min(cur + DAY, end)
        payload = call("GET", f"/sites/{site}/meters/telemetry",
                       params={"from": cur.isoformat(), "to": stop.isoformat(), "resolution": "HOUR"},
                       headers={"Authorization": f"Bearer {access_token}"})
        rows.extend(hourly_rows(payload, cur, stop, selected))
        cur = stop
        if cur < end:
            time.sleep(7)  # Stay below the Free tier's 10 calls/minute.
    result = splice(old, rows)
    print(f"SolarEdge: verified {len(result) - len(old):,} new readings through {result.date.max()} Central.")
    if opts.write:
        pending = opts.cache.with_suffix(".pkl.pending")
        result.to_pickle(pending)
        pending.replace(opts.cache)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        # Messages generated in this file are safe; never leak arbitrary API payloads.
        if type(exc) in (RuntimeError, ValueError) and str(exc).startswith(("SolarEdge", "Private ", "Stored ", "Set the private ", "Missing or invalid authorized SolarEdge", "Invalid SolarEdge", "Duplicate SolarEdge")):
            raise SystemExit(str(exc)) from None
        raise SystemExit(f"SolarEdge validation failed ({type(exc).__name__}); cache was not replaced.") from None
