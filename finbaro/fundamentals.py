"""財報分析：由公開財報數字直接計算，不經過 LLM，避免數字出錯。ETF 與其他商品改看配息、報酬與波動。"""
import math
from datetime import date, timedelta
from urllib.parse import quote

import numpy as np

from .web import get_json

FIELDS = {"OperatingRevenue": "TotalRevenue", "GrossProfit": "GrossProfit", "NetIncome": "NetIncome",
          "OrdinarySharesNumber": "Shares", "FreeCashFlow": "FreeCashFlow", "TotalDebt": "TotalDebt",
          "StockholdersEquity": "StockholdersEquity"}
FINMIND = {"Revenue": "TotalRevenue", "GrossProfit": "GrossProfit", "EquityAttributableToOwnersOfParent": "NetIncome",
           "EPS": "EPS"}
STALE = 160      # 天。季報最晚在季末後約 45 天公布（年報 90 天）
URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"


def fetch(symbol) -> dict:
    types = ",".join("quarterly" + f for f in FIELDS)
    start = date.today() - timedelta(days=5 * 365)
    stamp = lambda d: int(np.datetime64(d, "s").astype(int))
    data = parse(get_json(URL + quote(symbol), dict(type=types, period1=stamp(start), period2=stamp(date.today()) + 86400)))
    if symbol.endswith((".TW", ".TWO")) and age(data) > STALE:
        doc = get_json("https://api.finmindtrade.com/api/v4/data", dict(
            dataset="TaiwanStockFinancialStatements", data_id=symbol.split(".")[0],
            start_date=(date.today() - timedelta(days=600)).isoformat()))
        other = parse_finmind(doc)
        if age(other) < age(data):
            return other
    return data


def age(data) -> int:
    rows = data["quarters"]
    return (date.today() - date.fromisoformat(rows[-1]["date"])).days if rows else 9999


def parse(doc) -> dict:
    """{"currency": .., "quarters": [{"date": .., "TotalRevenue": ..}, ...]}，由舊到新。"""
    quarters, currency = {}, ""
    for series in doc["timeseries"]["result"] or []:
        key = series["meta"]["type"][0]
        for point in series.get(key) or []:
            if point:
                name = FIELDS[key.removeprefix("quarterly")]
                quarters.setdefault(point["asOfDate"], {})[name] = point["reportedValue"]["raw"]
                currency = point.get("currencyCode") or currency
    return _tidy(quarters, currency)


def parse_finmind(doc) -> dict:
    quarters = {}
    for r in doc.get("data", []):
        if r["type"] in FINMIND:
            quarters.setdefault(r["date"], {})[FINMIND[r["type"]]] = r["value"]
    return _tidy(quarters, "TWD")


def _tidy(quarters, currency):
    for q in quarters.values():
        if "EPS" not in q and q.get("NetIncome") is not None and q.get("Shares"):
            q["EPS"] = q["NetIncome"] / q["Shares"]
    return dict(currency=currency, quarters=[dict(date=d, **v) for d, v in sorted(quarters.items()) if "NetIncome" in v])


def quarter_name(day):
    """用季末年月標示。各公司會計年度不同，寫 Q1、Q2 容易誤會。"""
    return f"{day[:4]}/{day[5:7]}"


def year_ago(rows, latest):
    """找同季，不能只往前數四筆，因為來源偶爾缺季。"""
    target = date.fromisoformat(latest["date"]) - timedelta(days=365)
    best = min(rows, key=lambda r: abs((date.fromisoformat(r["date"]) - target).days))
    return best if abs((date.fromisoformat(best["date"]) - target).days) <= 20 else None


def ratio(row, a, b):
    if row and row.get(a) is not None and row.get(b):
        return row[a] / row[b]
    return None


def analyse(data, price, price_currency) -> dict | None:
    rows = data["quarters"]
    if not rows:
        return None
    now = rows[-1]
    before = year_ago(rows[:-1], now) if len(rows) > 1 else None
    checks = []

    def add(name, value, state, note):
        checks.append(dict(name=name, value=value, state=state, note=note))

    growth = None
    if before and now.get("TotalRevenue") and (before.get("TotalRevenue") or 0) > 0:
        growth = now["TotalRevenue"] / before["TotalRevenue"] - 1
        add("營收年增", f"{growth:+.1%}", "good" if growth > .05 else "bad" if growth < -.05 else "ok", "與去年同季相比")
    margin, old = ratio(now, "GrossProfit", "TotalRevenue"), ratio(before, "GrossProfit", "TotalRevenue")
    if margin is not None:
        diff = None if old is None else (margin - old) * 100
        add("毛利率", f"{margin:.1%}", "ok" if diff is None or abs(diff) < 1 else "good" if diff > 0 else "bad",
            "本業賺錢能力" if diff is None else f"較去年同季 {diff:+.1f} 個百分點")
    income = now.get("NetIncome")
    if income is not None:
        net = ratio(now, "NetIncome", "TotalRevenue")
        old_income = before.get("NetIncome") if before else None
        if income <= 0:
            note, state = "本季虧損", "bad"
        elif old_income and old_income > 0:
            change = income / old_income - 1
            note, state = f"淨利年增 {change:+.1%}", "good" if change > .05 else "bad" if change < -.05 else "ok"
        else:
            note, state = "本季獲利", "good"
        add("淨利率", f"{net:.1%}" if net is not None else "—", state, note)
    cash = now.get("FreeCashFlow")
    if cash is not None and margin is not None:      # 金融業的現金流含客戶存放款，不能這樣看
        add("自由現金流", "流入" if cash > 0 else "流出", "good" if cash > 0 else "bad", "扣除投資後的現金")
    debt = ratio(now, "TotalDebt", "StockholdersEquity")
    if debt is not None and margin is not None:      # 金融業沒有毛利，負債比也不適用一般標準
        add("負債權益比", f"{debt:.0%}", "good" if 0 <= debt < .5 else "bad" if debt > 1.5 or debt < 0 else "ok", "低於 50% 較穩健")
    eps = [r.get("EPS") for r in rows[-4:]]
    span = (date.fromisoformat(now["date"]) - date.fromisoformat(rows[-4]["date"])).days if len(rows) >= 4 else 0
    if len(eps) == 4 and None not in eps and 250 < span < 300 and data["currency"] == price_currency:
        total = sum(eps)
        if total > 0:
            add("本益比", f"{price / total:.1f} 倍", "ok", f"近四季 EPS {total:.2f}")
    if (date.today() - date.fromisoformat(now["date"])).days > 200:
        add("資料時間", quarter_name(now["date"]), "bad", "來源尚未更新，請留意")
    good, bad = sum(c["state"] == "good" for c in checks), sum(c["state"] == "bad" for c in checks)
    verdict = "體質穩健" if good >= 2 and bad == 0 else "多數指標走弱" if bad >= 3 else "有強有弱" if bad and good else \
        "大致持平" if not bad else "需要留意"
    return dict(kind="stock", title=quarter_name(now["date"]), verdict=verdict, checks=checks, currency=data["currency"],
                bars=[dict(label=quarter_name(r["date"]), revenue=r.get("TotalRevenue"), income=r.get("NetIncome")) for r in rows[-5:]])


def profile(closes, dates, dividends, kind) -> dict:
    """沒有財報的商品：看報酬、波動、回檔與配息。"""
    checks = []
    days = [date.fromisoformat(d) for d in dates]
    start = next((i for i, d in enumerate(days) if d >= days[-1] - timedelta(days=365)), 0)
    year = np.asarray(closes[start:], dtype=float)
    # 上市未滿一年時照實標示
    span = "近一年" if days[-1] - days[0] >= timedelta(days=360) else "上市以來"
    gain = year[-1] / year[0] - 1
    checks.append(dict(name=f"{span}漲跌", value=f"{gain:+.1%}", state="good" if gain > 0 else "bad", note="不含配息"))
    if kind == "etf" and dividends is not None:      # 沒抓到資料不等於沒有配息
        paid = [a for d, a in dividends if date.fromisoformat(d) > days[-1] - timedelta(days=365)]
        checks.append(dict(name="近一年配息", value=f"{sum(paid) / closes[-1]:.1%}" if paid else "無",
                           state="ok", note=f"共 {len(paid)} 次，合計 {sum(paid):.2f}" if paid else "未配息"))
    per_year = 365 if len(year) > 300 else 252
    vol = float(np.diff(np.log(year)).std() * math.sqrt(per_year)) if len(year) > 20 else None
    if vol is not None:
        checks.append(dict(name="年化波動", value=f"{vol:.0%}", state="good" if vol < .15 else "bad" if vol > .35 else "ok",
                           note="越低越平穩"))
    drop = float((year / np.maximum.accumulate(year) - 1).min())
    checks.append(dict(name="最大回檔", value=f"{drop:.1%}", state="good" if drop > -.1 else "bad" if drop < -.25 else "ok",
                       note=f"{span}由高點最多跌幅"))
    return dict(kind="profile", title=span, verdict="", checks=checks, bars=[])
