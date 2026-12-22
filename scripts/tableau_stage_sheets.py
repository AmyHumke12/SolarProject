"""Copy the dashboard CSV to one dedicated, private Google Sheets test tab.

Run as a standalone staging job. It never touches the production Drive CSV.
A Sheets refresh should not be started while this multi-request writer runs.
"""
import csv
import io
import zipfile
import re
import xml.etree.ElementTree as ET
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

SHEET_TITLE = "Solar Tableau Full Feed - Private Staging"
TAB_TITLE = "dashboard_data"
LOOKUP = "billing_lookup"
KEY = "Billing_Month_Start"
# Explicitly format these fields so Tableau does not infer text or whole numbers.
DECIMAL_FIELDS = {"Unified_Net_Usage", "Estimated_Remaining_Balance"}
LOOKUP_FIELDS = (KEY, "Billing_Year", "Billing_Year_Start", "Billing_Month_End",
                 "Billing_Month", "Billing_Month_Num", "Solaredge_Update_Date")
FACT_FIELDS = ("date_timestamp", "is_daylight", "predicted_value", "COST", KEY,
               "Cost_Label", "Second_Pass_Month_End_Excess_Credits_Cumulative_Final",
               "Row_Level_Savings", "Row_Level_Payout", "Unified_Production",
               "Unified_Consumption", "Unified_Net_Usage", "Data_Type_Label",
               "Estimated_Remaining_Balance", "Actual_Remaining_Balance")
DATE_FIELDS = {"date", "Billing_Year_Start"}
DATETIME_FIELDS = {"date_timestamp", "last_day_month", "Solaredge_Update_Date", "Billing_Month_Start", "Billing_Month_End"}
TEXT_FIELDS = {"YearMonth", "Billing_Month", "month", "Consumption_Status",
               "Estimated_Consumption_Label", "Estimated_Production_Label",
               "Cost_Label", "Data_Type_Label", "Billing_YearMonth", "FeedIn", "Purchased", "value"}
EPOCH = datetime(1899, 12, 30)
CELL_LIMIT = 10_000_000
ROWS_PER_REQUEST = 1000


def format_cells(value, field):
    if value == "":
        return ""
    if field in DATE_FIELDS | DATETIME_FIELDS:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            raise ValueError(f"Unexpected timezone in {field}")
        if field in DATE_FIELDS and parsed.time() != datetime.min.time():
            raise ValueError(f"Unexpected time in date field {field}")
        return (parsed - EPOCH).total_seconds() / 86400
    if field in TEXT_FIELDS:
        return value
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"Non-numeric input for {field}; staging update stopped") from exc
    if not math.isfinite(number):
        raise ValueError(f"Non-finite input for {field}")
    return number


def read_csv(path, valid_header):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        if header != valid_header or not header or len(header) != len(set(header)):
            raise ValueError("Unexpected dashboard schema; no Sheet changes made")
        positions = header.index("date_timestamp")
        rows = [header]
        times = set()
        for index, row in enumerate(reader, start=2):
            if len(row) != len(header):
                raise ValueError(f"Wrong number of cells in CSV row {index}")
            timestamp = row[positions]
            if not timestamp or timestamp in times:
                raise ValueError(f"Empty or duplicate timestamp on CSV row {index}")
            times.add(timestamp)
            rows.append([format_cells(cell, field) for field, cell in zip(header, row)])
    if len(rows) < 2 or len(rows) * len(header) > CELL_LIMIT:
        raise ValueError("Empty dashboard or Google Sheets cell limit exceeded")
    return rows


def compact(rows):
    header = rows[0]
    by_name = {name: index for index, name in enumerate(header)}
    facts = [list(FACT_FIELDS)]
    lookup = {}
    for row in rows[1:]:
        fact = [row[by_name[k]] for k in FACT_FIELDS]
        dim = tuple(row[by_name[k]] for k in LOOKUP_FIELDS)
        if dim[0] == "" or fact[0] == "" or row[by_name["date"]] != math.floor(fact[0]):
            raise ValueError("Missing key or date does not equal the hour's calendar date")
        if lookup.setdefault(dim[0], dim) != dim:
            raise ValueError("Billing lookup varies within one period")
        facts.append(fact)
    calendar = [list(LOOKUP_FIELDS)] + [list(lookup[k]) for k in sorted(lookup)]
    if sum(len(tab)*len(tab[0]) for tab in (facts, calendar)) > CELL_LIMIT:
        raise ValueError("Compact staging workbook exceeds cell limit")
    for field in DECIMAL_FIELDS:
        index = FACT_FIELDS.index(field)
        if not any(isinstance(row[index], (int, float)) and row[index] != 0
                   and row[index] != math.trunc(row[index]) for row in facts[1:]):
            raise ValueError(f"Missing nonzero fractional inputs for {field}; no Sheet changes made")
    # Excel connector sample-based type detection can lose later fractional
    # values if the leading historical balance rows are zero. Put real,
    # unmodified examples with fractional values for *every* relevant
    # measure at the front, then preserve the original order of other rows.
    # Timestamp keys, values and exact join cardinality do not change.
    inference_fields = ("Estimated_Remaining_Balance",
                        "Second_Pass_Month_End_Excess_Credits_Cumulative_Final",
                        "Row_Level_Payout", "predicted_value", "COST",
                        "Row_Level_Savings", "Unified_Production",
                        "Unified_Consumption", "Unified_Net_Usage",
                        "Actual_Remaining_Balance")
    indices = {f: FACT_FIELDS.index(f) for f in inference_fields}
    def fractional(row, field):
        value = row[indices[field]]
        return isinstance(value, (int, float)) and abs(value - round(value)) > 1e-9
    wanted = {f for f in inference_fields if any(fractional(row, f) for row in facts[1:])}
    remaining = set(wanted)
    first = []
    # First choose a row containing an actual fractional balance, and favor
    # rows that also demonstrate the most other decimal measures.
    balance = "Estimated_Remaining_Balance"
    if balance in remaining:
        index = max((i for i, row in enumerate(facts[1:], 1) if fractional(row, balance)),
                    key=lambda i: sum(fractional(facts[i], f) for f in remaining))
        first.append(index)
        remaining -= {f for f in remaining if fractional(facts[index], f)}
    while remaining:
        index = max(range(1, len(facts)), key=lambda i: sum(fractional(facts[i], f) for f in remaining))
        covered = {f for f in remaining if fractional(facts[index], f)}
        if not covered:
            raise ValueError("Could not construct genuine numeric inference examples")
        first.append(index)
        remaining -= covered
    first_set = set(first)
    facts = [facts[0]] + [facts[i] for i in first] + [
        row for i, row in enumerate(facts[1:], start=1) if i not in first_set
    ]
    print(f"Leading {len(first)} genuine observations cover fractions in {len(wanted)} measures; no rows added or removed.")
    return facts, calendar


def col_name(index):
    output = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        output = chr(65 + remainder) + output
    return output


def normalize(v):
    return "" if v is None else v


def same(expected, observed):
    if isinstance(expected, (int, float)) and isinstance(observed, (int, float)):
        return math.isclose(expected, observed, rel_tol=1e-12, abs_tol=1e-12)
    return normalize(expected) == normalize(observed)


def verify(values, spreadsheet_id, rows, tab_title):
    probes = {1, 2, len(rows)//2, len(rows)}
    for field in DECIMAL_FIELDS & set(rows[0]):
        index = rows[0].index(field)
        probes.add(next(i for i, row in enumerate(rows[1:], start=2)
                        if isinstance(row[index], (int, float)) and row[index] != math.trunc(row[index])))
    probes = sorted(probes)
    ranges = [f"'{tab_title}'!A{i}:{col_name(len(rows[0]))}{i}" for i in probes]
    result = values.batchGet(spreadsheetId=spreadsheet_id, ranges=ranges,
                             valueRenderOption="UNFORMATTED_VALUE",
                             dateTimeRenderOption="SERIAL_NUMBER").execute()
    if len(result.get("valueRanges", [])) != len(probes):
        raise RuntimeError("Read-back probe missing")
    for i, block in zip(probes, result["valueRanges"]):
        actual = (block.get("values") or [[]])[0]
        actual += [""] * (len(rows[0]) - len(actual))
        if len(actual) != len(rows[0]) or not all(map(lambda p: same(*p), zip(rows[i-1], actual))):
            raise RuntimeError(f"Read-back differed on row {i}")


def prepare_tabs(api, spreadsheet_id):
    meta = api.get(spreadsheetId=spreadsheet_id,
                   fields="properties(title),sheets(properties(sheetId,title,gridProperties))").execute()
    props = {tab["properties"]["title"]: tab["properties"] for tab in meta["sheets"]}
    if meta["properties"]["title"] != SHEET_TITLE or set(props) not in ({TAB_TITLE}, {TAB_TITLE, LOOKUP}):
        raise RuntimeError("Target is not the dedicated staging workbook")
    if LOOKUP not in props:
        result = api.batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": [
            {"addSheet": {"properties": {"title": LOOKUP, "gridProperties": {"rowCount": 200, "columnCount": 8}}}}
        ]}).execute()
        props[LOOKUP] = result["replies"][0]["addSheet"]["properties"]
    return props


def write_sheet(api, spreadsheet_id, rows, prop):
    tab_title = prop["title"]
    height, width = len(rows), len(rows[0])
    sheet_id = prop["sheetId"]
    grid = prop["gridProperties"]
    reqs = []
    if (grid["rowCount"], grid["columnCount"]) != (height, width):
        reqs.append({"updateSheetProperties": {"properties": {"sheetId": sheet_id, "gridProperties":
                     {"rowCount": height, "columnCount": width}}, "fields": "gridProperties(rowCount,columnCount)"}})
    for index, name in enumerate(rows[0]):
        kind = "DATE" if name in DATE_FIELDS | {"last_day_month"} else "DATE_TIME" if name in DATETIME_FIELDS else "NUMBER" if name in DECIMAL_FIELDS else None
        if kind:
            reqs.append({"repeatCell": {"range": {"sheetId": sheet_id, "startRowIndex": 1,
                         "endRowIndex": height, "startColumnIndex": index, "endColumnIndex": index+1},
                         "cell": {"userEnteredFormat": {"numberFormat": {"type": kind,
                                  "pattern": {"DATE": "yyyy-mm-dd", "DATE_TIME": "yyyy-mm-dd hh:mm:ss", "NUMBER": "0.000000000000"}[kind]}}},
                         "fields": "userEnteredFormat.numberFormat"}})
    if reqs:
        api.batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": reqs}).execute()
    values = api.values()
    for start in range(0, height, ROWS_PER_REQUEST):
        if start:
            time.sleep(1.1)  # Stay below the per-user write quota.
        subset = rows[start:start+ROWS_PER_REQUEST]
        result = values.update(spreadsheetId=spreadsheet_id,
                               range=f"'{tab_title}'!A{start+1}:{col_name(width)}{start+len(subset)}",
                               valueInputOption="RAW", body={"values": subset}).execute(num_retries=5)
        if result.get("updatedRows") != len(subset):
            raise RuntimeError(f"Google Sheets did not report the expected rows starting at {start+1}")
    verify(values, spreadsheet_id, rows, tab_title)
    print(f"Private staging feed verified: {height-1:,} rows x {width} columns; header and 3 data rows read back.")



def verify_numeric_export(book, facts):
    names = {f: col_name(facts[0].index(f)+1) for f in DECIMAL_FIELDS}
    want = {}
    for f, col in names.items():
        index = facts[0].index(f)
        examples = [(n, row[index]) for n, row in enumerate(facts[1:], 2)
                    if isinstance(row[index], (int, float)) and row[index] != math.trunc(row[index])]
        for n, number in (examples[0], examples[len(examples)//2], examples[-1]):
            want[f"{col}{n}"] = number
    for entry in (n for n in book.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        observed = {}
        with book.open(entry) as handle:
            for _, el in ET.iterparse(handle, events=("end",)):
                if el.tag == ns+"c":
                    address = el.get("r")
                    if address in want and el.get("t", "n") == "n":
                        try:
                            observed[address] = float(el.findtext(ns+"v"))
                        except (ValueError, TypeError):
                            pass
                    el.clear()
                elif el.tag == ns+"row":
                    el.clear()
        if len(observed) == len(want) and all(same(value, observed[key]) for key, value in want.items()):
            print("Google export preserved fractional numeric probes for both corrected measures.")
            return
    raise RuntimeError("Google XLSX export did not preserve both measures as numeric values.")


def explain_http_failure(exc):
    """Surface only allowlisted Google reasons in public Actions logs."""
    try:
        payload = json.loads(exc.content).get("error", {})
        reasons = {
            item.get("reason")
            for field in ("errors", "details")
            for item in payload.get(field, [])
            if isinstance(item, dict) and isinstance(item.get("reason"), str)
        }
    except (AttributeError, TypeError, ValueError):
        reasons = set()
    if reasons & {"SERVICE_DISABLED", "accessNotConfigured"}:
        return "Sheets API is disabled in the service account project"
    if reasons & {"ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientPermissions"}:
        return "the OAuth token lacks the required Sheets scope"
    if reasons & {"IAM_PERMISSION_DENIED", "insufficientFilePermissions"}:
        return "the service account does not have the required Sheet permission"
    return {403: "check Sheet editor access and Sheets API enablement",
            404: "check private Sheet ID and service account access",
            429: "Google Sheets quota exceeded; retry after the quota resets"}.get(
                exc.resp.status, "do not point Tableau at an unverified Sheet")


def main():
    import subprocess
    import sys

    path = Path("bi_solar_dashboard_final_csv.csv")
    baseline = subprocess.run(["git", "show", f"HEAD:{path.as_posix()}"], check=True,
                              capture_output=True).stdout.decode("utf-8-sig")
    known = next(csv.reader(baseline.splitlines(), strict=True))
    rows = read_csv(path, known)
    facts, calendar = compact(rows)
    print(f"Compact model: {len(facts)-1:,} hourly rows x {len(facts[0])} columns; {len(calendar)-1:,} billing periods.")
    if sys.argv[1:] == ['--validate-only']:
        print(f'Validated {len(rows)-1:,} data rows x {len(rows[0])} columns; no Sheet writes.')
        return
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    creds = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GDRIVE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets",
                "https://www.googleapis.com/auth/drive.readonly"],
    )
    api = build("sheets", "v4", credentials=creds).spreadsheets()
    target = os.environ.get('TABLEAU_STAGING_SPREADSHEET_ID')
    if not target:
        raise SystemExit('Missing dedicated private Sheet secret; no data written.')
    try:
        props = prepare_tabs(api, target)
        write_sheet(api, target, facts, props[TAB_TITLE])
        write_sheet(api, target, calendar, props[LOOKUP])
    except HttpError as exc:
        raise SystemExit(f'Sheets update failed (HTTP {exc.resp.status}); {explain_http_failure(exc)}.') from None

    try:
        drive = build("drive", "v3", credentials=creds)
        content = drive.files().export(
            fileId=target,
            mimeType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ).execute(num_retries=3)
        with zipfile.ZipFile(io.BytesIO(content)) as book:
            tabs = [name for name in book.namelist() if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")]
            if len(tabs) != 2:
                raise RuntimeError("Compact export did not contain both tabs")
            verify_numeric_export(book, facts)
        print(f"Google Drive XLSX export passed: {len(content):,} bytes, both tabs present.")
    except HttpError as exc:
        try:
            reasons = {e.get("reason") for e in json.loads(exc.content).get("error", {}).get("errors", [])}
        except (TypeError, ValueError, AttributeError):
            reasons = set()
        if "exportSizeLimitExceeded" in reasons:
            raise SystemExit("Google Drive rejected the compact workbook: export exceeds the converter limit.") from None
        raise SystemExit(f"Compact workbook written, but Drive export failed (HTTP {exc.resp.status}).") from None


if __name__ == "__main__":
    main()
