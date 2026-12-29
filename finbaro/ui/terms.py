"""使用者同意書。同意之前不下載模型、不更新資料，也不顯示桌面圖示。"""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QPushButton, QVBoxLayout

from . import theme
from .window import Bold, label

VERSION = 1             # 內容有實質改變時加一，會請使用者重新同意
VIDEO = "https://youtu.be/_ttWMKTX-68"
POINTS = (
    ("預測功能只是玩具", "金融市場預測的準確度比瞎猜還要低：回測中，預報的誤差比直接猜「價格不變」還大。切勿作為投資依據。"),
    ("不對投資結果負責", "這是免費的開源程式，依現狀提供。買賣決定與盈虧由你自己承擔，開發者不負任何責任。"),
    ("不保證資料正確", "價格、新聞與財報來自第三方，可能延遲、缺漏或出錯。開發者不對資料的正確性負責。"),
)


class Terms(QDialog):
    def __init__(self, parent=None, review=False):
        """review：已經同意過，從設定再看一次。"""
        super().__init__(parent)
        self.setObjectName("window")
        self.setWindowTitle("金融氣象局 使用者同意書")
        self.setStyleSheet(theme.QSS)
        self.setFixedWidth(520)
        box = QVBoxLayout(self)
        box.setContentsMargins(26, 22, 26, 20)
        box.setSpacing(12)
        box.addWidget(label("使用者同意書", 22, weight=Bold))
        for title, text in POINTS:
            part = QVBoxLayout()
            part.setSpacing(3)
            part.addWidget(label(title, 15, weight=Bold))
            part.addWidget(label(text, 14, theme.MUTED, wrap=True))
            box.addLayout(part)
        card = QFrame(objectName="card")
        line = QHBoxLayout(card)
        line.setContentsMargins(16, 12, 12, 12)
        line.setSpacing(12)
        line.addWidget(label("強烈建議先看影片，了解時間性預測的原理。", 14, wrap=True), 1)
        self.video = QPushButton("觀看影片")
        self.video.setToolTip(VIDEO)
        self.video.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(VIDEO)))
        line.addWidget(self.video)
        box.addWidget(card)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 6, 0, 0)
        foot.addStretch()
        self.no, self.yes = QPushButton("關閉" if review else "不同意並離開"), QPushButton("我已閱讀並同意")
        self.no.clicked.connect(self.reject)
        self.yes.clicked.connect(self.accept)
        self.yes.setStyleSheet(f"QPushButton{{background:{theme.ACCENT};border-color:{theme.ACCENT};color:white;font-weight:600;}}"
                               "QPushButton:hover{background:#2647B8;}QPushButton:focus{border:2px solid #14286B;}")
        self.yes.setVisible(not review)
        for b in (self.no, self.yes):
            foot.addWidget(b)
        for b in (self.video, self.no, self.yes):
            b.setAutoDefault(False)         # 按 Enter 不會不小心同意
        box.addLayout(foot)
        self.setFocus(Qt.FocusReason.OtherFocusReason)


def agreed(settings) -> bool:
    """第一次開啟時請使用者同意。回傳 False 就不啟動。"""
    if settings["terms"] >= VERSION:
        return True
    dialog = Terms()
    dialog.raise_()
    dialog.activateWindow()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    settings["terms"] = VERSION
    return True
