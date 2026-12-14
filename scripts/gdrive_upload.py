"""Update the existing CSV in the configured Drive folder without changing sharing."""
import json
import os
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


def main():
    filename = "bi_solar_dashboard_final_csv.csv"
    path = Path(__file__).resolve().parents[1] / filename
    folder_id = os.environ["GDRIVE_FOLDER_ID"]
    creds = service_account.Credentials.from_service_account_info(
        json.loads(os.environ["GDRIVE_SERVICE_ACCOUNT_JSON"]),
        scopes=["https://www.googleapis.com/auth/drive"],
    )
    drive = build("drive", "v3", credentials=creds)
    listing = drive.files().list(
        q=f"name='{filename}' and '{folder_id}' in parents and trashed=false",
        fields="nextPageToken,files(id)",
        pageSize=2,
    ).execute()
    files = listing.get("files", [])
    if len(files) != 1 or listing.get("nextPageToken"):
        raise RuntimeError("Expected one existing dashboard CSV in SolarData; no file changed")
    result = drive.files().update(
        fileId=files[0]["id"], media_body=MediaFileUpload(str(path), mimetype="text/csv"),
        fields="id,size",
    ).execute()
    if int(result.get("size", -1)) != path.stat().st_size:
        raise RuntimeError("Google Drive did not report the expected CSV size")
    print("Updated the existing SolarData CSV without changing its link or permissions.")


if __name__ == "__main__":
    main()
