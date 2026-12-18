"""Thin, read-only wrappers around the Windows APIs the app needs.

Every call here only *queries* information. Device handles are opened with an
access mask of 0 ("query attributes only"), which Windows allows for standard
users and which cannot read or write any data on the disk.
"""
from __future__ import annotations

import ctypes
import os
import string
import struct
import subprocess
import sys
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.DeviceIoControl.restype = wintypes.BOOL
kernel32.DeviceIoControl.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
kernel32.GetDriveTypeW.restype = wintypes.UINT
kernel32.GetLogicalDrives.restype = wintypes.DWORD
kernel32.GetVolumeInformationW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
]
kernel32.GetDiskFreeSpaceExW.argtypes = [
    wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_ulonglong),
    ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
]
kernel32.SetErrorMode.argtypes = [wintypes.UINT]
kernel32.SetErrorMode.restype = wintypes.UINT

INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
FILE_SHARE_READ_WRITE = 0x1 | 0x2
OPEN_EXISTING = 3

IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x560000
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x2D1080
FILE_DEVICE_DISK = 7

StorageDeviceProperty = 0
StorageDeviceSeekPenaltyProperty = 7
StorageDeviceProtocolSpecificProperty = 50
StorageDeviceTemperatureProperty = 52

DRIVE_TYPES = {
    2: "Removable",
    3: "Local Disk",
    4: "Network",
    5: "CD/DVD",
    6: "RAM Disk",
}

BUS_TYPES = {
    1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "IEEE 1394", 5: "SSA", 6: "Fibre",
    7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD",
    13: "MMC", 14: "Virtual", 15: "File-backed", 16: "Storage Spaces",
    17: "NVMe", 18: "SCM", 19: "UFS",
}

CREATE_NO_WINDOW = 0x08000000

# Don't let Windows pop up "insert a disk" dialogs for empty card readers.
kernel32.SetErrorMode(0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX


def _ioctl(path: str, code: int, inbuf: bytes | None, outsize: int) -> bytes | None:
    """Run a *query* IOCTL on a device opened with zero access rights."""
    handle = kernel32.CreateFileW(path, 0, FILE_SHARE_READ_WRITE, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE or handle is None:
        return None
    try:
        out = ctypes.create_string_buffer(outsize)
        returned = wintypes.DWORD()
        in_buf = ctypes.create_string_buffer(inbuf, len(inbuf)) if inbuf else None
        ok = kernel32.DeviceIoControl(
            handle, code, in_buf, len(inbuf) if inbuf else 0,
            out, outsize, ctypes.byref(returned), None,
        )
        return out.raw[: returned.value] if ok else None
    finally:
        kernel32.CloseHandle(handle)


# --------------------------------------------------------------------------- volumes

def list_drive_letters() -> list[str]:
    mask = kernel32.GetLogicalDrives()
    return [f"{c}:" for i, c in enumerate(string.ascii_uppercase) if mask & (1 << i)]


def drive_type(letter: str) -> int:
    return kernel32.GetDriveTypeW(letter + "\\")


def volume_label(letter: str) -> tuple[str, str]:
    """Return (label, filesystem) for a drive, or ('', '') if unavailable."""
    name = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ok = kernel32.GetVolumeInformationW(letter + "\\", name, 261, None, None, None, fs, 261)
    return (name.value, fs.value) if ok else ("", "")


def disk_usage(letter: str) -> tuple[int, int, int] | None:
    """Return (total, used, free) bytes for the volume, or None if not ready."""
    free_to_caller = ctypes.c_ulonglong()
    total = ctypes.c_ulonglong()
    free = ctypes.c_ulonglong()
    ok = kernel32.GetDiskFreeSpaceExW(letter + "\\", ctypes.byref(free_to_caller),
                                      ctypes.byref(total), ctypes.byref(free))
    if not ok or total.value == 0:
        return None
    return total.value, total.value - free.value, free.value


def volume_disk_number(letter: str) -> tuple[int | None, bool]:
    """(physical disk number, is_virtual) for a volume.

    Cloud / virtual drives (Google Drive, OneDrive mounts, VeraCrypt, ...) are
    not backed by a partition on a physical disk; they report a non-disk device
    type, so health and temperature do not apply to them.
    """
    data = _ioctl(rf"\\.\{letter}", IOCTL_STORAGE_GET_DEVICE_NUMBER, None, 12)
    if data and len(data) >= 12:
        dev_type, dev_num, part = struct.unpack_from("<III", data, 0)
        if dev_type == FILE_DEVICE_DISK and part != 0xFFFFFFFF:
            return dev_num, False
        return None, True
    extents = _volume_extent_disk(letter)
    return extents, extents is None


def _volume_extent_disk(letter: str) -> int | None:
    data = _ioctl(rf"\\.\{letter}", IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, None, 512)
    if not data or len(data) < 12:
        return None
    count = struct.unpack_from("<I", data, 0)[0]
    if count < 1:
        return None
    return struct.unpack_from("<I", data, 8)[0]


# --------------------------------------------------------------------------- physical disks

def disk_descriptor(disk: int) -> dict | None:
    """Model / bus type of a physical disk."""
    query = struct.pack("<II4x", StorageDeviceProperty, 0)
    data = _ioctl(rf"\\.\PhysicalDrive{disk}", IOCTL_STORAGE_QUERY_PROPERTY, query, 1024)
    if not data or len(data) < 32:
        return None
    (_ver, _size, _devtype, _devmod, removable, _cq,
     vendor_off, product_off, _rev_off, serial_off, bus) = struct.unpack_from("<IIBBBBIIIII", data, 0)

    def cstr(off: int) -> str:
        if not off or off >= len(data):
            return ""
        end = data.find(b"\0", off)
        return data[off:end if end != -1 else None].decode("ascii", "ignore").strip()

    model = " ".join(p for p in (cstr(vendor_off), cstr(product_off)) if p)
    return {
        "model": model or f"Disk {disk}",
        "bus": BUS_TYPES.get(bus, "Unknown"),
        "removable": bool(removable),
    }


def disk_is_ssd(disk: int) -> bool | None:
    query = struct.pack("<II4x", StorageDeviceSeekPenaltyProperty, 0)
    data = _ioctl(rf"\\.\PhysicalDrive{disk}", IOCTL_STORAGE_QUERY_PROPERTY, query, 64)
    if not data or len(data) < 9:
        return None
    return not bool(data[8])


def disk_temperature(disk: int) -> dict | None:
    """Current temperature in °C plus the drive's warning/critical thresholds."""
    query = struct.pack("<II4x", StorageDeviceTemperatureProperty, 0)
    data = _ioctl(rf"\\.\PhysicalDrive{disk}", IOCTL_STORAGE_QUERY_PROPERTY, query, 1024)
    if not data or len(data) < 24:
        return None
    _ver, _size, critical, warning, count = struct.unpack_from("<IIhhH", data, 0)
    temps = []
    for i in range(count):
        off = 24 + 16 * i
        if off + 4 > len(data):
            break
        _idx, t = struct.unpack_from("<Hh", data, off)
        if -40 < t < 150:
            temps.append(t)
    if not temps:
        return None
    return {
        "current": temps[0],
        "max_sensor": max(temps),
        "warning": warning if 0 < warning < 150 else None,
        "critical": critical if 0 < critical < 150 else None,
    }


def nvme_smart(disk: int) -> dict | None:
    """Read the NVMe SMART / Health Information log page (log id 0x02)."""
    # STORAGE_PROTOCOL_SPECIFIC_DATA: ProtocolType=NVMe(3), DataType=LogPage(2),
    # RequestValue=log id 2, SubValue=0, DataOffset=40, DataLength=512, rest 0
    psd = struct.pack("<10I", 3, 2, 2, 0, 40, 512, 0, 0, 0, 0)
    query = struct.pack("<II", StorageDeviceProtocolSpecificProperty, 0) + psd + b"\0" * 512
    data = _ioctl(rf"\\.\PhysicalDrive{disk}", IOCTL_STORAGE_QUERY_PROPERTY, query, len(query))
    if not data or len(data) < 48 + 192:
        return None
    log = data[48:48 + 512]

    def u128(off: int) -> int:
        return int.from_bytes(log[off:off + 16], "little")

    kelvin = struct.unpack_from("<H", log, 1)[0]
    return {
        "critical_warning": log[0],
        "temperature": kelvin - 273 if kelvin else None,
        "available_spare": log[3],
        "spare_threshold": log[4],
        "percentage_used": log[5],
        "data_written_bytes": u128(48) * 512_000,
        "data_read_bytes": u128(32) * 512_000,
        "power_cycles": u128(112),
        "power_on_hours": u128(128),
        "unsafe_shutdowns": u128(144),
        "media_errors": u128(160),
    }


# --------------------------------------------------------------------------- PowerShell helpers

def run_powershell_json(script: str, timeout: int = 20):
    """Run a read-only PowerShell query and parse its JSON output."""
    import json
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
        out = proc.stdout.strip()
        if not out:
            return None
        data = json.loads(out)
        return data
    except Exception:
        return None


# --------------------------------------------------------------------------- recycle bin

class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong),
                ("i64NumItems", ctypes.c_longlong)]


def recycle_bin_info(letter: str) -> tuple[int, int]:
    """(bytes, item count) in the Recycle Bin for one drive."""
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    try:
        hr = shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(letter + "\\"), ctypes.byref(info))
    except Exception:
        return 0, 0
    if hr != 0:
        return 0, 0
    return int(info.i64Size), int(info.i64NumItems)


# --------------------------------------------------------------------------- process / shell

def is_admin() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Ask Windows (UAC) to start a new elevated copy of this program."""
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ""
    else:
        exe = sys.executable
        params = subprocess.list2cmdline([os.path.abspath(sys.argv[0])])
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    rc = shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    return (rc or 0) > 32


def open_in_explorer(path: str, select: bool = False) -> bool:
    """Open a folder in File Explorer (or open its parent with the item selected).

    Only explorer.exe is started, with the path passed as a single argument, so
    nothing else can be executed through this function.
    """
    if path.startswith("shell:"):
        subprocess.Popen(["explorer.exe", path], creationflags=CREATE_NO_WINDOW)
        return True
    path = os.path.normpath(path)
    if not os.path.exists(path):
        return False
    if select or os.path.isfile(path):
        subprocess.Popen(f'explorer.exe /select,"{path}"', creationflags=CREATE_NO_WINDOW)
    else:
        subprocess.Popen(["explorer.exe", path], creationflags=CREATE_NO_WINDOW)
    return True


def launch_windows_tool(target: str, args: list[str] | None = None) -> None:
    """Start a built-in Windows tool such as cleanmgr.exe or an ms-settings: page."""
    if target.startswith("ms-settings:"):
        os.startfile(target)  # noqa: S606 - fixed, built-in settings URI
    else:
        subprocess.Popen([target] + (args or []))


def enable_dark_title_bar(hwnd: int) -> None:
    try:
        dwm = ctypes.WinDLL("dwmapi")
        value = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old builds)
            if dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(value),
                                         ctypes.sizeof(value)) == 0:
                break
        # Caption colour: navy (COLORREF is 0x00BBGGRR)
        color = ctypes.c_int(0x00301A0B)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 35, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass
