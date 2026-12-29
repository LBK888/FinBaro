"""桌面圖示與滑過展開的關注預報。"""
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme
from .theme import draw_weather

TILE, EDGE = 96, 10             # Windows 中圖示為 48px，兩倍即 96px。EDGE 是陰影空間
UP, DOWN = "#FFC940", "#8FCBFF"


def shadow(p, rect, radius):
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(EDGE - 2, 0, -1):
        p.setBrush(QColor(16, 28, 48, 7))
        p.drawRoundedRect(rect.adjusted(-i, -i + 2, i, i + 2), radius + i, radius + i)


class Floating(QWidget):
    """無邊框、不進工作列、不搶焦點的浮動視窗。"""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)


class Tile(Floating):
    """平時的樣子：大圖是今日天氣，下方六根短柱依序是今日到三個月。完全沒有文字。"""
    clicked = Signal()
    menu = Signal(QPoint)
    moved = Signal(QPoint)
    entered = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedSize(TILE + EDGE * 2, TILE + EDGE * 2)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.report, self.busy, self.angle = None, False, 0
        self.press = self.origin = None
        self.dragging = False
        self.spin = QTimer(self, interval=40, timeout=self._turn)
        self.setAccessibleName("金融氣象局")

    def set_report(self, report):
        self.report = report if report and "horizons" in report else None
        if self.report:
            h = self.report["horizons"][0]
            self.setAccessibleDescription(f'{report["entry"]["name"]} 今日{theme.KIND_NAME[h["kind"]]}')
        self.update()

    def set_busy(self, busy):
        self.busy = busy
        self.spin.start() if busy else self.spin.stop()
        self.update()

    def _turn(self):
        self.angle = (self.angle + 9) % 360
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(EDGE, EDGE, TILE, TILE)
        kind = self.report["horizons"][0]["kind"] if self.report else "cloud"
        shadow(p, box, 22)
        p.setBrush(theme.sky(box, kind))
        p.drawRoundedRect(box, 22, 22)
        draw_weather(p, QRectF(box.x() + 21, box.y() + 4, 54, 54), kind, on_sky=True)
        band = QRectF(box.x() + 8, box.bottom() - 36, TILE - 16, 28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(14, 24, 44, 120))
        p.drawRoundedRect(band, 9, 9)
        if self.report:
            self._bars(p, band)
        if self.busy:
            p.setPen(QPen(QColor(255, 255, 255, 210), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(box.right() - 21, box.y() + 9, 12, 12), -self.angle * 16, 250 * 16)

    def _bars(self, p, band):
        gap, mid = band.width() / 6, band.center().y()
        for i, h in enumerate(self.report["horizons"]):
            x = band.x() + gap * (i + .5)
            if h["kind"] == "cloud":
                p.setBrush(QColor(255, 255, 255, 220))
                p.drawRoundedRect(QRectF(x - 3.5, mid - 1, 7, 2), 1, 1)
                continue
            size = 3.5 + 9 * abs(h["strength"]) ** .7      # 開次方讓小幅度也分得出高低
            up = h["change"] > 0
            p.setBrush(QColor(UP if up else DOWN))
            p.drawRoundedRect(QRectF(x - 2.5, mid - size if up else mid, 5, size), 2, 2)

    def enterEvent(self, _):
        self.entered.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.press, self.origin, self.dragging = e.globalPosition().toPoint(), self.pos(), False

    def mouseMoveEvent(self, e):
        if self.press is None:
            return
        step = e.globalPosition().toPoint() - self.press
        if self.dragging or step.manhattanLength() > 6:
            self.dragging = True
            self.move(self.origin + step)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.menu.emit(e.globalPosition().toPoint())
        elif self.press is not None:
            self.press = None
            if self.dragging:
                self.move(self.inside(self.pos()))
                self.moved.emit(self.pos())
            else:
                self.clicked.emit()

    def inside(self, pos) -> QPoint:
        """拔掉外接螢幕或拖出邊界時拉回畫面內。"""
        center = pos + QPoint(self.width() // 2, self.height() // 2)
        area = (QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()).availableGeometry()
        return QPoint(max(area.left(), min(pos.x(), area.right() - self.width() + 1)),
                      max(area.top(), min(pos.y(), area.bottom() - self.height() + 1)))


class Peek(Floating):
    """滑過時展開：每列一個關注商品，每欄一個期間。"""
    picked = Signal(str)
    NAME, CELL, ROW, HEAD, PAD, LIMIT = 104, 40, 40, 30, 14, 10
    HEADS = ("今日", "明日", "3天", "1週", "1月", "3月")

    def __init__(self, tile: Tile):
        super().__init__()
        self.tile, self.rows, self.hover = tile, [], -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opening = QTimer(self, singleShot=True, interval=140, timeout=self.open)
        self.watcher = QTimer(self, interval=120, timeout=self._watch)
        self.away = 0
        tile.entered.connect(self.opening.start)

    def set_rows(self, rows):
        """rows: [(entry, report 或 None)]"""
        self.rows = rows[:self.LIMIT]
        self.setFixedSize(self.sizeHint())
        if self.isVisible():
            self._place()
        self.update()

    def sizeHint(self):
        return QSize(self.NAME + self.CELL * 6 + self.PAD * 2 + EDGE * 2,
                     self.HEAD + self.ROW * max(1, len(self.rows)) + self.PAD + EDGE * 2)

    def open(self):
        if self.tile.dragging and self.tile.press is not None or not self.tile.frameGeometry().contains(QCursor.pos()):
            return
        self._place()
        self.away = 0
        self.show()
        self.watcher.start()

    def dismiss(self):
        self.opening.stop()
        self.watcher.stop()
        self.hide()

    def _place(self):
        """靠在圖示旁有空間的那一側，不蓋住圖示。"""
        t = self.tile.frameGeometry()
        area = (QGuiApplication.screenAt(t.center()) or QGuiApplication.primaryScreen()).availableGeometry()
        overlap = EDGE + 4
        x = t.left() - self.width() + overlap
        if x < area.left():
            x = t.right() - overlap
        y = max(area.top(), min(t.top(), area.bottom() - self.height()))
        self.move(x, y)

    def _watch(self):
        """游標離開圖示與面板約 1/3 秒才收起，斜著移動不會誤關。"""
        pos = QCursor.pos()
        if self.frameGeometry().contains(pos) or self.tile.frameGeometry().contains(pos):
            self.away = 0
            return
        self.away += 1
        if self.away >= 3:
            self.dismiss()

    def _row_at(self, y):
        i = int((y - EDGE - self.HEAD) // self.ROW)
        return i if 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, e):
        row = self._row_at(e.position().y())
        if row != self.hover:
            self.hover = row
            self.update()

    def leaveEvent(self, _):
        self.hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        row = self._row_at(e.position().y())
        if e.button() == Qt.MouseButton.LeftButton and row >= 0:
            self.picked.emit(self.rows[row][0]["symbol"])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE)
        shadow(p, box, 16)
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(box, 16, 16)
        left = box.x() + self.PAD + self.NAME
        p.setFont(theme.font(11))
        p.setPen(QColor(theme.MUTED))
        for i, text in enumerate(self.HEADS):
            p.drawText(QRectF(left + i * self.CELL, box.y() + 6, self.CELL, self.HEAD - 6), Qt.AlignmentFlag.AlignCenter, text)
        for r, (entry, report) in enumerate(self.rows):
            y = box.y() + self.HEAD + r * self.ROW
            if r == self.hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(theme.HOVER))
                p.drawRoundedRect(QRectF(box.x() + 6, y, box.width() - 12, self.ROW), 9, 9)
            p.setPen(QColor(theme.INK))
            p.setFont(theme.font(13, QFont.Weight.DemiBold))
            name = p.fontMetrics().elidedText(entry["name"], Qt.TextElideMode.ElideRight, self.NAME - 8)
            p.drawText(QRectF(box.x() + self.PAD, y, self.NAME - 8, self.ROW), Qt.AlignmentFlag.AlignVCenter, name)
            for i in range(6):
                cell = QRectF(left + i * self.CELL + 6, y + 6, self.CELL - 12, self.ROW - 12)
                if report and "horizons" in report:
                    draw_weather(p, cell, report["horizons"][i]["kind"])
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(theme.LINE))
                    p.drawEllipse(QPointF(cell.center()), 3, 3)
