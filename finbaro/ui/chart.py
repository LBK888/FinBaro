"""歷史收盤與兩個模型的預報。實線是採用的模型與其 80% 區間，虛線是另一個模型。"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..forecast import MODEL_NAME
from . import theme

HISTORY = (30, 30, 30, 45, 90, 160)        # 期間越長，往回看的歷史越多


def nice_ticks(low, high, count=4):
    raw = (high - low) / count
    power = 10 ** len(str(int(1 / raw))) if raw < 1 else 1
    unit = 1 / power if raw < 1 else 10 ** (len(str(int(raw))) - 1)
    step = next((m * unit for m in (1, 2, 2.5, 5, 10) if m * unit >= raw), 10 * unit)
    first = int(low / step) * step
    ticks = [first + i * step for i in range(count + 4)]
    return [t for t in ticks if low <= t <= high]


class ForecastChart(QWidget):
    LEFT, RIGHT, TOP, BOTTOM = 12, 118, 14, 30

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self.report, self.index, self.cursor_x = None, 0, None

    def show_report(self, report, index):
        self.report, self.index = report, index
        self.update()

    def mouseMoveEvent(self, e):
        self.cursor_x = e.position().x()
        self.update()

    def leaveEvent(self, _):
        self.cursor_x = None
        self.update()

    def paintEvent(self, _):
        if not self.report:
            return
        r, h = self.report, self.report["horizons"][self.index]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = HISTORY[self.index]
        closes, dates = r["history"]["closes"][-n:], r["history"]["dates"][-n:]
        last, step, main = closes[-1], h["step"], h["model"]
        paths = {m: [[last] * 3] + [[last * v for v in q] for q in path[:step]] for m, path in r["paths"].items()}
        all_dates = dates + r["targets"][:step]
        values = closes + [v for m, path in paths.items() for q in path for v in (q if m == main else q[1:2])]
        low, high = min(values), max(values)
        pad = (high - low or last * .01) * .08
        low, high = low - pad, high + pad
        area = QRectF(self.LEFT, self.TOP, self.width() - self.LEFT - self.RIGHT, self.height() - self.TOP - self.BOTTOM)
        # 短期間的預報段至少占三成寬度，否則一天的預報會擠成一點
        total = len(all_dates) - 1
        split = min(1 - step / total, .7)

        def x(i):
            k = len(closes) - 1
            return area.x() + area.width() * (split * i / k if i <= k else split + (1 - split) * (i - k) / step)

        def y(v):
            return area.bottom() - (v - low) / (high - low) * area.height()

        p.setFont(theme.font(11))
        for t in nice_ticks(low, high):
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(area.x(), y(t)), QPointF(area.right(), y(t)))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(area.x(), y(t) - 15, 80, 14), Qt.AlignmentFlag.AlignLeft, theme.price(t))
        k = len(closes) - 1
        p.setPen(QPen(QColor("#C3CDDA"), 1, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(x(k), area.y()), QPointF(x(k), area.bottom()))
        p.setPen(QColor(theme.MUTED))
        year = lambda d: f"{d[:4]}/{theme.short_date(d)}" if d[:4] != dates[-1][:4] else theme.short_date(d)
        for i, align in ((0, Qt.AlignmentFlag.AlignLeft), (k, Qt.AlignmentFlag.AlignHCenter), (total, Qt.AlignmentFlag.AlignRight)):
            at = x(i) - {0: 0, k: 50, total: 100}[i]
            p.drawText(QRectF(at, area.bottom() + 8, 100, 18), align, year(all_dates[i]))

        fan = paths[main]
        band = QPolygonF([QPointF(x(k + i), y(q[2])) for i, q in enumerate(fan)]
                         + [QPointF(x(k + i), y(q[0])) for i, q in reversed(list(enumerate(fan)))])
        color = QColor(theme.tone(h["change"]) if h["kind"] != "cloud" else theme.MUTED)
        soft = QColor(color)
        soft.setAlpha(34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(soft)
        p.drawPolygon(band)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(theme.INK), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x(i), y(v)) for i, v in enumerate(closes)]))
        ends = []
        for m, path in sorted(paths.items(), key=lambda kv: kv[0] == main):
            c = color if m == main else QColor(theme.FAINT)
            p.setPen(QPen(c, 2.6 if m == main else 1.8, Qt.PenStyle.SolidLine if m == main else Qt.PenStyle.DashLine,
                          Qt.PenCapStyle.RoundCap))
            p.drawPolyline(QPolygonF([QPointF(x(k + i), y(q[1])) for i, q in enumerate(path)]))
            p.setPen(QPen(QColor(theme.CARD), 2))
            p.setBrush(c)
            p.drawEllipse(QPointF(x(total), y(path[-1][1])), 5, 5)
            p.setBrush(Qt.BrushStyle.NoBrush)
            ends.append([y(path[-1][1]), MODEL_NAME[m], path[-1][1], c, m == main])
        # 終點直接標示模型與價位；太近時上下錯開
        ends.sort(key=lambda e: e[0])
        if len(ends) == 2 and ends[1][0] - ends[0][0] < 34:
            mid = (ends[0][0] + ends[1][0]) / 2
            ends[0][0], ends[1][0] = mid - 17, mid + 17
        for at, name, value, c, strong in ends:
            at = max(area.y() + 14, min(area.bottom() - 14, at))
            p.setPen(c if strong else QColor(theme.MUTED))
            p.setFont(theme.font(12, QFont.Weight.DemiBold if strong else QFont.Weight.Normal))
            p.drawText(QRectF(area.right() + 12, at - 16, self.RIGHT - 14, 32), Qt.AlignmentFlag.AlignVCenter,
                       f"{name}\n{theme.price(value)}")
        if self.cursor_x is not None and area.x() <= self.cursor_x <= area.right():
            self._readout(p, area, x, y, closes, all_dates, fan, k)

    def _readout(self, p, area, x, y, closes, dates, fan, k):
        i = min(range(len(dates)), key=lambda j: abs(x(j) - self.cursor_x))
        value = closes[i] if i <= k else fan[i - k][1]
        lines = [f"{dates[i].replace('-', '/')}{'' if i <= k else ' 預報'}", theme.price(value)]
        if i > k:
            lines.append(f"{theme.price(fan[i - k][0])} – {theme.price(fan[i - k][2])}")
        p.setPen(QPen(QColor(theme.FAINT), 1))
        p.drawLine(QPointF(x(i), area.y()), QPointF(x(i), area.bottom()))
        p.setBrush(QColor(theme.INK))
        p.drawEllipse(QPointF(x(i), y(value)), 3.5, 3.5)
        p.setFont(theme.font(12))
        width = max(p.fontMetrics().horizontalAdvance(t) for t in lines) + 20
        left = x(i) + 10 if x(i) + 10 + width < area.right() else x(i) - 10 - width
        box = QRectF(left, area.y(), width, 18 * len(lines) + 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(26, 36, 51, 235))
        p.drawRoundedRect(box, 7, 7)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(box.adjusted(10, 6, -10, -6), Qt.AlignmentFlag.AlignVCenter, "\n".join(lines))


class QuarterBars(QWidget):
    """近五季營收與淨利。"""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(190)
        self.bars, self.currency = [], ""

    def show_bars(self, bars, currency):
        self.bars, self.currency = bars, currency
        self.update()

    @staticmethod
    def amount(v):
        if v is None:
            return ""
        return f"{v / 1e12:,.2f} 兆" if abs(v) >= 1e12 else f"{v / 1e8:,.0f} 億" if abs(v) >= 1e8 else f"{v / 1e4:,.0f} 萬"

    def paintEvent(self, _):
        if not self.bars:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        series = (("revenue", "營收", QColor("#B9C9E8")), ("income", "淨利", QColor(theme.ACCENT)))
        p.setFont(theme.font(12))
        at = 0
        for _k, name, color in series:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(at, 5, 10, 10), 3, 3)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(at + 15, 15), name)
            at += 58
        p.drawText(QPointF(at + 4, 15), f"單位：{self.currency}")
        values = [b[k] or 0 for b in self.bars for k, _n, _c in series]
        top, bottom = max(values + [0]), min(values + [0])
        area = QRectF(0, 44, self.width(), self.height() - 44 - 26)
        scale = area.height() / ((top - bottom) or 1)
        zero = area.y() + top * scale
        slot = area.width() / len(self.bars)
        wide = min(44, slot * .36)
        for i, b in enumerate(self.bars):
            center = slot * (i + .5)
            for j, (key, _n, color) in enumerate(series):
                v = b[key]
                if v is None:
                    continue
                left = center - wide - 1 if j == 0 else center + 1
                size = max(abs(v) * scale, 1.5)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawRoundedRect(QRectF(left, zero - size if v >= 0 else zero, wide, size), 3, 3)
                p.setPen(QColor(theme.INK if i == len(self.bars) - 1 else theme.MUTED))
                p.setFont(theme.font(11))
                # 營收標在左、淨利標在右，避免數字相疊
                box = QRectF(center - slot / 2, zero - size - 17, slot / 2 - 1, 15) if j == 0 else \
                    QRectF(center + 1, zero - size - 17 if v >= 0 else zero + size + 2, slot / 2, 15)
                p.drawText(box, Qt.AlignmentFlag.AlignRight if j == 0 else Qt.AlignmentFlag.AlignLeft, self.amount(v))
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.font(12))
            p.drawText(QRectF(center - slot / 2, self.height() - 20, slot, 18), Qt.AlignmentFlag.AlignCenter, b["label"])
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(0, zero), QPointF(area.right(), zero))


class OddChart(QWidget):
    """異象卡片的小圖：直條、橫條或走勢線。零點為基準，暖色向上、冷色向下。"""

    def __init__(self, chart):
        super().__init__()
        self.chart, self.at = chart, None
        self.setFixedHeight(24 * len(chart["labels"]) + 6 if chart["type"] == "rows" else 150)
        self.setMouseTracking(True)

    def mouseMoveEvent(self, e):
        self.at = e.position().x()
        self.update()

    def leaveEvent(self, _):
        self.at = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        getattr(self, "_" + self.chart["type"])(p, self.chart)

    @staticmethod
    def color(v):
        return QColor("#E08A1E" if v > 0 else "#4C8BE6")

    def _bars(self, p, c):
        values, labels = c["values"], c["labels"]
        top, bottom = max(values + [0]), min(values + [0])
        area = QRectF(0, 18, self.width(), self.height() - 18 - (50 if c.get("axis") else 36))
        scale = area.height() / ((top - bottom) or 1)
        zero, slot = area.y() + top * scale, area.width() / len(values)
        hover = int(self.at // slot) if self.at is not None and 0 <= self.at < self.width() else None
        shown = set(c.get("mark", range(len(values)))) if c.get("sparse") else set(range(len(values)))
        if c.get("sparse") and hover is not None:
            shown = {hover}
        p.setFont(theme.font(11))
        wide = min(34, slot * .68)
        used = []
        for i, v in enumerate(values):
            size = max(abs(v) * scale, 1.5)
            color = self.color(v)
            if "mark" in c and i not in c["mark"] and i != hover:
                color.setAlpha(120)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            center = slot * (i + .5)
            p.drawRoundedRect(QRectF(center - wide / 2, zero - size if v > 0 else zero, wide, size), 2, 2)
            if i in shown and all(abs(center - u) > 36 for u in used if len(values) > 12):
                used.append(center)
                left = max(-6, min(self.width() - 40, center - 23))
                p.setPen(QColor(theme.INK))
                p.drawText(QRectF(left, zero - size - 16 if v > 0 else zero + size + 1, 46, 15), Qt.AlignmentFlag.AlignCenter, c["texts"][i])
            if len(values) <= 12 or i % 3 == 2 or i == 0 or i == hover:
                if len(values) <= 12 or hover is None or i == hover:
                    p.setPen(QColor(theme.MUTED))
                    p.drawText(QRectF(center - 30, area.bottom() + 17, 60, 15), Qt.AlignmentFlag.AlignCenter, labels[i])
        p.setPen(QPen(QColor("#C3CDDA"), 1))
        p.drawLine(QPointF(0, zero), QPointF(self.width(), zero))
        if c.get("axis"):
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(0, self.height() - 16, self.width(), 15), Qt.AlignmentFlag.AlignCenter, c["axis"])

    def _rows(self, p, c):
        values = c["values"]
        limit = c.get("limit") or max(abs(v) for v in values) or 1
        name, number = 96, 52
        area = QRectF(name, 0, self.width() - name - number, self.height())
        low = min(values + [0]) < 0
        high = max(values + [0]) > 0
        zero = area.x() + (area.width() / 2 if low and high else area.width() if low else 0)
        scale = (area.width() / 2 if low and high else area.width()) / limit
        p.setFont(theme.font(12))
        for i, v in enumerate(values):
            y = 24 * i + 3
            p.setPen(QColor(theme.INK))
            p.drawText(QRectF(0, y, name - 8, 20), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(c["labels"][i], Qt.TextElideMode.ElideRight, name - 8))
            p.drawText(QRectF(area.right(), y, number, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, c["texts"][i])
            size = max(abs(v) * scale, 1.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.color(v))
            p.drawRoundedRect(QRectF(zero if v > 0 else zero - size, y + 4, size, 12), 2, 2)
        p.setPen(QPen(QColor("#C3CDDA"), 1))
        p.drawLine(QPointF(zero, 0), QPointF(zero, self.height()))

    def _lines(self, p, c):
        past, futures, middle = c["past"], c["futures"], c["middle"]
        every = past + [v for f in futures for v in f]
        low, high = min(every), max(every)
        area = QRectF(0, 8, self.width() - 46, self.height() - 32)
        n = len(past) - 1
        x = lambda i: area.x() + area.width() * i / (2 * n)
        y = lambda v: area.bottom() - (v - low) / ((high - low) or 1) * area.height()

        def draw(values, start, color, width):
            p.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF([QPointF(x(start + i), y(v)) for i, v in enumerate(values)]))
        p.setPen(QPen(QColor("#C3CDDA"), 1, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(x(n), 0), QPointF(x(n), area.bottom()))
        for f in futures:
            draw(f, n, "#C3CDDA", 1.4)
        draw(past, 0, theme.INK, 2)
        color = self.color(middle[-1])
        draw(middle, n, color, 2.6)
        p.setFont(theme.font(12, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.tone(middle[-1])))
        p.drawText(QRectF(area.right() + 4, y(middle[-1]) - 9, 44, 18), Qt.AlignmentFlag.AlignVCenter, theme.percent(middle[-1]))
        p.setFont(theme.font(11))
        p.setPen(QColor(theme.MUTED))
        for text, i, align in (("20 天前", 0, Qt.AlignmentFlag.AlignLeft), ("現在", n, Qt.AlignmentFlag.AlignHCenter),
                               ("20 天後", 2 * n, Qt.AlignmentFlag.AlignRight)):
            at = x(i) - {0: 0, n: 40, 2 * n: 80}[i]
            p.drawText(QRectF(at, area.bottom() + 6, 80, 16), align, text)
