"""模型推論子行程：讀入 JSON、寫出 JSON、結束。常駐的桌面程式因此不必載入 PyTorch。

用法：python -m finbaro.worker 輸入.json 輸出.json
輸入 [{"id": .., "values": [...], "horizon": 63}, ...]，輸出 {model: {id: [[p10, p50, p90], ...]}}，以最後收盤為 1。
"""
import contextlib
import json
import os
import sys
from itertools import groupby

from . import MODELS, ROOT

os.environ.update(HF_HUB_OFFLINE="1", HF_HOME=str(ROOT / ".hf"), HF_HUB_DISABLE_PROGRESS_BARS="1",
                  HF_HUB_DISABLE_TELEMETRY="1")
BATCH = 16


def run_timesfm(groups):
    import numpy as np
    from timesfm3 import ModelConfig, TimesFM3Evaluator
    model = TimesFM3Evaluator(ModelConfig(checkpoint_path=str(MODELS / "timesfm-3.0-pytorch"), device="cpu",
                                          per_core_batch_size=BATCH, local_files_only=True))
    for horizon, xs in groups:
        for r in model.predict_batch([x.copy() for x in xs], horizon=horizon, return_quantiles=True,
                                     use_symmetric_averaging=True, univariate=True):
            yield np.asarray(r.quantiles).reshape(horizon, 9)[:, [0, 4, 8]]


def run_chronos(groups):
    import torch
    from chronos import Chronos2Pipeline
    model = Chronos2Pipeline.from_pretrained(str(MODELS / "chronos-2"), device_map="cpu", local_files_only=True,
                                             dtype=torch.float32)
    for horizon, xs in groups:
        q, _ = model.predict_quantiles(inputs=[x.copy() for x in xs], prediction_length=horizon,
                                       quantile_levels=[.1, .5, .9], batch_size=BATCH, cross_learning=False)
        for r in q:
            yield r[0].float().numpy()


RUNNERS = {"timesfm": ("timesfm-3.0-pytorch", run_timesfm), "chronos": ("chronos-2", run_chronos)}


def installed() -> list[str]:
    """只有一個模型時仍可運作。"""
    return [name for name, (folder, _) in RUNNERS.items() if (MODELS / folder / "model.safetensors").exists()]


def main(source, target):
    import numpy as np
    import torch
    torch.set_num_threads(max(1, min(8, (os.cpu_count() or 2) // 2)))
    with open(source, encoding="utf8") as f:
        jobs = sorted(json.load(f), key=lambda j: j["horizon"])
    groups = [(h, [np.asarray(j["values"], dtype=np.float32) for j in g])
              for h, g in groupby(jobs, key=lambda j: j["horizon"])]
    out = {}
    with torch.inference_mode():
        for name in installed():
            out[name] = {}
            for job, path in zip(jobs, RUNNERS[name][1](groups), strict=True):
                path = np.sort(np.asarray(path, dtype=float), axis=1) / job["values"][-1]
                if path.shape != (job["horizon"], 3) or not np.isfinite(path).all() or (path <= 0).any():
                    continue    # 異常輸出不採用
                out[name][job["id"]] = path.tolist()
    with open(target, "w", encoding="utf8") as f:
        json.dump(out, f)


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        main(*sys.argv[1:3])
