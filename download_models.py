"""Pin the official weights locally. No authentication or remote model code."""
import hashlib
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
MODELS = {
    "google/timesfm-3.0-pytorch": (
        "297aa8f81ab7e152fa70c00de64e2da596d50572",
        "a7592b0a8432baee54483254e5647856911ce69e09d09a9bb65904b2d98f17da",
    ),
    "amazon/chronos-2": (
        "29ec3766d36d6f73f0696f85560a422f50e8498c",
        "ddcda3c7508bf2528087723e98a20707cc04b7f370ae275a9fd88078ddba4f42",
    ),
}


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fetch(repo, rev, sha):
    folder = ROOT / "models" / repo.split("/")[1]
    folder.mkdir(exist_ok=True, parents=True)
    files = ["config.json", "README.md", "model.safetensors"]
    if repo.startswith("google/"):
        files.insert(0, "LICENSE")
    for name in files:
        path = folder / name
        weights = name.endswith(".safetensors")
        if weights and path.exists() and digest(path) == sha:
            print(repo, "SHA256 OK", flush=True)
            continue
        url = f"https://huggingface.co/{repo}/resolve/{rev}/{name}"
        tmp = path.with_suffix(path.suffix + ".part")
        print(repo, name, flush=True)
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--retry", "4", "--connect-timeout", "25",
                        "--speed-time", "90", "--speed-limit", "1024", "--output", str(tmp),
                        url], check=True)
        if weights:
            if digest(tmp) != sha:
                raise ValueError(f"Unverified weights for {repo}")
            print(repo, "SHA256 OK", flush=True)
        tmp.replace(path)


if __name__ == "__main__":
    for name, spec in MODELS.items():
        fetch(name, *spec)
