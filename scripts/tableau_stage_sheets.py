"""Copy the dashboard CSV to one dedicated, private Google Sheets test tab.

Run as a standalone staging job. It never touches the production Drive CSV.
A Sheets refresh should not be started while this multi-request writer runs.
"""
import csv
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

SHEET_TITLE = "Solar Tableau Full Feed - Private Staging"
TAB_TITLE = "dashboard_data"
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


def verify(values, spreadsheet_id, rows):
    probes = sorted({1, 2, len(rows)//2, len(rows)})
    ranges = [f"'{TAB_TITLE}'!A{i}:{col_name(len(rows[0]))}{i}" for i in probes]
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


def write_sheet(api, spreadsheet_id, rows):
    meta = api.get(spreadsheetId=spreadsheet_id,
                   fields="properties(title,timeZone),sheets(properties(sheetId,title,gridProperties))").execute()
    if meta["properties"]["title"] != SHEET_TITLE or len(meta["sheets"]) != 1:
        raise RuntimeError("Target is not the dedicated single-tab staging workbook")
    prop = meta["sheets"][0]["properties"]
    if prop["title"] != TAB_TITLE:
        raise RuntimeError("Target must use the dedicated dashboard_data tab")
    height, width = len(rows), len(rows[0])
    sheet_id = prop["sheetId"]
    grid = prop["gridProperties"]
    reqs = []
    if (grid["rowCount"], grid["columnCount"]) != (height, width):
        reqs.append({"updateSheetProperties": {"properties": {"sheetId": sheet_id, "gridProperties":
                     {"rowCount": height, "columnCount": width}}, "fields": "gridProperties(rowCount,columnCount)"}})
    for index, name in enumerate(rows[0]):
        kind = "DATE" if name in DATE_FIELDS | {"last_day_month"} else "DATE_TIME" if name in DATETIME_FIELDS else None
        if kind:
            reqs.append({"repeatCell": {"range": {"sheetId": sheet_id, "startRowIndex": 1,
                         "endRowIndex": height, "startColumnIndex": index, "endColumnIndex": index+1},
                         "cell": {"userEnteredFormat": {"numberFormat": {"type": kind,
                                  "pattern": "yyyy-mm-dd" if kind == "DATE" else "yyyy-mm-dd hh:mm:ss"}}},
                         "fields": "userEnteredFormat.numberFormat"}})
    if reqs:
        api.batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": reqs}).execute()
    values = api.values()
    for start in range(0, height, ROWS_PER_REQUEST):
        if start:
            time.sleep(1.1)  # Stay below the per-user write quota.
        subset = rows[start:start+ROWS_PER_REQUEST]
        result = values.update(spreadsheetId=spreadsheet_id,
                               range=f"'{TAB_TITLE}'!A{start+1}:{col_name(width)}{start+len(subset)}",
                               valueInputOption="RAW", body={"values": subset}).execute(num_retries=5)
        if result.get("updatedRows") != len(subset):
            raise RuntimeError(f"Google Sheets did not report the expected rows starting at {start+1}")
    verify(values, spreadsheet_id, rows)
    print(f"Private staging feed verified: {height-1:,} rows x {width} columns; header and 3 data rows read back.")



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
    if sys.argv[1:] == ['--validate-only']:
        print(f'Validated {len(rows)-1:,} data rows x {len(rows[0])} columns; no Sheet writes.')
        return
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    creds = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GDRIVE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    api = build("sheets", "v4", credentials=creds).spreadsheets()
    target = os.environ.get('TABLEAU_STAGING_SPREADSHEET_ID')
    if not target:
        raise SystemExit('Missing dedicated private Sheet secret; no data written.')
    try:
        write_sheet(api, target, rows)
    except HttpError as exc:
        raise SystemExit(f'Sheets update failed (HTTP {exc.resp.status}); {explain_http_failure(exc)}.') from None


if __name__ == "__main__":
    main()
