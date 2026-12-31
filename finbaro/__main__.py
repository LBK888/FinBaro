"""啟動金融氣象局：python -m finbaro。封裝後的 exe 也從這裡開始。"""
import os
import sys

if sys.stdout is None:      # pythonw 沒有主控台
    sys.stdout = sys.stderr = open(os.devnull, "w")

from . import FROZEN, HOME, ROOT  # noqa: E402  必須最先匯入，決定 vnpy 的資料夾

if sys.argv[1:2] == ["--worker"]:       # exe 沒有 python -m 可用，由自己擔任模型子行程
    from .worker import main as work
    work(*sys.argv[2:4])
    sys.exit(0)

import winreg  # noqa: E402

from PySide6.QtCore import QDate, QLockFile, QObject, QPoint, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402
from vnpy.event import EventEngine  # noqa: E402
from vnpy.trader.engine import MainEngine  # noqa: E402
from vnpy.trader.setting import SETTINGS  # noqa: E402

from . import engine as core  # noqa: E402
from .app import FinBaroApp  # noqa: E402
from .ui import theme  # noqa: E402
from .ui.desktop import Peek, Tile  # noqa: E402
from .ui.settings import SettingsDialog  # noqa: E402
from .ui.terms import agreed  # noqa: E402
from .ui.window import MainWindow  # noqa: E402

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ABOUT = """每天收盤後，用最多 10 種策略預報走勢。3 天以內採用近一年誤差最小的策略，一週以上用全部策略的平均，成績都和直接猜「價格不變」比較。

天氣：太陽是上升，雲是持平，雨是下降。程度以該商品平時的波動衡量。

資料：Yahoo Finance、臺灣證券交易所、櫃買中心、FinMind、Google 新聞，以及你填入金鑰的報價服務。
模型：TimesFM 3.0（限非商業用途）、Chronos-2（Apache 2.0）、water-lab 的 Kalman、Holt 與 ESN、RNN、LSTM。
基底：VeighNa vn.py（MIT）。

預報常會出錯，不是投資建議。"""


class Bridge(QObject):
    """把 vnpy 事件執行緒的訊息安全地送回介面執行緒。"""
    report, watch, status, news, fund, odd, search, bars, past, quote, live, model = (Signal(object) for _ in range(12))

    def __init__(self, events):
        super().__init__()
        for kind, signal in ((core.EVENT_REPORT, self.report), (core.EVENT_WATCH, self.watch),
                             (core.EVENT_STATUS, self.status), (core.EVENT_NEWS, self.news),
                             (core.EVENT_FUND, self.fund), (core.EVENT_ODD, self.odd), (core.EVENT_SEARCH, self.search),
                             (core.EVENT_BARS, self.bars), (core.EVENT_PAST, self.past), (core.EVENT_QUOTE, self.quote), (core.EVENT_LIVE, self.live),
                             (core.EVENT_MODEL, self.model)):
            events.register(kind, lambda e, s=signal: s.emit(e.data))


def autostart_command():
    if FROZEN:
        return f'"{sys.executable}"'
    # 工作列與開機都用 pythonw，不會跳出主控台
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{exe}" "{ROOT / "FinBaro.pyw"}"'


def autostart(enable=None) -> bool:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if enable:
            winreg.SetValueEx(key, core.APP_NAME, 0, winreg.REG_SZ, autostart_command())
        elif enable is False:
            try:
                winreg.DeleteValue(key, core.APP_NAME)
            except FileNotFoundError:
                pass
        try:
            return bool(winreg.QueryValueEx(key, core.APP_NAME)[0])
        except FileNotFoundError:
            return False


def app_icon():
    icon = QIcon()
    for size in (16, 32, 48, 128):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        theme.draw_weather(p, pix.rect().toRectF(), "partly")
        p.end()
        icon.addPixmap(pix)
    return icon


class Shell:
    """把桌面圖示、滑過面板、完整視窗接到引擎。"""

    def __init__(self, app, main_engine, engine):
        self.app, self.main, self.engine = app, main_engine, engine
        self.settings = self.engine.settings
        theme.RED_UP = self.settings["red_up"]
        self.tile, self.window = Tile(), MainWindow(self.engine)
        self.dialog = None
        self.peek = Peek(self.tile)
        self.bridge = b = Bridge(main_engine.event_engine)
        b.report.connect(self.on_report)
        b.watch.connect(self.on_watch)
        b.status.connect(lambda d: (self.tile.set_busy(d["busy"]), self.window.set_status(d)))
        b.news.connect(self.window.show_news)
        b.fund.connect(self.window.show_fund)
        b.odd.connect(self.window.show_odd)
        b.search.connect(self.window.search_results)
        b.bars.connect(self.window.show_bars)
        b.past.connect(self.window.show_past)
        b.quote.connect(self.window.show_quote)
        b.live.connect(self.window.set_live)
        b.model.connect(self.on_model)
        self.tile.hold = self.peek.isVisible
        self.tile.turned.connect(lambda _: self.focus())
        self.tile.clicked.connect(lambda: self.open(self.tile.symbol))
        self.tile.moved.connect(lambda pos: self.engine.store.set("tile.pos", [pos.x(), pos.y()]))
        self.tile.menu.connect(lambda pos: self.menu().exec(pos))
        self.peek.picked.connect(self.open)
        self.window.focused.connect(self.focus)
        self.window.settings_requested.connect(lambda _: self.open_settings())
        self.on_top(self.settings["on_top"])
        area = app.primaryScreen().availableGeometry()
        x, y = self.engine.store.get("tile.pos", [area.right() - self.tile.width() - 12, area.bottom() - self.tile.height() - 12])
        self.tile.move(self.tile.inside(QPoint(x, y)))
        self.tile.show()
        self.on_watch(self.engine.watch)
        self.today = QDate.currentDate()
        self.midnight = QTimer(interval=30 * 1000, timeout=self.on_date)
        self.midnight.start()
        self.engine.start()

    def open(self, symbol):
        self.peek.dismiss()
        self.window.open(symbol)
        self.window.showNormal() if self.window.isMinimized() else self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def focus(self):
        """正在顯示的商品優先更新報價。"""
        self.engine.show(self.window.symbol if self.window.isVisible() else None, self.tile.symbol)

    def on_report(self, report):
        self.window.show_report(report)
        self.on_watch(self.engine.watch)

    def on_date(self):
        """過了午夜，明日要改稱今日。"""
        if self.today != QDate.currentDate():
            self.today = QDate.currentDate()
            self.on_watch(self.engine.watch)
            if self.window.report:
                self.window.show_report(self.window.report)

    def on_watch(self, symbols):
        rows = [(self.engine.catalog.find(s), self.engine.report(s)) for s in symbols]
        self.tile.set_rows(rows)
        self.peek.set_rows(rows)
        self.window.show_watch()

    def on_top(self, enable):
        self.settings["on_top"] = enable
        shown = self.tile.isVisible()
        self.tile.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enable)
        if shown:
            self.tile.show()        # 改旗標後 Qt 會隱藏視窗

    def menu(self):
        menu = QMenu()
        menu.setStyleSheet(theme.QSS)
        self._menu = menu           # 保留參照，避免顯示中被回收
        menu.addAction("開啟", lambda: self.open(self.tile.symbol))
        menu.addAction("立即更新", lambda: self.engine.refresh())
        menu.addAction("設定", self.open_settings)
        menu.addSeparator()
        menu.addAction("結束", self.app.quit)
        return menu

    def open_settings(self, page=0):
        if not self.dialog:
            self.dialog = SettingsDialog(self.engine, None, autostart, self.on_top, self.recolor, self.about)
        self.dialog.open_at(page)

    def on_model(self, data):
        if self.dialog:
            self.dialog.show_model(data)
        if data["progress"] is not None:
            self.window.set_status(dict(text=f'下載預測模型 {data["progress"]:.0%}'))
        elif not self.tile.busy:
            self.window.set_status(dict(text=""))

    def recolor(self, red_up):
        self.settings["red_up"] = theme.RED_UP = red_up
        self.window.retint()

    def about(self):
        box = QMessageBox(self.dialog)
        box.setWindowTitle("關於金融氣象局")
        box.setText(ABOUT)
        box.exec()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("金融氣象局")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    lock = QLockFile(str(HOME / ".vntrader" / "finbaro.lock"))
    if not lock.tryLock(100):
        return 0        # 已經在執行
    SETTINGS["log.console"] = False
    main_engine = MainEngine(EventEngine())
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)       # 介面是淺色，不跟隨系統的深色模式
    engine = main_engine.add_app(FinBaroApp)
    if not agreed(engine.settings):
        main_engine.close()
        return 0
    shell = Shell(app, main_engine, engine)
    app.shell = shell
    code = app.exec()
    main_engine.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
