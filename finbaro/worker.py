"""模型推論子行程：讀入 JSON、寫出 JSON、結束。常駐的桌面程式因此不必載入 PyTorch。

用法：python -m finbaro.worker 輸入.json 輸出.json
輸入 [{"id", "values", "horizon", "models": [...], "partners": [[...], ...]}, ...]
輸出 {model: {id: [[p10, p50, p90], ...]}}，以最後收盤為 1。
"""
import contextlib
import json
import os
import sys
import traceback
from collections import defaultdict

from . import HOME, weights
from .forecast import MODELS

os.environ.update(HF_HUB_OFFLINE="1", HF_HOME=str(HOME / ".hf"), HF_HUB_DISABLE_PROGRESS_BARS="1",
                  HF_HUB_DISABLE_TELEMETRY="1")
BATCH = 16


def load_timesfm():
    import numpy as np
    from timesfm3 import ModelConfig, TimesFM3Evaluator
    model = TimesFM3Evaluator(ModelConfig(checkpoint_path=str(weights.folder("timesfm")), device="cpu",
                                          per_core_batch_size=BATCH, local_files_only=True))

    def run(xs, partners, horizon):
        extra = dict(past_only_covariates=[p.copy() for p in partners]) if partners else dict(univariate=True)
        for r in model.predict_batch([x.copy() for x in xs], horizon=horizon, return_quantiles=True,
                                     use_symmetric_averaging=True, **extra):
            yield np.asarray(r.quantiles).reshape(horizon, 9)[:, [0, 4, 8]]
    return run


def load_chronos():
    os.environ["USE_HUB_KERNELS"] = "0"        # transformers 預設會從網路載入加速程式，這裡不需要
    import torch
    from chronos import Chronos2Pipeline
    model = Chronos2Pipeline.from_pretrained(str(weights.folder("chronos")), device_map="cpu", local_files_only=True,
                                             dtype=torch.float32)

    def run(xs, partners, horizon):
        inputs = [x.copy() for x in xs]
        if partners:
            inputs = [dict(target=x, past_covariates={str(k): row.copy() for k, row in enumerate(p)})
                      for x, p in zip(inputs, partners)]
        q, _ = model.predict_quantiles(inputs=inputs, prediction_length=horizon, quantile_levels=[.1, .5, .9],
                                       batch_size=BATCH * (1 + (len(partners[0]) if partners else 0)), cross_learning=False)
        for r in q:
            yield r[0].float().numpy()
    return run


def load_classic(name):
    import numpy as np
    from . import classic

    def run(xs, partners, horizon):
        y = np.log(np.stack(xs).astype(float))
        if name in ("rnn", "lstm"):
            center = classic.recurrent(y, horizon, name, np.log(np.stack(partners).astype(float)) if partners else None)
        else:
            center = getattr(classic, name)(y, horizon)
        return classic.band(y, center) * np.exp(y[:, -1])[:, None, None]
    return run


LOADERS = dict(timesfm=load_timesfm, chronos=load_chronos)


def available() -> list[str]:
    """大型模型要下載權重才有，其他演算法隨時可用。"""
    return [m for m in MODELS if m.rstrip("+") not in weights.SPECS or weights.installed(m.rstrip("+"))]


def clean(path, last, horizon):
    """換成相對最後收盤的倍率。波動大時 80% 區間下緣可能算到零以下，拉回正值；中間值不合理才整筆不用。"""
    import numpy as np
    path = np.sort(np.asarray(path, dtype=float), axis=1) / last
    if path.shape != (horizon, 3) or not np.isfinite(path).all() or (path[:, 1] <= 0).any():
        return None
    return np.maximum(path, .01).tolist()


def main(source, target):
    import numpy as np
    import torch
    torch.set_num_threads(max(1, min(8, (os.cpu_count() or 2) // 2)))
    with open(source, encoding="utf8") as f:
        jobs = json.load(f)
    out, failed = {}, False
    for base in dict.fromkeys(m.rstrip("+") for m in MODELS):
        run = None
        for name in (base, base + "+"):
            groups = defaultdict(list)
            for j in jobs:
                if name in j["models"]:
                    groups[(j["horizon"], len(j["values"]), len(j["partners"]) if name.endswith("+") else 0)].append(j)
            for (horizon, _, k), members in groups.items():
                try:
                    run = run or (LOADERS[base]() if base in LOADERS else load_classic(base))
                    for start in range(0, len(members), 128):
                        part = members[start:start + 128]
                        xs = [np.asarray(j["values"], dtype=np.float32 if base in LOADERS else float) for j in part]
                        partners = [np.asarray(j["partners"], dtype=np.float32) for j in part] if k else None
                        with torch.inference_mode():
                            paths = list(run(xs, partners, horizon))
                        for job, path in zip(part, paths, strict=True):
                            path = clean(path, job["values"][-1], horizon)
                            if path is not None:
                                out.setdefault(name, {})[job["id"]] = path
                except Exception:           # 一種演算法失敗，其他照常
                    traceback.print_exc()
                    failed = True
    if failed and not out:
        raise SystemExit("沒有任何演算法完成")
    with open(target, "w", encoding="utf8") as f:
        json.dump(out, f)


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        main(*sys.argv[1:3])
