"""走勢圖（折線、日週月 K）與預報，以及財報、異象的小圖。"""
from datetime import date

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..classic import marks_for
from ..forecast import MODEL_NAME, MODELS
from . import theme

HISTORY = (30, 30, 30, 45, 90, 160)        # 期間越長，往回看的歷史越多
PAST = (("高標", "#A9B4C1", Qt.PenStyle.DashLine, 1.3), ("平均", "#566273", Qt.PenStyle.SolidLine, 1.7),
        ("低標", "#A9B4C1", Qt.PenStyle.SolidLine, 1.3),         # 過往預測的三條線
        ("價格不變", "#8A4FC4", Qt.PenStyle.DotLine, 1.8))       # 對照：直接拿當時的價格當預測
AHEAD = 10                                  # 期間再短也至少畫出未來 10 天


def forecast_points(model, total, view, step, slot) -> list[int]:
    """要畫成圓點的天數。太擠時隔幾天畫一點，所選期間一定保留。"""
    if model.rstrip("+") in ("lstm", "rnn"):        # 中間是內插的，只標真正預測的日子
        days = [d for d in marks_for(total) if d <= view]
    else:
        gap = next((g for g in (1, 2, 5, 10) if g * slot >= 9), 21)
        days = [d for d in range(1, view + 1) if d % gap == 0]
    return sorted({*days, step})


def nice_ticks(low, high, count=4):
    raw = (high - low) / count
    power = 10 ** len(str(int(1 / raw))) if raw < 1 else 1
    unit = 1 / power if raw < 1 else 10 ** (len(str(int(raw))) - 1)
    step = next((m * unit for m in (1, 2, 2.5, 5, 10) if m * unit >= raw), 10 * unit)
    first = int(low / step) * step
    ticks = [first + i * step for i in range(count + 4)]
    return [t for t in ticks if low <= t <= high]


def resample(bars, mode) -> list[tuple]:
    """日 K 合併成週 K 或月 K：[(日期, 開, 高, 低, 收, 量)]，日期取該週或該月最後一個交易日。"""
    if mode not in ("week", "month"):
        return bars
    out, last = [], None
    for d, o, h, l, c, v in bars:
        key = d[:7] if mode == "month" else date.fromisoformat(d).isocalendar()[:2]
        if key == last:
            p = out[-1]
            out[-1] = (d, p[1], max(p[2], h), min(p[3], l), c, p[5] + v)
        else:
            out.append((d, o, h, l, c, v))
        last = key
    return out


def average(values, n) -> list:
    total = np.cumsum([0.0] + list(values))
    return [None] * min(n - 1, len(values)) + ((total[n:] - total[:-n]) / n).tolist()


class ForecastChart(QWidget):
    """實際價格與預報。滾輪縮放時間範圍，按住拖曳看更早，按兩下還原。"""
    LEFT, RIGHT, TOP, BOTTOM = 62, 118, 26, 46
    DEFAULT = dict(day=60, week=60, month=36)
    MA = ((5, "#E08A1E"), (20, "#2F55D4"), (60, "#8A4FC4"))

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(260)
        self.setMouseTracking(True)
        self.report, self.index, self.cursor_x = None, 0, None
        self.daily, self.quote, self.mode, self.past = [], None, "line", []
        self.count, self.back, self.drag = None, 0, None
        self.cache = {}

    # 資料 -------------------------------------------------------------------
    def show_report(self, report, index):
        if not self.report or self.report["entry"]["symbol"] != report["entry"]["symbol"]:
            self.count, self.back, self.quote = None, 0, None
            self.daily, self.past = [], []
        self.report, self.index = report, index
        if not self.daily:          # 完整日線載入前先用報告附的收盤
            h = report["history"]
            self.daily = [(d, c, c, c, c, 0) for d, c in zip(h["dates"], h["closes"])]
        self.cache = {}
        self.update()

    def show_bars(self, bars):
        self.daily, self.cache = [tuple(b) for b in bars], {}
        self.update()

    def show_past(self, past):
        """六個期間各一組 [(目標日, 高標, 平均, 低標)]。"""
        self.past = past
        self.update()

    def show_quote(self, quote):
        self.quote, self.cache = quote, {}
        self.update()

    def set_mode(self, mode):
        self.mode, self.count, self.back, self.cache = mode, None, 0, {}
        self.update()

    def bars(self) -> list[tuple]:
        """目前模式的完整序列。盤中會多一根還沒收盤的。"""
        if "bars" not in self.cache:
            rows = [b for b in self.daily if b[0] <= self.report["date"]]
            if self.mode != "line" and (now := self.today()):
                rows = rows + [now]
            self.cache["bars"] = resample(rows, self.mode)
        return self.cache["bars"]

    def today(self):
        q = self.quote
        if q and q["time"][:10] > self.report["date"]:
            return (q["time"][:10], q["open"], q["high"], q["low"], q["price"], q["volume"])

    @property
    def visible_count(self):
        return self.count or (HISTORY[self.index] if self.mode == "line" else self.DEFAULT[self.mode])

    # 操作 -------------------------------------------------------------------
    def wheelEvent(self, e):
        if not self.report:
            return
        total = len(self.bars())
        size = self.visible_count * (1 / 1.18 if e.angleDelta().y() > 0 else 1.18)
        size = max(10, min(total, round(size) + (1 if e.angleDelta().y() < 0 else -1)))
        self.count = size
        self.back = max(0, min(self.back, total - size))
        self.update()
        e.accept()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = (e.position().x(), self.back)

    def mouseReleaseEvent(self, _):
        self.drag = None

    def mouseDoubleClickEvent(self, _):
        self.count, self.back = None, 0
        self.update()

    def mouseMoveEvent(self, e):
        self.cursor_x = e.position().x()
        if self.drag and self.report:
            start, back = self.drag
            step = max(1.0, (self.width() - self.LEFT - self.RIGHT) / self.visible_count)
            most = max(0, len(self.bars()) - self.visible_count)
            self.back = max(0, min(most, round(back + (self.cursor_x - start) / step)))
        self.update()

    def leaveEvent(self, _):
        self.cursor_x = None
        self.update()

    # 繪製 -------------------------------------------------------------------
    def paintEvent(self, _):
        if not self.report:
            return
        r, h = self.report, self.report["horizons"][self.index]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        every, line = self.bars(), self.mode == "line"
        end = len(every) - self.back
        begin = max(0, end - self.visible_count)
        bars, ahead = every[begin:end], self.back == 0       # 往前拖曳時不畫預報
        last, main = r["close"], h["model"]
        step = min(max(h["step"], AHEAD), len(r["paths"][main])) if ahead else 0     # 畫到第幾天，可能比所選期間長
        paths = {m: [[last] * 3] + [[last * v for v in q] for q in path[:step]] for m, path in r["paths"].items() if m in (main, *MODELS)} if ahead else {}
        now = self.today() if line and ahead else None
        highs = [b[4] if line else b[2] for b in bars]
        lows = [b[4] if line else b[3] for b in bars]
        values = highs + lows + [v for m, path in paths.items() for q in path for v in (q if m == main else q[1:2])]
        if now:
            values += [now[4]]
        old = {d: v for d, *v in self.past[self.index]} if line and self.past else {}
        # 畫面上第幾天: (高標, 平均, 低標, 價格不變)
        old = {i: (*old[b[0]], every[begin + i - h["step"]][4]) for i, b in enumerate(bars) if b[0] in old and begin + i >= h["step"]}
        values += [v for row in old.values() for v in row]
        averages = []
        if not line:
            closes = [b[4] for b in every]
            for n, color in self.MA:
                full = self.cache.setdefault(f"ma{n}", average(closes, n))[begin:end]
                averages.append((n, color, full))
                values += [v for v in full if v is not None]
        low, high = min(values), max(values)
        pad = (high - low or last * .01) * .08
        low, high = low - pad, high + pad
        volume = not line and any(b[5] for b in bars)
        top = self.TOP + (18 if old else 0)         # 過往預測的圖例有兩行
        whole = QRectF(self.LEFT, top, self.width() - self.LEFT - self.RIGHT, self.height() - top - self.BOTTOM)
        area = QRectF(whole.x(), whole.y(), whole.width(), whole.height() * (.74 if volume else 1))
        n = len(bars)
        # 預報段至少占四成寬度，才放得下逐日的點
        split = min(1 - step / (n + step), .58) if ahead else 1
        slot = area.width() * split / (n if not line else max(n - 1, 1))
        edge = area.x() + area.width() * split

        def x(i):
            if i < n:
                return area.x() + slot * (i + (0 if line else .5))
            return edge + (area.right() - edge) * (i - n + 1) / step

        def y(v):
            return area.bottom() - (v - low) / (high - low) * area.height()

        dots = forecast_points(main, len(r["paths"][main]), step, h["step"], (area.right() - edge) / step) if ahead else []
        self._axes(p, area, whole, x, y, low, high, bars, n, edge if ahead else None)
        up, down = theme.rise(), theme.fall()
        if line:
            for k in (0, 2, 1, 3):      # 對照線幾乎與平均重疊，點線畫在上面兩條都看得到
                _name, color, style, width = PAST[k]
                self._curve(p, [(x(i), y(v[k])) for i, v in old.items()], color, width, style)
            if old:
                self._past_legend(p, h["step"])
            for rising, color in ((True, up), (False, down)):
                pieces = [QLineF(x(i - 1), y(bars[i - 1][4]), x(i), y(bars[i][4])) for i in range(1, n)
                          if (bars[i][4] >= bars[i - 1][4]) == rising]
                p.setPen(QPen(QColor(color), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLines(pieces)
        else:
            self._candles(p, bars, x, y, slot, up, down)
            for _n, color, row in averages:
                self._curve(p, [(x(i), y(v)) for i, v in enumerate(row) if v is not None], color)
            if volume:
                self._volume(p, bars, begin, end, every, x, slot, QRectF(whole.x(), area.bottom() + 10, whole.width(), whole.bottom() - area.bottom() - 10), up, down)
            self._legend(p, [(f"MA{n}", color) for n, color, row in averages if any(v is not None for v in row)])
        if ahead:
            self._forecast(p, area, x, y, edge, n, paths, main, h, dots, r["targets"])
            self._days(p, whole, x, n, dots, paths[main], last, h["step"], r["targets"])
        if now and step:
            at = QPointF(x(n), y(now[4]))
            p.setPen(QPen(QColor(theme.CARD), 2))
            p.setBrush(QColor(up if now[4] >= last else down))
            p.drawEllipse(at, 6, 6)
        if self.cursor_x is not None and area.x() <= self.cursor_x <= area.right() and not self.drag:
            self._readout(p, area, whole, x, y, bars, every, begin, r["targets"][:step], paths.get(main), n, last, old)

    def _axes(self, p, area, whole, x, y, low, high, bars, n, edge):
        p.setFont(theme.font(11))
        for t in nice_ticks(low, high):
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(area.x(), y(t)), QPointF(area.right(), y(t)))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(0, y(t) - 8, self.LEFT - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, theme.price(t))
        if edge is not None:
            p.setPen(QPen(QColor("#C3CDDA"), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(edge, area.y()), QPointF(edge, whole.bottom()))
        p.setPen(QColor(theme.MUTED))
        long = bars[0][0][:4] != bars[-1][0][:4]
        name = lambda d: f"{d[:4]}/{theme.short_date(d)}" if long and d[:4] != bars[-1][0][:4] else theme.short_date(d)
        labels = [(area.x(), Qt.AlignmentFlag.AlignLeft, name(bars[0][0]))]
        room = x(n - 1) - area.x()
        for k in range(1, int(room // 150) + 1):        # 中間每隔約 150px 標一個日期
            i = round((n - 1) * k / (int(room // 150) + 1))
            labels.append((x(i) - 50, Qt.AlignmentFlag.AlignHCenter, name(bars[i][0])))
        # 靠右對齊，把右邊留給預報的日期
        labels.append((x(n - 1) - 104, Qt.AlignmentFlag.AlignRight, name(bars[-1][0])))
        for at, align, text in labels:
            p.drawText(QRectF(at, whole.bottom() + 8, 100, 18), align, text)

    @staticmethod
    def _days(p, whole, x, n, dots, fan, last, step, targets):
        """預報日期與預估漲跌。空間有限，所選期間優先，其餘放得下才標。"""
        shown = [step]
        for d in reversed(dots):
            if x(n - 1 + d) - x(n) >= 26 and all(abs(x(n - 1 + d) - x(n - 1 + o)) >= 50 for o in shown):
                shown.append(d)
        for d in shown:
            change = fan[d][1] / last - 1
            at = x(n - 1 + d) - 30
            p.setFont(theme.font(11, QFont.Weight.DemiBold if d == step else QFont.Weight.Normal))
            p.setPen(QColor(theme.INK if d == step else theme.MUTED))
            p.drawText(QRectF(at, whole.bottom() + 8, 60, 16), Qt.AlignmentFlag.AlignHCenter, theme.short_date(targets[d - 1]))
            p.setPen(QColor(theme.tone(change)))
            p.drawText(QRectF(at, whole.bottom() + 24, 60, 16), Qt.AlignmentFlag.AlignHCenter, theme.percent(change))

    @staticmethod
    def _curve(p, points, color, width=1.4, style=Qt.PenStyle.SolidLine):
        p.setPen(QPen(QColor(color), width, style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(*q) for q in points]))

    @staticmethod
    def _candles(p, bars, x, y, slot, up, down):
        body = max(1.0, min(14.0, slot * .7))
        for i, (_d, o, h, l, c, _v) in enumerate(bars):
            color = QColor(up if c >= o else down)
            p.setPen(QPen(color, 1))
            p.drawLine(QPointF(x(i), y(h)), QPointF(x(i), y(l)))
            p.fillRect(QRectF(x(i) - body / 2, y(max(o, c)), body, max(1.0, abs(y(o) - y(c)))), color)

    def _volume(self, p, bars, begin, end, every, x, slot, box, up, down):
        top = max(b[5] for b in bars) or 1
        body = max(1.0, min(14.0, slot * .7))
        for i, b in enumerate(bars):
            color = QColor(up if b[4] >= b[1] else down)
            color.setAlpha(110)
            size = b[5] / top * box.height()
            p.fillRect(QRectF(x(i) - body / 2, box.bottom() - size, body, size), color)
        volumes = [b[5] for b in every]
        for n, color in self.MA[:2]:
            row = self.cache.setdefault(f"va{n}", average(volumes, n))[begin:end]
            self._curve(p, [(x(i), box.bottom() - min(v / top, 1) * box.height()) for i, v in enumerate(row) if v is not None], color)
        p.setPen(QColor(theme.MUTED))
        p.setFont(theme.font(11))
        p.drawText(QRectF(0, box.y(), self.LEFT - 8, 16), Qt.AlignmentFlag.AlignRight, "成交量")

    def _legend(self, p, names):
        at = self.LEFT
        p.setFont(theme.font(11, QFont.Weight.DemiBold))
        for text, color in names:
            p.setPen(QColor(color))
            p.drawText(QPointF(at, 14), text)
            at += p.fontMetrics().horizontalAdvance(text) + 12

    def _past_legend(self, p, step):
        at = self.LEFT
        p.setFont(theme.font(11))
        for text, color, style, width in PAST:
            p.setPen(QPen(QColor(color), width, style))
            p.drawLine(QPointF(at, 10), QPointF(at + 20, 10))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(at + 25, 14), text)
            at += p.fontMetrics().horizontalAdvance(text) + 37
        p.drawText(QPointF(at, 14), f"都以 {step} 天前的資料預測")
        p.drawText(QPointF(self.LEFT, 32), "高、低標是當天誤差排前 25%、後 25% 的策略。灰線落後，是因為預測接近當時的價格。")

    def _forecast(self, p, area, x, y, edge, n, paths, main, h, dots, targets):
        """採用的策略畫成彩色線與 80% 區間，其他候選是灰線。超過所選期間的點是空心。"""
        step = h["step"]
        at = lambda i: x(n - 1 + i) if i else edge
        fan = paths[main]
        color = QColor(theme.tone(h["change"]) if h["kind"] != "cloud" else theme.MUTED)
        soft = QColor(color)
        soft.setAlpha(34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(soft)
        p.drawPolygon(QPolygonF([QPointF(at(i), y(q[2])) for i, q in enumerate(fan)]
                                + [QPointF(at(i), y(q[0])) for i, q in reversed(list(enumerate(fan)))]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for m, path in paths.items():
            if m != main:
                self._curve(p, [(at(i), y(q[1])) for i, q in enumerate(path)], "#B4BFCC", 1.1)
        self._curve(p, [(at(i), y(q[1])) for i, q in enumerate(fan)], color, 2.6)
        for d in dots:
            if d != step:
                p.setPen(QPen(color, 1.4))
                p.setBrush(color if d < step else QColor(theme.CARD))
                p.drawEllipse(QPointF(at(d), y(fan[d][1])), 2.6, 2.6)
        p.setPen(QPen(QColor(theme.CARD), 2))
        p.setBrush(color)
        p.drawEllipse(QPointF(at(step), y(fan[step][1])), 5.5, 5.5)
        finish = y(fan[-1][1])
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(color)
        lines = [MODEL_NAME[main]] + (["＋相關市場"] if main.endswith("+") else []) + [f"{theme.short_date(targets[step - 1])}  {theme.price(fan[step][1])}"]
        half = 9 * len(lines)
        middle = max(area.y() + half, min(area.bottom() - half, finish))
        p.setFont(theme.font(12, QFont.Weight.DemiBold))
        p.drawText(QRectF(area.right() + 12, middle - half, self.RIGHT - 14, 2 * half), Qt.AlignmentFlag.AlignVCenter, "\n".join(lines))

    def _readout(self, p, area, whole, x, y, bars, every, begin, targets, fan, n, last, old):
        i = min(range(n + len(targets)), key=lambda j: abs(x(j) - self.cursor_x))
        if i < n:
            d, o, h, l, c, v = bars[i]
            before = every[begin + i - 1][4] if begin + i else None
            change = f"  {theme.percent(c / before - 1)}" if before else ""
            lines, value = [d.replace("-", "/"), theme.price(c) + change], c
            if self.mode != "line":
                lines += [f"開 {theme.price(o)}  高 {theme.price(h)}", f"低 {theme.price(l)}  收 {theme.price(c)}"]
                lines += [f"量 {theme.amount(v)}"] if v else []
            if i in old:
                lines += [f"平均預測 {theme.price(old[i][1])}", f"高標 {theme.price(old[i][0])}  低標 {theme.price(old[i][2])}",
                          f"價格不變 {theme.price(old[i][3])}"]
        else:
            low, value, high = fan[i - n + 1]
            lines = [f"{targets[i - n].replace('-', '/')} 預報", f"{theme.price(value)}  {theme.percent(value / last - 1)}", f"{theme.price(low)} – {theme.price(high)}"]
        p.setPen(QPen(QColor(theme.FAINT), 1))
        p.drawLine(QPointF(x(i), area.y()), QPointF(x(i), whole.bottom()))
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
                p.drawText(box, Qt.AlignmentFlag.AlignRight if j == 0 else Qt.AlignmentFlag.AlignLeft, theme.amount(v))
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
