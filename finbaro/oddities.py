"""異象：有趣但不一定有用的統計。純計算，每項附上隨機檢定，誠實標示是不是巧合。

每張卡片：id、title（發現）、note（算法與限制）、luck（巧合程度，可為 None）、chart（畫法與數值）。
"""
import math
from datetime import date, timedelta

import numpy as np

WEEK = "一二三四五六日"
SHUFFLES = 2000
# 拿來比對「前一天」的市場
DRIVERS = ["^TWII", "^GSPC", "^IXIC", "^SOX", "^VIX", "^N225", "GC=F", "CL=F", "^TNX", "TWD=X", "BTC-USD", "NVDA", "TSM"]


def luck(p):
    """一次看九張卡，光靠運氣也常會有一張低於 0.1，所以門檻放嚴。"""
    return "少見的規律" if p < .01 else "有點意思" if p < .05 else "多半是巧合"


def pct(v, digits=1):
    return f"{v * 100:+.{digits}f}%"


def compound(returns):
    return float(np.prod(1 + np.asarray(returns)) - 1)


def spread_p(values, labels) -> float:
    """把標籤隨機重排，看最好與最差組的差距有多常達到實際的大小。"""
    values, labels = np.asarray(values, float), np.unique(labels, return_inverse=True)[1]
    k = labels.max() + 1
    size = np.bincount(labels)
    rng = np.random.default_rng(7)

    def gap(v):
        means = np.stack([(v * (labels == g)).sum(-1) / size[g] for g in range(k)])
        return means.max(0) - means.min(0)
    shuffled = rng.permuted(np.tile(values, (SHUFFLES, 1)), axis=1)
    return float((1 + (gap(shuffled) >= gap(values[None])[0] - 1e-15).sum()) / (SHUFFLES + 1))


class Series:
    def __init__(self, dates, opens, closes):
        self.dates = [date.fromisoformat(d) for d in dates]
        self.opens, self.closes = np.asarray(opens, float), np.asarray(closes, float)
        self.returns = self.closes[1:] / self.closes[:-1] - 1       # returns[i] 屬於 dates[i + 1]

    def since(self, days):
        """近 days 天內第一筆報酬的位置。"""
        start = self.dates[-1] - timedelta(days=days)
        return next(i for i, d in enumerate(self.dates[1:]) if d > start)


def weekday(s, kind="stock"):
    i = s.since(365)
    r, days = s.returns[i:], np.array([d.weekday() for d in s.dates[1 + i:]])
    keys = [k for k in range(7) if (days == k).sum() >= 10]
    if len(keys) < 5:
        return None
    totals = [compound(r[days == k]) for k in keys]
    best, worst = keys[int(np.argmax(totals))], keys[int(np.argmin(totals))]
    keep = np.isin(days, keys)
    closes = s.closes[1 + i:]
    saved = [float((s.closes[-1] / closes[days == k]).mean() - 1) for k in keys]
    good = int(np.argmax(saved))
    chart = dict(type="bars", labels=["週" + WEEK[k] for k in keys], values=totals, texts=[pct(v) for v in totals])
    p = spread_p(r[keep], days[keep])
    if kind == "rate":          # 殖利率不能買賣
        return dict(id="weekday", title=f"週{WEEK[best]}升最多，週{WEEK[worst]}降最多", luck=luck(p), chart=chart,
                    note="近一年把同一個星期幾的每日變化累計起來。")
    return dict(id="weekday", title=f"週{WEEK[best]}最賺，週{WEEK[worst]}最虧",
                note=f"近一年只在那天持有一天（前一交易日收盤買、當天收盤賣）的累計報酬，未計手續費。改成每週固定買進一直抱著，"
                     f"週{WEEK[keys[good]]}買最划算（{pct(saved[good])}），但和最差的只差 {(max(saved) - min(saved)) * 100:.1f} 個百分點。",
                luck=luck(p), chart=chart)


def lead(s, others):
    """others: {名稱: Series}。用對方在本商品當日之前的最後一個交易日，對本商品當日的漲跌。"""
    rows, i = [], s.since(365)
    for name, o in others.items():
        position = {d: j for j, d in enumerate(o.dates[1:])}
        x, y = [], []
        for t in range(i, len(s.returns)):
            day, before = s.dates[t + 1], s.dates[t]
            # 對方必須在「上一個交易日到昨天」之間有開市，否則就不算前一天
            d = day - timedelta(days=1)
            while d >= before and d not in position:
                d -= timedelta(days=1)
            if d >= before:
                x.append(o.returns[position[d]])
                y.append(s.returns[t])
        if len(x) < 100 or np.std(x) == 0:
            continue
        x, y = np.array(x), np.array(y)
        rows.append(dict(name=name, r=float(np.corrcoef(x, y)[0, 1]), n=len(x), x=x, y=y))
    if not rows:
        return None
    rows.sort(key=lambda q: -abs(q["r"]))
    top = rows[0]
    # 同時比了多個市場，門檻依比較次數調整
    p = min(1.0, math.erfc(abs(top["r"]) * math.sqrt(top["n"]) / math.sqrt(2)) * len(rows))
    falls = top["x"] < 0
    down = float((top["y"][falls] < 0).mean())
    if p >= .05:
        title = "沒有誰能預告它的隔天"
    elif top["r"] > 0:
        title = f"{top['name']}前一天跌，它有 {down:.0%} 的時候也跌"
    else:
        title = f"{top['name']}前一天跌，它有 {1 - down:.0%} 的時候反而沒跌"
    usual = float((top["y"] < 0).mean())
    return dict(id="lead", title=title, luck=luck(p),
                note=f"近一年與其他市場「前一天」漲跌的相關係數，+1 是完全跟著走，-1 是完全相反。它平常下跌的比例是 {usual:.0%}。",
                chart=dict(type="rows", labels=[q["name"] for q in rows[:8]], values=[q["r"] for q in rows[:8]],
                           texts=[f"{q['r']:+.2f}" for q in rows[:8]], limit=max(.3, abs(top["r"]))))


def months_before(day, n):
    y, m = divmod(day.year * 12 + day.month - 1 - n, 12)
    last = (date(y + (m == 11), (m + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m + 1, min(day.day, last))


def holding(s, dividends, kind):
    values, labels = [], []
    paid = [(date.fromisoformat(d), a) for d, a in dividends]
    for n in range(1, 25):
        start = months_before(s.dates[-1], n)
        i = next((j for j in range(len(s.dates) - 1, -1, -1) if s.dates[j] <= start), None)
        if i is None:
            break
        income = sum(a for d, a in paid if d > s.dates[i])
        values.append(float((s.closes[-1] + income) / s.closes[i]))
        labels.append(str(n))
    if not values:
        return None
    best, worst = int(np.argmax(values)), int(np.argmin(values))
    n = min(12, len(values))
    if kind == "rate":
        title, note = f"現在是 {n} 個月前的 {values[n - 1]:.0%}", "殖利率水準與 N 個月前相比，100% 代表沒有變化。"
    else:
        title = f"抱了 {n} 個月，現在值 {values[n - 1]:.0%}"
        note = ("N 個月前買進抱到現在的價值，100% 是打平" + ("，已加計配息" if paid else "")
                + f"。{best + 1} 個月前買的最好（{values[best]:.0%}），{worst + 1} 個月前買的最差（{values[worst]:.0%}）。")
    return dict(id="holding", title=title, note=note, luck=None,
                chart=dict(type="bars", labels=labels, values=[v - 1 for v in values], texts=[f"{v:.0%}" for v in values],
                           axis="持有月數", sparse=True, mark=sorted({best, worst, n - 1})))


def overnight(s, kind):
    if kind not in ("stock", "etf"):        # 指數與全天交易商品的開盤價沒有可比性
        return None
    i = s.since(365)
    night = s.opens[1 + i:] / s.closes[i:-1] - 1
    day = s.closes[1 + i:] / s.opens[1 + i:] - 1
    a, b = compound(night), compound(day)
    diff = np.log1p(night) - np.log1p(day)
    flips = np.random.default_rng(7).choice([-1, 1], (SHUFFLES, len(diff)))
    p = float((1 + (abs((flips * diff).sum(1)) >= abs(diff.sum())).sum()) / (SHUFFLES + 1))
    title = "收盤後抱著睡覺比較賺" if a > b else "白天盤中比較賺"
    return dict(id="overnight", title=title, luck=luck(p),
                note="近一年的漲跌拆成兩段：隔夜是昨天收盤到今天開盤，盤中是開盤到收盤。未計手續費與配息。",
                chart=dict(type="rows", labels=["只抱隔夜", "只做盤中", "一直抱著"], values=[a, b, compound(s.returns[i:])],
                           texts=[pct(a), pct(b), pct(compound(s.returns[i:]))]))


def streak(s):
    sign = np.sign(s.returns)
    runs = np.zeros(len(sign), int)
    for i, v in enumerate(sign):
        runs[i] = 0 if v == 0 else int(v) if i == 0 or sign[i - 1] != v else runs[i - 1] + int(v)
    runs = np.clip(runs, -4, 4)
    up = sign[1:] > 0
    usual = float(up.mean())
    keys = [k for k in (-4, -3, -2, -1, 1, 2, 3, 4) if (runs[:-1] == k).sum() >= 5]
    if not keys:
        return None
    rate = {k: float(up[runs[:-1] == k].mean()) for k in keys}
    name = lambda k: f"連{'漲' if k > 0 else '跌'}{abs(k)}天" + ("以上" if abs(k) == 4 else "") if abs(k) > 1 else ("漲" if k > 0 else "跌") + "1天"
    now = int(runs[-1])
    focus = now if now in rate else max(keys, key=lambda k: abs(rate[k] - usual))
    count = int((runs[:-1] == focus).sum())
    z = abs(rate[focus] - usual) / math.sqrt(usual * (1 - usual) / count) if 0 < usual < 1 else 0
    title = (f"現在{name(focus)}，" if focus == now else f"{name(focus)}後，") + f"隔天有 {rate[focus]:.0%} 的時候上漲"
    p = math.erfc(z / math.sqrt(2))
    if focus != now:
        p = min(1.0, p * len(keys))      # 從多組中挑出最極端的，門檻要跟著提高
    short = lambda k: ("漲" if k > 0 else "跌") + str(abs(k)) + ("+" if abs(k) == 4 else "")
    return dict(id="streak", title=title, luck=luck(p),
                note=f"近五年連續漲跌之後，隔天上漲的機率，柱子是與平常（{usual:.0%}）的差距。這種情況出現過 {count} 次。",
                chart=dict(type="bars", labels=[short(k) for k in keys], values=[rate[k] - usual for k in keys],
                           texts=[f"{rate[k]:.0%}" for k in keys], mark=[keys.index(focus)], axis="連續漲跌天數"))


def moon_age(day):
    """距上次新月的天數，以 2000-01-06 18:14 UTC 的新月推算，誤差在一天內。"""
    return ((day - date(2000, 1, 6)).days - .26) % 29.530588


def moon(s):
    ages = np.array([moon_age(d) for d in s.dates[1:]])
    full, new = abs(ages - 14.765) <= 3, np.minimum(ages, 29.531 - ages) <= 3
    if min(full.sum(), new.sum()) < 20:
        return None
    rest = ~(full | new)
    means = [float(s.returns[m].mean()) for m in (full, new, rest)]
    pick = full | new
    return dict(id="moon", title="滿月前後比新月前後好" if means[0] > means[1] else "新月前後比滿月前後好",
                note="近五年滿月、新月前後三天內的平均每日漲跌。月亮大概不看盤。",
                luck=luck(spread_p(s.returns[pick], full[pick].astype(int))),
                chart=dict(type="rows", labels=["滿月前後", "新月前後", "其他日子"], values=means, texts=[pct(v, 2) for v in means]))


def month(s):
    ends = {}
    for d, c in zip(s.dates, s.closes):
        ends[(d.year, d.month)] = c
    keys = sorted(ends)
    # 第一個月與還沒結束的這個月都不完整，不列入
    pairs = [(b[1], ends[b] / ends[a] - 1) for a, b in zip(keys, keys[1:]) if b != keys[-1]]
    if len(pairs) < 36:
        return None
    r, m = np.array([p[1] for p in pairs]), np.array([p[0] for p in pairs])
    means = [float(r[m == k].mean()) for k in range(1, 13)]
    best, worst = int(np.argmax(means)), int(np.argmin(means))
    coming = s.dates[-1].month % 12
    return dict(id="month", title=f"{best + 1} 月通常最好，{worst + 1} 月通常最差", luck=luck(spread_p(r, m)),
                note=f"近五年每個月份的平均漲跌，每月只有 {len(pairs) // 12} 到 {-(-len(pairs) // 12)} 個樣本。接下來的 {coming + 1} 月平均 {pct(means[coming])}。",
                chart=dict(type="bars", labels=[str(k) for k in range(1, 13)], values=means, texts=[pct(v, 0) for v in means],
                           mark=sorted({best, worst}), axis="月份"))


def analog(s, span=20, count=5):
    """找過去形狀最像最近 20 天的時段，看之後 20 天。"""
    logs = np.log(s.closes)
    now = logs[-span - 1:] - logs[-span - 1]
    found = []
    for end in range(span, len(logs) - span - 1 - span):
        shape = logs[end - span:end + 1] - logs[end - span]
        found.append((float(np.sqrt(((shape - now) ** 2).mean())), end))
    picks = []
    for gap, end in sorted(found):
        if all(abs(end - p) > span for p in picks):
            picks.append(end)
        if len(picks) == count:
            break
    if len(picks) < count:
        return None
    after = [np.exp(logs[e:e + span + 1] - logs[e]) - 1 for e in picks]
    ups = sum(a[-1] > 0 for a in after)
    base = float((logs[span:] > logs[:-span]).mean())
    before = np.exp(logs[-span - 1:] - logs[-1]) - 1
    first = s.dates[picks[0]]
    return dict(id="analog", title=f"最像 {first.year} 年 {first.month} 月，相似走勢後 {ups}/{count} 次上漲", luck=None,
                note=f"灰線是近五年最像現在的 {count} 段走勢，在之後 20 個交易日的發展。平常任選 20 天，上漲的比例是 {base:.0%}。",
                chart=dict(type="lines", past=before.tolist(), futures=[a.tolist() for a in after],
                           middle=np.median(after, axis=0).tolist()))


def missed(s, count=10):
    if len(s.returns) < 500:
        return None
    r = np.sort(s.returns)
    values = [compound(r), compound(r[:-count]), compound(r[count:])]
    years = round((s.dates[-1] - s.dates[0]).days / 365)
    return dict(id="missed", title=f"錯過最好的 {count} 天，報酬從 {values[0]:+.0%} 變成 {values[1]:+.0%}", luck=None,
                note=f"近 {years} 年有 {len(r)} 個交易日，結果常由其中幾天決定。最好與最差的日子往往靠得很近，很難只避開一邊。",
                chart=dict(type="rows", labels=["一直抱著", f"錯過最好 {count} 天", f"躲過最差 {count} 天"], values=values,
                           texts=[f"{v:+.0%}" for v in values]))


def analyse(entry, series, others, dividends) -> list[dict]:
    kind = entry["kind"]
    cards = [weekday(series, kind), lead(series, others), holding(series, dividends, kind), analog(series), streak(series),
             overnight(series, kind), month(series), moon(series), missed(series) if kind != "rate" else None]
    return [c for c in cards if c]
