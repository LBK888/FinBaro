"""設定視窗：一般、即時報價、新聞 AI、預測模型。開關立即生效，金鑰與模型按「儲存並測試」。"""
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from .. import __version__, llm, quotes, weights
from . import theme
from .terms import Terms
from .window import Bold, clear, label

SERVICES = (("fugle", "富果 Fugle", "https://developer.fugle.tw/"), ("finnhub", "Finnhub", "https://finnhub.io/register"),
            ("twelve", "Twelve Data", "https://twelvedata.com/pricing"))
KINDS = (("off", "不使用，依標題自動分類"), ("local", "本地模型檔（GGUF）"), ("ollama", "Ollama"), ("openrouter", "OpenRouter"),
         ("openai", "其他 OpenAI 相容服務"))


class Combo(QComboBox):
    """樣式表會拿掉原生箭頭，自己畫一個。"""

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(theme.MUTED), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 18, self.height() / 2
        p.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])


def link(text, url):
    b = QPushButton(text, objectName="link")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet(f"color:{theme.ACCENT};font-size:13px;")
    b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
    return b


class SettingsDialog(QDialog):
    tested = Signal(str, bool, str)         # (項目, 成功, 訊息)
    listed = Signal(list)

    def __init__(self, engine, parent, autostart, on_top, recolor, about):
        super().__init__(parent)
        self.engine, self.settings = engine, engine.settings
        self.setObjectName("window")
        self.setWindowTitle("設定")
        self.setStyleSheet(theme.QSS)
        self.resize(620, 560)
        self.results = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 14, 24, 20)
        row, group, self.pages = QHBoxLayout(), QButtonGroup(self), QStackedWidget()
        row.setSpacing(0)
        self.tabs = []
        for i, (text, page) in enumerate((("一般", self._general(autostart, on_top, recolor, about)), ("即時報價", self._quotes()),
                                          ("新聞 AI", self._llm()), ("預測模型", self._models()))):
            b = QPushButton(text, objectName="tab", checkable=True, checked=i == 0, autoDefault=False)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.show_page(i))
            group.addButton(b, i)
            row.addWidget(b)
            self.tabs.append(b)
            area = QScrollArea(widgetResizable=True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(page)
            self.pages.addWidget(area)
        row.addStretch()
        box.addLayout(row)
        box.addWidget(self.pages, 1)
        self.tested.connect(self._show_result)
        self.listed.connect(self._show_ollama)

    def show_page(self, i):
        self.tabs[i].setChecked(True)
        self.pages.setCurrentIndex(i)
        if i == 0:
            self._show_schedule()
        if i == 2 and self.kind.currentData() == "ollama":
            self._list_ollama()

    def open_at(self, i=0):
        self.show_page(i)
        self.show()
        self.raise_()
        self.activateWindow()

    # 共用 -------------------------------------------------------------------
    @staticmethod
    def _page():
        page = QWidget(objectName="plain")
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 8, 8, 0)
        box.setSpacing(12)
        return page, box

    @staticmethod
    def _card(box, title, note=""):
        card = QFrame(objectName="card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(18, 14, 18, 16)
        inner.setSpacing(9)
        inner.addWidget(label(title, 15, weight=Bold))
        if note:
            inner.addWidget(label(note, 13, theme.MUTED, wrap=True))
        box.addWidget(card)
        return inner

    def _result(self, name):
        self.results[name] = label("", 13, theme.MUTED, wrap=True)
        return self.results[name]

    def _run(self, name, work):
        self._show_result(name, None, "測試中")

        def job():
            try:
                self.tested.emit(name, True, work())
            except (quotes.Rejected, llm.Unavailable) as e:
                self.tested.emit(name, False, str(e))
            except Exception as e:
                self.tested.emit(name, False, "連不上，請檢查網路" if isinstance(e, OSError) else "服務的回覆格式不符")
        self.engine.io.submit(job)

    def _show_result(self, name, ok, text):
        w = self.results[name]
        color = theme.MUTED if ok is None else "#12774A" if ok else "#B3261E"
        w.setStyleSheet(f"color:{color};font-size:13px;background:transparent;")
        w.setText(text)

    def _key(self, name):
        edit = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        edit.setAccessibleName(f"{name} 金鑰")
        edit.setPlaceholderText("已儲存，輸入新的可取代" if self.settings.secret(name) else "貼上 API key")
        return edit

    # 一般 -------------------------------------------------------------------
    def _general(self, autostart, on_top, recolor, about):
        page, box = self._page()
        inner = self._card(box, "目前的更新頻率")
        self.schedule = QGridLayout()
        self.schedule.setHorizontalSpacing(18)
        self.schedule.setVerticalSpacing(7)
        self.schedule.setColumnStretch(1, 1)
        inner.addLayout(self.schedule)
        inner = self._card(box, "顯示")
        for text, value, action in (("圖示保持在最上層", self.settings["on_top"], on_top), ("開機時啟動", autostart(), autostart)):
            check = QCheckBox(text, checked=value)
            check.toggled.connect(action)
            inner.addWidget(check)
        line = QHBoxLayout()
        line.addWidget(label("漲跌顏色", 14))
        colors = Combo()
        colors.addItems(["紅漲綠跌（台灣）", "綠漲紅跌（歐美）"])
        colors.setCurrentIndex(0 if self.settings["red_up"] else 1)
        colors.currentIndexChanged.connect(lambda i: recolor(i == 0))
        line.addWidget(colors)
        line.addStretch()
        inner.addLayout(line)
        line = QHBoxLayout()
        line.addWidget(label(f"版本 {__version__}", 12, theme.MUTED))
        more = link("關於與資料來源", "")
        more.clicked.disconnect()
        more.clicked.connect(about)
        line.addWidget(more)
        terms = link("使用者同意書", "")
        terms.clicked.disconnect()
        terms.clicked.connect(lambda: Terms(self, review=True).exec())
        line.addWidget(terms)
        line.addStretch()
        box.addLayout(line)
        box.addStretch()
        return page

    def _show_schedule(self):
        clear(self.schedule)
        for i, (name, text) in enumerate(self.engine.schedule()):
            self.schedule.addWidget(label(name, 13, theme.MUTED), i, 0, Qt.AlignmentFlag.AlignTop)
            self.schedule.addWidget(label(text, 13, wrap=True), i, 1)

    # 即時報價 ---------------------------------------------------------------
    def _quotes(self):
        page, box = self._page()
        box.addWidget(label("不填也能用，預設是 Yahoo 免費報價。填入金鑰後，正在看的商品改為每 5 秒更新一次即時報價。"
                            "金鑰加密存在這台電腦，只會傳給該服務。", 13, theme.MUTED, wrap=True))
        self.keys = {}
        for name, title, url in SERVICES:
            inner = self._card(box, title, quotes.COVERS[name])
            line = QHBoxLayout()
            self.keys[name] = edit = self._key(name)
            save = QPushButton("儲存並測試", autoDefault=False)
            save.clicked.connect(lambda _=False, n=name: self._save_quote(n))
            edit.returnPressed.connect(save.click)
            remove = QPushButton("清除", autoDefault=False)
            remove.clicked.connect(lambda _=False, n=name: self._clear_quote(n))
            line.addWidget(edit, 1)
            line.addWidget(save)
            line.addWidget(remove)
            inner.addLayout(line)
            line = QHBoxLayout()
            line.addWidget(self._result(name), 1)
            line.addWidget(link("申請金鑰", url))
            inner.addLayout(line)
        box.addStretch()
        return page

    def _save_quote(self, name):
        typed = self.keys[name].text().strip()
        key = typed or self.settings.secret(name)
        if not key:
            return self._show_result(name, False, "請先貼上金鑰")

        def work():
            text = quotes.test(name, key)
            if typed:           # 測試成功才存，避免用壞掉的金鑰
                self.settings.set_secret(name, typed)
            self.engine.quotes.reload()
            return text + "，已啟用"
        self._run(name, work)
        self.keys[name].clear()
        self.keys[name].setPlaceholderText("輸入新的可取代")

    def _clear_quote(self, name):
        self.settings.set_secret(name, "")
        self.engine.quotes.reload()
        self.keys[name].clear()
        self.keys[name].setPlaceholderText("貼上 API key")
        self._show_result(name, None, "已清除，改用 Yahoo")

    # 新聞 AI ----------------------------------------------------------------
    def _llm(self):
        page, box = self._page()
        inner = self._card(box, "用哪個 AI 整理新聞")
        self.kind = Combo()
        for value, text in KINDS:
            self.kind.addItem(text, value)
        inner.addWidget(self.kind)
        self.llm_fields = QStackedWidget()
        s, self.fields = self.settings, {}

        def field(form, row, name, title, hint="", browse=None):
            form.addWidget(label(title, 13, theme.MUTED), row, 0)
            edit = QLineEdit(s[name], placeholderText=hint)
            edit.setAccessibleName(title)
            self.fields[name] = edit
            form.addWidget(edit, row, 1)
            if browse:
                b = QPushButton("選擇", autoDefault=False)
                b.clicked.connect(lambda: self._browse(edit, browse))
                form.addWidget(b, row, 2)

        def section(note):
            w = QWidget(objectName="plain")
            form = QGridLayout(w)
            form.setContentsMargins(0, 4, 0, 0)
            form.setVerticalSpacing(9)
            form.setColumnStretch(1, 1)
            form.addWidget(label(note, 13, theme.MUTED, wrap=True), 9, 0, 1, 3)
            form.setRowStretch(10, 1)
            self.llm_fields.addWidget(w)
            return form
        section("只依標題中的字詞分類，不會用到 AI，也不會送出任何資料。")
        form = section("新聞不會離開這台電腦。同一個模型已經在執行時會直接共用，否則記憶體足夠才啟動，閒置 3 分鐘後關閉。")
        field(form, 0, "llm_model", "模型檔", "選擇 .gguf 檔", "模型 (*.gguf)")
        field(form, 1, "llama_server", "llama-server", "選擇 llama-server.exe", "llama-server (*.exe)")
        form = section("使用 Ollama 已下載的模型。預設網址就是本機，新聞不會離開這台電腦。")
        field(form, 0, "ollama_url", "網址")
        form.addWidget(label("模型", 13, theme.MUTED), 1, 0)
        self.ollama = Combo(editable=True)
        self.ollama.setCurrentText(s["ollama_model"])
        form.addWidget(self.ollama, 1, 1)
        self.secrets = {}
        form = section("會把新聞標題與摘要送到 OpenRouter 及所選的模型供應商，費用依該服務計算。")
        form.addWidget(label("API key", 13, theme.MUTED), 0, 0)
        self.secrets["openrouter"] = self._key("openrouter")
        form.addWidget(self.secrets["openrouter"], 0, 1)
        field(form, 1, "openrouter_model", "模型", "供應商/模型名稱")
        form = section("會把新聞標題與摘要送到你填的網址。適用 LM Studio、vLLM、OpenAI 等服務。本機服務通常不需要金鑰。")
        field(form, 0, "openai_url", "網址", "https://主機/v1")
        form.addWidget(label("API key", 13, theme.MUTED), 1, 0)
        self.secrets["openai"] = self._key("openai")
        form.addWidget(self.secrets["openai"], 1, 1)
        field(form, 2, "openai_model", "模型")
        inner.addWidget(self.llm_fields)
        line = QHBoxLayout()
        line.addWidget(self._result("llm"), 1)
        self.llm_save = QPushButton("儲存並測試", autoDefault=False)
        self.llm_save.clicked.connect(self._save_llm)
        line.addWidget(self.llm_save)
        inner.addLayout(line)
        box.addStretch()
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.kind.setCurrentIndex([k for k, _ in KINDS].index(s["llm"]))
        self._kind_changed(self.kind.currentIndex())
        return page

    def _kind_changed(self, i):
        self.llm_fields.setCurrentIndex(i)
        self.llm_save.setText("儲存" if i == 0 else "儲存並測試")
        self._show_result("llm", None, "" if KINDS[i][0] == self.settings["llm"] else "尚未儲存")
        if KINDS[i][0] == "ollama":
            self._list_ollama()

    def _browse(self, edit, pattern):
        path, _ = QFileDialog.getOpenFileName(self, "選擇檔案", str(Path(edit.text()).parent) if edit.text() else "", pattern)
        if path:
            edit.setText(path)

    def _list_ollama(self):
        url = self.fields["ollama_url"].text()

        def job():
            try:
                self.listed.emit(llm.ollama_models(url))
            except (OSError, ValueError, KeyError):
                self.listed.emit([])
        self.engine.io.submit(job)

    def _show_ollama(self, names):
        now = self.ollama.currentText()
        self.ollama.clear()
        self.ollama.addItems(names)
        self.ollama.setCurrentText(now or (names[0] if names else ""))
        if not names and self.kind.currentData() == "ollama":
            self._show_result("llm", False, "找不到 Ollama 或還沒下載模型")

    def _save_llm(self):
        kind = self.kind.currentData()
        for name, edit in self.fields.items():
            self.settings[name] = edit.text().strip()
        self.settings["ollama_model"] = self.ollama.currentText().strip()
        for name, edit in self.secrets.items():
            if edit.text().strip():
                self.settings.set_secret(name, edit.text())
                edit.clear()
                edit.setPlaceholderText("已儲存，輸入新的可取代")
        if kind != self.settings["llm"] or kind == "local":
            self.engine.think.submit(self.engine.llm.stop)      # 換掉模型時釋放記憶體
        self.settings["llm"] = kind
        if kind == "off":
            self._show_result("llm", True, "已儲存")
        else:
            self._run("llm", self.engine.llm.test)

    # 預測模型 ---------------------------------------------------------------
    def _models(self):
        page, box = self._page()
        self.model_rows = {}
        for name, title, size, note in (
                ("chronos", "Chronos-2", "457 MB", "Amazon 的時間序列模型，Apache 2.0 授權。"),
                ("timesfm", "TimesFM 3.0", "1.3 GB", "Google 的時間序列模型。授權只允許非商業的測試、評估與研究，不能用於商業或正式部署。")):
            inner = self._card(box, title, note)
            line = QHBoxLayout()
            state, bar = self._result(name), QProgressBar(textVisible=False, maximum=1000)
            bar.setFixedHeight(6)
            button = QPushButton(("同意授權並下載" if name == "timesfm" else "下載") + f"（{size}）", autoDefault=False)
            button.clicked.connect(lambda _=False, n=name: (self.engine.download(n), self.show_model(dict(name=n, progress=0, error=""))))
            line.addWidget(state, 1)
            if name == "timesfm":
                line.addWidget(link("授權條款", weights.TIMESFM_LICENSE))
            line.addWidget(button)
            inner.addLayout(line)
            inner.addWidget(bar)
            self.model_rows[name] = (button, bar)
            self.show_model(dict(name=name, progress=self.engine.downloading.get(name), error=""))
        self._card(box, "其他演算法", "Kalman、Holt、ESN、RNN、LSTM 內建，不需要下載。TimesFM、Chronos-2 與 LSTM 另有「＋相關市場」模式，"
                                      "會把前一天相關係數最高的 4 個市場一起當作輸入。3 天以內採用近一年誤差最小的策略，一週以上用全部策略的平均。")
        box.addStretch()
        return page

    def show_model(self, data):
        name, progress = data["name"], data["progress"]
        button, bar = self.model_rows[name]
        ready = weights.installed(name)
        button.setVisible(not ready and progress is None)
        bar.setVisible(progress is not None)
        if progress is not None:
            bar.setValue(int(progress * 1000))
            self._show_result(name, None, f"下載中 {progress:.0%}")
        else:
            self._show_result(name, not data["error"] if ready or data["error"] else None, data["error"] or ("使用中" if ready else "尚未下載"))
