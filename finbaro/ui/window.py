"""點擊後的完整介面：左邊搜尋與關注清單，右邊預報、新聞、財報。"""
import time
from datetime import datetime, timezone

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from ..catalog import KIND_LABEL
from ..forecast import FULL_NAME, MIN_PERIODS, MIN_TRIALS, MODE_NAME, MODEL_NAME, labels
from ..quotes import NAMES
from . import theme
from .chart import AHEAD, ForecastChart, OddChart, QuarterBars
from .theme import draw_weather, font

Bold = QFont.Weight.DemiBold
ENTRY = Qt.ItemDataRole.UserRole


def label(text="", size=14, color=theme.INK, weight=QFont.Weight.Normal, wrap=False):
    """外部文字一律當純文字，不解讀 HTML。"""
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(wrap)
    w.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{int(weight)};background:transparent;")
    return w


def clear(layout):
    while layout.count():
        entry = layout.takeAt(0)
        if entry.widget():
            entry.widget().hide()       # 刪除會延後，先隱藏避免新舊重疊
            entry.widget().deleteLater()
        elif entry.layout():
            clear(entry.layout())


def ago(iso):
    minutes = int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() // 60)
    return f"{max(minutes, 1)} 分鐘前" if minutes < 60 else f"{minutes // 60} 小時前" if minutes < 1440 else f"{minutes // 1440} 天前"


def newest(report, quote):
    """(價格, 前一天收盤, 是否為報價)。報價比最近收盤新時以報價為準，都沒有就是 None。"""
    if quote and (not report or quote["time"][:10] > report["date"]):
        return quote["price"], quote["prev"], True
    return (report["close"], report["close"] / (1 + report["change"]), False) if report else None


class WatchList(QListWidget):
    """可以拖曳排序的清單。拖曳時其他列即時讓位，放開才存檔。"""
    arranged = Signal()

    def __init__(self):
        super().__init__()
        self.fixed = False          # 搜尋結果不能排序
        self.press = self.moving = None
        self.moved = False

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if e.button() == Qt.MouseButton.LeftButton and not self.fixed:
            self.press, self.moving, self.moved = e.position().toPoint(), self.itemAt(e.position().toPoint()), False

    def mouseMoveEvent(self, e):
        if not self.moving:
            return super().mouseMoveEvent(e)
        at = e.position().toPoint()
        if not self.moved and (at - self.press).manhattanLength() < QApplication.startDragDistance():
            return
        self.moved = True
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        here = self.row(self.moving)
        over = self.itemAt(QPoint(self.viewport().width() // 2, max(0, min(at.y(), self.viewport().height() - 1))))
        there = self.row(over) if over else self.count() - 1
        if there != here:
            self.takeItem(here)
            self.insertItem(there, self.moving)
            self.setCurrentItem(self.moving)
        self.scrollToItem(self.moving)

    def mouseReleaseEvent(self, e):
        moved, self.moving, self.moved = self.moved, None, False
        self.blockSignals(moved)        # 拖曳結束不算點擊
        super().mouseReleaseEvent(e)
        self.blockSignals(False)
        if moved:
            self.viewport().unsetCursor()
            self.arranged.emit()


class LinkButton(QPushButton):
    """新聞標題：依可用寬度截斷，完整標題放在提示。"""

    def __init__(self, text, url):
        super().__init__(objectName="link")
        self.full = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setText(self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, self.width() - 4).replace("&", "&&"))


class RowDelegate(QStyledItemDelegate):
    """關注清單顯示價格、漲跌與下一個交易日的天氣；搜尋結果顯示加入或已關注。"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def sizeHint(self, *_):
        return QSize(200, 54)

    def paint(self, p, option, index):
        entry = index.data(ENTRY)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(option.rect).adjusted(6, 2, -6, -2)
        chosen = entry["symbol"] == self.window.symbol
        if chosen or option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#E3EAFB" if chosen else theme.HOVER))
            p.drawRoundedRect(box, 9, 9)
        text = box.adjusted(12, 7, -52, -7)
        engine = self.window.engine
        price = None if self.window.searching else newest(engine.report(entry["symbol"]), engine.quotes.latest.get(entry["symbol"]))
        note = entry["code"] + ("" if not self.window.searching else f' · {KIND_LABEL[entry["kind"]]}')
        value, change, color = "", "", theme.MUTED
        if price:
            now, before, _ = price
            value, color = theme.price(now), theme.moved(now - before)
            change = f"{theme.points(now - before, now)}  {theme.percent(now / before - 1)}"
        # 右邊的數字一定完整，左邊的名稱放不下才截斷
        for left, right, size, ink, tint, side in ((entry["name"], value, 14, theme.INK, theme.INK, Qt.AlignmentFlag.AlignTop),
                                                   (note, change, 12, theme.MUTED, color, Qt.AlignmentFlag.AlignBottom)):
            p.setFont(font(size, Bold if size == 14 else QFont.Weight.Normal))
            p.setPen(QColor(tint))
            p.drawText(text, side | Qt.AlignmentFlag.AlignRight, right)
            room = int(text.width()) - (p.fontMetrics().horizontalAdvance(right) + 10 if right else 0)
            p.setPen(QColor(ink))
            p.drawText(text, side, p.fontMetrics().elidedText(left, Qt.TextElideMode.ElideRight, room))
        mark = QRectF(box.right() - 44, box.center().y() - 16, 32, 32)
        if self.window.searching:
            watched = entry["symbol"] in self.window.engine.watch
            p.setPen(QPen(QColor(theme.FAINT if watched else theme.ACCENT), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            c = mark.center()
            if watched:
                p.drawPolyline([c.toPoint() + QPoint(*d) for d in ((-5, 0), (-1, 4), (6, -5))])
            else:
                p.drawLine(int(c.x() - 6), int(c.y()), int(c.x() + 6), int(c.y()))
                p.drawLine(int(c.x()), int(c.y() - 6), int(c.x()), int(c.y() + 6))
        else:
            report = engine.report(entry["symbol"])
            if report:
                draw_weather(p, mark, report["horizons"][0]["kind"])
        p.restore()


class ForecastCard(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setMinimumSize(104, 194)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.data = None

    def set_data(self, data):
        self.data = data
        if data:
            self.setAccessibleName(f'{data["label"]} {theme.KIND_NAME[data["kind"]]} {theme.percent(data["change"])}')
            self.setToolTip(f'{theme.KIND_NAME[data["kind"]]}，採用{theme.spaced(FULL_NAME[data["model"]])}。{theme.record(data)}。「不變」是直接猜價格不變')
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        p.setPen(QPen(QColor(theme.ACCENT if on else "#B7C4DC" if self.underMouse() or self.hasFocus() else theme.LINE), 2 if on else 1))
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(box, 12, 12)
        d = self.data
        if not d:
            return
        center = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        p.setPen(QColor(theme.INK))
        p.setFont(font(14, Bold))
        p.drawText(QRectF(box.x(), box.y() + 10, box.width(), 18), center, d["label"])
        p.setPen(QColor(theme.MUTED))
        p.setFont(font(11))
        p.drawText(QRectF(box.x(), box.y() + 28, box.width(), 15), center, theme.short_date(d["target"]))
        draw_weather(p, QRectF(box.center().x() - 24, box.y() + 44, 48, 48), d["kind"])
        p.setPen(QColor(theme.tone(d["change"]) if d["kind"] != "cloud" else theme.MUTED))
        p.setFont(font(17, Bold))
        p.drawText(QRectF(box.x(), box.y() + 94, box.width(), 22), center, theme.percent(d["change"]))
        good = theme.verdict(d)
        p.setPen(QColor(theme.ACCENT if good.endswith("%") else theme.MUTED))
        p.setFont(font(11, Bold))
        p.drawText(QRectF(box.x(), box.y() + 117, box.width(), 16), center, good)
        if d["skill"] is not None:
            p.setPen(QColor(theme.MUTED))
            p.setFont(font(11))
            p.drawText(QRectF(box.x(), box.y() + 132, box.width(), 16), center, f'方向對 {d["right"]:.0%}')
        p.setPen(QColor(theme.INK))
        p.setFont(font(12, Bold))
        p.drawText(QRectF(box.x(), box.y() + 152, box.width(), 16), center, MODEL_NAME[d["model"]])
        p.setPen(QColor(theme.ACCENT if d["model"].endswith("+") else theme.MUTED))
        p.setFont(font(11))
        p.drawText(QRectF(box.x(), box.y() + 168, box.width(), 16), center, MODE_NAME[d["model"]])


class MainWindow(QWidget):
    settings_requested = Signal(object)
    focused = Signal()          # 換了商品，或視窗收起、打開

    def __init__(self, engine):
        super().__init__()
        self.engine, self.symbol, self.searching, self.loaded = engine, None, False, 0.0
        self.quote, self.online = {}, None
        self.setObjectName("window")
        self.setWindowTitle("金融氣象局")
        self.setStyleSheet(theme.QSS)
        self.resize(1104, 780)
        self.setMinimumSize(1012, 620)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._side())
        root.addWidget(self._detail(), 1)
        QShortcut(QKeySequence("Ctrl+F"), self, self.search.setFocus)
        QShortcut(QKeySequence("Esc"), self, self._escape)
        self.report = None
        self.set_live(None)
        self.show_watch()

    # 版面 -------------------------------------------------------------------
    def _side(self):
        side = QFrame(objectName="side")
        side.setFixedWidth(300)
        box = QVBoxLayout(side)
        box.setContentsMargins(0, 16, 0, 12)
        self.search = QLineEdit(placeholderText="搜尋股票、ETF 或代號", clearButtonEnabled=True)
        self.search.setAccessibleName("搜尋商品")
        self.search.textChanged.connect(self._search)
        self.search.returnPressed.connect(self._open_first)
        holder = QHBoxLayout()
        holder.setContentsMargins(14, 0, 14, 6)
        holder.addWidget(self.search)
        box.addLayout(holder)
        self.list = WatchList()
        self.list.arranged.connect(self._arrange)
        self.list.setItemDelegate(RowDelegate(self))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.itemClicked.connect(self._clicked)
        self.list.itemActivated.connect(lambda i: self.open(i.data(ENTRY)))
        box.addWidget(self.list, 1)
        self.empty = label("", 13, theme.MUTED, wrap=True)
        self.empty.setContentsMargins(20, 0, 20, 0)
        self.empty.hide()
        box.addWidget(self.empty)
        foot = QHBoxLayout()
        foot.setContentsMargins(20, 0, 12, 0)
        self.live, self.status = label("", 13, weight=Bold), label("", 12, theme.MUTED)
        state = QVBoxLayout()
        state.setSpacing(0)
        state.addWidget(self.live)
        state.addWidget(self.status)
        gear = QPushButton("設定")
        gear.clicked.connect(lambda: self.settings_requested.emit(gear))
        foot.addLayout(state, 1)
        foot.addWidget(gear)
        box.addLayout(foot)
        return side

    def _detail(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(24, 18, 24, 12)
        box.setSpacing(12)
        head = QHBoxLayout()
        names = QVBoxLayout()
        names.setSpacing(2)
        self.name, self.code = label("", 23, weight=Bold), label("", 13, theme.MUTED)
        names.addWidget(self.name)
        names.addWidget(self.code)
        prices = QVBoxLayout()
        prices.setSpacing(2)
        self.price, self.day = label("", 23, weight=Bold), label("", 13, theme.MUTED)
        self.unit = label("", 14, theme.MUTED, Bold)
        line = QHBoxLayout()
        line.setSpacing(6)
        line.addStretch()
        line.addWidget(self.price)
        line.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBottom)
        self.unit.setContentsMargins(0, 0, 0, 4)
        prices.addLayout(line)
        self.day.setAlignment(Qt.AlignmentFlag.AlignRight)
        prices.addWidget(self.day)
        self.follow = QPushButton()
        self.follow.clicked.connect(self._toggle)
        head.addLayout(names, 1)
        head.addWidget(self.follow)
        head.addSpacing(14)
        head.addLayout(prices)
        box.addLayout(head)

        self.body = QStackedWidget()
        box.addWidget(self.body, 1)
        self.message = label("", 15, theme.MUTED, wrap=True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body.addWidget(self.message)

        content = QWidget()
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.cards, group = [], QButtonGroup(self)
        for i in range(6):
            card = ForecastCard()
            card.clicked.connect(lambda _=False, i=i: self._choose(i))
            group.addButton(card, i)
            row.addWidget(card, 1)
            self.cards.append(card)
        self.cards[0].setChecked(True)
        inner.addLayout(row)
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tabs, tab_group, self.pages = [], QButtonGroup(self), QStackedWidget()
        for i, text in enumerate(("走勢", "新聞", "財報", "異象")):
            b = QPushButton(text, objectName="tab", checkable=True, checked=i == 0)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.pages.setCurrentIndex(i))
            tab_group.addButton(b, i)
            tabs.addWidget(b)
            self.tabs.append(b)
        tabs.addStretch()
        inner.addLayout(tabs)
        inner.addWidget(self.pages, 1)
        self.pages.addWidget(self._trend_page())
        self.news_box, news_page = self._scroll()
        self.fund_box, fund_page = self._scroll()
        self.pages.addWidget(news_page)
        self.pages.addWidget(fund_page)
        self.odd_box, odd_page = self._scroll()
        self.pages.addWidget(odd_page)
        self.body.addWidget(content)
        box.addWidget(label("「不變」是直接猜價格不變。贏不過它的預報沒有參考價值，而且多數都贏不過。預報僅供參考，不是投資建議。", 12, theme.MUTED))
        return page

    def _trend_page(self):
        card = QFrame(objectName="card")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 12, 8, 12)
        self.chart = ForecastChart()
        modes, group = QHBoxLayout(), QButtonGroup(self)
        modes.setSpacing(6)
        self.modes = []
        for text, mode in (("走勢", "line"), ("日K", "day"), ("週K", "week"), ("月K", "month")):
            b = QPushButton(text, objectName="mode", checkable=True, checked=mode == "line")
            b.clicked.connect(lambda _=False, m=mode: self.chart.set_mode(m))
            group.addButton(b)
            modes.addWidget(b)
            self.modes.append(b)
        modes.addStretch()
        modes.addWidget(label("滾輪縮放，拖曳看更早，按兩下還原", 12, theme.MUTED))
        modes.addSpacing(8)
        box.addLayout(modes)
        self.why = label("", 13, theme.MUTED, wrap=True)
        box.addWidget(self.chart, 1)
        box.addWidget(self.why)
        return card

    def _scroll(self):
        area = QScrollArea(widgetResizable=True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(objectName="plain")
        box = QVBoxLayout(inner)
        box.setContentsMargins(0, 0, 8, 0)
        box.setSpacing(10)
        area.setWidget(inner)
        return box, area

    # 清單與搜尋 -------------------------------------------------------------
    def _fill(self, entries, nothing=""):
        self.list.clear()
        for e in entries:
            i = QListWidgetItem()
            i.setData(ENTRY, e)
            i.setData(Qt.ItemDataRole.AccessibleTextRole, f'{e["name"]} {e["code"]}')
            self.list.addItem(i)
        self.empty.setText(nothing)
        self.empty.setVisible(not entries)

    def show_watch(self):
        if not self.searching and (self.list.fixed or self._order() != self.engine.watch) and not self.list.moving:
            self._fill([self.engine.catalog.find(s) for s in self.engine.watch])
            self.list.fixed = False
        self.list.viewport().update()
        self._buttons()

    def _order(self) -> list[str]:
        return [self.list.item(i).data(ENTRY)["symbol"] for i in range(self.list.count())]

    def _arrange(self):
        """拖曳期間清單若有增減，以引擎的內容為準，只套用順序。"""
        order, watch = self._order(), self.engine.watch
        self.engine.set_watch([s for s in order if s in watch] + [s for s in watch if s not in order])

    def _search(self, text):
        self.searching = bool(text.strip())
        if self.searching:
            self.list.fixed = True
            self._fill(self.engine.search(text), "清單裡沒有，正在線上搜尋" if len(text.strip()) > 1 else "再多輸入一個字")
        else:
            self.show_watch()

    def search_results(self, data):
        if self.searching and data["query"] == self.search.text():
            self._fill(data["items"], "找不到符合的商品，試試代號或公司全名。")

    def _open_first(self):
        if self.searching and self.list.count():
            self.open(self.list.item(0).data(ENTRY))

    def _clicked(self, i):
        entry = i.data(ENTRY)
        x = self.list.viewport().mapFromGlobal(self.cursor().pos()).x()
        if self.searching and x > self.list.viewport().width() - 56:
            self._toggle_entry(entry)
        else:
            self.open(entry)

    def _escape(self):
        self.search.clear() if self.search.text() else self.hide()

    # 詳細頁 -----------------------------------------------------------------
    def open(self, entry):
        """entry 可以是商品或代號。"""
        entry = self.engine.catalog.find(entry) if isinstance(entry, str) else entry
        if entry["symbol"] != self.symbol:
            self.symbol, self.entry = entry["symbol"], entry
            self.engine.catalog.remember(entry)
            self.tabs[2].setText("財報" if entry["kind"] == "stock" else "概況")
            for box, text in ((self.news_box, "讀取新聞中"), (self.fund_box, "讀取資料中"), (self.odd_box, "尋找異象中")):
                clear(box)
                box.addWidget(label(text, 14, theme.MUTED))
                box.addStretch()
            self.quote, self.loaded = {}, 0.0
            report = self.engine.report(self.symbol)
            self.show_report(report or dict(entry=entry))
            self.show_quote(dict(symbol=self.symbol, quote=self.engine.quotes.latest.get(self.symbol)))
            self.engine.load_bars(self.symbol)
            if report:
                self.engine.load_past(self.symbol)
            self.focused.emit()
            if not report:
                self.engine.refresh([self.symbol])
        if time.time() - self.loaded > 1800:        # 隔一陣子再打開時，新聞也要是新的
            self.loaded = time.time()
            self.engine.load_details(self.symbol)
        self.list.viewport().update()
        if not self.searching:
            self.list.setFocus()

    def show_report(self, report):
        if report["entry"]["symbol"] != self.symbol:
            self.list.viewport().update()
            return
        entry = self.entry
        self.name.setText(entry["name"])
        self.code.setText(f'{entry["code"]} · {KIND_LABEL[entry["kind"]]}')
        self._buttons()
        self.list.viewport().update()
        if "horizons" not in report:
            for w in (self.price, self.unit, self.day):
                w.setText("")
            self.message.setText(report.get("error") or "模型預報中，第一次約需一分鐘")
            self.body.setCurrentIndex(0)
            return
        for card, h, name in zip(self.cards, report["horizons"], labels(report)):
            card.set_data(dict(h, label=name))
        fresh = self.report is None or self.report["entry"]["symbol"] != self.symbol or self.report["date"] != report["date"]
        self.report = report
        self._header()
        self.body.setCurrentIndex(1)
        if fresh and self.loaded:
            self.engine.load_bars(self.symbol)      # 有新的收盤
            self.engine.load_past(self.symbol)
        self._choose(next(i for i, c in enumerate(self.cards) if c.isChecked()))

    def show_past(self, data):
        if data["symbol"] == self.symbol:
            self.chart.show_past(data["past"])

    def show_quote(self, data):
        self.list.viewport().update()
        if data["symbol"] == self.symbol and data["quote"]:
            self.quote = data["quote"]
            self._header()
            self.chart.show_quote(self.quote)

    def show_bars(self, data):
        if data["symbol"] == self.symbol and data["bars"]:
            self.chart.show_bars(data["bars"])

    def _header(self):
        """盤中或收盤價，報價比最近收盤新時以報價為準。"""
        r, q = self.report, self.quote
        if not r or r["entry"]["symbol"] != self.symbol:
            return
        value, before, live = newest(r, q)
        change, when = value / before - 1, f'{theme.short_date(r["date"])} 收盤'
        if live:
            when = f'{theme.short_date(q["time"])} 收盤'
            if q["open_now"]:           # 盤中用這台電腦的時間，收盤日期則依交易所當地
                when = datetime.fromisoformat(q["time"]).astimezone().strftime("%m/%d %H:%M 盤中").lstrip("0")
        self.price.setText(theme.price(value))
        self.unit.setText(r["currency"])
        self.day.setText(f'{when}  {"▲" if change > 0 else "▼" if change < 0 else ""} {theme.percent(change)}')
        self.day.setStyleSheet(f"color:{theme.moved(change)};font-size:13px;font-weight:600;background:transparent;")
        self.day.setToolTip(f'報價來源：{NAMES[q["source"]]}' if q else "")

    def _choose(self, i):
        self.chart.show_report(self.report, i)
        h = self.report["horizons"][i]
        text = f'{labels(self.report)[i]}採用{theme.spaced(FULL_NAME[h["model"]])}'
        if h["skill"] is None:
            text += f'。目前有 {h["count"]} 天的成績，滿 {MIN_TRIALS} 天才會顯示，缺的會在背景補算。'
        else:
            better, periods = round(h["skill"] * 100), h["count"] // h["step"]
            text += (f'：近一年 {h["count"]} 次預測，平均誤差 {h["error"]:.2%}，直接猜「價格不變」是 {h["naive"]:.2%}，'
                     + (f"準 {better}%" if better > 0 else f"差 {-better}%，參考價值低" if better < 0 else "兩者相當，參考價值低")
                     + f'。方向對 {h["right"]:.0%}。')
            if h["step"] > 5:
                text += f"這段時間只有約 {periods} 段不重疊的行情，" + ("樣本太少，成績可能只是巧合。" if periods < MIN_PERIODS else "成績要保守看待。")
        if h["total"] > 1:
            text += f'{h["total"]} 種策略中有 {h["agree"]} 種同方向。'
        if h["model"].endswith("+") and self.report["partners"]:
            text += f'參考市場：{"、".join(self.report["partners"])}。'
        if h["step"] < AHEAD:
            text += "空心點是同一策略再往後的預報，不在上述成績內。"
        self.why.setText(text)

    def _buttons(self):
        if not self.symbol:
            return
        watch = self.engine.watch
        watched = self.symbol in watch
        self.follow.setText("取消關注" if watched else "加入關注")
        self.follow.setEnabled(not watched or len(watch) > 1)

    def _toggle_entry(self, entry):
        self.engine.toggle(entry)
        if not self.engine.report(entry["symbol"]) and entry["symbol"] in self.engine.watch:
            self.engine.refresh([entry["symbol"]])

    def _toggle(self):
        self._toggle_entry(self.entry)

    def set_status(self, data):
        self.working = data["text"]
        self._status()

    def set_live(self, data):
        """綠點：報價持續更新中。紅點：連不上網路，畫面是最後一次的資料。"""
        self.online = data
        self.working = getattr(self, "working", "")
        self._status()

    def _status(self):
        d = self.online
        color, text = (theme.MUTED, "連線中") if not d else ("#12915A", "Live") if d["online"] else ("#D6333F", "Offline")
        self.live.setTextFormat(Qt.TextFormat.RichText)
        self.live.setText(f'<span style="color:{color}">●</span> {text}')
        self.status.setText(self.working or (f'更新於 {d["at"]:%H:%M:%S}' if d and d["at"] else ""))

    # 新聞 -------------------------------------------------------------------
    def show_news(self, data):
        if data["symbol"] != self.symbol:
            return
        box = self.news_box
        clear(box)
        digest = data.get("digest")
        if data.get("error"):
            box.addWidget(label(data["error"], 13, theme.MUTED))
        if not data["items"]:
            if not data.get("error"):
                box.addWidget(label("最近 30 天沒有找到相關新聞。", 14, theme.MUTED))
            box.addStretch()
            return
        card = QFrame(objectName="card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(18, 14, 18, 16)
        inner.setSpacing(9)
        top = QHBoxLayout()
        top.addWidget(label(f'近期消息{digest["tone"]}', 16, weight=Bold))
        top.addStretch()
        by = "AI 整理中" if data.get("pending") else f'{digest.get("service", "AI")} 整理' if digest["by"] == "llm" else "依標題自動分類"
        if digest.get("why"):
            by += f'（{digest["why"]}）'
        top.addWidget(label(by, 12, theme.MUTED))
        inner.addLayout(top)
        inner.addWidget(label(digest["summary"], 14, wrap=True))
        for point in digest["points"]:
            line = QHBoxLayout()
            line.setSpacing(12)
            color = {"利多": theme.WARM, "利空": theme.COOL}.get(point["impact"], theme.MUTED)
            tag = label(point["impact"], 13, color, Bold)
            tag.setFixedWidth(30)
            line.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            line.addWidget(label(point["text"], 14, wrap=True), 1)
            refs = label("新聞 " + "、".join(map(str, point["refs"][:5])), 12, theme.MUTED)
            line.addWidget(refs, 0, Qt.AlignmentFlag.AlignTop)
            inner.addLayout(line)
        box.addWidget(card)
        card = QFrame(objectName="card")
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 12, 18, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1)
        for i, n in enumerate(data["items"], 1):
            grid.addWidget(label(str(i), 13, theme.MUTED), i, 0)
            grid.addWidget(LinkButton(n["title"], n["link"]), i, 1)
            source = label("", 12, theme.MUTED)
            source.setText(source.fontMetrics().elidedText(n["source"], Qt.TextElideMode.ElideRight, 96))
            grid.addWidget(source, i, 2)
            grid.addWidget(label(ago(n["time"]), 12, theme.MUTED), i, 3, Qt.AlignmentFlag.AlignRight)
        box.addWidget(card)
        box.addStretch()

    # 財報 -------------------------------------------------------------------
    def show_fund(self, message):
        if message["symbol"] != self.symbol:
            return
        box, data = self.fund_box, message["data"]
        clear(box)
        if not data:
            box.addWidget(label(message.get("error", ""), 14, theme.MUTED))
            box.addStretch()
            return
        card = QFrame(objectName="card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(18, 14, 18, 16)
        inner.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label(data["verdict"] or f'{data["title"]}表現', 16, weight=Bold))
        top.addStretch()
        if data["kind"] == "stock":
            top.addWidget(label(f'{data["title"]} 季報', 12, theme.MUTED))
        elif self.entry["kind"] == "stock":
            top.addWidget(label("查無財報，改看價格表現", 12, theme.MUTED))
        inner.addLayout(top)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(14)
        for i, c in enumerate(data["checks"]):
            cell = QVBoxLayout()
            cell.setSpacing(1)
            cell.addWidget(label(c["name"], 12, theme.MUTED))
            line = QHBoxLayout()
            line.setSpacing(6)
            line.addWidget(label(c["value"], 19, weight=Bold))
            sign, color = {"good": ("佳", theme.WARM), "bad": ("留意", theme.COOL)}.get(c["state"], ("", theme.MUTED))
            line.addWidget(label(sign, 12, color, Bold), 0, Qt.AlignmentFlag.AlignBottom)
            line.addStretch()
            cell.addLayout(line)
            cell.addWidget(label(c["note"], 12, theme.MUTED))
            grid.addLayout(cell, i // 3, i % 3)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        inner.addLayout(grid)
        box.addWidget(card)
        if len(data["bars"]) > 1:
            card = QFrame(objectName="card")
            inner = QVBoxLayout(card)
            inner.setContentsMargins(18, 14, 18, 12)
            bars = QuarterBars()
            bars.show_bars(data["bars"], data["currency"])
            inner.addWidget(bars)
            box.addWidget(card)
        box.addStretch()

    # 異象 -------------------------------------------------------------------
    def show_odd(self, message):
        if message["symbol"] != self.symbol:
            return
        box = self.odd_box
        clear(box)
        if not message["cards"]:
            box.addWidget(label(message.get("error", ""), 14, theme.MUTED))
            box.addStretch()
            return
        columns = QHBoxLayout()
        columns.setSpacing(10)
        sides = [QVBoxLayout(), QVBoxLayout()]
        heights = [0, 0]
        for side in sides:
            side.setSpacing(10)
            columns.addLayout(side, 1)
        for c in message["cards"]:
            card = QFrame(objectName="card")
            inner = QVBoxLayout(card)
            inner.setContentsMargins(16, 13, 16, 13)
            inner.setSpacing(8)
            inner.addWidget(label(c["title"], 15, weight=Bold, wrap=True))
            if c["luck"]:
                inner.addWidget(label(c["luck"], 12, theme.MUTED if c["luck"] == "多半是巧合" else theme.ACCENT, Bold))
            chart = OddChart(c["chart"])
            inner.addWidget(chart)
            inner.addWidget(label(c["note"], 12, theme.MUTED, wrap=True))
            i = heights.index(min(heights))         # 放進較短的一欄
            sides[i].addWidget(card)
            heights[i] += chart.height() + 130
        for side in sides:
            side.addStretch()
        box.addLayout(columns)
        box.addWidget(label("「多半是巧合」表示隨機打亂日期也常出現這種差距，過去的規律不代表會重演。", 12, theme.MUTED, wrap=True))
        box.addStretch()

    def retint(self):
        """漲跌顏色改變後重畫。"""
        self._header()
        self.chart.update()
        self.list.viewport().update()

    def closeEvent(self, e):
        """關閉只是收回桌面圖示。"""
        e.ignore()
        self.hide()

    def showEvent(self, e):
        super().showEvent(e)
        self.focused.emit()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.focused.emit()
