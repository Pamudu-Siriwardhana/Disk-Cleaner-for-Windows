# Disk Cleaner for Windows

A safe disk cleanup helper for Windows 10 and 11, with a navy, gray, white and black theme.

- **Storage**: used and free space for every drive, shown on an animated gauge.
- **Temperature**: live drive temperature with the drive's own warning and critical limits, plus a 2-minute history chart.
- **Disk health**: a health score from the drive's SMART data (life remaining, spare blocks, power-on time, data written, media errors). Drives without SMART data fall back to Windows' own health status.
- **Files you can delete**: temp files, caches, crash dumps, the Recycle Bin, Windows Update leftovers, developer caches, your Downloads folder and your largest files. Each item has an **Open in Explorer** button and a **Delete** button.

## Safety

- **Nothing is deleted without your confirmation.** Every Delete click shows what will be removed, how much, and whether it can be undone.
- **Delete** clears the *contents* of cache and temp folders; the folders themselves stay. Files in use are skipped, and temp files changed in the last 24 hours are kept.
- **Large files go to the Recycle Bin** (the **Recycle** button), so you can restore them. Windows warns you if a file is too big for the Recycle Bin.
- **Empty** empties the Recycle Bin for that drive only.
- **Delete all** (on the *Safe to delete* tab) cleans every safe item in one go, after one confirmation that lists what will happen. Emptying the Recycle Bin is a separate checkbox there, and **Stop** halts it after the current item. Personal files are never included.
- Your **Downloads folder** and **Windows.old** have no Delete button. Open Downloads in Explorer and choose files yourself; remove Windows.old with Windows Disk Cleanup.
- The delete code only accepts locations the scanner itself found, and always refuses drive roots, Windows, Program Files, ProgramData and your user folders.
- It runs as a normal user, without administrator rights. "Restart as administrator" is optional.
- Disks are opened in query-only mode (access mask 0), so the app cannot read or write disk data.
- Scanning and deleting never follow symbolic links or junctions, and the large-file search skips Windows, Program Files, ProgramData and AppData.
- Cloud and virtual drives (Google Drive, OneDrive mounts and similar) are detected. The app doesn't walk them, so it won't trigger downloads.
- Every item is labelled **Safe to delete**, **Review first** or **Your files**.

## Download and run

Run `DiskCleaner.exe`. There's nothing to install: it's one self-contained file, and Python isn't needed.

> Windows SmartScreen may warn the first time because the exe isn't code-signed. Choose **More info → Run anyway**.

## Build from source

Requirements: Windows 10/11 and Python 3.10 or newer.

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

The script creates a `.venv`, installs `requirements.txt`, generates the icon, and writes `dist\DiskCleaner.exe`.

To run from source without building:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

## Project layout

```
main.py                     entry point
disk_cleaner/
  winapi.py                 read-only Windows API calls (IOCTLs, volumes, Recycle Bin, Explorer)
  disk_info.py              drives, temperature, SMART health score
  scanner.py                finds cleanable locations (read-only)
  cleaner.py                guarded delete: folder contents, Recycle Bin, empty Recycle Bin
  ui/theme.py               colours and style sheet
  ui/widgets.py             animated gauges, cards, buttons, rows, toast, app icon
  ui/main_window.py         main window
tools/make_icon.py          renders assets/app.ico
tools/version_info.txt      exe version metadata
build.ps1                   one-command build
```
