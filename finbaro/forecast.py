"""預報規則：期間定義、近 5 次評分、選模型、換成天氣。純計算，不碰網路與模型。"""
import math
from datetime import date

import numpy as np

from .sessions import future

MODELS = ("timesfm", "chronos")
MODEL_NAME = dict(timesfm="TimesFM", chronos="Chronos-2")
LABELS = ("今日", "明日", "3 天", "一週", "一個月", "三個月")
STEPS = (1, 2, 3, 5, 21, 63)            # 交易日
STEPS_7D = (1, 2, 3, 7, 30, 90)         # 全年無休的市場用日曆日
CONTEXT = 512
MIN_CONTEXT = 64
TRIALS = 5
# 預期漲跌 ÷ 該期間的正常波動。低於 FLAT 視為持平，高於 STRONG 視為明顯。
FLAT, STRONG = 0.05, 0.25


def steps_for(market):
    return STEPS_7D if market == "7D" else STEPS


def trial_offsets(step) -> list[int]:
    """近 5 次預報的起算點（距最新收盤的交易日數）。取互不重疊的期間，避免同一段行情重複計分。"""
    return [step * k for k in range(1, TRIALS + 1)]


def needed_origins(n_bars, market) -> list[int]:
    """需要預報的起算位置（索引），含最新一筆。"""
    offsets = {0} | {o for s in steps_for(market) for o in trial_offsets(s)}
    return sorted(n_bars - 1 - o for o in offsets if n_bars - o >= MIN_CONTEXT)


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
    """方向猜對次數多者勝，同分比平均誤差。都沒有紀錄時用 Chronos-2。"""
    def key(model):
        s = scores[model]
        return (-sum(t["hit"] for t in s), float(np.mean([t["error"] for t in s])))
    ready = [m for m in MODELS if scores.get(m)]
    return min(ready, key=key) if ready else "chronos"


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


def build_report(entry, closes, dates, forecasts, tw_holidays=()) -> dict:
    """單一商品的完整預報，介面只讀這份資料。"""
    market, last = entry["market"], closes[-1]
    steps = steps_for(market)
    targets = future(market, date.fromisoformat(dates[-1]), steps[-1], tw_holidays)
    sigma = float(np.diff(np.log(closes[-61:])).std())
    live = {m: forecasts[(m, dates[-1])] for m in MODELS if (m, dates[-1]) in forecasts}
    if not live:
        raise ValueError("沒有最新預報")
    horizons = []
    for label, step in zip(LABELS, steps):
        trials = {m: score(closes, dates, forecasts, m, step) for m in live}
        best = choose(trials)
        best = best if best in live else next(iter(live))
        change = live[best][step - 1][1] - 1
        kind, strength = weather(change, sigma, step)
        others = {m: live[m][step - 1][1] - 1 for m in live if m != best}
        s = trials[best]
        error, naive = (float(np.mean([t[k] for t in s])) if s else None for k in ("error", "naive"))
        horizons.append(dict(
            label=label, step=step, target=targets[step - 1].isoformat(), model=best, change=change,
            low=live[best][step - 1][0] - 1, high=live[best][step - 1][2] - 1, kind=kind, strength=strength,
            trials=trials, hits=sum(t["hit"] for t in s), error=error, naive=naive,
            opposed=any(o * change < 0 for o in others.values()), others=others))
    return dict(entry=entry, date=dates[-1], close=last, change=last / closes[-2] - 1, sigma=sigma,
                history=dict(dates=dates[-160:], closes=[round(c, 6) for c in closes[-160:]]),
                targets=[t.isoformat() for t in targets], paths=live, horizons=horizons)
