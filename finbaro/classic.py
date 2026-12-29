"""輕量演算法：Kalman、Holt、ESN 移植自 water-lab（LBK888.github.io/teaching/water-lab/forecast.js），另有小型 RNN、LSTM。

輸入都是對數價格。同長度的序列一起算，回傳「累積對數漲跌」，形狀 (序列數, 期間)。
"""
import math

import numpy as np

FIT_WINDOW, FIT_HORIZON = 300, 10       # 與 water-lab 相同：用最近 300 筆、1–10 步的誤差挑參數
FLOOR = 1e-12


# Kalman：局部線性趨勢（水準、斜率） ------------------------------------------
KALMAN_Q = (.003, .01, .03, .1, .3, 1, 3)


def _kalman(y, q):
    """y (..., T)，q 可廣播。逐步產生 (水準, 斜率)。"""
    shape = np.broadcast_shapes(y.shape[:-1], np.shape(q))
    v = np.full(shape, FLOOR * 100)
    level, slope = np.broadcast_to(y[..., 0], shape).copy(), np.zeros(shape)
    a, c, d, e = v * 10, np.zeros(shape), np.zeros(shape), v * 10
    yield level, slope
    for t in range(1, y.shape[-1]):
        d2 = (y[..., t] - y[..., t - 1]) ** 2
        v = np.broadcast_to(d2, shape) if t == 1 else v + .05 * (d2 - v)
        s = np.maximum(v, FLOOR)
        level = level + slope
        a, c, d, e = a + c + d + e + q * .1 * s, c + e, d + e, e + q * .01 * s
        total = a + s
        k0, k1, gap = a / total, d / total, y[..., t] - level
        level, slope = level + k0 * gap, slope + k1 * gap
        a, c, d, e = a - k0 * a, c - k0 * c, d - k1 * a, e - k1 * c
        yield level, slope


# Holt：阻尼趨勢 ----------------------------------------------------------------
HOLT = np.array([(a, b, f) for a in (.1, .2, .3, .5, .7, .9) for b in (.02, .05, .1, .2, .4) for f in (.8, .9, .95, 1)])


def _holt(y, params):
    alpha, beta, phi = np.moveaxis(np.asarray(params), -1, 0)
    shape = np.broadcast_shapes(y.shape[:-1], alpha.shape)
    level, slope = np.broadcast_to(y[..., 0], shape).copy(), np.zeros(shape)
    yield level, slope
    for t in range(1, y.shape[-1]):
        before = level
        level = alpha * y[..., t] + (1 - alpha) * (level + phi * slope)
        slope = beta * (level - before) + (1 - beta) * phi * slope
        yield level, slope


def _grid(steps, y, damp, warm):
    """每組參數從頭跑一次，取 1–10 步平均誤差最小者。回傳每條序列選中的組別。"""
    n = y.shape[-1]
    error, count = 0, 0
    for i, (level, slope) in enumerate(steps):
        if i + 1 < warm or i + 1 >= n:
            continue
        ahead = y[..., i + 1:i + 1 + FIT_HORIZON]
        guess = level[..., None] + slope[..., None] * damp[..., :ahead.shape[-1]]
        error = error + abs(ahead - guess).sum(-1)
        count += ahead.shape[-1]
    return np.argmin(error / count, axis=-1)


def kalman(y, horizon):
    recent = y[:, None, -FIT_WINDOW:]
    best = np.array(KALMAN_Q)[_grid(_kalman(recent, np.array(KALMAN_Q)), recent, np.arange(1, FIT_HORIZON + 1), 10)]
    for level, slope in _kalman(y, best):
        pass
    return level[:, None] + slope[:, None] * np.arange(1, horizon + 1) - y[:, -1:]


def holt(y, horizon):
    recent = y[:, None, -FIT_WINDOW:]
    damp = np.cumsum(HOLT[:, 2:] ** np.arange(1, FIT_HORIZON + 1), axis=1)
    best = HOLT[_grid(_holt(recent, HOLT), recent, damp, 10)]
    for level, slope in _holt(y, best):
        pass
    return level[:, None] + slope[:, None] * np.cumsum(best[:, 2:] ** np.arange(1, horizon + 1), axis=1) - y[:, -1:]


# ESN：儲備池計算，讀出層以 RLS 線上學習 ----------------------------------------
def _rng(seed):
    """mulberry32，與 JS 版產生相同的儲備池。"""
    a, m = seed & 0xFFFFFFFF, 0xFFFFFFFF

    def draw():
        nonlocal a
        a = (a + 0x6D2B79F5) & m
        t = ((a ^ a >> 15) * (a | 1)) & m
        t ^= (t + (((t ^ t >> 7) * (t | 61)) & m)) & m
        return ((t ^ t >> 14) & m) / 4294967296
    return draw


def _reservoir(size=40, rho=.9, scale=.5, seed=7):
    draw = _rng(seed)
    links = [[(math.floor(draw() * size), draw() * 2 - 1) for _ in range(min(8, size))] for _ in range(size)]
    w = np.zeros((size, size))
    for i, row in enumerate(links):
        for j, value in row:
            w[i, j] += value
    v = np.array([draw() - .5 for _ in range(size)])
    logs = []
    for it in range(60):        # 冪次迭代估譜半徑
        v = w @ v
        norm = np.linalg.norm(v) or 1e-12
        if it >= 20:
            logs.append(math.log(norm))
        v = v / norm
    w *= rho / (math.exp(np.mean(logs)) or 1)
    into = np.array([[(draw() * 2 - 1) * .2, (draw() * 2 - 1) * scale] for _ in range(size)])
    return w, into


def esn(y, horizon, leak=.3, forget=.998):
    w, into = _reservoir()
    jobs, n, size = len(y), y.shape[1], len(w)
    d = size + 2
    state, readout = np.zeros((jobs, size)), np.zeros((jobs, horizon, d))
    p = np.broadcast_to(np.eye(d), (jobs, d, d)).copy()
    mu, var, spread, updates = y[:, 0].copy(), np.zeros(jobs), np.zeros((jobs, horizon)), 0
    xs, sds = [], []
    for t in range(n):
        if t:
            gap = y[:, t] - mu
            if t < 30:
                mu = mu + gap / (t + 1)
                var = var + (gap * (y[:, t] - mu) - var) / (t + 1)
            else:
                mu = mu + .01 * gap
                var = var + .01 * (gap * gap - var)
        sd = np.sqrt(np.maximum(var, 1e-10))
        u = np.clip((y[:, t] - mu) / sd, -5, 5)
        state = (1 - leak) * state + leak * np.tanh(into[:, 0] + into[:, 1] * u[:, None] + state @ w.T)
        xs.append(np.column_stack([np.ones(jobs), u, state]))
        sds.append(sd)
        i = t - horizon
        if i < 30:
            continue
        x = xs[i]
        target = np.clip((y[:, i + 1:t + 1] - y[:, i:i + 1]) / sds[i][:, None], -6, 6)
        spread = spread + .02 * (target ** 2 - spread) if updates else target ** 2
        px = np.einsum("jab,jb->ja", p, x)
        gain = px / (forget + (x * px).sum(1))[:, None]
        miss = target - np.clip(np.einsum("jhd,jd->jh", readout, x), -6, 6)
        readout += miss[:, :, None] * gain[:, None, :]
        p = (p - gain[:, :, None] * px[:, None, :]) / forget
        trace = np.trace(p, axis1=1, axis2=2)
        p *= np.where(trace > 1e4 * d, 1e4 * d / trace, 1)[:, None, None]
        updates += 1
    if updates < 20:
        return np.full((jobs, horizon), np.nan)
    out = np.clip(np.einsum("jhd,jd->jh", readout, xs[-1]), -6, 6)
    cap = 3 * np.sqrt(spread)       # 沒見過的極端值會讓線性讀出層外插過頭
    return np.clip(out, -cap, cap) * sds[-1][:, None]


# RNN、LSTM：每條序列各訓練一個小網路，只看得到起算日以前的資料 ----------------------
def marks_for(horizon) -> list[int]:
    """網路直接預測的天數。其餘日子由相鄰兩點內插，不是獨立的預報。"""
    return [h for h in (1, 2, 3, 5, 10, 21, 42, 63, 90) if h < horizon] + [horizon]


def recurrent(y, horizon, cell, related=None, hidden=12, span=20, epochs=40):
    """y (J, T)；related (J, K, T) 是相關市場的對數價格。直接預測數個期間，中間以線性內插。"""
    import torch
    marks = marks_for(horizon)
    r = np.diff(y, axis=1)
    sigma = r.std(1, keepdims=True) + 1e-9
    feats = [r / sigma]
    if related is not None:
        for k in range(related.shape[1]):
            q = np.diff(related[:, k], axis=1)
            feats.append(q / (q.std(1, keepdims=True) + 1e-9))
    x = np.clip(np.stack(feats, -1), -5, 5)
    jobs, n = r.shape
    ends = np.arange(span - 1, n)[::-1][::2][::-1]          # 隔天取樣，一定包含最後一天
    windows = np.stack([x[:, e - span + 1:e + 1] for e in ends], 1)
    root = np.sqrt(marks)
    target, known = np.zeros((jobs, len(ends), len(marks))), np.zeros((len(ends), len(marks)))
    for m, h in enumerate(marks):
        ok = ends + 1 + h <= n
        known[ok, m] = 1
        target[:, ok, m] = (y[:, ends[ok] + 1 + h] - y[:, ends[ok] + 1]) / sigma / root[m]
    target = np.clip(target, -4, 4)
    with torch.inference_mode(False), torch.enable_grad():
        make = torch.Generator().manual_seed(7)
        tensor = lambda v: torch.tensor(v, dtype=torch.float32)
        inputs, goal, mask = tensor(windows), tensor(target), tensor(known)
        gates, width = (4 if cell == "lstm" else 1), inputs.shape[-1] + hidden
        weight = lambda *s: (torch.randn(s, generator=make) / math.sqrt(s[0])).expand(jobs, *s).clone().requires_grad_()
        core, bias, head = weight(width, hidden * gates), weight(1, hidden * gates), weight(hidden, len(marks))
        with torch.no_grad():
            head *= .1
        params = [core, bias, head]
        optimiser = torch.optim.AdamW(params, lr=.01, weight_decay=.05)

        def run(batch):
            h = c = batch.new_zeros(jobs, batch.shape[1], hidden)
            for t in range(span):
                z = torch.baddbmm(bias, torch.cat([batch[:, :, t], h], -1), core)
                if cell == "lstm":
                    i, f, o, g = z.chunk(4, -1)
                    c = torch.sigmoid(f + 1) * c + torch.sigmoid(i) * torch.tanh(g)
                    h = torch.sigmoid(o) * torch.tanh(c)
                else:
                    h = torch.tanh(z)
            return torch.bmm(h, head)
        for _ in range(epochs):
            optimiser.zero_grad()
            # 各序列互不影響，所以加總而不是平均
            loss = ((run(inputs) - goal) ** 2 * mask).sum((1, 2)) / mask.sum()
            loss.sum().backward()
            optimiser.step()
        with torch.no_grad():
            out = run(inputs[:, -1:])[:, 0].double().numpy() * root * sigma
    grid = np.arange(1, horizon + 1)
    return np.stack([np.interp(grid, [0] + marks, [0, *row]) for row in out])


def band(y, center):
    """以近 60 日波動隨時間開根號放大，取 80% 區間。"""
    sigma = np.diff(y[:, -61:], axis=1).std(1, keepdims=True)
    limit = sigma * np.sqrt(np.arange(1, center.shape[1] + 1))
    center = np.clip(center, -limit, limit)         # 線性外插偶爾會離譜，最多一個標準差
    half = 1.2816 * sigma * np.sqrt(np.arange(1, center.shape[1] + 1))
    return np.exp(np.stack([center - half, center, center + half], -1))
