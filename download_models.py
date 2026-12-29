"""下載官方模型權重到 models/。在介面的「設定 → 預測模型」也能下載。"""
import sys

from finbaro import weights

if __name__ == "__main__":
    for name in sys.argv[1:] or weights.SPECS:
        print(weights.SPECS[name][0], flush=True)
        weights.fetch(name, lambda p: print(f"\r{p:6.1%}", end="", flush=True))
        print(" OK")
