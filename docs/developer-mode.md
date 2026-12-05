# Developer mode

We added developer mode so the TrueDiv owner can validate the reader during real play. It lets the owner compare the loot they picked up with the items and values TrueDiv showed without stopping to file a report.

Developer mode is off by default. Only the `TRUEDIV_DEV_RECORDS` environment variable enables it. While it is on, the overlay and dashboard show “Developer mode: recording readings”. The engine logs only the folder name at startup.

Each map return with a grid reading produces a folder containing `grid.png` and `reading.json`. The image contains only the inventory grid used for that reading. The JSON holds the app version, language, game resolution, map and seed, UTC time, items and cells, skipped cells, baseline, loot, cost, profit, confidence flags and warnings. Records never include a full screenshot, file paths, a Windows user name, account or character names, `Client.txt` lines, or chat. A return without a grid reading has no image to record.

Developer mode keeps its records on the machine. When you confirm a report, opening the public GitHub form sends the displayed fields to GitHub before you submit the issue. You attach the image manually.

Recent returns have local previews even with developer mode off. The preview folder keeps up to 300 records or 500 MB, whichever limit is reached first. Confirmed reports have their own folder and are kept until you delete them.

| Install | Previews | Saved reports |
| --- | --- | --- |
| Windows installer | `%APPDATA%\TrueDiv\data\reading-records\` | `%APPDATA%\TrueDiv\reports\` |
| From source | `data/reading-records/` | `data/reports/` |

To delete previews or saved reports, close TrueDiv, open the corresponding folder and delete the `rr-…` folders you want to remove. Deleting a preview removes its report button from history when you reopen TrueDiv.

Deleting a session also deletes its reading previews. If a file is locked, the dashboard shows how many previews remain and TrueDiv retries automatically. Saved reports and copies in the developer folder can be deleted from their own folders. When a return is recovered, the preview combines the original grid with only the cells confirmed by the follow-up reading.

Close TrueDiv and set the variable in PowerShell before launching the app. Choose a separate folder on a local drive, outside the preview and report folders.

```powershell
$env:TRUEDIV_DEV_RECORDS = 'C:\TrueDiv-Readings'
```

Run your installed `TrueDiv.exe` from that PowerShell session. When running from source, go to `overlay/` and run `npm start`. To turn the mode off, close the app, run `Remove-Item Env:TRUEDIV_DEV_RECORDS` and reopen TrueDiv.

The mode keeps the latest 300 records or 500 MB, whichever comes first. To delete them, close TrueDiv and delete the `rr-…` record folders in your chosen folder. If records from an earlier version fill the folder, move them to a separate archive to resume recording. You can delete the whole folder if you dedicated it to developer mode.
