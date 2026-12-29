"""下載官方模型權重：固定版本、核對 SHA-256、可續傳。不需要帳號，也不執行遠端程式碼。"""
import hashlib
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import MODELS

SPECS = {
    "timesfm": ("google/timesfm-3.0-pytorch", "297aa8f81ab7e152fa70c00de64e2da596d50572",
                "a7592b0a8432baee54483254e5647856911ce69e09d09a9bb65904b2d98f17da"),
    "chronos": ("amazon/chronos-2", "29ec3766d36d6f73f0696f85560a422f50e8498c",
                "ddcda3c7508bf2528087723e98a20707cc04b7f370ae275a9fd88078ddba4f42"),
}
TIMESFM_LICENSE = "https://huggingface.co/google/timesfm-3.0-pytorch/blob/main/LICENSE"


def folder(name):
    return MODELS / SPECS[name][0].split("/")[1]


def installed(name) -> bool:
    return (folder(name) / "model.safetensors").exists()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _get(url, target, progress, stopped):
    have = target.stat().st_size if target.exists() else 0
    try:
        reply = urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0", **({"Range": f"bytes={have}-"} if have else {})}), timeout=60)
    except HTTPError as e:
        if e.code == 416:           # 上次其實已經下載完
            return
        raise
    with reply, target.open("ab" if reply.status == 206 else "wb") as f:
        have = have if reply.status == 206 else 0
        total = have + int(reply.headers.get("Content-Length") or 0)
        while chunk := reply.read(1 << 20):
            if stopped():
                raise InterruptedError("已停止下載")
            f.write(chunk)
            have += len(chunk)
            progress(have / total if total else 0)


def fetch(name, progress=lambda p: None, stopped=lambda: False):
    repo, revision, sha = SPECS[name]
    where = folder(name)
    where.mkdir(parents=True, exist_ok=True)
    # 權重放最後：installed() 只看它在不在
    for file in (["LICENSE"] if name == "timesfm" else []) + ["config.json", "README.md", "model.safetensors"]:
        target, weights = where / file, file.endswith(".safetensors")
        if target.exists() and (not weights or digest(target) == sha):
            continue
        part = target.with_name(file + ".part")
        _get(f"https://huggingface.co/{repo}/resolve/{revision}/{file}", part, progress if weights else lambda p: None, stopped)
        if weights and digest(part) != sha:
            part.unlink()
            raise ValueError("模型檔案核對失敗，請重新下載")
        part.replace(target)
