"""Preview a ComEd Daily Usage CSV or ZIP against the dashboard's XLSX input.

Read-only unless --append-csv is supplied, which writes a *new local file*.
It never changes the input workbook or sends the raw export anywhere.
"""
import argparse
from contextlib import contextmanager
import csv
from datetime import date, datetime, time
from decimal import Decimal
import io
from pathlib import Path
import re
from zipfile import ZipFile

from openpyxl import load_workbook

FIELDS = ("TYPE", "DATE", "START_TIME", "END_TIME", "USAGE_(kWh)",
          "COST", "ESTIMATED_USAGE", "NOTES")
REQUIRED = FIELDS[:6]
LIMIT = 30_000_000


def header(raw):
    name = re.sub(r"\s+", "_", str(raw).strip()).upper()
    return {"USAGE_(KWH)": "USAGE_(kWh)", "USAGE": "USAGE_(kWh)",
            "COST_(USD)": "COST"}.get(name, name)


def day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)) if "-" in str(value) else datetime.strptime(str(value), "%m/%d/%Y").date()


def clock(value):
    if isinstance(value, time):
        return value
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return datetime.strptime(str(value).upper(), "%I:%M %p").time()


def number(value):
    result = Decimal(str(value).strip().replace("$", "").replace(",", ""))
    if not result.is_finite():
        raise ValueError("Usage and cost must be finite")
    return result


def parsed(raw):
    kind = str(raw["TYPE"]).strip()
    if kind.casefold() != "electric usage":
        raise ValueError("Expected a single electricity usage series")
    d, start, end = day(raw["DATE"]), clock(raw["START_TIME"]), clock(raw["END_TIME"])
    if (start.minute, end.minute) not in ((0, 29), (30, 59)) or start.hour != end.hour or start.second:
        raise ValueError("Found an interval outside the existing half-hour format")
    estimate = raw.get("ESTIMATED_USAGE")
    estimated = None if estimate in ("", None) else number(estimate)
    return ("Electric usage", d, start, end, number(raw["USAGE_(kWh)"]),
            number(raw["COST"]), estimated, None)


@contextmanager
def csv_text(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            files = [f for f in archive.infolist() if not f.is_dir() and f.filename.lower().endswith(".csv")]
            if len(files) != 1 or files[0].file_size > LIMIT:
                raise ValueError("Expected one CSV in the ZIP, under 30 MB")
            with archive.open(files[0]) as data, io.TextIOWrapper(data, encoding="utf-8-sig", newline="") as txt:
                yield txt
    elif path.suffix.lower() == ".csv" and path.stat().st_size <= LIMIT:
        with path.open(encoding="utf-8-sig", newline="") as txt:
            yield txt
    else:
        raise ValueError("Expected a ComEd CSV or CSV ZIP")


def imported(path):
    with csv_text(path) as txt:
        names = None
        for row in csv.reader(txt):
            if not any(str(v).strip() for v in row):
                continue
            if names is None:
                names_seen = tuple(map(header, row))
                if set(REQUIRED) <= set(names_seen):
                    if len(set(names_seen)) != len(names_seen):
                        raise ValueError("Duplicate column names in ComEd export")
                    names = names_seen
                continue  # Ignore personal identifiers in the export preamble.
            # ComEd may omit trailing delimiters for empty optional fields.
            if len(row) > len(names) or set(names[len(row):]) & set(REQUIRED):
                raise ValueError("A ComEd row is missing required fields")
            yield parsed(dict(zip(names, row)))
        if names is None:
            raise ValueError("Didn't find a ComEd usage-and-cost header")


def existing(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook["Electric_Data"].iter_rows(max_col=len(FIELDS), values_only=True)
        names = next(rows)
        if names != FIELDS:
            raise ValueError("Unexpected columns in the dashboard workbook")
        for row in rows:
            if any(value is not None for value in row):
                yield parsed(dict(zip(names, row)))
    finally:
        workbook.close()


def preview(workbook, exports):
    history = {}
    for row in existing(workbook):
        history.setdefault(row[1:3], set()).add(row[:6])
    incoming = {}
    duplicate = 0
    seen = 0
    for path in exports:
        for row in imported(path):
            seen += 1
            key = row[1:3]
            if key in history:
                if history[key] != {row[:6]}:
                    raise ValueError(f"Overlap has conflicting values at {key[0]} {key[1]}; nothing written")
                duplicate += 1
            elif key in incoming:
                if incoming[key] != row:
                    raise ValueError(f"Incoming exports disagree at {key[0]} {key[1]}; nothing written")
                duplicate += 1
            else:
                incoming[key] = row
    if not seen:
        raise ValueError("No usage rows found")
    return [incoming[k] for k in sorted(incoming)], duplicate


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("workbook", type=Path)
    cli.add_argument("export", nargs="+", type=Path)
    cli.add_argument("--append-csv", type=Path, help="Only create a new local CSV of clean, non-duplicate rows")
    args = cli.parse_args()
    rows, duplicates = preview(args.workbook, args.export)
    print(f"{len(rows):,} new intervals; {duplicates:,} already present or repeated.")
    if rows:
        print(f"New readings: {rows[0][1]} through {rows[-1][1]}.")
        if args.append_csv:
            with args.append_csv.open("x", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(FIELDS)
                writer.writerows(rows)
    print("The original workbook was not changed.")


if __name__ == "__main__":
    main()
