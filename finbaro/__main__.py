"""啟動金融氣象局：python -m finbaro"""
import os
import sys

if sys.stdout is None:      # pythonw 沒有主控台
    sys.stdout = sys.stderr = open(os.devnull, "w")

from . import HOME, ROOT  # noqa: E402  必須最先匯入，決定 vnpy 的資料夾

import winreg  # noqa: E402

from PySide6.QtCore import QLockFile, QObject, QPoint, Qt, Signal  # noqa: E402
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402
from vnpy.event import EventEngine  # noqa: E402
from vnpy.trader.engine import MainEngine  # noqa: E402
from vnpy.trader.setting import SETTINGS  # noqa: E402

from . import engine as core  # noqa: E402
from .app import FinBaroApp  # noqa: E402
from .ui import theme  # noqa: E402
from .ui.desktop import Peek, Tile  # noqa: E402
from .ui.window import MainWindow  # noqa: E402

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ABOUT = """每天收盤後，用兩個時間序列模型預報走勢。每個期間各自比較兩個模型最近 5 次預報，方向猜對較多的那個會顯示出來，同分時取誤差較小者。

天氣：太陽是上升，雲是持平，雨是下降。程度以該商品平時的波動衡量。

資料：Yahoo Finance、臺灣證券交易所、櫃買中心、FinMind、Google 新聞。
模型：TimesFM 3.0（限非商業用途）、Chronos-2（Apache 2.0）。
基底：VeighNa vn.py（MIT）。

預報常會出錯，不是投資建議。"""


class Bridge(QObject):
    """把 vnpy 事件執行緒的訊息安全地送回介面執行緒。"""
    report, watch, status, news, fund, odd, search = (Signal(object) for _ in range(7))

    def __init__(self, events):
        super().__init__()
        for kind, signal in ((core.EVENT_REPORT, self.report), (core.EVENT_WATCH, self.watch),
                             (core.EVENT_STATUS, self.status), (core.EVENT_NEWS, self.news),
                             (core.EVENT_FUND, self.fund), (core.EVENT_ODD, self.odd), (core.EVENT_SEARCH, self.search)):
            events.register(kind, lambda e, s=signal: s.emit(e.data))


def autostart_command():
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

    def __init__(self, app, main_engine):
        self.app, self.main = app, main_engine
        self.engine = main_engine.add_app(FinBaroApp)
        self.tile, self.window = Tile(), MainWindow(self.engine)
        self.peek = Peek(self.tile)
        self.bridge = b = Bridge(main_engine.event_engine)
        b.report.connect(self.on_report)
        b.watch.connect(self.on_watch)
        b.status.connect(lambda d: (self.tile.set_busy(d["busy"]), self.window.set_status(d)))
        b.news.connect(self.window.show_news)
        b.fund.connect(self.window.show_fund)
        b.odd.connect(self.window.show_odd)
        b.search.connect(self.window.search_results)
        self.tile.clicked.connect(lambda: self.open(self.engine.watch[0]))
        self.tile.moved.connect(lambda pos: self.engine.store.set("tile.pos", [pos.x(), pos.y()]))
        self.tile.menu.connect(lambda pos: self.menu().exec(pos))
        self.peek.picked.connect(self.open)
        self.window.settings_requested.connect(
            lambda button: self.menu().exec(button.mapToGlobal(QPoint(0, -self.menu().sizeHint().height()))))
        self.on_top(self.engine.store.get("on_top", True))
        area = app.primaryScreen().availableGeometry()
        x, y = self.engine.store.get("tile.pos", [area.right() - self.tile.width() - 12, area.bottom() - self.tile.height() - 12])
        self.tile.move(self.tile.inside(QPoint(x, y)))
        self.tile.show()
        self.on_watch(self.engine.watch)
        self.engine.start()

    def open(self, symbol):
        self.peek.dismiss()
        self.window.open(symbol)
        self.window.showNormal() if self.window.isMinimized() else self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def on_report(self, report):
        self.window.show_report(report)
        self.on_watch(self.engine.watch)

    def on_watch(self, symbols):
        self.tile.set_report(self.engine.report(symbols[0]))
        self.peek.set_rows([(self.engine.catalog.find(s), self.engine.report(s)) for s in symbols])
        self.window.show_watch()

    def on_top(self, enable):
        self.engine.store.set("on_top", enable)
        shown = self.tile.isVisible()
        self.tile.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enable)
        if shown:
            self.tile.show()        # 改旗標後 Qt 會隱藏視窗

    def menu(self):
        menu = QMenu()
        menu.setStyleSheet(theme.QSS)
        self._menu = menu           # 保留參照，避免顯示中被回收
        for text, checked, action in (
                ("保持在最上層", self.engine.store.get("on_top", True), self.on_top),
                ("開機時啟動", autostart(), autostart)):
            item = QAction(text, menu, checkable=True, checked=checked)
            item.toggled.connect(action)
            menu.addAction(item)
        menu.addSeparator()
        menu.addAction("立即更新", lambda: self.engine.refresh())
        menu.addAction("關於", self.about)
        menu.addSeparator()
        menu.addAction("結束", self.app.quit)
        return menu

    def about(self):
        box = QMessageBox(self.window)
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
    shell = Shell(app, main_engine)
    app.shell = shell
    code = app.exec()
    main_engine.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
