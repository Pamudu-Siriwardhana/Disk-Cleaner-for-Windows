"""Disk Cleaner for Windows - entry point."""
from __future__ import annotations

import ctypes
import os
import sys
import traceback


def _show_fatal(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "Disk Cleaner for Windows", 0x10)
    except Exception:
        print(message, file=sys.stderr)


def main() -> int:
    if sys.platform != "win32":
        print("Disk Cleaner for Windows only runs on Windows.")
        return 1

    # Own taskbar identity so Windows shows our icon instead of Python's.
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DiskCleanerForWindows.App.1")
    except Exception:
        pass

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QGuiApplication, QPalette
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Disk Cleaner for Windows")
    app.setStyle("Fusion")

    from disk_cleaner.ui import theme as T
    from disk_cleaner.ui.main_window import MainWindow

    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(T.NAVY_950))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(T.WHITE))
    pal.setColor(QPalette.ColorRole.Base, QColor(T.BG))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(T.NAVY_900))
    pal.setColor(QPalette.ColorRole.Text, QColor(T.WHITE))
    pal.setColor(QPalette.ColorRole.Button, QColor(T.NAVY_800))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(T.WHITE))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(T.NAVY_600))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(T.WHITE))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(T.NAVY_900))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(T.WHITE))
    app.setPalette(pal)
    app.setStyleSheet(T.STYLE_SHEET)

    def excepthook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        _show_fatal("An unexpected error occurred. No files were changed.\n\n" + text[-1500:])

    sys.excepthook = excepthook

    window = MainWindow()
    window.show()

    shot = os.environ.get("DISK_CLEANER_SCREENSHOT")  # developer aid: save a screenshot and quit
    if shot:
        from PySide6.QtCore import QTimer
        delay = int(os.environ.get("DISK_CLEANER_SCREENSHOT_DELAY", "4000"))

        def grab():
            from PySide6.QtWidgets import QScrollArea
            window.grab().save(shot)
            areas = window.findChildren(QScrollArea)
            if areas:
                page = max(areas, key=lambda a: a.width()).widget()
                page.grab().save(shot.replace(".png", "_page.png"))
            window.cancel_event.set()
            app.quit()

        flt = os.environ.get("DISK_CLEANER_SCREENSHOT_FILTER")  # e.g. "safe"
        if flt in getattr(window, "chips", {}):
            QTimer.singleShot(max(0, delay - 1500), window.chips[flt].click)
        QTimer.singleShot(delay, grab)
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        _show_fatal("Disk Cleaner could not start.\n\n" + traceback.format_exc()[-1500:])
        sys.exit(1)
