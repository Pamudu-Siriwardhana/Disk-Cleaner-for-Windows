"""Deletes what the scanner found - only after the user confirmed it in the UI.

Rules (defence in depth, on top of the confirmation dialog):
* Only paths the scanner itself produces can be deleted. Anything else is refused.
* Folders are never removed themselves: only their *contents* (cache / temp files).
* Drive roots, Windows, Program Files, the user profile and similar folders are
  always refused, even if a scan target somehow pointed at them.
* Symbolic links and junctions are never followed.
* Files in use or without permission are skipped, never forced.
* Temp folders keep files changed in the last 24 hours (apps may still need them).
* Personal files (large files) go to the Recycle Bin, never deleted permanently.
"""
from __future__ import annotations

import ctypes
import fnmatch
import os
import stat
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

from . import scanner

shell32 = ctypes.WinDLL("shell32", use_last_error=True)


class DeleteRefused(Exception):
    """Raised when a path is not something the app is allowed to delete."""


@dataclass
class DeleteResult:
    freed: int = 0          # bytes removed (or moved to the Recycle Bin)
    deleted: int = 0        # files removed
    skipped: int = 0        # files in use, too new, or without permission
    recycled: bool = False  # True when the files went to the Recycle Bin


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _forbidden_roots() -> set[str]:
    env = os.environ.get
    home = os.path.expanduser("~")
    windir = env("WINDIR", r"C:\Windows")
    roots = {
        windir, os.path.join(windir, "System32"), os.path.join(windir, "SysWOW64"),
        env("ProgramFiles", r"C:\Program Files"), env("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        env("ProgramData", r"C:\ProgramData"), env("LOCALAPPDATA", ""), env("APPDATA", ""),
        home, os.path.dirname(home), scanner.downloads_folder(),
        os.path.join(home, "Desktop"), os.path.join(home, "Documents"),
        os.path.join(home, "Pictures"), os.path.join(home, "Videos"), os.path.join(home, "Music"),
    }
    return {_norm(r) for r in roots if r}


def _check_folder_target(item: scanner.ScanItem) -> None:
    path = _norm(item.path)
    drive = os.path.splitdrive(item.path)[0]
    if not drive or path.rstrip("\\/") == _norm(drive + "\\").rstrip("\\/"):
        raise DeleteRefused("Refusing to clean a whole drive.")
    if path in _forbidden_roots():
        raise DeleteRefused("This folder is protected.")
    allowed = {_norm(t.path) for t in scanner.build_targets(drive)
               if t.deletable and not t.recycle and not t.is_file}
    if path not in allowed:
        raise DeleteRefused("This folder is not one of Disk Cleaner's known cleanup locations.")
    if not os.path.isdir(item.path):
        raise DeleteRefused("The folder no longer exists.")
    st = os.stat(item.path, follow_symlinks=False)
    if getattr(st, "st_file_attributes", 0) & scanner.FILE_ATTRIBUTE_REPARSE_POINT:
        raise DeleteRefused("This folder is a link to another location.")


def _check_file_target(item: scanner.ScanItem) -> None:
    path = item.path
    if not os.path.isfile(path):
        raise DeleteRefused("The file no longer exists.")
    st = os.stat(path, follow_symlinks=False)
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & (scanner.FILE_ATTRIBUTE_REPARSE_POINT | scanner.FILE_ATTRIBUTE_SYSTEM):
        raise DeleteRefused("This is a system file or a link.")
    drive = os.path.splitdrive(path)[0]
    known_files = {_norm(t.path) for t in scanner.build_targets(drive) if t.is_file and t.deletable}
    if _norm(path) in known_files:
        return
    name = os.path.basename(path).lower()
    if name in scanner.PROTECTED_FILE_NAMES or os.path.splitext(name)[1] in scanner.PROTECTED_EXTENSIONS:
        raise DeleteRefused("This type of file is protected.")
    parts = [p.lower() for p in os.path.normpath(os.path.dirname(path)).split(os.sep)[1:]]
    if any(p in scanner.PROTECTED_DIR_NAMES or p.startswith("$") for p in parts):
        raise DeleteRefused("This file is inside a protected folder.")


# --------------------------------------------------------------------------- folder contents

def purge_folder(item: scanner.ScanItem, cancel: threading.Event,
                 progress: Callable[[int, int], None] | None = None) -> DeleteResult:
    """Permanently delete the contents of a cache/temp folder (not the folder itself)."""
    _check_folder_target(item)
    res = DeleteResult()
    cutoff = time.time() - item.min_age_hours * 3600 if item.min_age_hours else None
    recursive = item.pattern is None
    last = [time.monotonic()]

    def report() -> None:
        now = time.monotonic()
        if progress and now - last[0] > 0.1:
            last[0] = now
            progress(res.freed, res.deleted)

    def clean(folder: str) -> None:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            res.skipped += 1
            return
        for entry in entries:
            if cancel.is_set():
                return
            try:
                st = entry.stat(follow_symlinks=False)
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & scanner.FILE_ATTRIBUTE_REPARSE_POINT or entry.is_symlink():
                    continue  # never follow or delete links
                if entry.is_dir(follow_symlinks=False):
                    if not recursive or _norm(entry.path) in scanner._SELF_DIRS:
                        continue
                    clean(entry.path)
                    if cutoff is None or st.st_mtime < cutoff:
                        try:
                            os.rmdir(entry.path)   # only succeeds when empty
                        except OSError:
                            pass
                    continue
                if item.pattern and not fnmatch.fnmatch(entry.name.lower(), item.pattern):
                    continue
                if cutoff is not None and st.st_mtime > cutoff:
                    res.skipped += 1
                    continue
                size = st.st_size
                try:
                    os.remove(entry.path)
                except PermissionError:
                    if attrs & stat.FILE_ATTRIBUTE_READONLY:
                        os.chmod(entry.path, stat.S_IWRITE)
                        os.remove(entry.path)
                    else:
                        raise
                res.freed += size
                res.deleted += 1
                report()
            except OSError:
                res.skipped += 1

    clean(item.path)
    if progress:
        progress(res.freed, res.deleted)
    return res


# --------------------------------------------------------------------------- Recycle Bin

class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
FOF_WANTNUKEWARNING = 0x4000   # warn if the file would be deleted permanently instead


def recycle_file(item: scanner.ScanItem, hwnd: int = 0) -> DeleteResult:
    """Move one file to the Recycle Bin (Windows warns if that isn't possible)."""
    _check_file_target(item)
    size = os.path.getsize(item.path)
    op = SHFILEOPSTRUCTW()
    op.hwnd = hwnd
    op.wFunc = FO_DELETE
    op.pFrom = os.path.abspath(item.path) + "\0"   # list must end with a double NUL
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING | FOF_NOERRORUI | FOF_SILENT
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted or os.path.exists(item.path):
        return DeleteResult(skipped=1, recycled=True)
    return DeleteResult(freed=size, deleted=1, recycled=True)


SHERB_NOCONFIRMATION = 0x1


def empty_recycle_bin(drive_letter: str, hwnd: int = 0) -> DeleteResult:
    from . import winapi
    before, count = winapi.recycle_bin_info(drive_letter)
    shell32.SHEmptyRecycleBinW(wintypes.HWND(hwnd), ctypes.c_wchar_p(drive_letter + "\\"),
                               SHERB_NOCONFIRMATION)
    after, left = winapi.recycle_bin_info(drive_letter)
    return DeleteResult(freed=max(0, before - after), deleted=max(0, count - left), skipped=left)
