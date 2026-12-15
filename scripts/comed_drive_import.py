"""Append verified ComEd intervals, with an optional exact-target Drive write.

The default Drive run is a dry run. The pilot can only replace an explicitly
configured test copy. A live run requires its own destination config and flag.
"""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from xml.sax.saxutils import escape
from zipfile import ZipFile

from comed_import_preview import existing, preview

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET = "xl/worksheets/sheet1.xml"
TEST_NAME = "Electricity_Data - ComEd Import Test.xlsx"
LIVE_NAME = "Electricity_Data.xlsx"


def quick_verify(before, after, new_rows):
    # Validate the parsed workbook as the dashboard will see it.
    old = list(existing(before))
    result = list(existing(after))
    if result[:len(old)] != old or result[len(old):] != new_rows:
        raise ValueError("The saved workbook did not preserve existing rows and append the expected values")


def append_xlsx(original, output, new_rows):
    """Change only the known worksheet XML, keeping the rest of the workbook intact."""
    if not new_rows or output.exists():
        raise ValueError("Expected new rows and a fresh output path")
    with ZipFile(original) as old:
        if set(n for n in old.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)) != {SHEET}:
            raise ValueError("Unexpected workbook structure")
        xml = old.read(SHEET).decode("utf-8")
        workbook_xml = old.read("xl/workbook.xml")
        if b'date1904="1"' in workbook_xml or b'date1904="true"' in workbook_xml:
            raise ValueError("Unexpected Excel date system")
        if xml.count("</sheetData>") != 1:
            raise ValueError("Unexpected worksheet structure")
        last = re.search(r'<row\b[^>]*\br="(\d+)"[^>]*>(?:(?!</row>).)*</row>\s*</sheetData>', xml, flags=re.S)
        if not last or re.search(r"<dimension\b", xml):
            raise ValueError("Could not locate the end of the supported worksheet")
        first = int(last[1]) + 1
        styles = dict(re.findall(r'<c\s+r="([A-H])'+str(first-1)+r'"\s+s="(\d+)"', last[0]))
        if not set("ABCDEF") <= styles.keys() or first + len(new_rows) > 1_048_577:
            raise ValueError("Unexpected worksheet styles or too many rows")
        additions = []
        for i, (kind, day, start, end, usage, cost, estimated, _) in enumerate(new_rows, first):
            serial = (day - date(1899, 12, 30)).days
            minutes = lambda t: (t.hour * 3600 + t.minute * 60 + t.second) / 86400
            values = (kind, serial, minutes(start), minutes(end), usage, cost, estimated)
            cells = []
            for col, value in zip("ABCDEFG", values):
                if value is None:
                    continue
                style = styles.get(col, styles["E"])
                attrs = f'r="{col}{i}" s="{style}"'
                if isinstance(value, str):
                    cells.append(f'<c {attrs} t="inlineStr"><is><t>{escape(value)}</t></is></c>')
                else:
                    cells.append(f'<c {attrs}><v>{value}</v></c>')
            additions.append(f'<row r="{i}">{"".join(cells)}</row>')
        data = xml.replace("</sheetData>", "".join(additions) + "</sheetData>", 1).encode("utf-8")
        with ZipFile(output, "x") as new:
            for member in old.infolist():
                new.writestr(member, data if member.filename == SHEET else old.read(member))
    quick_verify(original, output, new_rows)


def digest(path):
    return hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()


def drive_run(apply=False, live=False, expect_new=None, first_import=False):
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

    credentials = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GDRIVE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/drive"],
    )
    drive = build("drive", "v3", credentials=credentials)
    def staged_id(name):
        folder = os.environ["GDRIVE_FOLDER_ID"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", folder):
            raise ValueError("Unexpected Drive folder setting")
        result = drive.files().list(
            q=f"name='{name}' and '{folder}' in parents and trashed=false",
            fields="nextPageToken,files(id)", pageSize=2,
        ).execute()
        if len(result.get("files", [])) != 1 or result.get("nextPageToken"):
            raise ValueError(f"Expected exactly one {name} in the configured private Drive folder")
        return result["files"][0]["id"]
    if live:
        dest = os.environ["COMED_LIVE_WORKBOOK_ID"]
        source = staged_id("ComEd - Import Test.csv" if first_import else "ComEd - Pending.zip")
    else:
        dest = staged_id(TEST_NAME)
        source = staged_id("ComEd - Import Test.csv")
    if not dest or not source or dest == source:
        raise ValueError("The export and workbook must be explicitly configured as separate files")
    fields = "id,name,mimeType,md5Checksum,trashed,capabilities(canEdit),size"
    def meta(file):
        return drive.files().get(fileId=file, fields=fields).execute()
    before = meta(dest)
    expected = LIVE_NAME if live else TEST_NAME
    if before.get("trashed") or before.get("name") != expected or before.get("mimeType") != MIME:
        raise ValueError("Drive target does not match the specifically named Excel workbook")
    if apply and not before.get("capabilities", {}).get("canEdit"):
        raise ValueError("Drive has not granted edit access to this workbook")
    export = meta(source)
    if export.get("trashed") or not 0 < int(export.get("size", 0)) < 30_000_000:
        raise ValueError("The configured export is missing or has an unexpected size")
    suffix = Path(export["name"]).suffix.lower()
    if suffix not in {".zip", ".csv"}:
        raise ValueError("Configured export must be a CSV or ZIP")
    # The one test deliberately neither reads from nor publishes to the public repo.
    with tempfile.TemporaryDirectory(prefix="comed-") as folder:
        root = Path(folder)
        def download(ident, path):
            with path.open("xb") as stream:
                transfer = MediaIoBaseDownload(stream, drive.files().get_media(fileId=ident))
                done = False
                while not done:
                    _, done = transfer.next_chunk()
        original, result, export_path = root/"input.xlsx", root/"result.xlsx", root/("usage"+suffix)
        download(dest, original)
        download(source, export_path)
        if digest(original) != before.get("md5Checksum") or digest(export_path) != export.get("md5Checksum"):
            raise ValueError("A downloaded file changed while it was being read")
        additions, overlap = preview(original, [export_path])
        print(f"{len(additions):,} new intervals and {overlap:,} duplicates skipped.")
        if expect_new is not None and len(additions) != expect_new:
            raise ValueError("The count of new intervals did not match the pilot expectation")
        if not additions:
            print("No Drive write needed.")
            return
        append_xlsx(original, result, additions)
        if not apply:
            print("Preview only; Drive unchanged.")
            return
        if meta(dest).get("md5Checksum") != before["md5Checksum"]:
            raise ValueError("Workbook changed since preview; not writing")
        saved = drive.files().update(
            fileId=dest, fields="id,md5Checksum",
            media_body=MediaFileUpload(str(result), mimetype=MIME, resumable=True),
        ).execute()
        if saved.get("id") != dest or saved.get("md5Checksum") != digest(result):
            raise ValueError("Drive write outcome needs manual verification; do not retry blindly")
        print("Drive verified the updated contents and original file ID.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--apply", action="store_true", help="Apply to the staged workbook, after preview")
    cli.add_argument("--live", action="store_true", help="Use the explicitly configured live workbook instead")
    cli.add_argument("--expect-new", type=int, help="Reject an unexpected row count in tests")
    cli.add_argument("--first-import", action="store_true", help="Use the validated December 2026 export")
    args = cli.parse_args()
    if args.first_import and not args.live:
        cli.error("--first-import requires --live")
    try:
        drive_run(apply=args.apply, live=args.live, expect_new=args.expect_new, first_import=args.first_import)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        # Do not surface raw provider responses, Drive IDs, paths, or data in public logs.
        raise SystemExit(f"ComEd import stopped: {type(error).__name__}") from None


if __name__ == "__main__":
    main()
