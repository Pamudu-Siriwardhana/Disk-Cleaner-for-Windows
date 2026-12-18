"""Navy / gray / white / black colour palette and the global style sheet."""
from PySide6.QtGui import QColor, QFont

BLACK = "#05070D"
BG = "#080C17"          # main background (near black, navy tint)
NAVY_950 = "#0A1430"    # sidebar
NAVY_900 = "#0E1B3F"    # cards
NAVY_800 = "#132552"    # raised / hover
NAVY_700 = "#1B3270"
NAVY_600 = "#24428F"    # accent
NAVY_500 = "#3157B5"    # accent hover / highlight
NAVY_400 = "#5B7FD6"    # gauge highlight
GRAY_800 = "#1C2333"
GRAY_700 = "#2A3245"    # borders / tracks
GRAY_600 = "#3D4659"
GRAY_500 = "#5E687C"
GRAY_400 = "#8C96AA"    # secondary text
GRAY_300 = "#B3BBCA"
GRAY_200 = "#D5DAE3"
WHITE = "#FFFFFF"

# Status colours are used sparingly (small dots and badges only).
GOOD = "#5FC59A"
CAUTION = "#E6B450"
BAD = "#E5605B"

STATUS_COLORS = {"Good": GOOD, "Caution": CAUTION, "Bad": BAD, "Unknown": GRAY_400}

FONT_FAMILY = "Segoe UI"


def qc(hex_color: str, alpha: int | None = None) -> QColor:
    c = QColor(hex_color)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def mix(a: str | QColor, b: str | QColor, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    t = max(0.0, min(1.0, t))
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
        round(ca.alpha() + (cb.alpha() - ca.alpha()) * t),
    )


def font(size: float = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


STYLE_SHEET = f"""
* {{
    font-family: "{FONT_FAMILY}";
    color: {WHITE};
}}
QMainWindow, #Root {{
    background: {BG};
}}
QToolTip {{
    background: {NAVY_900};
    color: {WHITE};
    border: 1px solid {NAVY_600};
    padding: 6px 8px;
    border-radius: 4px;
}}
QLabel {{ background: transparent; }}
QLabel[role="muted"] {{ color: {GRAY_400}; }}
QLabel[role="h1"] {{ font-size: 22pt; font-weight: 600; }}
QLabel[role="h2"] {{ font-size: 13pt; font-weight: 600; }}
QLabel[role="caption"] {{ color: {GRAY_400}; font-size: 8.5pt; letter-spacing: 1px; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 4px 2px 4px 0;
}}
QScrollBar::handle:vertical {{
    background: {GRAY_700}; border-radius: 4px; min-height: 40px;
}}
QScrollBar::handle:vertical:hover {{ background: {NAVY_600}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
#Sidebar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {NAVY_950}, stop:1 {BLACK});
    border-right: 1px solid {GRAY_800};
}}
"""
