"""vnpy 資料服務：Yahoo Finance 免費日線。只回傳已收盤的 K 棒，盤中的半根一律捨棄。"""
import time
from datetime import datetime, timezone
from urllib.parse import quote

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.database import DB_TZ
from vnpy.trader.datafeed import BaseDatafeed
from vnpy.trader.object import BarData, HistoryRequest

from .web import get_json

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
SETTLE = 15 * 60      # 收盤後留 15 分鐘給來源定稿


def exchange_of(symbol) -> Exchange:
    return {"GC=F": Exchange.COMEX, "SI=F": Exchange.COMEX, "HG=F": Exchange.COMEX, "CL=F": Exchange.NYMEX,
            "NG=F": Exchange.NYMEX}.get(symbol, Exchange.GLOBAL if not symbol.isalpha() else Exchange.SMART)


def parse_chart(result, now) -> tuple[dict, list[tuple]]:
    """回傳 (摘要, [(日期, 開, 高, 低, 收, 量)])，日期依交易所當地時間。"""
    meta, quote_ = result["meta"], result["indicators"]["quote"][0]
    offset = meta["gmtoffset"]
    day = lambda ts: datetime.fromtimestamp(ts + offset, timezone.utc).date()
    period = meta["currentTradingPeriod"]["regular"]
    open_day = day(period["start"]) if now < period["end"] + SETTLE else None
    rows, gap = {}, None
    for i, ts in enumerate(result.get("timestamp", [])):
        d = day(ts)
        o, h, l, c, v = (quote_[k][i] for k in ("open", "high", "low", "close", "volume"))
        if c is None and day(meta["regularMarketTime"]) == d:
            c = meta["regularMarketPrice"]      # 指數收盤有時晚一步填入，摘要已有同日收盤
        if open_day and d >= open_day:
            continue
        if not c or c <= 0:
            gap = d
            continue
        rows[d] = (d, o or c, h or c, l or c, c, v or 0)
    events = result.get("events", {})
    info = dict(currency=meta.get("currency", ""), type=meta.get("instrumentType", ""),
                name=meta.get("longName") or meta.get("shortName") or meta["symbol"],
                dividends=[(day(e["date"]).isoformat(), e["amount"]) for e in events.get("dividends", {}).values()])
    out = [rows[d] for d in sorted(rows)]
    info["gap"] = gap.isoformat() if gap and out and gap > out[-1][0] else ""     # 最近一天的收盤來源還沒補上
    return info, out


class FreeDatafeed(BaseDatafeed):
    def __init__(self):
        self.info: dict[str, dict] = {}

    def init(self, output=print) -> bool:
        return True

    def query_bar_history(self, req: HistoryRequest, output=print) -> list[BarData]:
        if req.interval not in (None, Interval.DAILY):
            output("只提供日線")
            return []
        doc = get_json(CHART + quote(req.symbol), dict(
            interval="1d", period1=int(req.start.timestamp()), period2=int((req.end or datetime.now()).timestamp()),
            events="div,splits"))
        info, rows = parse_chart(doc["chart"]["result"][0], time.time())
        if gap := info.pop("gap"):
            # 新的一天開盤後，指數前一天的收盤常會暫時消失，但當日摘要的「前收」是對的
            meta = get_json(CHART + quote(req.symbol), dict(interval="1d", range="1d"))["chart"]["result"][0]["meta"]
            prev = meta.get("chartPreviousClose") or 0
            if prev > 0 and abs(prev / rows[-1][4] - 1) > 1e-6:       # 相同代表那天休市
                rows.append((datetime.fromisoformat(gap).date(), prev, prev, prev, prev, 0))
        self.info[req.symbol] = info
        return [BarData(gateway_name="YAHOO", symbol=req.symbol, exchange=req.exchange, interval=Interval.DAILY,
                        datetime=datetime(d.year, d.month, d.day, tzinfo=DB_TZ),
                        open_price=o, high_price=h, low_price=l, close_price=c, volume=v)
                for d, o, h, l, c, v in rows]
