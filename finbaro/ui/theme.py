"""顏色、字型與天氣圖示。

預報用暖色（升溫）與冷色（降溫）。已發生的漲跌用紅綠，預設依台灣習慣紅漲綠跌，可在設定對調。
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen

from ..forecast import MIN_PERIODS, MIN_TRIALS

INK, MUTED, FAINT = "#1A2433", "#5A6779", "#8793A4"
PAGE, CARD, LINE, HOVER = "#F3F6FA", "#FFFFFF", "#E1E7EF", "#EAF0F8"
WARM, COOL, ACCENT = "#B85C00", "#1F63C6", "#2F55D4"
SUN, RAIN, BOLT = "#FFAE1A", "#2F7BEA", "#F29A00"
CLOUD, CLOUD_DARK = "#B9C5D4", "#7485A0"
FONTS = ["Segoe UI", "Microsoft JhengHei UI"]
KIND_NAME = dict(sun="明顯上升", partly="略為上升", cloud="大致持平", rain="略為下降", storm="明顯下降")
SKY = dict(sun=("#2C86F0", "#7CC1FB"), partly=("#4793DF", "#98C8EF"), cloud=("#7788A0", "#AAB8C9"),
           rain=("#45617F", "#7892AF"), storm=("#2B3750", "#56657F"))


def font(size, weight=QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(FONTS)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


RED, GREEN = "#D6333F", "#12915A"
RED_UP = True


def rise() -> str:
    return RED if RED_UP else GREEN


def fall() -> str:
    return GREEN if RED_UP else RED


def moved(value) -> str:
    """已發生的漲跌。"""
    return rise() if value > 0 else fall() if value < 0 else MUTED


def amount(v) -> str:
    if v is None:
        return ""
    return f"{v / 1e12:,.2f} 兆" if abs(v) >= 1e12 else f"{v / 1e8:,.{0 if abs(v) >= 1e10 else 1}f} 億" if abs(v) >= 1e8 else f"{v / 1e4:,.0f} 萬" if abs(v) >= 1e4 else f"{v:,.0f}"


def verdict(h) -> str:
    """和直接猜「價格不變」相比。沒有贏過就不給數字，免得看起來很準。"""
    if h["skill"] is None:
        return "成績不足"
    if h["count"] < MIN_PERIODS * h["step"]:
        return "樣本太少"
    better = round(h["skill"] * 100)
    return f"比不變準 {better}%" if better > 0 else "參考價值低"


def record(h) -> str:
    return f'近一年 {h["count"]} 次預測，方向對 {h["right"]:.0%}' if h["skill"] is not None else f"滿 {MIN_TRIALS} 天才有成績，正在背景補算"


def spaced(name) -> str:
    """接在中文後面的英文名稱前要空一格。"""
    return f" {name}" if name[0].isascii() else name


def tone(value) -> str:
    return WARM if value > 0 else COOL if value < 0 else MUTED


def percent(value) -> str:
    digits = 1 if abs(value) >= .001 else 2
    text = f"{value * 100:+.{digits}f}%"
    return "0.0%" if float(text[:-1]) == 0 else text


def price(value) -> str:
    return f"{value:,.0f}" if value >= 10000 else f"{value:,.2f}" if value >= 1 else f"{value:.4f}"


def points(value, close) -> str:
    """漲跌金額，小數位數與價格一致。"""
    text = f"{value:+,.{0 if close >= 10000 else 2 if close >= 1 else 4}f}"
    return text[1:] if not float(text.replace(",", "")) else text


def short_date(iso) -> str:
    return f"{int(iso[5:7])}/{int(iso[8:10])}"


def cloud_path(x=0.0, y=0.0, k=1.0) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for cx, cy, r in ((30, 58, 17), (50, 44, 22), (70, 57, 18)):
        path.addEllipse(QPointF(x + cx * k, y + cy * k), r * k, r * k)
    path.addRoundedRect(QRectF(x + 14 * k, y + 52 * k, 73 * k, 23 * k), 11.5 * k, 11.5 * k)
    return path.simplified()


def draw_sun(p, cx, cy, r):
    p.setPen(QPen(QColor(SUN), r * .28, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i in range(8):
        p.save()
        p.translate(cx, cy)
        p.rotate(i * 45)
        p.drawLine(QPointF(0, -r * 1.42), QPointF(0, -r * 1.78))
        p.restore()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(SUN))
    p.drawEllipse(QPointF(cx, cy), r, r)


def draw_weather(p: QPainter, rect: QRectF, kind: str, on_sky=False):
    """在 100×100 的座標內繪製，任何大小都清楚。"""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    side = min(rect.width(), rect.height())
    p.translate(rect.center().x() - side / 2, rect.center().y() - side / 2)
    p.scale(side / 100, side / 100)
    white = QColor("#FFFFFF")
    light = white if on_sky else QColor(CLOUD)
    dark = QColor("#D5DEE9") if on_sky else QColor(CLOUD_DARK)
    if kind == "sun":
        draw_sun(p, 50, 50, 24)
    elif kind == "partly":
        draw_sun(p, 64, 36, 18)
        p.fillPath(cloud_path(0, 18, .9), light)
    elif kind == "cloud":
        p.fillPath(cloud_path(), light)
    else:
        p.fillPath(cloud_path(0, -12), dark)
        drop = QColor("#A9D6FF") if on_sky else QColor(RAIN)
        p.setPen(QPen(drop, 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if kind == "rain":
            for x in (32, 51, 70):
                p.drawLine(QPointF(x, 74), QPointF(x - 6, 90))
        else:
            for x in (25, 78):
                p.drawLine(QPointF(x, 74), QPointF(x - 6, 90))
            bolt = QPainterPath(QPointF(56, 54))
            for x, y in ((38, 78), (50, 78), (44, 98), (66, 70), (53, 70), (60, 54)):
                bolt.lineTo(x, y)
            bolt.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.fillPath(bolt, QColor("#FFC940") if on_sky else QColor(BOLT))
    p.restore()


def sky(rect: QRectF, kind) -> QLinearGradient:
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    top, bottom = SKY[kind]
    g.setColorAt(0, QColor(top))
    g.setColorAt(1, QColor(bottom))
    return g


QSS = f"""
QWidget {{ color: {INK}; font-family: "Segoe UI", "Microsoft JhengHei UI"; font-size: 14px; }}
#window {{ background: {PAGE}; }}
#side {{ background: {CARD}; border-right: 1px solid {LINE}; }}
#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QLineEdit {{ background: {PAGE}; border: 1px solid {LINE}; border-radius: 10px; padding: 9px 12px; selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border: 1px solid {ACCENT}; background: {CARD}; }}
QListView {{ background: transparent; border: none; outline: none; }}
QScrollArea, #plain {{ background: transparent; border: none; }}
QPushButton {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 9px; padding: 7px 14px; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:focus {{ border: 1px solid {ACCENT}; }}
QPushButton:disabled {{ color: {FAINT}; }}
QPushButton#tab {{ border: none; background: transparent; color: {MUTED}; padding: 7px 4px; margin-right: 18px; border-radius: 0; border-bottom: 2px solid transparent; font-size: 15px; }}
QPushButton#tab:hover, QPushButton#tab:focus {{ color: {INK}; }}
QPushButton#tab:checked {{ color: {INK}; font-weight: 600; border-bottom: 2px solid {ACCENT}; }}
QPushButton#link {{ border: none; background: transparent; text-align: left; padding: 0; }}
QPushButton#link:hover, QPushButton#link:focus {{ color: {ACCENT}; }}
QPushButton#mode {{ padding: 4px 11px; font-size: 13px; color: {MUTED}; border-radius: 7px; }}
QPushButton#mode:checked {{ background: #E3EAFB; border-color: #C5D2F3; color: {INK}; font-weight: 600; }}
QComboBox {{ background: {PAGE}; border: 1px solid {LINE}; border-radius: 9px; padding: 7px 12px; min-width: 150px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {LINE}; selection-background-color: {HOVER}; selection-color: {INK}; }}
QCheckBox {{ spacing: 8px; }}
QProgressBar {{ background: {LINE}; border: none; border-radius: 3px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #C5CFDB; border-radius: 3px; min-height: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QMenu {{ background: {CARD}; border: 1px solid {LINE}; padding: 6px; }}
QMenu::item {{ padding: 7px 26px 7px 26px; border-radius: 6px; }}
QMenu::item:selected {{ background: {HOVER}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 5px 8px; }}
"""
