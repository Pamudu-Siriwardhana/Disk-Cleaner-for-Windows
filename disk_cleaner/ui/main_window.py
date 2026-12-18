"""Main application window."""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION, cleaner, disk_info, scanner, winapi
from . import theme as T
from .widgets import (GLYPH, AnimButton, Card, CategoryHeader, DriveButton, Gauge, PulseDot,
                      ResultRow, ShimmerBar, Sparkline, StatChip, Toast, draw_app_icon, fade_in,
                      human_size, icon_font)


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        draw_app_icon(p, size)
        p.end()
        icon.addPixmap(pm)
    return icon


class Bridge(QObject):
    """Carries results from worker threads back to the UI thread."""
    health_ready = Signal(object, object)          # key, Health
    scan_progress = Signal(str, str, float)        # drive, message, fraction
    scan_item = Signal(str, object)                # drive, ScanItem
    scan_done = Signal(str, bool)                  # drive, cancelled
    delete_progress = Signal(object, int, int)     # row, bytes freed, files deleted
    delete_done = Signal(str, object, object, object, object)  # drive, item, row, result, remaining
    bulk_progress = Signal(str, int, int, str, object)  # drive, index, total, title, row
    bulk_item = Signal(str, object, object, object, object)    # like delete_done, during "Delete all"
    bulk_done = Signal(str, bool)                               # drive, stopped


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1280, 860)
        self.setMinimumSize(1060, 700)

        self.bridge = Bridge()
        self.bridge.health_ready.connect(self._on_health)
        self.bridge.scan_progress.connect(self._on_scan_progress)
        self.bridge.scan_item.connect(self._on_scan_item)
        self.bridge.scan_done.connect(self._on_scan_done)
        self.bridge.delete_progress.connect(self._on_delete_progress)
        self.bridge.delete_done.connect(self._on_delete_done)
        self.bridge.bulk_progress.connect(self._on_bulk_progress)
        self.bridge.bulk_item.connect(self._on_bulk_item)
        self.bridge.bulk_done.connect(self._on_bulk_done)
        self.deleting = False
        self.bulk_running = False
        self.bulk_letter: str | None = None
        self.bulk_rows: list[ResultRow] = []
        self.bulk_totals = cleaner.DeleteResult()
        self.bulk_failed = 0
        self.delete_cancel = threading.Event()

        self.drives: list[disk_info.Drive] = []
        self.drive_buttons: dict[str, DriveButton] = {}
        self.current: disk_info.Drive | None = None
        self.health: dict[object, disk_info.Health] = {}
        self.temp_info: dict[int, dict | None] = {}
        self.temp_history: dict[int, list[int]] = {}
        self.results: dict[str, list[scanner.ScanItem]] = {}
        self.scan_state: dict[str, str] = {}       # letter -> "running" | "done" | "cancelled"
        self.scanning_letter: str | None = None
        self.cancel_event = threading.Event()
        self._last_progress = 0.0
        self.filter = "all"
        self.rows: list[ResultRow] = []
        self.headers: dict[str, CategoryHeader] = {}
        self._row_delay = 0

        root = QWidget(objectName="Root")
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._build_sidebar())
        h.addWidget(self._build_main(), 1)

        self.toast = Toast(root)

        self._load_drives()
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self._live_update)
        self.timer.start()

    # ------------------------------------------------------------------ layout: sidebar

    def _build_sidebar(self) -> QWidget:
        side = QFrame(objectName="Sidebar")
        side.setFixedWidth(280)
        v = QVBoxLayout(side)
        v.setContentsMargins(16, 22, 16, 18)
        v.setSpacing(6)

        logo_row = QHBoxLayout()
        logo_row.setSpacing(12)
        logo = QLabel()
        pm = QPixmap(44, 44)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        draw_app_icon(p, 44)
        p.end()
        logo.setPixmap(pm)
        logo_row.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        n1 = QLabel("Disk Cleaner")
        n1.setFont(T.font(13.5, QFont.Weight.Bold))
        n2 = QLabel("for Windows")
        n2.setProperty("role", "muted")
        n2.setFont(T.font(9))
        names.addWidget(n1)
        names.addWidget(n2)
        logo_row.addLayout(names, 1)
        v.addLayout(logo_row)
        v.addSpacing(22)

        cap = QLabel("DRIVES")
        cap.setProperty("role", "caption")
        cap.setFont(T.font(8.5, QFont.Weight.DemiBold))
        v.addWidget(cap)
        v.addSpacing(4)

        self.drive_list = QVBoxLayout()
        self.drive_list.setSpacing(4)
        drive_holder = QWidget()
        drive_holder.setLayout(self.drive_list)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(drive_holder)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        v.addWidget(scroll, 1)
        self.drive_group = QButtonGroup(self)
        self.drive_group.setExclusive(True)

        v.addSpacing(8)
        cap2 = QLabel("WINDOWS TOOLS")
        cap2.setProperty("role", "caption")
        cap2.setFont(T.font(8.5, QFont.Weight.DemiBold))
        v.addWidget(cap2)
        b1 = AnimButton("Windows Disk Cleanup", "clean", "subtle")
        b1.setToolTip("Opens Windows' own Disk Cleanup tool (cleanmgr) for this drive.\n"
                      "Use 'Clean up system files' there to remove Windows.old and update leftovers.")
        b1.clicked.connect(self._open_cleanmgr)
        b2 = AnimButton("Storage Sense settings", "settings", "subtle")
        b2.setToolTip("Opens Windows Settings > Storage, where Windows can clean up automatically.")
        b2.clicked.connect(lambda: winapi.launch_windows_tool("ms-settings:storagesense"))
        for b in (b1, b2):
            b.align_left = True
            v.addWidget(b)

        v.addSpacing(8)
        if winapi.is_admin():
            adm = QLabel(f"{GLYPH['shield']}")
            row = QHBoxLayout()
            adm.setFont(icon_font(10))
            adm.setStyleSheet(f"color: {T.NAVY_400};")
            t = QLabel("Running as administrator")
            t.setProperty("role", "muted")
            t.setFont(T.font(8.5))
            row.addWidget(adm)
            row.addWidget(t, 1)
            v.addLayout(row)
        else:
            b3 = AnimButton("Restart as administrator", "shield", "ghost")
            b3.setToolTip("Optional. Lets the app read protected folders (like Windows Temp) completely\n"
                          "and show wear counters for SATA drives. Windows will ask for permission.")
            b3.clicked.connect(self._restart_admin)
            v.addWidget(b3)

        v.addSpacing(6)
        ver = QLabel(f"v{APP_VERSION}  ·  deletes only what you confirm")
        ver.setProperty("role", "muted")
        ver.setFont(T.font(8))
        v.addWidget(ver)
        return side

    # ------------------------------------------------------------------ layout: main

    def _build_main(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        scroll.setWidget(page)
        v = QVBoxLayout(page)
        v.setContentsMargins(32, 26, 32, 32)
        v.setSpacing(20)

        # header
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel("")
        self.title.setFont(T.font(22, QFont.Weight.DemiBold))
        self.subtitle = QLabel("")
        self.subtitle.setProperty("role", "muted")
        self.subtitle.setFont(T.font(9.5))
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.open_drive_btn = AnimButton("Open drive", "folder", "ghost")
        self.open_drive_btn.clicked.connect(lambda: self.current and winapi.open_in_explorer(self.current.letter + "\\"))
        self.refresh_btn = AnimButton("Refresh", "refresh", "ghost")
        self.refresh_btn.clicked.connect(self._refresh_all)
        head.addWidget(self.open_drive_btn)
        head.addWidget(self.refresh_btn)
        v.addLayout(head)

        # gauges
        cards = QHBoxLayout()
        cards.setSpacing(18)
        self.storage_card = self._build_storage_card()
        self.temp_card = self._build_temp_card()
        self.health_card = self._build_health_card()
        for c in (self.storage_card, self.temp_card, self.health_card):
            c.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            cards.addWidget(c, 1)
        v.addLayout(cards)

        v.addWidget(self._build_cleanup_card())
        v.addStretch(1)
        return scroll

    def _legend_row(self, grid: QGridLayout, row: int, color: str, label: str) -> QLabel:
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background: {color}; border-radius: 5px;")
        name = QLabel(label)
        name.setProperty("role", "muted")
        name.setFont(T.font(9))
        val = QLabel("-")
        val.setFont(T.font(9.5, QFont.Weight.DemiBold))
        val.setAlignment(Qt.AlignmentFlag.AlignRight)
        grid.addWidget(dot, row, 0)
        grid.addWidget(name, row, 1)
        grid.addWidget(val, row, 2)
        return val

    def _build_storage_card(self) -> Card:
        card = Card("Storage", "chart")
        self.storage_gauge = Gauge()
        self.storage_gauge.color_fn = lambda v: (T.NAVY_600, T.CAUTION if v >= 0.9 else T.NAVY_400)
        card.body.addWidget(self.storage_gauge)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        self.lbl_used = self._legend_row(grid, 0, T.NAVY_400, "Used")
        self.lbl_free = self._legend_row(grid, 1, T.GRAY_600, "Free")
        self.lbl_total = self._legend_row(grid, 2, T.GRAY_300, "Total capacity")
        self.lbl_freeable = self._legend_row(grid, 3, T.WHITE, "Can be freed safely")
        self.lbl_freeable.setToolTip("Total of the 'Safe to delete' items found by the last scan.")
        card.body.addLayout(grid)
        self.storage_note = QLabel("")
        self.storage_note.setWordWrap(True)
        self.storage_note.setProperty("role", "muted")
        self.storage_note.setFont(T.font(8.5))
        card.body.addWidget(self.storage_note)
        card.body.addStretch(1)
        return card

    def _build_temp_card(self) -> Card:
        card = Card("Temperature", "temp")
        live = QHBoxLayout()
        live.setSpacing(4)
        self.live_dot = PulseDot()
        live_lbl = QLabel("LIVE")
        live_lbl.setProperty("role", "caption")
        live_lbl.setFont(T.font(7.5, QFont.Weight.DemiBold))
        live.addWidget(self.live_dot)
        live.addWidget(live_lbl)
        card.title_row.addLayout(live)
        self.temp_gauge = Gauge(span=240)
        card.body.addWidget(self.temp_gauge)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        self.lbl_temp_state = self._legend_row(grid, 0, T.NAVY_400, "Status")
        self.lbl_temp_warn = self._legend_row(grid, 1, T.CAUTION, "Warning limit")
        self.lbl_temp_crit = self._legend_row(grid, 2, T.BAD, "Critical limit")
        card.body.addLayout(grid)
        self.temp_note = QLabel("")
        self.temp_note.setWordWrap(True)
        self.temp_note.setProperty("role", "muted")
        self.temp_note.setFont(T.font(8.5))
        card.body.addWidget(self.temp_note)
        card.body.addStretch(1)
        self.temp_spark = Sparkline(capacity=40)
        card.body.addWidget(self.temp_spark)
        return card

    def _build_health_card(self) -> Card:
        card = Card("Disk health", "heart")
        self.health_gauge = Gauge()
        card.body.addWidget(self.health_gauge)
        self.health_status = QLabel("")
        self.health_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.health_status.setFont(T.font(11, QFont.Weight.DemiBold))
        card.body.addWidget(self.health_status)
        self.health_grid = QGridLayout()
        self.health_grid.setHorizontalSpacing(10)
        self.health_grid.setVerticalSpacing(5)
        self.health_grid.setColumnStretch(0, 1)
        card.body.addLayout(self.health_grid)
        self.health_note = QLabel("")
        self.health_note.setWordWrap(True)
        self.health_note.setProperty("role", "muted")
        self.health_note.setFont(T.font(8.5))
        card.body.addWidget(self.health_note)
        card.body.addStretch(1)
        return card

    def _build_cleanup_card(self) -> Card:
        card = Card()
        card.outer.setContentsMargins(24, 22, 24, 24)
        top = QHBoxLayout()
        t = QVBoxLayout()
        t.setSpacing(3)
        h2 = QLabel("Files you can delete")
        h2.setFont(T.font(14, QFont.Weight.DemiBold))
        sub = QLabel("Delete clears caches and temporary files after you confirm; large personal files go to "
                     "the Recycle Bin. Prefer to choose yourself? Open any location in File Explorer.")
        sub.setWordWrap(True)
        sub.setProperty("role", "muted")
        sub.setFont(T.font(9))
        t.addWidget(h2)
        t.addWidget(sub)
        top.addLayout(t, 1)
        top.addSpacing(16)
        self.scan_btn = AnimButton("Scan drive", "search", "primary")
        self.scan_btn.setFixedWidth(170)
        self.scan_btn.setMinimumHeight(42)
        self.scan_btn.clicked.connect(self._scan_clicked)
        top.addWidget(self.scan_btn, 0, Qt.AlignmentFlag.AlignTop)
        card.body.addLayout(top)

        self.progress = ShimmerBar()
        self.progress_lbl = QLabel("")
        self.progress_lbl.setProperty("role", "muted")
        self.progress_lbl.setFont(T.font(8.5))
        self.progress_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        card.body.addWidget(self.progress)
        card.body.addWidget(self.progress_lbl)
        self.progress.hide()
        self.progress_lbl.hide()

        chips = QHBoxLayout()
        chips.setSpacing(10)
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.chips = {
            "all": StatChip("All found", T.WHITE),
            scanner.SAFE: StatChip("Safe to delete", T.NAVY_400),
            scanner.REVIEW: StatChip("Review first", T.CAUTION),
            scanner.PERSONAL: StatChip("Your files", T.GRAY_300),
        }
        for key, chip in self.chips.items():
            chip.setToolTip({
                "all": "Everything found on this drive.",
                scanner.SAFE: "Caches and temporary files that Windows and apps recreate automatically.",
                scanner.REVIEW: "Usually removable, but read the description first.",
                scanner.PERSONAL: "Your own files (Downloads and large files). Check each one before deleting.",
            }[key])
            chip.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self.chip_group.addButton(chip)
            chips.addWidget(chip)
        self.chips["all"].setChecked(True)
        card.body.addSpacing(6)
        card.body.addLayout(chips)

        # "Delete all" bar, shown on the "Safe to delete" tab
        self.bulk_bar = QFrame()
        self.bulk_bar.setObjectName("BulkBar")
        self.bulk_bar.setStyleSheet(
            f"#BulkBar {{ background: rgba(91,127,214,22); border: 1px solid {T.NAVY_600};"
            " border-radius: 12px; }")
        bb = QHBoxLayout(self.bulk_bar)
        bb.setContentsMargins(16, 10, 10, 10)
        bb.setSpacing(12)
        bulk_icon = QLabel(GLYPH["shield"])
        bulk_icon.setFont(icon_font(13))
        bulk_icon.setStyleSheet(f"color: {T.NAVY_400};")
        bb.addWidget(bulk_icon)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.bulk_title = QLabel("")
        self.bulk_title.setFont(T.font(10, QFont.Weight.DemiBold))
        self.bulk_sub = QLabel("Caches and temporary files only. Files in use are skipped; "
                               "your personal files are never included.")
        self.bulk_sub.setProperty("role", "muted")
        self.bulk_sub.setFont(T.font(8.5))
        self.bulk_sub.setWordWrap(True)
        texts.addWidget(self.bulk_title)
        texts.addWidget(self.bulk_sub)
        bb.addLayout(texts, 1)
        self.bulk_btn = AnimButton("Delete all", "clean", "danger")
        self.bulk_btn.setFixedWidth(150)
        self.bulk_btn.setMinimumHeight(40)
        self.bulk_btn.setToolTip("Deletes every item in the Safe to delete list. You will be asked to confirm.")
        self.bulk_btn.clicked.connect(self._bulk_clicked)
        bb.addWidget(self.bulk_btn)
        self.bulk_bar.hide()
        card.body.addWidget(self.bulk_bar)

        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(8)
        card.body.addLayout(self.results_box)

        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setProperty("role", "muted")
        self.empty.setFont(T.font(10))
        self.empty.setMinimumHeight(120)
        self.empty.setWordWrap(True)
        card.body.addWidget(self.empty)
        return card

    # ------------------------------------------------------------------ drives

    def _populate_drives(self) -> None:
        """(Re)build the drive list in the sidebar and start reading health in the background."""
        while self.drive_list.count():
            item = self.drive_list.takeAt(0)
            w = item.widget()
            if w:
                self.drive_group.removeButton(w)
                w.deleteLater()
        self.drive_buttons.clear()
        self.drives = disk_info.list_drives()
        for i, d in enumerate(self.drives):
            btn = DriveButton(d)
            btn.clicked.connect(lambda _=False, letter=d.letter: self._select_drive(letter))
            self.drive_group.addButton(btn)
            self.drive_list.addWidget(btn)
            self.drive_buttons[d.letter] = btn
            fade_in(btn, 450, delay=120 + i * 90)
            btn.animate_fill(delay=250 + i * 90)
        self.drive_list.addStretch(1)
        threading.Thread(target=self._health_worker, args=(list(self.drives),), daemon=True).start()

    def _load_drives(self) -> None:
        self._populate_drives()
        if not self.drives:
            self.title.setText("No drives found")
            return
        if self.drives:
            first = next((d for d in self.drives if d.is_system), self.drives[0])
            self._select_drive(first.letter)
            if not first.is_virtual:
                QTimer.singleShot(900, self._start_scan)

    def _emit(self, name: str, *args) -> None:
        """Emit a Bridge signal from a worker thread; ignore it if the window is already gone."""
        try:
            getattr(self.bridge, name).emit(*args)
        except RuntimeError:
            pass

    def _health_key(self, d: disk_info.Drive):
        return "virtual" if d.is_virtual else d.disk_number

    def _health_worker(self, drives: list[disk_info.Drive]) -> None:
        disk_info.physical_disks()       # warm the cache once
        done = set()
        for d in drives:
            key = self._health_key(d)
            if key in done:
                continue
            done.add(key)
            try:
                h = disk_info.assess_health(d.disk_number, d.is_virtual)
            except Exception as exc:     # never crash the UI because of a driver quirk
                h = disk_info.Health("Unknown", None, f"Health information unavailable ({exc}).")
            self._emit("health_ready", key, h)

    def _select_drive(self, letter: str) -> None:
        d = next((x for x in self.drives if x.letter == letter), None)
        if not d:
            return
        self.current = d
        self.drive_buttons[letter].setChecked(True)
        self.title.setText(d.display_name)
        parts = [d.type_name, d.filesystem or "Unknown file system"]
        if d.is_system:
            parts.append("Windows drive")
        self.subtitle.setText("  ·  ".join(parts))

        # staggered entrance of the three cards; gauges sweep up from zero
        for i, c in enumerate((self.storage_card, self.temp_card, self.health_card)):
            fade_in(c, 500, delay=i * 90)
        self._show_storage(d, from_zero=True)
        self._show_temperature(from_zero=True)
        self._show_health(from_zero=True)
        self._render_results(animate=True)
        self._update_scan_button()

    # ------------------------------------------------------------------ storage

    def _show_storage(self, d: disk_info.Drive, from_zero: bool = False) -> None:
        self.storage_gauge.sub_text = "used"
        self.storage_gauge.set_value(d.used_pct / 100, from_zero=from_zero,
                                     duration=1200 if from_zero else 700)
        self.lbl_used.setText(human_size(d.used))
        self.lbl_free.setText(human_size(d.free))
        self.lbl_total.setText(human_size(d.total))
        if d.used_pct >= 95:
            note = "Almost full. Windows needs free space to update and run smoothly."
        elif d.used_pct >= 85:
            note = "Getting full. Keeping 15% or more free helps performance."
        else:
            note = "Plenty of free space."
        self.storage_note.setText(note)

    # ------------------------------------------------------------------ temperature

    def _sample_temperatures(self) -> list[int]:
        """Read every physical disk's temperature once and record it in the history."""
        updated = []
        for disk in {d.disk_number for d in self.drives if not d.is_virtual and d.disk_number is not None}:
            info = disk_info.temperature(disk)
            self.temp_info[disk] = info
            if info:
                hist = self.temp_history.setdefault(disk, [])
                hist.append(info["current"])
                del hist[:-40]
                updated.append(disk)
        return updated

    def _show_temperature(self, from_zero: bool = False, live: bool = False) -> None:
        d = self.current
        if not d:
            return
        if not d.is_virtual and d.disk_number is not None and d.disk_number not in self.temp_info:
            self._sample_temperatures()
        info = None if d.is_virtual else self.temp_info.get(d.disk_number)
        g = self.temp_gauge
        if from_zero:
            self.temp_spark.values = list(self.temp_history.get(d.disk_number, [])) if info else []
            self.temp_spark.update()
        elif live and info:
            self.temp_spark.add(info["current"])
        self.temp_spark.setVisible(bool(info))
        self.live_dot.setVisible(bool(info))
        if not info:
            g.sub_text = ""
            g.markers = []
            g.set_value(None)
            g.na_text = "N/A"
            self.lbl_temp_state.setText("Not reported")
            self.lbl_temp_warn.setText("-")
            self.lbl_temp_crit.setText("-")
            self.temp_note.setText("This drive does not report its temperature (common for USB, SD card "
                                   "and virtual drives).")
            return
        cur = info["current"]
        warn = info.get("warning")
        crit = info.get("critical")
        top = max(90, (crit or 0) + 5)
        g.markers = []
        if warn:
            g.markers.append((warn / top, T.CAUTION))
        if crit:
            g.markers.append((crit / top, T.BAD))
        hot_at = warn or 70
        warm_at = hot_at - 15

        def colors(v: float) -> tuple[str, str]:
            t = v * top
            if t >= hot_at:
                return T.NAVY_600, T.BAD
            if t >= warm_at:
                return T.NAVY_600, T.CAUTION
            return T.NAVY_600, T.NAVY_400

        g.color_fn = colors
        g.text_fn = lambda v: f"{v * top:.0f}°C"
        g.sub_text = "current"
        g.set_value(cur / top, from_zero=from_zero, duration=1200 if from_zero else 800)
        if cur >= hot_at:
            state = "Hot"
            note = "The drive is running hot. Make sure the PC is well ventilated."
        elif cur >= warm_at:
            state = "Warm"
            note = "A little warm, which is normal during heavy use."
        else:
            state = "Normal"
            note = "Temperature is in the normal range."
        if info.get("max_sensor") and info["max_sensor"] != cur:
            note += f" Hottest internal sensor: {info['max_sensor']}°C."
        self.lbl_temp_state.setText(state)
        self.lbl_temp_warn.setText(f"{warn}°C" if warn else "Not reported")
        self.lbl_temp_crit.setText(f"{crit}°C" if crit else "Not reported")
        self.temp_note.setText(note)

    # ------------------------------------------------------------------ health

    def _on_health(self, key, health) -> None:
        self.health[key] = health
        if self.current and self._health_key(self.current) == key:
            self._show_health(from_zero=True)

    def _show_health(self, from_zero: bool = False) -> None:
        d = self.current
        if not d:
            return
        h = self.health.get(self._health_key(d))
        g = self.health_gauge
        while self.health_grid.count():
            w = self.health_grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        if h is None:
            g.sub_text = "checking"
            g.set_loading(True)
            self.health_status.setText("Reading drive health...")
            self.health_status.setStyleSheet(f"color: {T.GRAY_400};")
            self.health_note.setText("")
            return
        color = T.STATUS_COLORS.get(h.status, T.GRAY_400)
        accent = {"Good": T.NAVY_400, "Caution": T.CAUTION, "Bad": T.BAD}.get(h.status, T.GRAY_500)
        g.color_fn = lambda v: (T.NAVY_600, accent)
        if h.score is not None:
            g.text_fn = lambda v: f"{v * 100:.0f}%"
            g.sub_text = "health"
            g.set_value(h.score / 100, from_zero=from_zero)
        else:
            g.text_fn = lambda v, s=h.status: s if v > 0.99 else "..."
            g.sub_text = "status"
            if h.status == "Unknown":
                g.set_value(None)
                g.na_text = "N/A"
            else:
                g.set_value(1.0, from_zero=from_zero)
        self.health_status.setText(f"\u25CF  {h.status}" + (f"  ·  {h.model}" if h.model else ""))
        self.health_status.setStyleSheet(f"color: {color};")
        self.health_status.setToolTip(" · ".join(x for x in (h.model, h.media, h.bus) if x))
        for i, (k, val) in enumerate(h.details):
            a = QLabel(k)
            a.setProperty("role", "muted")
            a.setFont(T.font(8.8))
            b = QLabel(val)
            b.setFont(T.font(8.8, QFont.Weight.DemiBold))
            b.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.health_grid.addWidget(a, i, 0)
            self.health_grid.addWidget(b, i, 1)
        self.health_note.setText(h.summary)

    # ------------------------------------------------------------------ live updates

    def _live_update(self) -> None:
        if not self.isVisible() or self.isMinimized():
            return
        self._sample_temperatures()
        if self.current:
            self._show_temperature(live=True)
        self._refresh_usage()

    def _refresh_usage(self) -> None:
        for d in self.drives:
            before = d.free
            disk_info.refresh_usage(d)
            if d.free != before:
                btn = self.drive_buttons.get(d.letter)
                if btn:
                    btn.animate_fill()
                if d is self.current:
                    self._show_storage(d)

    def changeEvent(self, e) -> None:
        # Coming back from File Explorer: show the space that was freed.
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            QTimer.singleShot(300, self._refresh_usage)
        super().changeEvent(e)

    def _refresh_all(self) -> None:
        current = self.current.letter if self.current else None
        if self.scanning_letter:
            self.toast.show_message("Please wait for the current scan to finish.")
            return
        disk_info.clear_caches()
        self.health.clear()
        self._populate_drives()
        target = current if current in self.drive_buttons else (self.drives[0].letter if self.drives else None)
        if target:
            self._select_drive(target)
        self.toast.show_message("Drive information refreshed")

    # ------------------------------------------------------------------ scanning

    def _update_scan_button(self) -> None:
        d = self.current
        if not d:
            return
        if self.scanning_letter == d.letter:
            self.scan_btn.setText("Cancel")
            self.scan_btn.glyph = GLYPH["cancel"]
            self.scan_btn.setEnabled(True)
        elif self.scanning_letter:
            self.scan_btn.setText(f"Scanning {self.scanning_letter}")
            self.scan_btn.glyph = GLYPH["search"]
            self.scan_btn.setEnabled(False)
        else:
            self.scan_btn.setText("Scan again" if d.letter in self.results else "Scan drive")
            self.scan_btn.glyph = GLYPH["refresh"] if d.letter in self.results else GLYPH["search"]
            self.scan_btn.setEnabled(not self.deleting)
        self.scan_btn.update()
        running_here = self.scanning_letter == d.letter or (self.bulk_running and self.bulk_letter == d.letter)
        self.progress.setVisible(running_here)
        self.progress_lbl.setVisible(running_here)
        self._update_bulk_bar()

    def _scan_clicked(self) -> None:
        if self.scanning_letter and self.current and self.scanning_letter == self.current.letter:
            self.cancel_event.set()
            self.progress_lbl.setText("Cancelling...")
            return
        self._start_scan()

    def _start_scan(self) -> None:
        d = self.current
        if not d or self.scanning_letter:
            return
        self.cancel_event = threading.Event()
        self.scanning_letter = d.letter
        self.results[d.letter] = []
        self.scan_state[d.letter] = "running"
        self._render_results(animate=False)
        self.progress.start()
        self.progress.set_value(0.02)
        self._update_scan_button()

        letter, deep, cancel = d.letter, not d.is_virtual, self.cancel_event

        def work() -> None:
            cancelled = False
            try:
                scanner.scan_drive(
                    letter, cancel,
                    on_progress=lambda msg, frac: self._emit_progress(letter, msg, frac),
                    on_item=lambda item: self._emit("scan_item", letter, item),
                    search_large_files=deep,
                )
            except Exception as exc:  # keep the app alive on unexpected errors
                self._emit("scan_progress", letter, f"Scan stopped: {exc}", 1.0)
            cancelled = cancel.is_set()
            self._emit("scan_done", letter, cancelled)

        threading.Thread(target=work, daemon=True).start()

    def _emit_progress(self, letter: str, msg: str, frac: float) -> None:
        now = time.monotonic()
        if frac >= 1.0 or now - self._last_progress > 0.08:
            self._last_progress = now
            self._emit("scan_progress", letter, msg, frac)

    def _on_scan_progress(self, letter: str, msg: str, frac: float) -> None:
        if self.current and self.current.letter == letter:
            fm = self.progress_lbl.fontMetrics()
            self.progress_lbl.setText(fm.elidedText(msg, Qt.TextElideMode.ElideMiddle,
                                                    max(200, self.progress_lbl.width())))
            self.progress.set_value(max(0.02, frac))

    def _on_scan_item(self, letter: str, item: scanner.ScanItem) -> None:
        self.results.setdefault(letter, []).append(item)
        if self.current and self.current.letter == letter:
            self._add_row(item, animate=True)
            self._update_totals()

    def _on_scan_done(self, letter: str, cancelled: bool) -> None:
        self.scanning_letter = None
        self.scan_state[letter] = "cancelled" if cancelled else "done"
        self.progress.stop()
        self._update_scan_button()
        if self.current and self.current.letter == letter:
            self._update_empty_state()
            items = self.results.get(letter, [])
            safe = sum(i.size for i in items if i.safety == scanner.SAFE)
            if cancelled:
                self.toast.show_message("Scan cancelled")
            else:
                self.toast.show_message(f"Scan complete  ·  {human_size(safe)} can be safely freed on {letter}")

    # ------------------------------------------------------------------ results list

    def _clear_rows(self) -> None:
        while self.results_box.count():
            w = self.results_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.rows.clear()
        self.headers.clear()

    def _render_results(self, animate: bool) -> None:
        self._clear_rows()
        for chip in self.chips.values():
            chip.reset()
        d = self.current
        if not d:
            return
        self._row_delay = 0
        for item in self.results.get(d.letter, []):
            self._add_row(item, animate=animate)
        self._update_totals()
        self._update_empty_state()

    def _add_row(self, item: scanner.ScanItem, animate: bool) -> None:
        header = self.headers.get(item.category)
        if header is None:
            header = CategoryHeader(item.category)
            self.headers[item.category] = header
            self.results_box.addWidget(header)
        row = ResultRow(item)
        row.open_requested.connect(self._open_item)
        row.delete_requested.connect(self._delete_row)
        # insert after the last row of the same category (keeps groups together)
        idx = self.results_box.indexOf(header) + 1
        while idx < self.results_box.count():
            w = self.results_box.itemAt(idx).widget()
            if isinstance(w, ResultRow) and w.item.category == item.category:
                idx += 1
            else:
                break
        self.results_box.insertWidget(idx, row)
        self.rows.append(row)
        visible = self.filter == "all" or item.safety == self.filter
        row.setVisible(visible)
        if animate and visible:
            delay = min(self._row_delay, 600)
            self._row_delay += 45
            QTimer.singleShot(1200, self, lambda: setattr(self, "_row_delay", 0))
            fade_in(row, 420, delay=delay, slide_layout=row.row_layout, slide=36)
        self._update_headers()
        self.empty.hide()

    def _update_headers(self) -> None:
        for name, header in self.headers.items():
            rows = [r for r in self.rows if r.item.category == name
                    and (self.filter == "all" or r.item.safety == self.filter)]
            header.setVisible(bool(rows))
            header.set_total(sum(r.item.size for r in rows))

    def _update_totals(self) -> None:
        d = self.current
        items = self.results.get(d.letter, []) if d else []
        dl = os.path.normcase(scanner.downloads_folder()) + os.sep

        def total(level: str | None) -> tuple[int, int]:
            sel = [i for i in items if level is None or i.safety == level]
            # large files that live inside Downloads are already part of the Downloads total
            size = sum(i.size for i in sel if not (i.category == "Large files"
                                                   and os.path.normcase(i.path).startswith(dl)
                                                   and any(x.category == "Your files" for x in sel)))
            return size, len(sel)

        self.chips["all"].set_amount(*total(None))
        for level in (scanner.SAFE, scanner.REVIEW, scanner.PERSONAL):
            self.chips[level].set_amount(*total(level))
        if d and d.letter in self.results:
            self.lbl_freeable.setText(human_size(total(scanner.SAFE)[0]))
        else:
            self.lbl_freeable.setText("Scan to see")
        self._update_bulk_bar()

    def _update_empty_state(self) -> None:
        d = self.current
        if not d:
            return
        items = self.results.get(d.letter)
        state = self.scan_state.get(d.letter)
        visible = [r for r in self.rows if not r.isHidden()]
        if self.scanning_letter == d.letter and not items:
            text = "Scanning..."
        elif items is None:
            text = "Press  Scan drive  to find files you can remove from this drive."
        elif not items:
            text = ("Nothing to clean here. This drive is already tidy." if state == "done"
                    else "Scan cancelled before anything was found.")
        elif not visible:
            text = "Nothing in this group. Choose another filter above."
        else:
            self.empty.hide()
            return
        self.empty.setText(text)
        self.empty.show()

    def _set_filter(self, key: str) -> None:
        self.filter = key
        delay = 0
        for r in self.rows:
            show = key == "all" or r.item.safety == key
            was_hidden = r.isHidden()
            r.setVisible(show)
            if show and was_hidden:
                fade_in(r, 320, delay=min(delay, 400), slide_layout=r.row_layout, slide=24)
                delay += 30
        self._update_headers()
        self._update_empty_state()
        self._update_bulk_bar(animate=True)

    def _open_item(self, item: scanner.ScanItem) -> None:
        ok = winapi.open_in_explorer(item.path, select=item.select)
        if ok:
            if item.category == "Recycle Bin":
                self.toast.show_message("Recycle Bin opened  ·  use 'Empty Recycle Bin' to free the space")
            else:
                self.toast.show_message(f"Opened in File Explorer  ·  {item.title}")
        else:
            self.toast.show_message("That location no longer exists. Try scanning again.")

    # ------------------------------------------------------------------ deleting

    def _confirm_delete(self, item: scanner.ScanItem) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Warning)
        size = human_size(item.size)
        if item.action == "empty_recycle":
            box.setText(f"Empty the Recycle Bin on {self.current.letter}?")
            info = (f"{item.count:,} items ({size}) will be permanently deleted.\n\n"
                    "This can't be undone.")
            ok_text = "Empty Recycle Bin"
        elif item.action == "recycle_file":
            box.setText(f"Move \u201c{os.path.basename(item.path)}\u201d to the Recycle Bin?")
            info = (f"{size}\n{item.path}\n\nYou can restore it from the Recycle Bin. The space is freed "
                    "when you empty the Recycle Bin.")
            ok_text = "Move to Recycle Bin"
        else:
            box.setText(f"Delete the files in \u201c{item.title}\u201d?")
            info = (f"About {size} in {item.count:,} files will be permanently deleted from:\n{item.path}\n\n"
                    "The folder itself stays, and files that are in use are skipped.")
            if item.min_age_hours:
                info += f" Files changed in the last {item.min_age_hours:.0f} hours are kept."
            if item.safety == scanner.SAFE:
                info += "\n\nApps recreate these files automatically when they need them."
            else:
                info += f"\n\nReview first: {item.description}"
            if item.category == "Browser cache":
                info += "\n\nTip: close the browser first so more files can be removed."
            ok_text = "Delete files"
        box.setInformativeText(info)
        yes = box.addButton(ok_text, QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is yes

    def _delete_row(self, row: ResultRow) -> None:
        item = row.item
        letter = self.current.letter if self.current else ""
        if self.deleting:
            self.toast.show_message("Please wait for the current deletion to finish.")
            return
        if self.scanning_letter:
            self.toast.show_message("Please wait for the scan to finish first.")
            return
        if not self._confirm_delete(item):
            return
        self.deleting = True
        self._update_scan_button()
        row.set_busy("Deleting...")
        hwnd = int(self.winId())

        if item.action in ("recycle_file", "empty_recycle"):
            # Shell operations run on the UI thread so Windows can show its own dialogs.
            try:
                if item.action == "recycle_file":
                    res = cleaner.recycle_file(item, hwnd)
                    remaining = (0, 0) if res.deleted else (item.size, item.count)
                else:
                    res = cleaner.empty_recycle_bin(letter, hwnd)
                    remaining = winapi.recycle_bin_info(letter)
                self._on_delete_done(letter, item, row, res, remaining)
            except cleaner.DeleteRefused as exc:
                self._on_delete_done(letter, item, row, None, str(exc))
            except OSError as exc:
                self._on_delete_done(letter, item, row, None, f"Could not delete: {exc.strerror or exc}")
            return

        self.delete_cancel = cancel = threading.Event()

        def work() -> None:
            try:
                res = cleaner.purge_folder(
                    item, cancel, lambda freed, n: self._emit("delete_progress", row, freed, n))
                size, count, _ = scanner.folder_size(item.path, threading.Event(), item.pattern,
                                                     recursive=item.pattern is None)
                self._emit("delete_done", letter, item, row, res, (size, count))
            except cleaner.DeleteRefused as exc:
                self._emit("delete_done", letter, item, row, None, str(exc))
            except Exception as exc:  # never crash the UI
                self._emit("delete_done", letter, item, row, None, f"Could not delete: {exc}")

        threading.Thread(target=work, daemon=True).start()

    def _on_delete_progress(self, row: ResultRow, freed: int, deleted: int) -> None:
        try:
            row.set_busy(f"Freed {human_size(freed)}")
        except RuntimeError:
            pass  # the row was removed (e.g. another drive was selected)

    def _on_delete_done(self, letter: str, item: scanner.ScanItem, row: ResultRow,
                        res: cleaner.DeleteResult | None, remaining) -> None:
        self.deleting = False
        self._update_scan_button()
        self._apply_delete_result(letter, item, row, res, remaining)
        if res is None:
            self.toast.show_message(str(remaining))
            return
        verb = "Moved to Recycle Bin" if res.recycled else "Freed"
        if res.recycled and not res.deleted:
            msg = "The file was not moved. It may be open in another app."
        elif res.deleted == 0 and res.freed == 0:
            msg = "Nothing could be deleted - the files are in use or need administrator rights."
        else:
            msg = f"{verb} {human_size(res.freed)}"
            if res.skipped:
                msg += f"  ·  {res.skipped:,} file{'s' if res.skipped != 1 else ''} skipped (in use or protected)"
        self.toast.show_message(msg, 4200)

    def _apply_delete_result(self, letter: str, item: scanner.ScanItem, row: ResultRow,
                             res: cleaner.DeleteResult | None, remaining) -> None:
        """Update the row, the stored results and the totals after one item was deleted."""
        try:
            row.isVisible()
            row_alive = True
        except RuntimeError:
            row_alive = False

        if res is None:  # refused or failed
            if row_alive:
                row.set_busy(None)
                row.update_item(item.size, item.count)
            return

        size, count = remaining
        gone = size < scanner.MIN_ITEM_SIZE and item.action != "empty_recycle" or size == 0
        if gone:
            items = self.results.get(letter, [])
            if item in items:
                items.remove(item)
        else:
            item.size, item.count = size, count

        if row_alive:
            if gone:
                def removed() -> None:
                    if row in self.rows:
                        self.rows.remove(row)
                    self._update_headers()
                    self._update_empty_state()
                row.collapse(removed)
            else:
                row.set_busy(None)
                row.update_item(size, count)
        self._update_totals()
        self._refresh_usage()

    # ------------------------------------------------------------------ delete all (safe items)

    def _safe_bulk_rows(self) -> list[ResultRow]:
        return [r for r in self.rows if r.item.safety == scanner.SAFE and r.item.action != "none"]

    def _update_bulk_bar(self, animate: bool = False) -> None:
        d = self.current
        rows = self._safe_bulk_rows()
        running_here = self.bulk_running and d is not None and self.bulk_letter == d.letter
        show = (self.filter == scanner.SAFE and d is not None and d.letter in self.results
                and (bool(rows) or running_here))
        was_hidden = self.bulk_bar.isHidden()
        self.bulk_bar.setVisible(show)
        if not show:
            return
        if animate and was_hidden:
            fade_in(self.bulk_bar, 380)
        if running_here:
            self.bulk_title.setText("Deleting safe items...")
            self.bulk_btn.setText("Stop")
            self.bulk_btn.glyph = GLYPH["cancel"]
            self.bulk_btn.setEnabled(True)
        elif self.scanning_letter:
            self.bulk_title.setText("Scan in progress...")
            self.bulk_btn.setText("Delete all")
            self.bulk_btn.glyph = GLYPH["clean"]
            self.bulk_btn.setEnabled(False)
        else:
            size = sum(r.item.size for r in rows)
            self.bulk_title.setText(f"Delete all {len(rows)} safe item{'s' if len(rows) != 1 else ''}"
                                    f"  ·  {human_size(size)}")
            self.bulk_btn.setText("Delete all")
            self.bulk_btn.glyph = GLYPH["clean"]
            self.bulk_btn.setEnabled(not self.deleting)
        self.bulk_btn.update()

    def _confirm_bulk(self, rows: list[ResultRow]) -> tuple[bool, bool]:
        """Ask before deleting. Returns (confirmed, include_recycle_bin)."""
        from PySide6.QtWidgets import QCheckBox

        folders = [r for r in rows if r.item.action == "purge"]
        files = [r for r in rows if r.item.action == "recycle_file"]
        bins = [r for r in rows if r.item.action == "empty_recycle"]
        total = sum(r.item.size for r in rows)
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"Delete all {len(rows)} safe items on {self.current.letter}?")
        lines = [f"About {human_size(total)} will be freed:", ""]
        if folders:
            lines.append(f"\u2022 {len(folders)} cache and temp folders: their files are permanently deleted "
                         f"({human_size(sum(r.item.size for r in folders))}). The folders themselves stay.")
        if files:
            lines.append(f"\u2022 {len(files)} file{'s' if len(files) != 1 else ''} moved to the Recycle Bin "
                         f"({human_size(sum(r.item.size for r in files))}).")
        if bins:
            lines.append(f"\u2022 Recycle Bin: {bins[0].item.count:,} items permanently deleted "
                         f"({human_size(bins[0].item.size)}). This can't be undone.")
        lines += ["", "Files in use are skipped, and temp files changed in the last 24 hours are kept. "
                      "Apps recreate caches when they need them. Your personal files are not included.",
                  "", "Tip: close your web browsers first so their caches can be cleared."]
        box.setInformativeText("\n".join(lines))
        check = None
        if bins:
            check = QCheckBox("Also empty the Recycle Bin")
            check.setChecked(True)
            box.setCheckBox(check)
        yes = box.addButton("Delete all", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is yes, bool(check and check.isChecked())

    def _bulk_clicked(self) -> None:
        if self.bulk_running:
            self.delete_cancel.set()
            self.bulk_title.setText("Stopping after the current item...")
            self.bulk_btn.setEnabled(False)
            return
        if self.deleting:
            self.toast.show_message("Please wait for the current deletion to finish.")
            return
        if self.scanning_letter or not self.current:
            self.toast.show_message("Please wait for the scan to finish first.")
            return
        rows = self._safe_bulk_rows()
        if not rows:
            return
        ok, include_bin = self._confirm_bulk(rows)
        if not ok:
            return
        if not include_bin:
            rows = [r for r in rows if r.item.action != "empty_recycle"]
            if not rows:
                return

        letter = self.current.letter
        self.deleting = True
        self.bulk_running = True
        self.bulk_letter = letter
        self.bulk_rows = rows
        self.bulk_totals = cleaner.DeleteResult()
        self.bulk_failed = 0
        self.delete_cancel = cancel = threading.Event()
        for r in rows:
            r.set_busy("Waiting...")
        self.progress.start()
        self.progress.set_value(0.02)
        self.progress_lbl.setText("Preparing...")
        self._update_scan_button()
        self._update_bulk_bar()

        # Shell operations (Recycle Bin) run on the UI thread so Windows can show its own dialogs.
        hwnd = int(self.winId())
        for r in [r for r in rows if r.item.action in ("recycle_file", "empty_recycle")]:
            item = r.item
            r.set_busy("Deleting...")
            try:
                if item.action == "recycle_file":
                    res = cleaner.recycle_file(item, hwnd)
                    remaining = (0, 0) if res.deleted else (item.size, item.count)
                else:
                    res = cleaner.empty_recycle_bin(letter, hwnd)
                    remaining = winapi.recycle_bin_info(letter)
                self._on_bulk_item(letter, item, r, res, remaining)
            except (cleaner.DeleteRefused, OSError) as exc:
                self._on_bulk_item(letter, item, r, None, str(exc))

        jobs = [(r.item, r) for r in rows if r.item.action == "purge"]

        def work() -> None:
            stopped = False
            for i, (item, row) in enumerate(jobs):
                if cancel.is_set():
                    stopped = True
                    break
                self._emit("bulk_progress", letter, i, len(jobs), item.title, row)
                try:
                    res = cleaner.purge_folder(item, cancel)
                    size, count, _ = scanner.folder_size(item.path, threading.Event(), item.pattern,
                                                         recursive=item.pattern is None)
                    self._emit("bulk_item", letter, item, row, res, (size, count))
                except Exception as exc:  # refused or failed: report and continue with the next
                    self._emit("bulk_item", letter, item, row, None, str(exc))
            self._emit("bulk_done", letter, stopped or cancel.is_set())

        threading.Thread(target=work, daemon=True).start()

    def _on_bulk_progress(self, letter: str, index: int, total: int, title: str, row: ResultRow) -> None:
        try:
            row.set_busy("Deleting...")
        except RuntimeError:
            pass
        if self.current and self.current.letter == letter:
            self.progress.set_value(max(0.02, index / max(1, total)))
            self.progress_lbl.setText(f"Deleting {index + 1} of {total}  ·  {title}")

    def _on_bulk_item(self, letter: str, item: scanner.ScanItem, row: ResultRow,
                      res: cleaner.DeleteResult | None, remaining) -> None:
        if res is None:
            self.bulk_failed += 1
        else:
            t = self.bulk_totals
            t.freed += res.freed
            t.deleted += res.deleted
            t.skipped += res.skipped
        self._apply_delete_result(letter, item, row, res, remaining)

    def _on_bulk_done(self, letter: str, stopped: bool) -> None:
        self.deleting = False
        self.bulk_running = False
        self.progress.set_value(1.0)
        self.progress.stop()
        for r in self.bulk_rows:  # rows that were never reached (stopped early)
            try:
                if r.count_lbl.text() in ("Waiting...", "Deleting..."):
                    r.set_busy(None)
                    r.update_item(r.item.size, r.item.count)
            except RuntimeError:
                pass
        self.bulk_rows = []
        self._update_scan_button()
        self._update_totals()
        self._update_empty_state()
        t = self.bulk_totals
        msg = ("Stopped  ·  " if stopped else "Done  ·  ") + f"freed {human_size(t.freed)}"
        if t.skipped:
            msg += f"  ·  {t.skipped:,} files skipped (in use or protected)"
        if self.bulk_failed:
            msg += f"  ·  {self.bulk_failed} location{'s' if self.bulk_failed != 1 else ''} could not be cleaned"
        self.toast.show_message(msg, 5200)

    # ------------------------------------------------------------------ windows tools

    def _open_cleanmgr(self) -> None:
        letter = self.current.letter if self.current else "C:"
        try:
            winapi.launch_windows_tool("cleanmgr.exe", ["/d", letter[0]])
        except OSError:
            self.toast.show_message("Windows Disk Cleanup is not available on this PC.")

    def _restart_admin(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("Restart Disk Cleaner as administrator?")
        box.setInformativeText("This is optional. It lets the app measure protected folders completely "
                               "and read wear counters on SATA drives. It also lets Delete clear "
                               "protected folders such as Windows Temp.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() == QMessageBox.StandardButton.Yes:
            if winapi.relaunch_as_admin():
                self.close()
            else:
                self.toast.show_message("Administrator restart was cancelled.")

    # ------------------------------------------------------------------ window

    def showEvent(self, e) -> None:
        super().showEvent(e)
        winapi.enable_dark_title_bar(int(self.winId()))

    def closeEvent(self, e) -> None:
        self.cancel_event.set()
        self.delete_cancel.set()
        super().closeEvent(e)
