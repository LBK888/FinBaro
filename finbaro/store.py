"""預報紀錄、快取與使用者設定。K 線本身存在 vnpy 的資料庫。"""
import json
import sqlite3
import threading
import time

from . import HOME

DEFAULT_WATCH = ["^TWII", "2330.TW", "0050.TW", "^GSPC", "NVDA", "GC=F", "CL=F", "^TNX"]


class Store:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path or HOME / ".vntrader" / "finbaro.db", check_same_thread=False)
        with self.lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS forecast(
                symbol TEXT, model TEXT, origin TEXT, path TEXT, made REAL,
                PRIMARY KEY(symbol, model, origin))""")
            self.db.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT, t REAL)")

    # 快取與設定 -------------------------------------------------------------
    def get(self, key, default=None, max_age=None):
        with self.lock:
            row = self.db.execute("SELECT v, t FROM kv WHERE k=?", (key,)).fetchone()
        if not row or (max_age is not None and time.time() - row[1] > max_age):
            return default
        return json.loads(row[0])

    def set(self, key, value):
        with self.lock, self.db:
            self.db.execute("REPLACE INTO kv VALUES(?,?,?)",
                            (key, json.dumps(value, ensure_ascii=False), time.time()))

    # 預報 -------------------------------------------------------------------
    def forecasts(self, symbol) -> dict:
        """{(model, origin): [[p10, p50, p90], ...]}，數值是相對起算日收盤的倍率。"""
        with self.lock:
            rows = self.db.execute("SELECT model, origin, path FROM forecast WHERE symbol=?", (symbol,)).fetchall()
        return {(m, o): json.loads(p) for m, o, p in rows}

    def save_forecasts(self, symbol, rows):
        """已存在的預報不覆寫，確保評分用的是當時的預測。"""
        now = time.time()
        with self.lock, self.db:
            self.db.executemany("INSERT OR IGNORE INTO forecast VALUES(?,?,?,?,?)",
                                [(symbol, m, o, json.dumps([[round(x, 6) for x in s] for s in p]), now)
                                 for m, o, p in rows])

    def close(self):
        with self.lock:
            self.db.close()
