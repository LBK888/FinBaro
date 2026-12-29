"""盤中報價。預設用 Yahoo（免費，部分市場延遲），使用者填了金鑰的市場改用該服務的即時資料。"""
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .datafeed import CHART
from .web import get_json

FREE, FAST, SHUT = 60, 5, 300         # 秒：一般、即時金鑰的主要商品、休市中
NAMES = dict(yahoo="Yahoo", fugle="富果", finnhub="Finnhub", twelve="Twelve Data")
COVERS = dict(fugle="台股、台灣 ETF", finnhub="美股、美國 ETF", twelve="美股、匯率、加密貨幣")


class Rejected(Exception):
    """金鑰無效、權限不足或超過用量。"""


def call(url, headers, params=None):
    """金鑰只放在標頭，不進網址，避免留在紀錄裡。"""
    try:
        with urlopen(Request(url + ("?" + urlencode(params) if params else ""),
                             headers={"User-Agent": "Mozilla/5.0", **headers}), timeout=10) as r:
            return json.load(r)
    except HTTPError as e:
        reason = {401: "金鑰無效", 403: "這組金鑰沒有權限", 404: "這個商品不在方案內", 429: "超過用量上限"}.get(e.code)
        if reason:
            raise Rejected(reason) from e
        raise


def result(price, prev, open_, high, low, volume, when, live, source):
    if not price or price <= 0:
        raise ValueError("沒有報價")
    prev = prev or price
    return dict(price=float(price), prev=float(prev), open=float(open_ or price), high=max(float(high or price), float(price)),
                low=min(float(low or price), float(price)), volume=float(volume or 0), time=when.isoformat(),
                open_now=bool(live), source=source)


def yahoo(entry, _key=None):
    r = get_json(CHART + quote(entry["symbol"]), dict(interval="1d", range="1d"), timeout=10, tries=1)["chart"]["result"][0]
    m, bar = r["meta"], r["indicators"]["quote"][0]
    session = m["currentTradingPeriod"]["regular"]
    return result(m["regularMarketPrice"], m.get("chartPreviousClose"), (bar.get("open") or [None])[-1], m.get("regularMarketDayHigh"),
                  m.get("regularMarketDayLow"), m.get("regularMarketVolume"),
                  datetime.fromtimestamp(m["regularMarketTime"], timezone(timedelta(seconds=m["gmtoffset"]))),
                  session["start"] <= time.time() < session["end"], "yahoo")


def fugle(entry, key):
    d = call(f"https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote/{quote(entry['symbol'].split('.')[0])}", {"X-API-KEY": key})
    when = datetime.fromtimestamp(d["lastUpdated"] / 1e6, timezone(timedelta(hours=8)))
    return result(d.get("lastPrice"), d.get("previousClose"), d.get("openPrice"), d.get("highPrice"), d.get("lowPrice"),
                  d.get("total", {}).get("tradeVolume", 0) * 1000, when, not d.get("isClose"), "fugle")       # 張換成股


def _new_york(ts):
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(ts, ZoneInfo("America/New_York"))


def finnhub(entry, key):
    d = call("https://finnhub.io/api/v1/quote", {"X-Finnhub-Token": key}, dict(symbol=entry["symbol"].replace("-", ".")))
    return result(d.get("c"), d.get("pc"), d.get("o"), d.get("h"), d.get("l"), 0, _new_york(d["t"]), time.time() - d["t"] < 900, "finnhub")


def twelve_symbol(entry):
    s = entry["symbol"]
    if entry["kind"] == "fx":
        pair = s.removesuffix("=X")
        return f"USD/{pair}" if len(pair) == 3 else f"{pair[:3]}/{pair[3:]}"
    return s.replace("-", "/") if entry["kind"] == "crypto" else s.replace("-", ".")


def twelve(entry, key):
    d = call("https://api.twelvedata.com/quote", {"Authorization": f"apikey {key}"}, dict(symbol=twelve_symbol(entry)))
    if "close" not in d:        # 有些錯誤以 200 回傳
        raise Rejected("超過用量上限" if d.get("code") == 429 else "金鑰無效" if d.get("code") == 401 else "這個商品不在方案內")
    num = lambda k: float(d.get(k) or 0)
    ts = d.get("last_quote_at") or d["timestamp"]
    when = _new_york(ts) if entry["market"] == "US" else datetime.fromtimestamp(ts, timezone.utc)
    return result(num("close"), num("previous_close"), num("open"), num("high"), num("low"), num("volume"), when,
                  d.get("is_market_open"), "twelve")


FETCH = dict(yahoo=yahoo, fugle=fugle, finnhub=finnhub, twelve=twelve)
SAMPLE = dict(fugle=dict(symbol="2330.TW", kind="stock", market="TW"), finnhub=dict(symbol="AAPL", kind="stock", market="US"),
              twelve=dict(symbol="AAPL", kind="stock", market="US"))


def provider_for(entry, keys) -> str:
    """keys: {服務: 金鑰}。指數、期貨與殖利率一律用 Yahoo。"""
    share = entry["kind"] in ("stock", "etf")
    if share and entry["market"] == "TW":
        return "fugle" if keys.get("fugle") else "yahoo"
    if share and entry["market"] == "US":
        return next((p for p in ("finnhub", "twelve") if keys.get(p)), "yahoo")
    return "twelve" if entry["kind"] in ("fx", "crypto") and keys.get("twelve") else "yahoo"


class Quotes:
    """決定誰該更新、向誰要。金鑰失效或超量時退回 Yahoo，並記下原因給設定頁看。"""

    def __init__(self, settings):
        self.settings = settings
        self.latest, self.asked = {}, {}
        self.problem, self.pace = {}, {}
        self.online, self.at = None, None
        self.reload()

    def reload(self):
        self.keys = {p: self.settings.secret(p) for p in SAMPLE}
        self.problem, self.pace = {}, {p: FAST for p in SAMPLE}
        self.asked = {}

    def every(self, entry, main) -> int:
        """這個商品現在的更新間隔（秒）。"""
        source, last = provider_for(entry, self.keys), self.latest.get(entry["symbol"])
        if last and not last["open_now"]:
            return SHUT
        fast = source != "yahoo" and main and self.problem.get(source) != "金鑰無效"
        return self.pace[source] if fast else FREE

    def due(self, entries, main) -> list[dict]:
        now = time.monotonic()
        out = [e for e in entries if now - self.asked.get(e["symbol"], -1e9) >= self.every(e, e["symbol"] in main)]
        if not out and entries and now - max(self.asked.values(), default=0) >= FREE:
            out = entries[:1]           # 全部休市時仍每分鐘確認一次連線
        for e in out:
            self.asked[e["symbol"]] = now
        return out

    def fetch(self, entry) -> dict:
        source = provider_for(entry, self.keys)
        quote_ = None
        if source != "yahoo" and self.problem.get(source) != "金鑰無效":
            try:
                quote_ = FETCH[source](entry, self.keys[source])
                self.problem.pop(source, None)
            except Rejected as e:
                self.problem[source] = str(e)
                if "用量" in str(e):
                    self.pace[source] = min(FREE, self.pace[source] * 2)
            except (OSError, ValueError, KeyError, TypeError):
                self.problem[source] = "暫時連不上"
        quote_ = quote_ or yahoo(entry)
        self.latest[entry["symbol"]] = quote_
        self.at = datetime.now()
        return quote_


def test(source, key) -> str:
    """設定頁的測試。回傳給使用者看的結果。"""
    q = FETCH[source](SAMPLE[source], key)
    return f"連線成功，{SAMPLE[source]['symbol'].split('.')[0]} 現價 {q['price']:,.2f}"
