"""Collects storage, temperature and health information for each drive."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import winapi


@dataclass
class Drive:
    letter: str              # "C:"
    label: str
    filesystem: str
    type_name: str
    total: int
    used: int
    free: int
    disk_number: int | None
    is_system: bool
    is_virtual: bool = False

    @property
    def used_pct(self) -> float:
        return (self.used / self.total * 100.0) if self.total else 0.0

    @property
    def display_name(self) -> str:
        name = self.label or self.type_name
        return f"{name} ({self.letter})"


@dataclass
class Health:
    status: str                       # Good / Caution / Bad / Unknown
    score: int | None                 # 0..100 (None when the drive does not report it)
    summary: str
    details: list[tuple[str, str]] = field(default_factory=list)
    model: str = ""
    media: str = ""
    bus: str = ""


SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:").upper()


def list_drives() -> list[Drive]:
    drives: list[Drive] = []
    for letter in winapi.list_drive_letters():
        dtype = winapi.drive_type(letter)
        if dtype not in (2, 3, 6):  # removable, fixed, RAM disk (skip network / optical)
            continue
        usage = winapi.disk_usage(letter)
        if not usage:
            continue  # e.g. card reader with no card inserted
        label, fs = winapi.volume_label(letter)
        total, used, free = usage
        disk_number, virtual = winapi.volume_disk_number(letter)
        drives.append(Drive(
            letter=letter.upper(), label=label, filesystem=fs,
            type_name="Virtual Drive" if virtual else winapi.DRIVE_TYPES.get(dtype, "Drive"),
            total=total, used=used, free=free,
            disk_number=disk_number,
            is_system=letter.upper() == SYSTEM_DRIVE,
            is_virtual=virtual,
        ))
    return drives


def refresh_usage(drive: Drive) -> Drive:
    usage = winapi.disk_usage(drive.letter)
    if usage:
        drive.total, drive.used, drive.free = usage
    return drive


# --------------------------------------------------------------------------- physical-disk metadata

_physical_cache: dict[int, dict] | None = None


def physical_disks() -> dict[int, dict]:
    """Health status reported by Windows Storage Management (works without admin)."""
    global _physical_cache
    if _physical_cache is not None:
        return _physical_cache
    script = (
        "Get-PhysicalDisk | Select-Object DeviceId,FriendlyName,"
        "@{n='MediaType';e={\"$($_.MediaType)\"}},@{n='BusType';e={\"$($_.BusType)\"}},"
        "@{n='HealthStatus';e={\"$($_.HealthStatus)\"}},"
        "@{n='OperationalStatus';e={\"$($_.OperationalStatus)\"}},Size | ConvertTo-Json -Compress"
    )
    data = winapi.run_powershell_json(script)
    result: dict[int, dict] = {}
    if isinstance(data, dict):
        data = [data]
    for d in data or []:
        try:
            result[int(d.get("DeviceId"))] = d
        except (TypeError, ValueError):
            continue
    _physical_cache = result
    return result


_reliability_cache: dict[int, dict] | None = None


def reliability_counters() -> dict[int, dict]:
    """Wear / power-on hours for SATA & other drives. Needs administrator rights."""
    global _reliability_cache
    if _reliability_cache is not None:
        return _reliability_cache
    result: dict[int, dict] = {}
    if winapi.is_admin():
        script = (
            "Get-PhysicalDisk | ForEach-Object { $r = $_ | Get-StorageReliabilityCounter; "
            "[pscustomobject]@{DeviceId=$_.DeviceId; Wear=$r.Wear; PowerOnHours=$r.PowerOnHours; "
            "ReadErrorsUncorrected=$r.ReadErrorsUncorrected; WriteErrorsUncorrected=$r.WriteErrorsUncorrected; "
            "Temperature=$r.Temperature; TemperatureMax=$r.TemperatureMax} } | ConvertTo-Json -Compress"
        )
        data = winapi.run_powershell_json(script)
        if isinstance(data, dict):
            data = [data]
        for d in data or []:
            try:
                result[int(d.get("DeviceId"))] = d
            except (TypeError, ValueError):
                continue
    _reliability_cache = result
    return result


def clear_caches() -> None:
    global _physical_cache, _reliability_cache
    _physical_cache = None
    _reliability_cache = None


# --------------------------------------------------------------------------- temperature

def temperature(disk: int | None) -> dict | None:
    if disk is None:
        return None
    t = winapi.disk_temperature(disk)
    if t:
        return t
    smart = winapi.nvme_smart(disk)
    if smart and smart.get("temperature"):
        return {"current": smart["temperature"], "max_sensor": smart["temperature"],
                "warning": None, "critical": None}
    rel = reliability_counters().get(disk)
    if rel and rel.get("Temperature"):
        return {"current": int(rel["Temperature"]), "max_sensor": int(rel["Temperature"]),
                "warning": int(rel["TemperatureMax"]) if rel.get("TemperatureMax") else None,
                "critical": None}
    return None


# --------------------------------------------------------------------------- health

def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1024 or unit == "PB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} PB"


def _fmt_hours(h: int) -> str:
    days = h / 24
    if days >= 365:
        return f"{h:,} h  (~{days / 365:.1f} years)"
    return f"{h:,} h  (~{days:.0f} days)"


def assess_health(disk: int | None, virtual: bool = False) -> Health:
    if virtual:
        return Health("Unknown", None, "This is a virtual or cloud drive (for example Google Drive "
                      "or OneDrive). It has no physical disk, so health does not apply.",
                      model="Virtual drive", media="Virtual")
    if disk is None:
        return Health("Unknown", None, "This drive's physical disk could not be identified.")

    desc = winapi.disk_descriptor(disk) or {}
    ps = physical_disks().get(disk, {})
    model = (ps.get("FriendlyName") or desc.get("model") or f"Disk {disk}").strip()
    bus = ps.get("BusType") or desc.get("bus", "")
    media = ps.get("MediaType") or ""
    if media in ("", "Unspecified"):
        ssd = winapi.disk_is_ssd(disk)
        media = "SSD" if ssd else ("HDD" if ssd is False else "Unknown")

    base = dict(model=model, media=media, bus=bus)
    smart = winapi.nvme_smart(disk)

    # ---- NVMe drives: full SMART log is available without admin rights
    if smart:
        used = min(int(smart["percentage_used"]), 255)
        life = max(0, 100 - used)
        problems: list[str] = []
        severe = False
        cw = smart["critical_warning"]
        if cw & 0x01 or smart["available_spare"] < smart["spare_threshold"]:
            problems.append("spare blocks are below the safe threshold"); severe = True
        if cw & 0x04:
            problems.append("the drive reports degraded reliability"); severe = True
        if cw & 0x08:
            problems.append("the drive has switched to read-only mode"); severe = True
        if cw & 0x10:
            problems.append("the cache backup has failed"); severe = True
        if cw & 0x02:
            problems.append("temperature has crossed a warning limit")
        if smart["media_errors"] > 0:
            problems.append(f"{smart['media_errors']:,} media/data-integrity errors were logged")
        if used >= 100:
            problems.append("rated write endurance has been used up"); severe = True
        elif used >= 90:
            problems.append("most of the rated write endurance has been used")

        score = life
        if smart["media_errors"] > 0:
            score = max(0, score - min(30, 5 + smart["media_errors"]))
        if severe:
            score = min(score, 25)

        if severe:
            status = "Bad"
        elif problems or score < 50:
            status = "Caution"
        else:
            status = "Good"

        if problems:
            summary = "Attention: " + "; ".join(problems) + ". Back up important files."
        else:
            summary = "No problems reported by the drive's self-monitoring (SMART)."

        details = [
            ("Life remaining", f"{life}%"),
            ("Spare blocks", f"{smart['available_spare']}%  (min {smart['spare_threshold']}%)"),
            ("Power-on time", _fmt_hours(smart["power_on_hours"])),
            ("Power cycles", f"{smart['power_cycles']:,}"),
            ("Data written", _fmt_bytes(smart["data_written_bytes"])),
            ("Unsafe shutdowns", f"{smart['unsafe_shutdowns']:,}"),
            ("Media errors", f"{smart['media_errors']:,}"),
        ]
        return Health(status, score, summary, details, **base)

    # ---- Other drives: Windows health status (+ reliability counters when elevated)
    hs = (ps.get("HealthStatus") or "").strip()
    rel = reliability_counters().get(disk, {})
    details: list[tuple[str, str]] = []
    if ps.get("OperationalStatus"):
        details.append(("Operational status", str(ps["OperationalStatus"])))
    wear = rel.get("Wear")
    score: int | None = None
    if isinstance(wear, (int, float)) and media == "SSD":
        score = max(0, 100 - int(wear))
        details.append(("Life remaining", f"{score}%"))
    if rel.get("PowerOnHours"):
        details.append(("Power-on time", _fmt_hours(int(rel["PowerOnHours"]))))
    errs = (rel.get("ReadErrorsUncorrected") or 0) + (rel.get("WriteErrorsUncorrected") or 0)
    if rel:
        details.append(("Uncorrected errors", f"{errs:,}"))

    if hs == "Healthy":
        status = "Caution" if errs else "Good"
        summary = ("Windows reports this drive as healthy." if not errs
                   else "Healthy, but some uncorrected read/write errors were logged.")
    elif hs == "Warning":
        status = "Caution"
        score = min(score, 60) if score is not None else None
        summary = "Windows reports a warning for this drive. Back up important files."
    elif hs == "Unhealthy":
        status = "Bad"
        score = min(score, 20) if score is not None else None
        summary = "Windows reports this drive as unhealthy. Back up your files now."
    else:
        status = "Unknown"
        summary = "This drive does not report health information."

    if not rel and not winapi.is_admin() and status != "Unknown":
        summary += " Run as administrator for wear and error counters."
    return Health(status, score, summary, details, **base)
