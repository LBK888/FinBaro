"""預報規則：期間定義、相關市場、近一年評分、選策略、換成天氣。純計算，不碰網路與模型。"""
import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

from .sessions import future

# 結尾有 + 的策略會把相關性最高的幾個市場一起當作輸入
MODELS = ("timesfm", "timesfm+", "chronos", "chronos+", "lstm", "lstm+", "rnn", "esn", "holt", "kalman")
BASE_NAME = dict(timesfm="TimesFM", chronos="Chronos-2", lstm="LSTM", rnn="RNN", esn="ESN", holt="Holt", kalman="Kalman")
MODEL_NAME = {m: BASE_NAME[m.rstrip("+")] for m in MODELS}
MODE_NAME = {m: "＋相關市場" if m.endswith("+") else "只看本身" for m in MODELS}
FULL_NAME = {m: BASE_NAME[m.rstrip("+")] + ("＋相關市場" if m.endswith("+") else "") for m in MODELS}
MEAN = "mean"                           # 全部策略的平均，由上面各策略算出來，不必另外預報
MODEL_NAME[MEAN], MODE_NAME[MEAN], FULL_NAME[MEAN] = "全部平均", "各策略平均", "全部策略的平均"
LONGER = ("3 天", "一週", "一個月", "三個月")
STEPS = (1, 2, 3, 5, 21, 63)            # 交易日
STEPS_7D = (1, 2, 3, 7, 30, 90)         # 全年無休的市場用日曆日
NEW_YORK = ZoneInfo("America/New_York")
CONTEXT = 512
MIN_CONTEXT = 64
SHORT = 3                               # 前 3 個期間（3 天以內）挑一種策略。更長的，一年裡不重疊的行情太少，分不出高下，用全部平均
MIN_TRIALS = 60                         # 累積這麼多天的成績才拿來挑策略與顯示
MIN_PERIODS = 5                         # 互不重疊的行情少於這個段數，成績只是巧合
PAST_MODELS = 4                         # 策略太少時分不出前 25% 與後 25%
PARTNERS, CORR_DAYS = 4, 252             # 取前一天相關係數最高的 4 個市場，看最近一年
# 預期漲跌 ÷ 該期間的正常波動。低於 FLAT 視為持平，高於 STRONG 視為明顯。
FLAT, STRONG = 0.05, 0.25


def steps_for(market):
    return STEPS_7D if market == "7D" else STEPS


def labels(report, now=None) -> list[str]:
    """六個期間的名稱。前兩個是接下來兩個交易日，依現在的日期稱呼，所以要在顯示時才計算：
    台股收盤後第一個是明日，過了午夜就成了今日，週五收盤後則是週一。"""
    now = now or datetime.now().astimezone()
    today, days = now.date(), [date.fromisoformat(h["target"]) for h in report["horizons"][:2]]
    if report["entry"]["market"] == "US" and days[0] == today - timedelta(days=1) == now.astimezone(NEW_YORK).date():
        today = days[0]         # 台灣已過午夜，美股這一天還沒結束
    near = {-1: "昨日", 0: "今日", 1: "明日", 2: "後天"}
    return [near.get((d - today).days, "週" + "一二三四五六日"[d.weekday()]) for d in days] + list(LONGER)


def past_days(market) -> int:
    """評分用的起算日數，約一年。"""
    return 365 if market == "7D" else 250


def past_origins(n, market) -> range:
    """評分與走勢圖的過往預測所需的起算位置，新到舊。每過一天只會多一個。"""
    return range(n - 2, max(n - 2 - past_days(market), MIN_CONTEXT - 2), -1)


def past_lines(closes, dates, forecasts, step) -> list[tuple]:
    """[(目標日, 高標, 平均, 低標)]，舊到新。都是在 step 天前做的預測價格。
    高標、低標是把各策略依當天的誤差由小到大排，落在前 25% 與後 25% 位置的那一個，事後才知道是哪個策略。"""
    out = []
    for i in range(len(closes) - step):
        actual = closes[i + step]
        made = sorted((closes[i] * path[step - 1][1] for m in MODELS
                       if (path := forecasts.get((m, dates[i]))) and len(path) >= step), key=lambda v: abs(v - actual))
        if len(made) >= PAST_MODELS:
            top = len(made) - 1
            out.append((dates[i + step], made[round(top * .25)], sum(made) / len(made), made[round(top * .75)]))
    return out


class Partners:
    """相關市場。第 i 天只看得到當時已經收盤的資料，挑選與輸入都不會用到未來。"""

    def __init__(self, closes, dates, others):
        """others: {代號: (收盤, 日期)}"""
        self.dates, self.logs = dates, np.log(closes)
        self.last = {s: d[-1] for s, (_, d) in others.items() if len(d)}
        self.names, rows = [], []
        for symbol, (values, days) in others.items():
            values = np.asarray(values, float)
            if len(days) < CORR_DAYS or (values <= 0).any():
                continue
            at = np.searchsorted(days, dates, side="right") - 1      # 當天或更早的最後一筆
            rows.append(np.where(at >= 0, np.log(values)[np.maximum(at, 0)], np.nan))
            self.names.append(symbol)
        self.rows = np.array(rows).reshape(len(rows), len(dates))

    def ready(self, i, now=None) -> bool:
        """同一天的各市場都收盤了才預報，否則回測看得到隔夜美股、實際預報卻看不到，評分會失真。
        遇到休市不會有資料，最晚等到隔天 00:30 UTC（台北 08:30，台股開盤前）。"""
        day = self.dates[i]
        limit = datetime.combine(date.fromisoformat(day) + timedelta(days=1), datetime.min.time(), timezone.utc) + timedelta(minutes=30)
        return (now or datetime.now(timezone.utc)) >= limit or all(d >= day for d in self.last.values())

    def pick(self, i, context=CONTEXT) -> list[tuple[str, float, list[float]]]:
        """[(代號, 前一天相關係數, 對齊後的價格)]，由高到低。"""
        first = max(0, i + 1 - context)
        lo = max(first, i - CORR_DAYS)
        if i - lo < 60:
            return []
        own = np.diff(self.logs[lo:i + 1])[1:]                       # 隔天的漲跌
        out = []
        for name, row in zip(self.names, self.rows):
            if np.isnan(row[first]):
                continue
            theirs = np.diff(row[lo:i + 1])[:-1]
            if theirs.std() == 0 or own.std() == 0:
                continue
            out.append((name, float(np.corrcoef(theirs, own)[0, 1]), np.exp(row[first:i + 1]).tolist()))
        return sorted(out, key=lambda q: -abs(q[1]))[:PARTNERS]


def usable(model, n, horizon) -> bool:
    """歷史太短時不足以訓練的演算法先不用。"""
    return n >= dict(rnn=horizon + 80, lstm=horizon + 80, esn=horizon + 51).get(model.rstrip("+"), MIN_CONTEXT)


def score(closes, dates, forecasts, models, step, market, single) -> dict:
    """近一年照同一套規則做會有什麼成績。每一天都只用當時已經到期的預報挑策略，再記錄它後來的表現；
    直接看勝出者自己的成績會偏高，因為它正是因為成績好才被挑中的。single 為假時一律用全部平均。"""
    n = len(closes)
    days = range(max(0, n - 1 - past_days(market)), n - step)
    made = np.full((len(models) + 1, len(days)), np.nan)         # 最後一列是全部平均
    for row, model in enumerate(models):
        for k, i in enumerate(days):
            path = forecasts.get((model, dates[i]))
            if path is not None and len(path) >= step:
                made[row, k] = path[step - 1][1] - 1
    known = ~np.isnan(made[:-1])
    enough = known.sum(0) * 2 >= len(models)                    # 缺太多策略的日子不算平均
    made[-1, enough] = np.where(known, made[:-1], 0).sum(0)[enough] / known.sum(0)[enough]
    closes = np.asarray(closes, float)
    actual = np.array([closes[i + step] / closes[i] - 1 for i in days])
    error, naive, known = np.abs(made - actual), np.abs(actual), ~np.isnan(made)
    # 各策略累計到每一天的誤差，除以同樣那些日子猜「價格不變」的誤差
    count = known.cumsum(1)
    total, base = np.where(known, error, 0).cumsum(1), np.where(known, naive, 0).cumsum(1)
    fair = (count >= MIN_TRIALS) & (count * 2 >= count.max(0)) & (base > 0)
    ratio = np.where(fair, total / np.where(base > 0, base, 1), np.inf)
    best = np.where(single & fair.any(0), ratio.argmin(0), len(models)) if len(days) else np.array([], int)
    rows = [(best[k - step], k) for k in range(step, len(days)) if known[best[k - step], k]]
    out = dict(model=(*models, MEAN)[best[-1]] if len(days) else MEAN, count=len(rows), error=None, naive=None, right=None, skill=None)
    if len(rows) >= MIN_TRIALS:
        r, k = np.array(rows).T
        out |= dict(error=float(error[r, k].mean()), naive=float(naive[k].mean()), right=float((made[r, k] * actual[k] > 0).mean()))
        out["skill"] = 1 - out["error"] / out["naive"] if out["naive"] else None
    return out


def weather(change, sigma, step) -> tuple[str, float]:
    """(天氣, 強度 -1..1)。強度以該商品自身的波動衡量，讓債券與個股可以互相比較。"""
    z = math.log1p(change) / max(sigma * math.sqrt(step), 1e-9)
    if abs(z) < FLAT:
        kind = "cloud"
    elif z > 0:
        kind = "sun" if z >= STRONG else "partly"
    else:
        kind = "storm" if z <= -STRONG else "rain"
    return kind, max(-1.0, min(1.0, z / (2 * STRONG)))


def build_report(entry, closes, dates, forecasts, tw_holidays=(), currency="", partners=()) -> dict:
    """單一商品的完整預報，介面只讀這份資料。"""
    market, last = entry["market"], closes[-1]
    steps = steps_for(market)
    targets = future(market, date.fromisoformat(dates[-1]), steps[-1], tw_holidays)
    sigma = float(np.diff(np.log(closes[-61:])).std())
    live = {m: forecasts[(m, dates[-1])] for m in MODELS if (m, dates[-1]) in forecasts}
    if not live:
        raise ValueError("沒有最新預報")
    if len(live) > 1:
        paths = live | {MEAN: np.mean([live[m] for m in live], 0).tolist()}
    else:
        paths = live
    horizons = []
    for i, step in enumerate(steps):
        s = score(closes, dates, forecasts, list(live), step, market, i < SHORT)
        best = s["model"] if s["model"] in paths else next(iter(live))
        low, middle, high = (v - 1 for v in paths[best][step - 1])
        kind, strength = weather(middle, sigma, step)
        same = sum((path[step - 1][1] - 1) * middle > 0 for path in live.values())
        horizons.append(dict(s, step=step, target=targets[step - 1].isoformat(), model=best, change=middle, low=low, high=high,
                             kind=kind, strength=strength, agree=same, total=len(live)))
    return dict(entry=entry, date=dates[-1], close=last, change=last / closes[-2] - 1, sigma=sigma,
                currency=currency, partners=list(partners), history=dict(dates=dates[-160:], closes=[round(c, 6) for c in closes[-160:]]),
                targets=[t.isoformat() for t in targets], paths=paths, horizons=horizons)
