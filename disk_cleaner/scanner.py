"""Finds files that are usually safe to remove to free up space.

SAFETY: this module is strictly read-only. It only lists directories and reads
file sizes, and never follows symbolic links or junctions. Deleting happens only
in cleaner.py, only for items this scanner produced, and only after the user
confirms it in the UI.
"""
from __future__ import annotations

import ctypes
import fnmatch
import glob
import heapq
import os
import stat
import threading
import uuid
from dataclasses import dataclass
from typing import Callable

from . import winapi

SAFE = "safe"          # caches / temp data that programs recreate automatically
REVIEW = "review"      # usually removable, but check first
PERSONAL = "personal"  # the user's own files: check carefully

SAFETY_TEXT = {
    SAFE: "Safe to delete",
    REVIEW: "Review first",
    PERSONAL: "Your files - check carefully",
}

LARGE_FILE_MIN = 250 * 1024 * 1024   # 250 MB
LARGE_FILE_LIMIT = 30
MIN_ITEM_SIZE = 1024 * 1024          # hide locations holding less than 1 MB

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_SYSTEM = 0x4

# Folders never walked for the "large files" search: removing things there can
# break Windows or installed programs.
PROTECTED_DIR_NAMES = {
    "windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
    "system volume information", "recovery", "$winreagent", "$windows.~bt", "$windows.~ws",
    "$sysreset", "$getcurrent", "boot", "efi", "msocache", "perflogs", "appdata",
    "windows.old", "config.msi", "intel", "amd", "nvidia", "onedrivetemp",
    "node_modules", ".git", "site-packages", ".venv", "venv",
}
PROTECTED_FILE_NAMES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log", "dumpstack.log.tmp"}
PROTECTED_EXTENSIONS = {".sys", ".dll", ".exe", ".msi", ".vhd", ".vhdx", ".avhdx", ".vmdk", ".vdi",
                        ".pst", ".ost", ".edb", ".mdf", ".ldf"}


@dataclass
class Target:
    category: str
    title: str
    description: str
    path: str
    safety: str
    pattern: str | None = None      # only count files matching this (in the top folder)
    is_file: bool = False
    recycle: bool = False
    deletable: bool = True          # False: the app offers "Open in Explorer" only
    min_age_hours: float = 0        # only delete files older than this (temp folders)


@dataclass
class ScanItem:
    category: str
    title: str
    description: str
    path: str                   # what "Open in Explorer" opens
    size: int
    count: int
    safety: str
    select: bool = False        # open parent folder with the file selected
    partial: bool = False       # some sub-folders could not be read
    action: str = "none"        # empty_recycle | purge | recycle_file | none
    pattern: str | None = None  # purge: only files matching this, top folder only
    min_age_hours: float = 0    # purge: keep files newer than this


# --------------------------------------------------------------------------- known folders

class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


def _known_folder(guid_text: str) -> str | None:
    try:
        u = uuid.UUID(guid_text)
        g = GUID(u.fields[0], u.fields[1], u.fields[2],
                 (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        ptr = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(ptr)) != 0:
            return None
        path = ptr.value
        ctypes.windll.ole32.CoTaskMemFree(ptr)
        return path
    except Exception:
        return None


def downloads_folder() -> str:
    return (_known_folder("374DE290-123F-4565-9164-39C4925E467B")
            or os.path.join(os.path.expanduser("~"), "Downloads"))


# --------------------------------------------------------------------------- targets

def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _browser_cache_targets(local: str, roaming: str) -> list[Target]:
    targets: list[Target] = []
    chromium = {
        "Google Chrome": os.path.join(local, "Google", "Chrome", "User Data"),
        "Microsoft Edge": os.path.join(local, "Microsoft", "Edge", "User Data"),
        "Brave": os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data"),
        "Vivaldi": os.path.join(local, "Vivaldi", "User Data"),
        "Opera": os.path.join(local, "Opera Software", "Opera Stable"),
        "Opera GX": os.path.join(local, "Opera Software", "Opera GX Stable"),
    }
    desc = ("Saved copies of web pages and images. The browser rebuilds them automatically. "
            "Close the browser before deleting.")
    for name, root in chromium.items():
        if not os.path.isdir(root):
            continue
        profiles = [root] + [p for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p)]
        for prof in profiles:
            for sub in ("Cache", "Code Cache", "GPUCache", os.path.join("Service Worker", "CacheStorage")):
                p = os.path.join(prof, sub)
                if os.path.isdir(p):
                    pname = os.path.basename(prof) if prof != root else ""
                    label = f"{name} - {sub}" + (f" ({pname})" if pname else "")
                    targets.append(Target("Browser cache", label, desc, p, SAFE))
    for prof in glob.glob(os.path.join(local, "Mozilla", "Firefox", "Profiles", "*")):
        p = os.path.join(prof, "cache2")
        if os.path.isdir(p):
            targets.append(Target("Browser cache", f"Firefox - cache ({os.path.basename(prof)})", desc, p, SAFE))
    return targets


def build_targets(drive_letter: str) -> list[Target]:
    local = _env("LOCALAPPDATA")
    roaming = _env("APPDATA")
    home = os.path.expanduser("~")
    windir = _env("WINDIR", r"C:\Windows")
    progdata = _env("PROGRAMDATA", r"C:\ProgramData")
    temp = _env("TEMP", os.path.join(local, "Temp"))

    t: list[Target] = [
        Target("Temporary files", "Your temporary files", (
            "Leftover files that apps create while running. Files still in use will be "
            "skipped when you delete them."), temp, SAFE, min_age_hours=24),
        Target("Temporary files", "Windows temporary files", (
            "Temporary files created by Windows and installers."), os.path.join(windir, "Temp"), SAFE,
            min_age_hours=24),
        Target("System cache", "Thumbnail cache", (
            "Picture previews used by File Explorer. Windows recreates them when needed. "
            "Delete only the thumbcache_*.db / iconcache_*.db files."),
            os.path.join(local, "Microsoft", "Windows", "Explorer"), SAFE, pattern="*cache_*.db"),
        Target("System cache", "DirectX shader cache", (
            "Compiled graphics shaders. Games and apps rebuild them automatically."),
            os.path.join(local, "D3DSCache"), SAFE),
        Target("System cache", "NVIDIA shader cache", "Compiled graphics shaders (NVIDIA).",
               os.path.join(local, "NVIDIA", "DXCache"), SAFE),
        Target("System cache", "NVIDIA OpenGL cache", "Compiled graphics shaders (NVIDIA).",
               os.path.join(local, "NVIDIA", "GLCache"), SAFE),
        Target("System cache", "AMD shader cache", "Compiled graphics shaders (AMD).",
               os.path.join(local, "AMD", "DxCache"), SAFE),
        Target("Crash data", "App crash dumps", (
            "Memory snapshots saved when an app crashed. Only useful for debugging."),
            os.path.join(local, "CrashDumps"), SAFE),
        Target("Crash data", "Windows mini dumps", (
            "Small memory dumps saved after a blue-screen crash."),
            os.path.join(windir, "Minidump"), SAFE),
        Target("Crash data", "Windows memory dump", (
            "Full memory dump from the last system crash. Can be several GB."),
            os.path.join(windir, "MEMORY.DMP"), SAFE, is_file=True),
        Target("Crash data", "Error reports (all users)", (
            "Windows Error Reporting files that were already sent or queued."),
            os.path.join(progdata, "Microsoft", "Windows", "WER"), SAFE),
        Target("Crash data", "Error reports (your account)", (
            "Windows Error Reporting files for your account."),
            os.path.join(local, "Microsoft", "Windows", "WER"), SAFE),
        Target("Windows Update", "Windows Update downloads", (
            "Installer files Windows Update already used. Delete only when no update is "
            "installing or waiting for a restart. Windows re-downloads anything it still needs."),
            os.path.join(windir, "SoftwareDistribution", "Download"), REVIEW),
        Target("Windows Update", "Previous Windows installation (Windows.old)", (
            "Your old Windows version, kept for 10 days after a big upgrade so you can go back. "
            "Remove it with the 'Windows Disk Cleanup' button (Clean up system files) - "
            "Explorer cannot delete it directly."),
            os.path.join(drive_letter + "\\", "Windows.old"), REVIEW, deletable=False),
        Target("Developer caches", "pip cache", "Downloaded Python packages. Re-downloaded when needed.",
               os.path.join(local, "pip", "cache"), SAFE),
        Target("Developer caches", "npm cache", "Downloaded Node.js packages. Re-downloaded when needed.",
               os.path.join(local, "npm-cache"), SAFE),
        Target("Developer caches", "Yarn cache", "Downloaded Node.js packages. Re-downloaded when needed.",
               os.path.join(local, "Yarn", "Cache"), SAFE),
        Target("Developer caches", "NuGet packages", ".NET packages. Re-downloaded on the next build.",
               os.path.join(home, ".nuget", "packages"), REVIEW),
        Target("Developer caches", "Gradle caches", "Java/Android build caches. Rebuilt on the next build.",
               os.path.join(home, ".gradle", "caches"), REVIEW),
        Target("Developer caches", "Maven repository", "Downloaded Java libraries. Re-downloaded when needed.",
               os.path.join(home, ".m2", "repository"), REVIEW),
        Target("Your files", "Downloads folder", (
            "Files you downloaded. Often contains old installers and archives you no longer need, "
            "but check each file before deleting."), downloads_folder(), PERSONAL, deletable=False),
    ]
    t += _browser_cache_targets(local, roaming)

    drive = drive_letter.upper().rstrip("\\")
    on_drive = [x for x in t if os.path.splitdrive(x.path)[0].upper() == drive]
    on_drive.insert(0, Target("Recycle Bin", "Recycle Bin", (
        "Files you already deleted. Empty the Recycle Bin to free this space for good."),
        "shell:RecycleBinFolder", SAFE, recycle=True))
    return on_drive


# --------------------------------------------------------------------------- walking

# The packaged .exe unpacks itself into %TEMP%\_MEIxxxx while running; never
# suggest deleting the app's own files.
_SELF_DIRS = {os.path.normcase(os.path.normpath(p)) for p in
              (getattr(__import__("sys"), "_MEIPASS", None),) if p}


def _is_reparse(entry: os.DirEntry) -> bool:
    try:
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or entry.is_symlink()
    except OSError:
        return True


def folder_size(path: str, cancel: threading.Event, pattern: str | None = None,
                recursive: bool = True) -> tuple[int, int, bool]:
    """Total size and file count under *path*. Returns (bytes, files, partial)."""
    total = files = 0
    partial = False
    stack = [path]
    while stack:
        if cancel.is_set():
            break
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if _is_reparse(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and os.path.normcase(entry.path) not in _SELF_DIRS:
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            if pattern and not fnmatch.fnmatch(entry.name.lower(), pattern):
                                continue
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        partial = True
        except OSError:
            partial = True
    return total, files, partial


def find_large_files(root: str, cancel: threading.Event,
                     progress: Callable[[str], None] | None = None) -> list[tuple[int, str]]:
    """Largest personal files on the drive, skipping Windows and program folders."""
    heap: list[tuple[int, str]] = []
    stack = [root]
    seen = 0
    while stack:
        if cancel.is_set():
            break
        cur = stack.pop()
        seen += 1
        if progress and seen % 200 == 0:
            progress(cur)
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        name = entry.name.lower()
                        if _is_reparse(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if name not in PROTECTED_DIR_NAMES and not name.startswith("$"):
                                stack.append(entry.path)
                            continue
                        if name in PROTECTED_FILE_NAMES or os.path.splitext(name)[1] in PROTECTED_EXTENSIONS:
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_size < LARGE_FILE_MIN:
                            continue
                        if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_SYSTEM:
                            continue
                        item = (st.st_size, entry.path)
                        if len(heap) < LARGE_FILE_LIMIT:
                            heapq.heappush(heap, item)
                        else:
                            heapq.heappushpop(heap, item)
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(heap, reverse=True)


# --------------------------------------------------------------------------- scan

def scan_drive(drive_letter: str, cancel: threading.Event,
               on_progress: Callable[[str, float], None],
               on_item: Callable[[ScanItem], None],
               search_large_files: bool = True) -> list[ScanItem]:
    """Scan one drive. Cloud/virtual drives should pass search_large_files=False so
    the scan does not walk (and possibly download) the whole online library."""
    items: list[ScanItem] = []
    targets = build_targets(drive_letter)
    steps = len(targets) + 1
    seen_paths: set[str] = set()

    for i, tgt in enumerate(targets):
        if cancel.is_set():
            return items
        on_progress(f"Checking {tgt.title}...", i / steps)
        if tgt.recycle:
            size, count = winapi.recycle_bin_info(drive_letter)
            partial = False
        elif tgt.is_file:
            if not os.path.isfile(tgt.path):
                continue
            try:
                size, count, partial = os.stat(tgt.path).st_size, 1, False
            except OSError:
                continue
        else:
            norm = os.path.normcase(os.path.normpath(tgt.path))
            if norm in seen_paths or not os.path.isdir(tgt.path):
                continue
            seen_paths.add(norm)
            size, count, partial = folder_size(tgt.path, cancel, tgt.pattern,
                                               recursive=tgt.pattern is None)
        if size <= 0 or (size < MIN_ITEM_SIZE and not tgt.recycle):
            continue
        if not tgt.deletable:
            action = "none"
        elif tgt.recycle:
            action = "empty_recycle"
        elif tgt.is_file:
            action = "recycle_file"
        else:
            action = "purge"
        item = ScanItem(tgt.category, tgt.title, tgt.description, tgt.path, size, count,
                        tgt.safety, select=tgt.is_file, partial=partial, action=action,
                        pattern=tgt.pattern, min_age_hours=tgt.min_age_hours)
        items.append(item)
        on_item(item)

    if not search_large_files:
        on_progress("Scan complete", 1.0)
        return items

    on_progress(f"Looking for large files on {drive_letter}...", len(targets) / steps)
    base = len(targets) / steps

    def lf_progress(path: str) -> None:
        on_progress(f"Looking for large files: {path}", base + (1 - base) * 0.5)

    for size, path in find_large_files(drive_letter + "\\", cancel, lf_progress):
        if cancel.is_set():
            break
        item = ScanItem("Large files", os.path.basename(path),
                        "A large file in your folders. Delete it only if you no longer need it.",
                        path, size, 1, PERSONAL, select=True, action="recycle_file")
        items.append(item)
        on_item(item)

    on_progress("Scan complete", 1.0)
    return items
