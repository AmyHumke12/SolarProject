"""Authorize and privately store a calibrated SolarEdge connection."""
import argparse
from datetime import datetime, timedelta, timezone
from getpass import getpass
from csv import DictReader
from itertools import combinations
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
import json, math, os, re, time, webbrowser
from solaredge_v2 import secret_args, save_token_state, meter_mapping

UTC = timezone.utc
API = "https://monitoringapi.solaredge.com/v2"
REDIRECT = "http://localhost:8080/oauth/callback"
START = datetime(2026, 10, 31, 5, tzinfo=UTC)
HOUR = timedelta(hours=1)
METRICS = ("productionEnergy", "consumptionEnergy", "importEnergy", "exportEnergy")

class TestError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(stage, path, payload=None, token=None):
    opener = build_opener(NoRedirect)
    req_headers = {"Accept": "application/json"}
    if token:
        req_headers["Authorization"] = "Bearer " + token
    if payload:
        req_headers["Content-Type"] = "application/json"
    req = Request(API + path, data=json.dumps(payload).encode() if payload else None,
                  headers=req_headers, method="POST" if payload else "GET")
    for attempt in range(3):
        try:
            with opener.open(req, timeout=40) as r:
                return json.loads(r.read())
        except HTTPError as e:
            if not payload and e.code in (429, 500, 502, 503, 504) and attempt < 2:
                retry = e.headers.get("Retry-After", "")
                time.sleep(min(int(retry), 75) if retry.isdecimal() else 10)
                continue
            tag = ""
            if payload:
                try:
                    body = json.loads(e.read(8192))
                    key = str(body.get("error", "")).lower()
                    hint = " ".join(str(body.get(k, "")) for k in ("detail", "error_description", "title")).lower()
                    known = {"invalid_client", "invalid_grant", "invalid_request", "invalid_scope",
                             "unsupported_grant_type", "unauthorized_client", "access_denied"}
                    if "redirect" in hint:
                        tag = " (redirect URI rejected)"
                    elif "expired" in hint:
                        tag = " (approval code expired)"
                    elif "already" in hint and ("code" in hint or "used" in hint):
                        tag = " (approval code already used)"
                    elif key in known:
                        tag = f" ({key})"
                    elif "client secret" in hint or "client credentials" in hint:
                        tag = " (client credentials rejected)"
                except (AttributeError, ValueError):
                    pass
            raise TestError(f"{stage}: SolarEdge returned HTTP {e.code}{tag}.") from None
        except (URLError, TimeoutError) as e:
            raise TestError(f"{stage}: network request failed ({type(e).__name__}).") from None
        except ValueError:
            raise TestError(f"{stage}: SolarEdge did not return JSON.") from None
    raise TestError(f"{stage}: no response after retries.")


def read_window(site, token, start, end):
    query = urlencode({"from": start.isoformat(), "to": end.isoformat(), "resolution": "HOUR"})
    return fetch("Hourly telemetry", f"/sites/{site}/meters/telemetry?{query}", token=token)


def series_window(payload, start, end):
    if payload.get("resolution") != "HOUR" or not isinstance(payload.get("meters"), dict):
        raise TestError("Telemetry did not contain hourly meters.")
    expected = {start + n * HOUR for n in range(int((end - start) / HOUR))}
    result = {metric: {} for metric in METRICS}
    for serial, meter in payload["meters"].items():
        for metric, source in meter.items():
            if metric not in result or not source.get("values") or str(source.get("unit", "")).upper() != "WH":
                continue
            readings = {}
            for v in source["values"]:
                dt = datetime.fromisoformat(v["timestamp"].replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    break
                dt = dt.astimezone(UTC)
                if not start <= dt < end:
                    continue
                value = v.get("value")
                if dt in readings or dt not in expected or type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    break
                readings[dt] = value
            else:
                if set(readings) == expected:
                    result[metric][serial] = readings
    return result


def match_meter(candidates, reference):
    complete = {serial: v for serial, v in candidates.items() if set(v) == set(reference)}
    if not complete or len(complete) > 5:
        return None, None, len(complete)
    denom = max(sum(abs(v) for v in reference.values()), 1)
    scores = []
    for n in range(1, len(complete) + 1):
        for selected in combinations(sorted(complete), n):
            error = sum(abs(sum(complete[s][dt] for s in selected) - value)
                        for dt, value in reference.items()) / denom
            scores.append((error, selected))
    scores.sort()
    best, selected = scores[0]
    if best > .08 or (len(scores) > 1 and scores[1][0] - best < .025):
        return None, round(best * 100, 2), len(complete)
    return selected, round(best * 100, 2), len(complete)


def calibrate(site, token, comparison):
    prior = {metric: {} for metric in METRICS}
    kinds = dict(zip(("Production", "Consumption", "Purchased", "FeedIn"), METRICS))
    cdt = timezone(timedelta(hours=-5))
    with comparison.open(newline="", encoding="utf-8") as f:
        for row in DictReader(f):
            dt = datetime.fromisoformat(row["date"]).replace(tzinfo=cdt).astimezone(UTC)
            prior[kinds[row["meter_type"]]][dt] = float(row["value"])
    if any(len(v) != 168 for v in prior.values()):
        raise TestError("Historical comparison is missing hours.")
    cur = min(prior[METRICS[0]])
    samples = {metric: {} for metric in METRICS}
    while cur < START:
        end = cur + 24 * HOUR
        for metric, choices in series_window(read_window(site, token, cur, end), cur, end).items():
            for serial, readings in choices.items():
                samples[metric].setdefault(serial, {}).update(readings)
        cur = end
        time.sleep(7)
    selected, diagnostics = {}, {}
    for metric in METRICS:
        labels, deviation, complete = match_meter(samples[metric], prior[metric])
        diagnostics[metric] = {"complete_series": complete, "best_hourly_difference_pct": deviation,
                               "matched_series_count": len(labels) if labels else 0}
        if labels:
            selected[metric] = labels
    return selected, diagnostics


def authorize(client_id, secret):
    state = token_urlsafe(32)
    approval = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Do not log query parameters or the authorization code.

        def do_GET(self):
            target = urlparse(self.path)
            if target.path != "/oauth/callback":
                self.send_error(404)
                return
            data = parse_qs(target.query)
            returned_state = data.get("state", [""])[0]
            if returned_state and not compare_digest(returned_state, state):
                self.send_error(400, "This callback does not match the current setup.")
                return
            code = data.get("code", [""])[0]
            site = data.get("site_id", [""])[0]
            if not code or not re.fullmatch(r"[0-9]+", site):
                approval["failed"] = True
                self.send_error(400, "Consent not completed. Return to PowerShell.")
                return
            approval.update(code=code, site=site, manual=not returned_state)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            if returned_state:
                self.wfile.write(b"SolarEdge approval received. You can close this tab.")
            else:
                self.wfile.write(b"SolarEdge approval received. Copy this address from the browser bar, then paste it ONLY into the hidden PowerShell prompt. Do not share this page or address.")

    with HTTPServer(("127.0.0.1", 8080), Callback) as server:
        server.timeout = 1
        query = urlencode({"client_id": client_id, "scope": "SITE_DATA DEVICE_DATA",
                           "redirect_uri": REDIRECT, "state": state, "access_duration": 1}, quote_via=quote)
        url = "https://connect.solaredge.com/authorize?" + query
        if not webbrowser.open(url):
            print("Open this SolarEdge approval page in your browser:\n" + url)
        print("In your browser, choose your home SolarEdge site and click Approve.", flush=True)
        deadline = time.monotonic() + 360
        while not approval and time.monotonic() < deadline:
            server.handle_request()
    if not approval.get("code"):
        raise TestError("SolarEdge did not return a completed site approval.")
    if approval["manual"]:
        text = getpass("Copy the new localhost address from the browser into this hidden prompt, then press Enter: ").strip()
        parsed = urlparse(text)
        vals = parse_qs(parsed.query)
        if (parsed.scheme, parsed.netloc, parsed.path) != ("http", "localhost:8080", "/oauth/callback"):
            raise TestError("That address is not the expected local SolarEdge callback.")
        if (not compare_digest(vals.get("code", [""])[0], approval["code"])
                or not compare_digest(vals.get("site_id", [""])[0], approval["site"])):
            raise TestError("The copied address does not match this attempt. Start a new approval.")
    tokens = fetch("Authorization exchange", "/oauth2/token", {
        "grant_type": "authorization_code", "code": approval["code"],
        "client_id": client_id, "client_secret": secret,
    })
    if not tokens.get("access_token"):
        raise TestError("Authorization exchange: SolarEdge sent no access token.")
    if not tokens.get("refresh_token"):
        raise TestError("SolarEdge did not issue a refresh token.")
    return approval["site"], tokens["access_token"], tokens["refresh_token"]

def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--comparison", type=Path, required=True,
                      help="Local October SolarEdge comparison CSV; never published")
    options=args.parse_args()
    secret_args()
    if not options.comparison.is_file():
        raise TestError("The local historical comparison CSV was not found.")
    client_id=os.environ.get("SOLAREDGE_V2_CLIENT_ID") or input("SolarEdge app Client ID: ").strip()
    secret=getpass("SolarEdge app Client Secret (hidden): ").strip()
    if not client_id or not secret:
        raise TestError("SolarEdge app credentials are required.")
    site, token, next_token=authorize(client_id, secret)
    mapping, checks=calibrate(site, token, options.comparison)
    expected={"productionEnergy":2,"consumptionEnergy":1,"importEnergy":1,"exportEnergy":1}
    if any(len(mapping.get(k, ())) != count or checks[k]["best_hourly_difference_pct"] != 0
           for k, count in expected.items()):
        raise TestError("Meter calibration did not match the verified historical series. Nothing was stored.")
    mapping={k:list(v) for k,v in mapping.items()}
    meter_mapping(mapping)
    save_token_state({"site_id":site,"refresh_token":next_token,"meter_mapping":mapping})
    print("Saved the verified connection privately. No token, meter ID, or reading was printed.")

if __name__ == "__main__":
    try:
        main()
    except TestError as exc:
        raise SystemExit(str(exc)) from None
    except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit(f"SolarEdge setup stopped ({type(exc).__name__}).") from None
