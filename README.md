# FinBaro 金融氣象局

把股票、ETF、指數、原物料的走勢預報畫成天氣，放在 Windows 桌面上。每天收盤後用最多 10 種策略各預報一次，哪個最近比較準就顯示哪個。盤中會更新報價，但不能下單。

預報常會出錯，請當作參考，不是投資建議。

**使用前強烈建議先看影片，了解時間性預測的原理：<https://youtu.be/_ttWMKTX-68>**

[![觀看影片：畫面上寫著「準確率 80%」，實際呢？](https://i.ytimg.com/vi/_ttWMKTX-68/hqdefault.jpg)](https://youtu.be/_ttWMKTX-68)

![桌面圖示與展開的關注清單](docs/desktop.png)

## 下載

到 [Releases](https://github.com/LBK888/FinBaro/releases/latest) 下載 `FinBaro-win64.exe`，執行後選一個資料夾解開，再開啟裡面的 `FinBaro.exe`。不需要安裝 Python、顯示卡或任何 API 金鑰。

- 程式沒有數位簽章，Windows 可能顯示「已保護您的電腦」。確認是從這個 repo 下載的，再選「其他資訊」→「仍要執行」。
- 第一次開啟要先閱讀並同意使用者同意書，不同意就不會啟動。
- 同意後會在背景下載 Chronos-2（457 MB），完成前先用內建的演算法預報。
- TimesFM 3.0（1.3 GB）授權只限非商業用途，要用的話到「設定 → 預測模型」閱讀授權後自行下載。

## 三段式介面

1. **平時**是桌面圖示兩倍大的小圖，每分鐘輪流顯示一個關注商品。左上是代號，中間是下一個交易日的天氣，下方六根短柱依序是接下來第 1、2、3 個交易日、一週、一個月、三個月，暖色向上、冷色向下。
2. **滑鼠滑過**會展開關注清單，每個商品各有六個期間的天氣。停在圖示上可看到日期、採用的策略與準確率。
3. **點一下**開啟完整介面，可搜尋、看走勢、新聞、財報與異象。

前兩格依今天的日期稱呼：收盤後顯示明日、後天，過了午夜改稱今日、明日，隔著假日就寫星期幾。各市場的下一個交易日不同天時，關注清單的欄位寫 1天、2天。

太陽是上升，雲是持平，雨是下降，閃電是明顯下降。程度以該商品平時的波動衡量，所以債券和個股可以互相比較。

![走勢預報](docs/forecast.png)

走勢圖除了所選期間，也會畫出其他未來日子的預報點，至少到未來 10 天，下方標出日期與預估漲跌，游標移過去可看當天的價格與 80% 區間。空心點是所選期間之後的預報，不在該期間的準確率內。

走勢圖可切換折線、日 K、週 K、月 K。滾輪縮放時間範圍，按住拖曳看更早的歷史，按兩下還原。左下角綠點表示報價持續更新中，紅點表示連不上網路。

![日K 與均線](docs/candles.png)

## 怎麼預報

| 演算法 | 來源 | 只看本身 | ＋相關市場 |
|---|---|:-:|:-:|
| TimesFM 3.0 | Google，選用 | ✓ | ✓ |
| Chronos-2 | Amazon | ✓ | ✓ |
| LSTM | 每個商品現場訓練的小網路 | ✓ | ✓ |
| RNN | 同上 | ✓ | |
| ESN、Holt、Kalman | 移植自 [water-lab](https://github.com/LBK888/LBK888.github.io/tree/main/teaching/water-lab) | ✓ | |

每種策略一次預報未來 63 個交易日（全年無休的市場是 90 天）。LSTM 與 RNN 只直接預測第 1、2、3、5、10、21、42、63 天（全年無休的市場再加第 90 天），其他日子由前後兩點連線推算，圖上不標成預報點。

「＋相關市場」會從 13 個市場中，挑出前一天漲跌與這個商品隔天漲跌相關係數最高的 4 個，一起當作輸入。例如台積電會參考費城半導體與台積電 ADR。這個模式要等隔夜市場都收盤才預報，最晚是台北時間早上 8:30。

每個商品的每個期間各自評分：取每種策略最近 5 次、期間互不重疊的預報，方向猜對最多的勝出，同分時取平均誤差較小的。首次使用時會以當時已有的資料補算過去的預報，不會用到之後的價格。

### 準確率要打折看

卡片上的準確率是採用策略的近 5 次成績。從 10 種策略中挑最近 5 次最準的，很容易挑到只是運氣好的。我們用 8 個商品、最近 90 個交易日檢查過這個方法：

| | 畫面上平均顯示 | 之後實際對的比例 | 誤差（價格不變 = 1） |
|---|--:|--:|--:|
| 1 天後 | 80% | 53%（±4%） | 1.04 |
| 5 天後 | 77% | 47%（±10%） | 1.11 |

也就是方向大約五五波，誤差比直接假設價格不變還大一點。模型發布前的歷史也可能出現在它們的訓練資料中。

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

## 設定

全部都有預設值，不設定也能用。

**即時報價**：預設用 Yahoo 免費報價，每 60 秒更新，台股約晚 20 分鐘。填入自己的金鑰後，正在看的商品改為每 5 秒更新。

| 服務 | 涵蓋 |
|---|---|
| [富果 Fugle](https://developer.fugle.tw/) | 台股、台灣 ETF |
| [Finnhub](https://finnhub.io/) | 美股、美國 ETF |
| [Twelve Data](https://twelvedata.com/) | 美股、匯率、加密貨幣 |

**新聞 AI**：預設依標題分類，不使用 AI。可改用本地 GGUF 模型檔（需自備 llama.cpp 的 `llama-server.exe`）、Ollama、OpenRouter，或任何 OpenAI 相容服務。後兩者會把新聞標題與摘要送到該服務。

金鑰以 Windows 帳號加密後存在本機，只傳給對應的服務。exe 版的資料在 `%LOCALAPPDATA%\FinBaro`，要完全移除時，把這個資料夾和程式資料夾一起刪掉。

## 從原始碼執行

需要 Windows 10 以上與 [uv](https://docs.astral.sh/uv/)。

```powershell
git clone https://github.com/LBK888/FinBaro.git
cd FinBaro
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe --torch-backend cpu -r requirements.txt
.\.venv\Scripts\pythonw.exe .\FinBaro.pyw
```

測試與打包（打包另需 [7-Zip](https://www.7-zip.org/)）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
uv pip install --python .venv\Scripts\python.exe pyinstaller
.\.venv\Scripts\python.exe .\packaging\build.py
```

以 [VeighNa (vn.py)](https://github.com/vnpy/vnpy) 為基底，使用它的 `MainEngine`、`EventEngine`、`BaseDatafeed`、`BarData` 與 SQLite 資料庫。沒有載入任何交易介面。

| 檔案 | 用途 |
|---|---|
| `finbaro/engine.py` | vnpy 引擎，安排更新、預報與分析 |
| `finbaro/datafeed.py`、`quotes.py` | 已收盤的日線、盤中報價 |
| `finbaro/forecast.py` | 期間、相關市場、評分、選策略、換算天氣 |
| `finbaro/classic.py` | Kalman、Holt、ESN、RNN、LSTM |
| `finbaro/worker.py`、`weights.py` | 在獨立程序執行模型、下載權重 |
| `finbaro/oddities.py` | 異象統計 |
| `finbaro/news.py`、`llm.py`、`fundamentals.py` | 新聞、AI 整理、財報 |
| `finbaro/settings.py` | 設定與加密的金鑰 |
| `finbaro/ui/` | 桌面圖示、展開面板、完整介面、設定 |

## 授權與資料來源

本專案採 MIT 授權，但它使用的模型與資料另有限制：

- **TimesFM 3.0 權重只限非商業的測試、評估與研究**，不能用於商業或正式部署，也不能轉散布，所以不附在 repo 與 Release 中。詳見[授權條款](https://huggingface.co/google/timesfm-3.0-pytorch/blob/main/LICENSE)。
- Chronos-2 採 Apache 2.0，vn.py 採 MIT，PySide6 採 LGPL。exe 版附有各套件的授權全文。
- 價格與財報來自 Yahoo Finance 的非官方介面，新聞來自 Google 新聞與 Yahoo 的 RSS，供個人使用。商品清單、休市日來自臺灣證券交易所與櫃買中心，部分台股財報來自 FinMind。使用自己的報價金鑰時，依該服務的條款。

若要商業化，需要更換價格與新聞來源，並停用 TimesFM。
