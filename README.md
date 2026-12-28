# FinBaro 金融氣象局

把股票、ETF、指數、原物料的走勢預報畫成天氣，放在 Windows 桌面上。每天收盤後用 TimesFM 3.0 和 Chronos-2 各預報一次，哪個模型最近比較準就顯示哪個。

不做即時行情，也不能下單。預報常會出錯，請當作參考，不是投資建議。

![桌面圖示與展開的關注清單](docs/desktop.png)

## 三段式介面

1. **平時**是桌面圖示兩倍大的小圖，沒有文字。上方是今日天氣，下方六根短柱依序是今日、明日、3 天、一週、一個月、三個月，暖色向上、冷色向下。
2. **滑鼠滑過**會展開關注清單，每個商品各有六個期間的天氣。
3. **點一下**開啟完整介面，可搜尋、看走勢、新聞、財報與異象。

圖示可以拖曳，按右鍵有設定。太陽是上升，雲是持平，雨是下降，閃電是明顯下降。程度以該商品平時的波動衡量，所以債券和個股可以互相比較。

![走勢預報](docs/forecast.png)

## 怎麼決定用哪個模型

每個商品的每個期間各自評分。取兩個模型最近 5 次、期間互不重疊的預報，方向猜對較多的勝出，同分時取平均誤差較小的。三個月預報因此會回顧過去 15 個月。

- 首次使用時，程式會以當時已有的資料補算過去的預報，不會用到之後的價格。之後每天的預報存檔後不再改寫。
- 卡片上的五個圓點是採用模型的近 5 次成績，實心代表方向正確。
- 兩個模型看法相反，或預報不如「假設價格不變」時，走勢頁會直接寫出來。

只有 5 次成績，樣本很小，模型之間的勝負不代表長期優劣。模型發布前的歷史也可能出現在它們的訓練資料中。

## 異象

有趣但不一定有用的統計。能檢定的項目都會標示是「少見的規律」、「有點意思」還是「多半是巧合」。

| 分析 | 內容 |
|---|---|
| 星期幾 | 近一年固定在星期幾交易，哪天最賺、哪天最虧 |
| 誰是前兆 | 與其他市場前一天漲跌的相關係數 |
| 持有 N 個月 | 1 到 24 個月前買進，現在值多少，含配息 |
| 歷史相似走勢 | 過去五年最像現在的 5 段走勢，後來怎麼了 |
| 連漲連跌 | 連續漲跌之後，隔天上漲的機率 |
| 隔夜與盤中 | 錢是睡覺時賺的，還是白天賺的 |
| 月份、月相 | 哪個月最好，滿月前後有沒有差別 |
| 錯過最好的 10 天 | 少了幾天，報酬差多少 |

![異象分析](docs/oddities.png)

## 安裝

需要 Windows 10 以上與 [uv](https://docs.astral.sh/uv/)。約需 4 GB 空間，不需要顯示卡，也不需要任何 API 金鑰。

```powershell
git clone https://github.com/LBK888/FinBaro.git
cd FinBaro
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe --torch-backend cpu -r requirements.txt
.\.venv\Scripts\python.exe .\download_models.py
.\.venv\Scripts\pythonw.exe .\FinBaro.pyw
```

首次開啟會補算過去的預報，8 個預設商品約需 20 秒。之後每小時檢查一次有沒有新的收盤，有才重新預報。想開機自動啟動，在設定中勾選即可。

### 用本地 LLM 整理新聞（選用）

沒有設定時，新聞依標題自動分類。要改用自己的模型，在專案資料夾建立 `finbaro.local.json`：

```json
{
  "llm_model": "D:/models/your-model.gguf",
  "llama_server": ["D:/llama.cpp/llama-server.exe"]
}
```

如果本機已有 llama-server 載入同一個模型檔，會直接共用。否則在記憶體足夠時自行啟動，閒置 3 分鐘後關閉。摘要中的每個重點都附新聞編號，可以點回原文查證。財報數字由程式計算，不經過 LLM。

## 架構

以 [VeighNa (vn.py)](https://github.com/vnpy/vnpy) 為基底，使用它的 `MainEngine`、`EventEngine`、`BaseDatafeed`、`BarData` 與 SQLite 資料庫。沒有載入任何交易介面。

| 檔案 | 用途 |
|---|---|
| `finbaro/engine.py` | vnpy 引擎，安排更新、預報與分析 |
| `finbaro/datafeed.py` | vnpy 資料服務，只收已收盤的日線 |
| `finbaro/forecast.py` | 期間、評分、選模型、換算天氣 |
| `finbaro/worker.py` | 模型在獨立程序執行，做完就釋放記憶體 |
| `finbaro/oddities.py` | 異象統計 |
| `finbaro/news.py`、`llm.py`、`fundamentals.py` | 新聞、本地 LLM、財報 |
| `finbaro/ui/` | 桌面圖示、展開面板與完整介面 |

預報、快取與設定都存在專案內的 `.vntrader`。執行測試：

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```

## 授權與資料來源

本專案採 MIT 授權，但它使用的模型與資料另有限制：

- **TimesFM 3.0 權重只限非商業的測試、評估與研究**，不能用於商業或正式部署，也不能轉散布。詳見[授權條款](https://huggingface.co/google/timesfm-3.0-pytorch/blob/main/LICENSE)。刪除 `models/timesfm-3.0-pytorch` 後，程式會只用 Chronos-2 運作。
- Chronos-2 採 Apache 2.0，vn.py 採 MIT，PySide6 採 LGPL。
- 價格與財報來自 Yahoo Finance 的非官方介面，新聞來自 Google 新聞與 Yahoo 的 RSS，供個人使用。商品清單、休市日來自臺灣證券交易所與櫃買中心，部分台股財報來自 FinMind。

若要商業化，需要更換價格與新聞來源，並停用 TimesFM。
