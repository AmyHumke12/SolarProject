# Monthly ComEd import

1. On ComEd, download **Daily Usage Data** as a CSV ZIP. Include one day already in the workbook if handy; matching intervals are skipped.
2. Rename the ZIP to `ComEd - Pending.zip` and put it in the **private SolarData folder** in Drive. Replace the old pending ZIP there, so only one file has that name. Do not upload ComEd exports to GitHub.
3. In GitHub, go to **Actions → ComEd Import → Run workflow** on `main`. Leave the Dec. 13 setup box unchecked. To preview, leave the save box unchecked. For a regular import, check **Save to the live workbook**.
4. A green run reports how many intervals were added or skipped. A second pass checks that importing the same file again would add zero rows. If any interval differs from the saved value, the job stops without overwriting it.
5. The next dashboard-data refresh reads the updated workbook. This import doesn't publish Tableau or change its refresh schedule.

The importer keeps the existing workbook link and format. It reads the export from the private Drive folder, discards ComEd's account-details preamble, and appends only new interval readings. The Drive automation account needs Editor access to the one target workbook; its existing private folder and credentials are reused. No raw export is written to GitHub or attached to its run logs.
