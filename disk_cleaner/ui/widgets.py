"""Custom painted, animated widgets."""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import theme as T

ICON_FONT = "Segoe MDL2 Assets"   # present on every Windows 10 / 11 install
GLYPH = {
    "drive": "\uEDA2", "refresh": "\uE72C", "search": "\uE721", "shield": "\uEA18",
    "settings": "\uE713", "info": "\uE946", "warning": "\uE7BA", "folder": "\uE8B7",
    "open": "\uED25", "cancel": "\uE711", "check": "\uE73E", "clean": "\uE74D",
    "recycle": "\uE74D", "temp": "\uE7B8", "cache": "\uE81E", "crash": "\uE7BA",
    "update": "\uE895", "code": "\uE943", "user": "\uE77B", "globe": "\uE774",
    "file": "\uE7C3", "heart": "\uEB51", "chart": "\uE9D2",
}


def icon_font(size: float) -> QFont:
    f = QFont(ICON_FONT)
    f.setPointSizeF(size)
    return f


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def fade_in(widget: QWidget, duration: int = 450, delay: int = 0,
            slide_layout: QHBoxLayout | QVBoxLayout | None = None, slide: int = 0) -> None:
    """Fade a widget in (and optionally slide its content), then drop the effect."""
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    base_margins = slide_layout.contentsMargins() if slide_layout else None

    anim = QVariantAnimation(widget)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setDuration(duration)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def step(v: float) -> None:
        try:
            effect.setOpacity(v)
        except RuntimeError:
            return
        if slide_layout and base_margins is not None:
            off = round(slide * (1 - v))
            slide_layout.setContentsMargins(base_margins.left() + off, base_margins.top(),
                                            base_margins.right() - min(off, base_margins.right()),
                                            base_margins.bottom())

    def done() -> None:
        try:
            widget.setGraphicsEffect(None)
        except RuntimeError:
            pass

    anim.valueChanged.connect(step)
    anim.finished.connect(done)
    if delay:
        QTimer.singleShot(delay, widget, lambda: anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped))
    else:
        anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)


class HoverMixin:
    """Gives a widget an animated 0..1 `_hover` value."""

    def _init_hover(self, duration: int = 180) -> None:
        self._hover = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(duration)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_value)

    def _on_hover_value(self, v: float) -> None:
        self._hover = v
        self.update()

    def _animate_hover(self, target: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()


# --------------------------------------------------------------------------- Gauge

class Gauge(QWidget):
    """Animated arc gauge. Value is a fraction 0..1."""

    def __init__(self, span: float = 270, thickness: int = 12, parent: QWidget | None = None):
        super().__init__(parent)
        self.span = span
        self.thickness = thickness
        self._value = 0.0
        self.text_fn: Callable[[float], str] = lambda v: f"{v * 100:.0f}%"
        self.sub_text = ""
        self.color_fn: Callable[[float], tuple[str, str]] = lambda v: (T.NAVY_600, T.NAVY_400)
        self.markers: list[tuple[float, str]] = []
        self.na_text: str | None = None
        self._loading = False
        self._spin = 0.0
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(16)
        self._spin_timer.timeout.connect(self._tick)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(1200)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_display)
        self.setMinimumSize(150, 150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(170)

    def _set_display(self, v: float) -> None:
        self._value = v
        self.update()

    def _tick(self) -> None:
        self._spin = (self._spin + 4.5) % 360
        self.update()

    def set_loading(self, loading: bool) -> None:
        self._loading = loading
        if loading:
            self._spin_timer.start()
        else:
            self._spin_timer.stop()
        self.update()

    def set_value(self, value: float | None, from_zero: bool = False, duration: int = 1200) -> None:
        self.set_loading(False)
        if value is None:
            self._anim.stop()
            self._value = 0.0
            self.update()
            return
        self.na_text = None
        value = max(0.0, min(1.0, value))
        self._anim.stop()
        self._anim.setDuration(duration)
        self._anim.setStartValue(0.0 if from_zero else self._value)
        self._anim.setEndValue(value)
        self._anim.start()

    def sizeHint(self) -> QSize:
        return QSize(180, 170)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 8
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        arc = rect.adjusted(self.thickness, self.thickness, -self.thickness, -self.thickness)
        start = 90 + self.span / 2  # degrees, counter-clockwise from 3 o'clock

        # soft background glow
        glow = QRadialGradient(rect.center(), side / 2)
        glow.setColorAt(0.0, T.qc(T.NAVY_700, 70))
        glow.setColorAt(1.0, T.qc(T.NAVY_700, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(rect)

        # track
        pen = QPen(T.qc(T.GRAY_700), self.thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc, int(start * 16), int(-self.span * 16))

        # threshold markers
        for frac, color in self.markers:
            ang = math.radians(start - self.span * frac)
            r_out = arc.width() / 2 + self.thickness * 0.9
            r_in = arc.width() / 2 + self.thickness * 0.55
            c = arc.center()
            p.setPen(QPen(T.qc(color), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(c.x() + r_in * math.cos(ang), c.y() - r_in * math.sin(ang)),
                       QPointF(c.x() + r_out * math.cos(ang), c.y() - r_out * math.sin(ang)))

        if self._loading:
            pen = QPen(T.qc(T.NAVY_400), self.thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(arc, int(-self._spin * 16), int(-70 * 16))
        elif self._value > 0.001:
            c1, c2 = self.color_fn(self._value)
            grad = QLinearGradient(arc.bottomLeft(), arc.topRight())
            grad.setColorAt(0.0, T.qc(c1))
            grad.setColorAt(1.0, T.qc(c2))
            # outer glow
            glow_pen = QPen(QBrush(T.qc(c2, 45)), self.thickness + 8, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap)
            p.setPen(glow_pen)
            span = self.span * self._value
            p.drawArc(arc, int(start * 16), int(-span * 16))
            p.setPen(QPen(QBrush(grad), self.thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc, int(start * 16), int(-span * 16))
            # leading dot
            ang = math.radians(start - span)
            r = arc.width() / 2
            c = arc.center()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(T.qc(T.WHITE))
            p.drawEllipse(QPointF(c.x() + r * math.cos(ang), c.y() - r * math.sin(ang)),
                          self.thickness * 0.28, self.thickness * 0.28)

        # centre text
        p.setPen(T.qc(T.WHITE))
        big = T.font(max(14.0, side / 8.2), QFont.Weight.DemiBold)
        p.setFont(big)
        if self._loading:
            text = "..."
        elif self.na_text is not None:
            text = self.na_text
        else:
            text = self.text_fn(self._value)
        text_rect = QRectF(rect.left(), rect.center().y() - side * 0.17, rect.width(), side * 0.26)
        p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
        if self.sub_text:
            p.setPen(T.qc(T.GRAY_400))
            p.setFont(T.font(max(7.5, side / 19)))
            sub_rect = QRectF(rect.left(), rect.center().y() + side * 0.09, rect.width(), side * 0.14)
            p.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, self.sub_text)
        p.end()


# --------------------------------------------------------------------------- Card

class Card(QFrame, HoverMixin):
    """Rounded navy panel with an animated border on hover."""

    def __init__(self, title: str = "", glyph: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_hover(260)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(20, 16, 20, 18)
        self.outer.setSpacing(10)
        if title:
            row = QHBoxLayout()
            row.setSpacing(8)
            if glyph:
                g = QLabel(GLYPH.get(glyph, glyph))
                g.setFont(icon_font(10))
                g.setStyleSheet(f"color: {T.NAVY_400};")
                row.addWidget(g)
            lbl = QLabel(title.upper())
            lbl.setProperty("role", "caption")
            lbl.setFont(T.font(8.5, QFont.Weight.DemiBold))
            row.addWidget(lbl)
            row.addStretch(1)
            self.title_row = row
            self.outer.addLayout(row)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        self.outer.addLayout(self.body, 1)

    def enterEvent(self, e) -> None:
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0.0, T.mix(T.NAVY_900, T.NAVY_800, self._hover * 0.5))
        grad.setColorAt(1.0, T.qc("#0A1330"))
        p.setBrush(grad)
        p.setPen(QPen(T.mix(T.qc(T.GRAY_800), T.qc(T.NAVY_500), self._hover), 1))
        p.drawRoundedRect(r, 14, 14)
        # subtle top highlight line
        p.setPen(QPen(T.qc(T.WHITE, int(14 + 18 * self._hover)), 1))
        p.drawLine(QPointF(r.left() + 16, r.top() + 0.5), QPointF(r.right() - 16, r.top() + 0.5))
        p.end()


# --------------------------------------------------------------------------- Buttons

class AnimButton(QPushButton, HoverMixin):
    """Push button with animated hover colour. Variants: primary, ghost, subtle."""

    def __init__(self, text: str = "", glyph: str | None = None, variant: str = "primary",
                 parent: QWidget | None = None):
        super().__init__(text, parent)
        self._init_hover()
        self.glyph = GLYPH.get(glyph, glyph) if glyph else None
        self.variant = variant
        self.align_left = False
        self._press = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFont(T.font(9.5, QFont.Weight.DemiBold if variant == "primary" else QFont.Weight.Medium))
        self.setMinimumHeight(36 if variant != "subtle" else 32)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        w = fm.horizontalAdvance(self.text()) + 36 + (24 if self.glyph else 0)
        return QSize(w, 38 if self.variant != "subtle" else 32)

    def enterEvent(self, e) -> None:
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        self._press = 1.0
        self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._press = 0.0
        self.update()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self._press:
            r.adjust(1, 1, -1, -1)
        h = self._hover
        enabled = self.isEnabled()
        if self.variant == "primary":
            grad = QLinearGradient(r.topLeft(), r.bottomRight())
            grad.setColorAt(0.0, T.mix(T.NAVY_600, T.NAVY_500, h))
            grad.setColorAt(1.0, T.mix(T.NAVY_700, T.NAVY_600, h))
            p.setBrush(grad if enabled else QBrush(T.qc(T.GRAY_700)))
            p.setPen(QPen(T.mix(T.qc(T.NAVY_500), T.qc(T.NAVY_400), h), 1))
            text_color = T.qc(T.WHITE if enabled else T.GRAY_400)
        elif self.variant == "ghost":
            p.setBrush(T.mix(T.qc(T.NAVY_900, 0), T.qc(T.NAVY_800), h))
            p.setPen(QPen(T.mix(T.qc(T.GRAY_700), T.qc(T.NAVY_400), h), 1))
            text_color = T.mix(T.GRAY_200, T.WHITE, h) if enabled else T.qc(T.GRAY_500)
        elif self.variant == "danger":
            p.setBrush(T.mix(T.qc(T.BAD, 0), T.qc(T.BAD, 45), h) if enabled else QBrush(Qt.BrushStyle.NoBrush))
            p.setPen(QPen(T.mix(T.qc(T.GRAY_700), T.qc(T.BAD), h) if enabled else T.qc(T.GRAY_800), 1))
            text_color = T.mix(T.GRAY_200, T.WHITE, h) if enabled else T.qc(T.GRAY_600)
        else:  # subtle
            p.setBrush(T.mix(T.qc(T.NAVY_800, 0), T.qc(T.NAVY_800, 220), h))
            p.setPen(Qt.PenStyle.NoPen)
            text_color = T.mix(T.GRAY_300, T.WHITE, h) if enabled else T.qc(T.GRAY_500)
        radius = min(10.0, r.height() / 2)
        p.drawRoundedRect(r, radius, radius)

        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(self.text())
        glyph_w = 22 if self.glyph else 0
        x = r.left() + 12 if self.align_left else r.center().x() - (text_w + glyph_w) / 2
        if self.glyph:
            p.setFont(icon_font(self.font().pointSizeF()))
            p.setPen(text_color)
            p.drawText(QRectF(x, r.top(), 18, r.height()), Qt.AlignmentFlag.AlignVCenter, self.glyph)
        p.setFont(self.font())
        p.setPen(text_color)
        p.drawText(QRectF(x + glyph_w, r.top(), text_w + 2, r.height()),
                   Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


# --------------------------------------------------------------------------- Drive list item

class DriveButton(QAbstractButton, HoverMixin):
    def __init__(self, drive, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_hover()
        self.drive = drive
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(70)
        self._fill = 0.0
        self._checked_v = 0.0
        self._check_anim = QVariantAnimation(self)
        self._check_anim.setDuration(260)
        self._check_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._check_anim.valueChanged.connect(lambda v: (setattr(self, "_checked_v", v), self.update()))
        self.toggled.connect(self._on_toggled)
        self._fill_anim = QVariantAnimation(self)
        self._fill_anim.setDuration(1100)
        self._fill_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fill_anim.valueChanged.connect(lambda v: (setattr(self, "_fill", v), self.update()))

    def animate_fill(self, delay: int = 0) -> None:
        self._fill_anim.stop()
        self._fill_anim.setStartValue(self._fill)
        self._fill_anim.setEndValue(self.drive.used_pct / 100)
        QTimer.singleShot(delay, self, self._fill_anim.start)

    def _on_toggled(self, on: bool) -> None:
        self._check_anim.stop()
        self._check_anim.setStartValue(self._checked_v)
        self._check_anim.setEndValue(1.0 if on else 0.0)
        self._check_anim.start()

    def enterEvent(self, e) -> None:
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        c = self._checked_v
        bg = T.mix(T.qc(T.NAVY_800, 0), T.qc(T.NAVY_800, 150), self._hover)
        bg = T.mix(bg, T.qc(T.NAVY_800), c)
        p.setPen(QPen(T.mix(T.qc(T.NAVY_600, 0), T.qc(T.NAVY_600), c), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 10, 10)
        # accent bar
        if c > 0.01:
            bar_h = (r.height() - 24) * c
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(T.qc(T.NAVY_400))
            p.drawRoundedRect(QRectF(r.left() + 3, r.center().y() - bar_h / 2, 3, bar_h), 1.5, 1.5)

        # icon
        p.setFont(icon_font(17))
        p.setPen(T.mix(T.GRAY_400, T.WHITE, max(c, self._hover)))
        p.drawText(QRectF(r.left() + 14, r.top(), 30, r.height() - 14), Qt.AlignmentFlag.AlignVCenter,
                   GLYPH["drive"])

        x = r.left() + 52
        d = self.drive
        p.setFont(T.font(10, QFont.Weight.DemiBold))
        p.setPen(T.qc(T.WHITE))
        name = QFontMetrics(p.font()).elidedText(d.display_name, Qt.TextElideMode.ElideMiddle,
                                                 int(r.right() - x - 10))
        p.drawText(QRectF(x, r.top() + 9, r.right() - x - 8, 20), Qt.AlignmentFlag.AlignLeft, name)
        p.setFont(T.font(8.2))
        p.setPen(T.qc(T.GRAY_400))
        p.drawText(QRectF(x, r.top() + 29, r.right() - x - 8, 16), Qt.AlignmentFlag.AlignLeft,
                   f"{human_size(d.free)} free of {human_size(d.total)}")
        # usage bar
        bar = QRectF(x, r.bottom() - 15, r.right() - x - 12, 5)
        p.setBrush(T.qc(T.GRAY_700))
        p.drawRoundedRect(bar, 2.5, 2.5)
        fill = QRectF(bar.left(), bar.top(), bar.width() * self._fill, bar.height())
        color = T.CAUTION if d.used_pct >= 90 else T.NAVY_400
        grad = QLinearGradient(fill.topLeft(), fill.topRight())
        grad.setColorAt(0, T.qc(T.NAVY_600))
        grad.setColorAt(1, T.qc(color))
        p.setBrush(grad)
        p.drawRoundedRect(fill, 2.5, 2.5)
        p.end()


# --------------------------------------------------------------------------- Progress bar

class ShimmerBar(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self._value = 0.0
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(400)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_value", v), self.update()))

    def _tick(self) -> None:
        self._phase = (self._phase + 0.012) % 1.4
        self.update()

    def start(self) -> None:
        self._value = 0.0
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def set_value(self, v: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(max(self._value, min(1.0, v)))
        self._anim.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qc(T.GRAY_800))
        p.drawRoundedRect(r, 3, 3)
        fill = QRectF(r.left(), r.top(), r.width() * self._value, r.height())
        grad = QLinearGradient(fill.topLeft(), fill.topRight())
        grad.setColorAt(0, T.qc(T.NAVY_600))
        grad.setColorAt(1, T.qc(T.NAVY_400))
        p.setBrush(grad)
        p.drawRoundedRect(fill, 3, 3)
        # moving shine
        if fill.width() > 4:
            x = fill.left() + (self._phase - 0.2) * fill.width()
            shine = QLinearGradient(QPointF(x - 60, 0), QPointF(x + 60, 0))
            shine.setColorAt(0, T.qc(T.WHITE, 0))
            shine.setColorAt(0.5, T.qc(T.WHITE, 120))
            shine.setColorAt(1, T.qc(T.WHITE, 0))
            p.setClipRect(fill)
            p.setBrush(shine)
            p.drawRoundedRect(fill, 3, 3)
        p.end()


# --------------------------------------------------------------------------- Pulse dot

class PulseDot(QWidget):
    """Small 'live' indicator that pulses."""

    def __init__(self, color: str = T.NAVY_400, parent: QWidget | None = None):
        super().__init__(parent)
        self.color = color
        self.setFixedSize(14, 14)
        self._t = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._t = (self._t + 0.025) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qc(self.color, int(150 * (1 - self._t))))
        p.drawEllipse(c, 2.5 + 4.5 * self._t, 2.5 + 4.5 * self._t)
        p.setBrush(T.qc(self.color))
        p.drawEllipse(c, 3, 3)
        p.end()


# --------------------------------------------------------------------------- Sparkline

class Sparkline(QWidget):
    """Smoothly scrolling line chart of recent readings (temperature history)."""

    def __init__(self, capacity: int = 40, parent: QWidget | None = None):
        super().__init__(parent)
        self.capacity = capacity
        self.values: list[float] = []
        self.suffix = "°C"
        self.setFixedHeight(64)
        self._shift = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(600)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_shift", v), self.update()))

    def clear(self) -> None:
        self.values = []
        self.update()

    def add(self, value: float) -> None:
        self.values.append(value)
        self.values = self.values[-self.capacity:]
        self._anim.stop()
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 14, -2, -4)
        p.setPen(T.qc(T.GRAY_500))
        p.setFont(T.font(7.5))
        p.drawText(QRectF(r.left(), 0, r.width(), 12), Qt.AlignmentFlag.AlignLeft, "LAST 2 MINUTES")
        if len(self.values) < 2:
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Collecting readings...")
            p.end()
            return
        lo, hi = min(self.values) - 2, max(self.values) + 2
        step = r.width() / (self.capacity - 1)
        n = len(self.values)

        def pt(i: int, v: float) -> QPointF:
            x = r.right() - (n - 1 - i - self._shift) * step
            y = r.bottom() - (v - lo) / (hi - lo) * r.height()
            return QPointF(x, y)

        line = QPainterPath()
        line.moveTo(pt(0, self.values[0]))
        for i in range(1, n):
            a, b = pt(i - 1, self.values[i - 1]), pt(i, self.values[i])
            mid = (a.x() + b.x()) / 2
            line.cubicTo(QPointF(mid, a.y()), QPointF(mid, b.y()), b)
        area = QPainterPath(line)
        area.lineTo(pt(n - 1, lo).x(), r.bottom())
        area.lineTo(pt(0, lo).x(), r.bottom())
        area.closeSubpath()
        p.setClipRect(r.adjusted(0, -4, 0, 4))
        fill = QLinearGradient(r.topLeft(), r.bottomLeft())
        fill.setColorAt(0, T.qc(T.NAVY_400, 90))
        fill.setColorAt(1, T.qc(T.NAVY_400, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPath(area)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(T.qc(T.NAVY_400), 2))
        p.drawPath(line)
        last = pt(n - 1, self.values[-1])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qc(T.WHITE))
        p.drawEllipse(last, 3, 3)
        p.setClipping(False)
        p.setPen(T.qc(T.GRAY_400))
        p.drawText(QRectF(r.left(), 0, r.width(), 12), Qt.AlignmentFlag.AlignRight,
                   f"min {min(self.values):.0f}{self.suffix}  ·  max {max(self.values):.0f}{self.suffix}")
        p.end()


# --------------------------------------------------------------------------- Pill / badges

SAFETY_STYLE = {
    "safe": (T.NAVY_400, "Safe to delete"),
    "review": (T.CAUTION, "Review first"),
    "personal": (T.GRAY_300, "Your files"),
}


class Pill(QLabel):
    def __init__(self, text: str, color: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setFont(T.font(8, QFont.Weight.DemiBold))
        c = T.qc(color)
        self.setStyleSheet(
            f"color: {color}; background: rgba({c.red()},{c.green()},{c.blue()},28);"
            f"border: 1px solid rgba({c.red()},{c.green()},{c.blue()},110);"
            "border-radius: 9px; padding: 2px 9px;")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)


# --------------------------------------------------------------------------- Filter chip

class StatChip(QAbstractButton, HoverMixin):
    """Checkable chip that shows a label and an animated size total."""

    def __init__(self, label: str, accent: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_hover()
        self.label = label
        self.accent = accent
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(64)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._amount = 0.0
        self.count = 0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(700)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_amount", v), self.update()))
        self.toggled.connect(lambda _: self.update())

    def set_amount(self, value: float, count: int) -> None:
        self.count = count
        self._anim.stop()
        self._anim.setStartValue(float(self._amount))
        self._anim.setEndValue(float(value))
        self._anim.start()

    def reset(self) -> None:
        self._anim.stop()
        self._amount = 0.0
        self.count = 0
        self.update()

    def enterEvent(self, e) -> None:
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        checked = self.isChecked()
        p.setBrush(T.qc(T.NAVY_800) if checked else T.mix(T.qc(T.BLACK, 90), T.qc(T.NAVY_900), self._hover))
        p.setPen(QPen(T.qc(self.accent) if checked else T.mix(T.qc(T.GRAY_700), T.qc(T.GRAY_500), self._hover), 1))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qc(self.accent))
        p.drawEllipse(QPointF(r.left() + 16, r.top() + 21), 4, 4)
        p.setPen(T.qc(T.GRAY_300))
        p.setFont(T.font(8.5, QFont.Weight.Medium))
        p.drawText(QRectF(r.left() + 28, r.top() + 11, r.width() - 34, 20), Qt.AlignmentFlag.AlignLeft,
                   f"{self.label}" + (f"  ·  {self.count}" if self.count else ""))
        p.setPen(T.qc(T.WHITE))
        p.setFont(T.font(13, QFont.Weight.DemiBold))
        p.drawText(QRectF(r.left() + 14, r.top() + 30, r.width() - 20, 26), Qt.AlignmentFlag.AlignLeft,
                   human_size(self._amount))
        p.end()


# --------------------------------------------------------------------------- Result row

CATEGORY_GLYPH = {
    "Recycle Bin": "recycle", "Temporary files": "temp", "System cache": "cache",
    "Crash data": "crash", "Windows Update": "update", "Developer caches": "code",
    "Your files": "user", "Browser cache": "globe", "Large files": "file",
}


DELETE_LABELS = {
    "purge": ("Delete", "Permanently deletes the files in this folder (the folder itself stays). "
                        "Files in use are skipped. You will be asked to confirm."),
    "recycle_file": ("Recycle", "Moves this file to the Recycle Bin. You will be asked to confirm."),
    "empty_recycle": ("Empty", "Empties the Recycle Bin for this drive. You will be asked to confirm."),
    "none": ("Delete", "Your personal files: open the folder in Explorer and choose what to delete yourself."),
}


class ResultRow(QFrame, HoverMixin):
    open_requested = Signal(object)
    delete_requested = Signal(object)

    def __init__(self, item, parent: QWidget | None = None):
        super().__init__(parent)
        self._init_hover()
        self.item = item
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMinimumHeight(64)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)
        self.row_layout = lay

        icon = QLabel(GLYPH[CATEGORY_GLYPH.get(item.category, "folder")])
        icon.setFont(icon_font(14))
        icon.setFixedSize(40, 40)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet(f"background: {T.NAVY_800}; border-radius: 10px; color: {T.GRAY_200};")
        lay.addWidget(icon)

        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel(item.title)
        title.setFont(T.font(10, QFont.Weight.DemiBold))
        title.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        sub_text = item.path if not item.path.startswith("shell:") else "Recycle Bin"
        self.sub = QLabel(sub_text)
        self.sub.setProperty("role", "muted")
        self.sub.setFont(T.font(8.3))
        self.sub.setMinimumWidth(80)
        self.sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full_sub = sub_text
        text.addWidget(title)
        text.addWidget(self.sub)
        lay.addLayout(text, 1)
        tip = item.description
        if item.partial:
            tip += "\n\nSome files here could not be read without administrator rights, so the real size may be larger."
        self.setToolTip(f"{item.title}\n{sub_text}\n\n{tip}")

        color, label = SAFETY_STYLE.get(item.safety, (T.GRAY_300, item.safety))
        lay.addWidget(Pill(label, color))

        size_box = QVBoxLayout()
        size_box.setSpacing(0)
        self.size_lbl = QLabel()
        self.size_lbl.setFont(T.font(11, QFont.Weight.DemiBold))
        self.size_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.count_lbl = QLabel()
        self.count_lbl.setProperty("role", "muted")
        self.count_lbl.setFont(T.font(8))
        self.count_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        size_box.addWidget(self.size_lbl)
        size_box.addWidget(self.count_lbl)
        wrap = QWidget()
        wrap.setLayout(size_box)
        wrap.setFixedWidth(92)
        lay.addWidget(wrap)
        self.update_item(item.size, item.count)

        btn_text = "Show in Explorer" if item.select else "Open in Explorer"
        self.btn = AnimButton(btn_text, "open", "ghost")
        self.btn.setFixedWidth(162)
        self.btn.setToolTip("Opens this location in File Explorer so you can review it yourself.")
        self.btn.clicked.connect(lambda: self.open_requested.emit(self.item))
        lay.addWidget(self.btn)

        label, tip = DELETE_LABELS.get(item.action, DELETE_LABELS["none"])
        if item.action == "none" and "Windows.old" in item.path:
            tip = "Windows.old can only be removed with Windows Disk Cleanup (button in the sidebar)."
        self.del_btn = AnimButton(label, "clean", "danger")
        self.del_btn.setFixedWidth(112)
        self.del_btn.setToolTip(tip)
        self.del_btn.setEnabled(item.action != "none")
        self.del_btn.clicked.connect(lambda: self.delete_requested.emit(self))
        lay.addWidget(self.del_btn)

    def update_item(self, size: int, count: int) -> None:
        self.item.size, self.item.count = size, count
        self.size_lbl.setText(human_size(size))
        noun = "item" if self.item.category == "Recycle Bin" else "file"
        self.count_lbl.setText(f"{count:,} {noun}{'s' if count != 1 else ''}")

    def set_busy(self, text: str | None) -> None:
        """Show a status (e.g. 'Deleting...') in place of the file count and lock the buttons."""
        busy = text is not None
        self.btn.setEnabled(not busy)
        self.del_btn.setEnabled(not busy and self.item.action != "none")
        if busy:
            self.count_lbl.setText(text)

    def collapse(self, on_done: Callable[[], None] | None = None) -> None:
        """Fade out and shrink the row, then remove it."""
        effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(effect)
        start_h = self.height()
        anim = QVariantAnimation(self)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setDuration(420)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def step(v: float) -> None:
            effect.setOpacity(v)
            self.setMinimumHeight(0)
            self.setMaximumHeight(max(0, round(start_h * v)))

        def done() -> None:
            self.hide()
            if on_done:
                on_done()
            self.deleteLater()

        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        anim.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def resizeEvent(self, e) -> None:
        fm = QFontMetrics(self.sub.font())
        self.sub.setText(fm.elidedText(self._full_sub, Qt.TextElideMode.ElideMiddle, max(60, self.sub.width())))
        super().resizeEvent(e)

    def enterEvent(self, e) -> None:
        self._animate_hover(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._animate_hover(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(T.mix(T.qc(T.BLACK, 110), T.qc(T.NAVY_900), self._hover))
        p.setPen(QPen(T.mix(T.qc(T.GRAY_800), T.qc(T.NAVY_600), self._hover), 1))
        p.drawRoundedRect(r, 12, 12)
        p.end()


class CategoryHeader(QWidget):
    def __init__(self, name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.name = name
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 14, 4, 2)
        self.title = QLabel(name.upper())
        self.title.setProperty("role", "caption")
        self.title.setFont(T.font(8.5, QFont.Weight.DemiBold))
        self.total = QLabel("")
        self.total.setProperty("role", "muted")
        self.total.setFont(T.font(8.5))
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {T.GRAY_800};")
        line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.title)
        lay.addWidget(line, 1)
        lay.addWidget(self.total)

    def set_total(self, size: int) -> None:
        self.total.setText(human_size(size))


# --------------------------------------------------------------------------- Toast

class Toast(QLabel):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFont(T.font(9.5, QFont.Weight.Medium))
        self.setStyleSheet(
            f"background: {T.NAVY_800}; color: {T.WHITE}; border: 1px solid {T.NAVY_500};"
            "border-radius: 10px; padding: 10px 18px;")
        self.hide()
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(320)
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._slide_out)

    def show_message(self, text: str, ms: int = 3200) -> None:
        self.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        x = (parent.width() - self.width()) // 2
        end = QPoint(x, parent.height() - self.height() - 28)
        start = QPoint(x, parent.height() + 10)
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._anim.setStartValue(start)
        self._anim.setEndValue(end)
        self.move(start)
        self.show()
        self.raise_()
        self._anim.start()
        self._hide_timer.start(ms)

    def _slide_out(self) -> None:
        parent = self.parentWidget()
        self._anim.stop()
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(self.x(), parent.height() + 10))
        self._anim.start()


# --------------------------------------------------------------------------- App icon

def draw_app_icon(painter: QPainter, size: float) -> None:
    """Navy tile with a white disk gauge and a sparkle. Used for the window and .exe icon."""
    p = painter
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size
    tile = QRectF(s * 0.03, s * 0.03, s * 0.94, s * 0.94)
    grad = QLinearGradient(tile.topLeft(), tile.bottomRight())
    grad.setColorAt(0.0, T.qc(T.NAVY_500))
    grad.setColorAt(0.55, T.qc(T.NAVY_700))
    grad.setColorAt(1.0, T.qc(T.BLACK))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(tile, s * 0.22, s * 0.22)

    ring = QRectF(s * 0.22, s * 0.24, s * 0.56, s * 0.56)
    w = max(1.5, s * 0.075)
    p.setPen(QPen(T.qc(T.WHITE, 60), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(ring, 225 * 16, -270 * 16)
    p.setPen(QPen(T.qc(T.WHITE), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(ring, 225 * 16, -190 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(T.qc(T.WHITE))
    p.drawEllipse(ring.center(), s * 0.075, s * 0.075)

    # sparkle (four-point star)
    cx, cy, r = s * 0.77, s * 0.22, s * 0.12
    path = QPainterPath()
    path.moveTo(cx, cy - r)
    path.quadTo(cx, cy, cx + r, cy)
    path.quadTo(cx, cy, cx, cy + r)
    path.quadTo(cx, cy, cx - r, cy)
    path.quadTo(cx, cy, cx, cy - r)
    p.setBrush(T.qc(T.GRAY_200))
    p.drawPath(path)
