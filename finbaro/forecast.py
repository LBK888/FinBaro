"""預報規則：期間定義、相關市場、近 5 次評分、選策略、換成天氣。純計算，不碰網路與模型。"""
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
LONGER = ("3 天", "一週", "一個月", "三個月")
STEPS = (1, 2, 3, 5, 21, 63)            # 交易日
STEPS_7D = (1, 2, 3, 7, 30, 90)         # 全年無休的市場用日曆日
NEW_YORK = ZoneInfo("America/New_York")
CONTEXT = 512
MIN_CONTEXT = 64
TRIALS = 5
PAST_DAYS, PAST_SPAN = 50, 160          # 走勢圖的過往預測：最近 50 個交易日逐日，更早的每週一次，涵蓋圖上最長的 160 天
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


def trial_offsets(step) -> list[int]:
    """近 5 次預報的起算點（距最新收盤的交易日數）。取互不重疊的期間，避免同一段行情重複計分。"""
    return [step * k for k in range(1, TRIALS + 1)]


def needed_origins(n_bars, market) -> list[int]:
    """需要預報的起算位置（索引），含最新一筆。"""
    offsets = {0} | {o for s in steps_for(market) for o in trial_offsets(s)}
    return sorted(n_bars - 1 - o for o in offsets if n_bars - o >= MIN_CONTEXT)


def past_origins(dates, market) -> list[int]:
    """走勢圖要畫過往預測所需的起算位置，新到舊。每週取最後一個交易日，過了一天仍是同一批，不必重算。"""
    n = len(dates)
    recent = range(n - 2, max(n - 2 - PAST_DAYS, MIN_CONTEXT - 2), -1)
    first = max(MIN_CONTEXT - 1, n - 1 - PAST_SPAN - steps_for(market)[-1])
    week = lambda i: date.fromisoformat(dates[i]).isocalendar()[:2]
    return [*recent, *(i for i in range(min(recent, default=n - 1) - 1, first - 1, -1) if week(i) != week(i + 1))]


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


def score(closes, dates, forecasts, model, step) -> list[dict]:
    """新到舊。每次預報記錄方向是否正確、誤差，以及「價格不變」的誤差。"""
    out = []
    for off in trial_offsets(step):
        i = len(closes) - 1 - off
        path = forecasts.get((model, dates[i])) if i >= 0 else None
        if path is None or len(path) < step:
            continue
        predicted, actual = path[step - 1][1] - 1, closes[i + step] / closes[i] - 1
        out.append(dict(origin=dates[i], target=dates[i + step], predicted=predicted, actual=actual,
                        hit=bool(predicted * actual > 0), error=abs(predicted - actual), naive=abs(actual)))
    return out


def choose(scores: dict) -> str:
    """方向猜對次數多者勝，同分比平均誤差。都沒有紀錄時用排在最前面的。"""
    def key(model):
        s = scores[model]
        return (-sum(t["hit"] for t in s), float(np.mean([t["error"] for t in s])))
    ready = [m for m in MODELS if scores.get(m)]
    return min(ready, key=key) if ready else next(iter(scores))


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
    horizons = []
    for step in steps:
        trials = {m: score(closes, dates, forecasts, m, step) for m in live}
        best = choose(trials)
        change = live[best][step - 1][1] - 1
        kind, strength = weather(change, sigma, step)
        same = sum((path[step - 1][1] - 1) * change > 0 for path in live.values())
        s = trials[best]
        error, naive = (float(np.mean([t[k] for t in s])) if s else None for k in ("error", "naive"))
        horizons.append(dict(
            step=step, target=targets[step - 1].isoformat(), model=best, change=change,
            low=live[best][step - 1][0] - 1, high=live[best][step - 1][2] - 1, kind=kind, strength=strength,
            trials=s, hits=sum(t["hit"] for t in s), error=error, naive=naive, agree=same, total=len(live)))
    return dict(entry=entry, date=dates[-1], close=last, change=last / closes[-2] - 1, sigma=sigma,
                currency=currency, partners=list(partners), history=dict(dates=dates[-160:], closes=[round(c, 6) for c in closes[-160:]]),
                targets=[t.isoformat() for t in targets], paths=live, horizons=horizons)
