"""封裝成 Windows 程式：在乾淨環境執行 python packaging/build.py，產物是 dist/FinBaro-win64.exe。需要 7-Zip。

不含任何模型權重。TimesFM 的授權禁止轉散布，Chronos-2 由程式第一次啟動時下載。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "build"
os.environ["FINBARO_HOME"] = tempfile.mkdtemp(prefix="finbaro-build-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(ROOT))


def icon(path):
    from PySide6.QtGui import QPainter, QPixmap
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtWidgets import QApplication
    from finbaro.ui import theme
    app = QApplication([])
    pix = QPixmap(256, 256)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.sky(QRectF(8, 8, 240, 240), "partly"))
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 56, 56)
    theme.draw_weather(p, QRectF(38, 38, 180, 180), "partly", on_sky=True)
    p.end()
    assert pix.save(str(path), "ICO")
    app.quit()


def notices(path):
    """第三方套件的授權全文。"""
    parts = []
    for d in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
        files = [f for f in d.files or [] if any(k in f.name.upper() for k in ("LICENSE", "LICENCE", "COPYING", "NOTICE")) and f.suffix not in (".py", ".pyc")]
        text = "\n\n".join(Path(d.locate_file(f)).read_text("utf8", "replace") for f in files if Path(d.locate_file(f)).is_file())
        name = d.metadata.get("License-Expression") or (d.metadata.get("License") or "").splitlines()[:1]
        parts.append(f"{'=' * 78}\n{d.metadata['Name']} {d.version}  {name if isinstance(name, str) else ''.join(name)}\n{'=' * 78}\n{text}")
    parts.append("自解壓縮程式使用 7-Zip 的 7z.sfx（GNU LGPL 2.1 以上），原始碼見 https://www.7-zip.org/ 。\nPySide6 與 Qt 採 LGPLv3（全文在 licenses 資料夾），以可替換的 DLL 形式附在 _internal/PySide6，原始碼見 https://code.qt.io/ 。\n"
                 "tokenizers 採 Apache 2.0，全文與 transformers 所附相同。\n"
                 "Python 採 PSF License，見 https://docs.python.org/3/license.html 。")
    path.write_text("\n\n".join(parts), encoding="utf8")


def check(exe):
    """用封裝好的程式把每種策略各跑一次。少任何一種就中止，不產生安裝檔。"""
    from finbaro import weights
    from finbaro.forecast import MODELS
    here = Path(os.environ["FINBARO_HOME"])
    names = [m for m in MODELS if m.rstrip("+") not in weights.SPECS or weights.installed(m.rstrip("+"))]
    waves = [[100 + i * .1 + 5 * math.sin(i / (7 + k)) for i in range(512)] for k in range(5)]
    (here / "in.json").write_text(json.dumps([dict(id="x", values=waves[0], horizon=21, models=names, partners=waves[1:])]))
    done = subprocess.run([str(exe), "--worker", str(here / "in.json"), str(here / "out.json")], capture_output=True, timeout=300,
                          env=os.environ | dict(FINBARO_MODELS=str(weights.MODELS)))
    made = json.loads((here / "out.json").read_text()) if (here / "out.json").exists() else {}
    if missing := set(names) - set(made):
        raise SystemExit(f"{missing} 在 exe 中無法執行\n" + done.stderr.decode("utf8", "replace")[-3000:])
    print("OK", len(names), "種策略", "" if len(names) == len(MODELS) else "（未測沒有下載的模型）")


def pack(folder, target):
    """壓成一個自解壓縮的 exe。執行後選資料夾即可解開。"""
    tool = Path(os.environ["ProgramFiles"]) / "7-Zip"
    archive = WORK / "FinBaro.7z"
    archive.unlink(missing_ok=True)
    subprocess.run([str(tool / "7z.exe"), "a", "-mx=5", "-mmt=6", "-bso0", "-bsp0", str(archive), str(folder)], check=True)
    with target.open("wb") as out:
        for part in (tool / "7z.sfx", archive):
            with part.open("rb") as f:
                shutil.copyfileobj(f, out, 1 << 24)
    print("OK", target, f"{target.stat().st_size / 2 ** 20:,.0f} MB")


def main():
    WORK.mkdir(exist_ok=True)
    icon(WORK / "finbaro.ico")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "FinBaro",
                    "--icon", str(WORK / "finbaro.ico"), "--distpath", str(WORK / "app"), "--workpath", str(WORK), "--specpath", str(WORK),
                    "--paths", str(ROOT), "--hidden-import", "finbaro.worker", "--hidden-import", "finbaro.classic",
                    "--hidden-import", "vnpy_sqlite", "--collect-data", "vnpy",
                    "--collect-submodules", "timesfm3.torch", "--collect-submodules", "chronos",
                    "--copy-metadata", "chronos-forecasting", "--copy-metadata", "timesfm",
                    "--exclude-module", "tkinter", "--exclude-module", "matplotlib", "--exclude-module", "IPython",
                    "--exclude-module", "timesfm3.mlx", "--exclude-module", "kernels", "--exclude-module", "torch.utils.tensorboard",
                    str(ROOT / "FinBaro.pyw")], check=True)
    out = WORK / "app" / "FinBaro"          # 不放在 dist/，免得刪到正在執行的程式
    (out / "LICENSE.txt").write_text((ROOT / "LICENSE").read_text("utf8"), encoding="utf8")
    notices(out / "THIRD-PARTY-LICENSES.txt")
    shutil.copytree(ROOT / "packaging" / "licenses", out / "licenses", dirs_exist_ok=True)
    print("OK", out, f"{sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) / 2 ** 20:,.0f} MB")
    check(out / "FinBaro.exe")
    (ROOT / "dist").mkdir(exist_ok=True)
    pack(out, ROOT / "dist" / "FinBaro-win64.exe")


if __name__ == "__main__":
    main()
