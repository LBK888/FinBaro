"""金融氣象局：以 vnpy 為基底，用 TimesFM 3 與 Chronos-2 做收盤走勢預報。沒有即時行情，也沒有交易功能。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

# vnpy 在匯入時決定資料夾：工作目錄有 .vntrader 就用它，資料因此留在專案內。
# 測試可用 FINBARO_HOME 指到別處，不碰使用者的資料。
HOME = Path(os.environ.get("FINBARO_HOME", ROOT))
(HOME / ".vntrader").mkdir(parents=True, exist_ok=True)
os.chdir(HOME)
