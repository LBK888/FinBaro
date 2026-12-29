"""金融氣象局：以 vnpy 為基底，用多種預測演算法做走勢預報，並以天氣圖示呈現。沒有交易功能。"""
import os
import sys
from pathlib import Path

__version__ = "1.1.1"
FROZEN = getattr(sys, "frozen", False)       # 封裝後的 exe
ROOT = Path(sys.executable if FROZEN else __file__).resolve().parent
ROOT = ROOT if FROZEN else ROOT.parent

# vnpy 在匯入時決定資料夾：工作目錄有 .vntrader 就用它。原始碼執行時資料留在專案內，
# exe 放在使用者的 AppData，換新版時資料不會不見。測試可用 FINBARO_HOME 指到別處。
HOME = Path(os.environ.get("FINBARO_HOME") or (Path(os.environ["LOCALAPPDATA"]) / "FinBaro" if FROZEN else ROOT))
MODELS = Path(os.environ.get("FINBARO_MODELS") or (HOME if FROZEN else ROOT) / "models")
(HOME / ".vntrader").mkdir(parents=True, exist_ok=True)
os.chdir(HOME)
