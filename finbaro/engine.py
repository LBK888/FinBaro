"""vnpy 引擎：抓日線、跑各種預測、評分、追蹤盤中報價、整理新聞。結果以事件送往介面。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import vnpy.trader.datafeed as vnpy_datafeed
from vnpy.event import Event, EventEngine
from vnpy.trader.constant import Interval
from vnpy.trader.database import DB_TZ, get_database
from vnpy.trader.datafeed import get_datafeed
from vnpy.trader.engine import BaseEngine, MainEngine
from vnpy.trader.event import EVENT_TIMER
from vnpy.trader.object import HistoryRequest

from . import FROZEN, HOME, ROOT, forecast, fundamentals, news, oddities, sessions, weights
from .catalog import Catalog, search_online
from .datafeed import FreeDatafeed, exchange_of
from .llm import LLM, Unavailable
from .quotes import COVERS, FREE, NAMES, SHUT, Quotes, provider_for
from .settings import Settings
from .store import DEFAULT_WATCH, Store
from .worker import available

APP_NAME = "FinBaro"
EVENT_REPORT = "eFinBaroReport"        # 單一商品預報更新
EVENT_WATCH = "eFinBaroWatch"          # 關注清單變動
EVENT_STATUS = "eFinBaroStatus"        # {"busy": bool, "text": str}
EVENT_NEWS = "eFinBaroNews"            # {"symbol", "items", "digest", "error", "pending"}
EVENT_FUND = "eFinBaroFund"            # {"symbol", "data", "error"}
EVENT_ODD = "eFinBaroOdd"              # {"symbol", "cards", "error"}
EVENT_BARS = "eFinBaroBars"              # {"symbol", "bars": [(日期, 開, 高, 低, 收, 量)]}
EVENT_PAST = "eFinBaroPast"              # {"symbol", "past": [六個期間各一組 (目標日, 高標, 平均, 低標)]}
EVENT_QUOTE = "eFinBaroQuote"            # {"symbol", "quote"}
EVENT_LIVE = "eFinBaroLive"              # {"online": bool, "at": datetime 或 None}
EVENT_MODEL = "eFinBaroModel"            # {"name", "progress", "error"}
EVENT_SEARCH = "eFinBaroSearch"        # {"query", "items"}

REFRESH = 60 * 60          # 每小時確認一次有沒有新的收盤
NEWS = 30 * 60
YEARS = 5
CHUNK = 50                 # 補算過往預測時，每批的起算日數，約 25 秒
HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


class FinBaroEngine(BaseEngine):
    def __init__(self, main_engine: MainEngine, event_engine: EventEngine):
        super().__init__(main_engine, event_engine, APP_NAME)
        vnpy_datafeed.datafeed = FreeDatafeed()
        self.feed, self.bars_db = get_datafeed(), get_database()
        self.store = Store()
        self.catalog = Catalog(self.store)
        self.settings = Settings(self.store)
        self.llm = LLM(self.settings)
        self.quotes = Quotes(self.settings)
        self.main_symbols = ()       # 桌面與視窗正在顯示的商品，報價優先更新
        self.downloading = {}
        self.io = ThreadPoolExecutor(6, "finbaro-io")
        self.jobs = ThreadPoolExecutor(1, "finbaro-model")      # 模型一次只跑一輪
        self.think = ThreadPoolExecutor(1, "finbaro-llm")
        self.live = ThreadPoolExecutor(4, "finbaro-quote")
        self.fetcher = ThreadPoolExecutor(1, "finbaro-weights")
        self.closed = threading.Event()
        self.worker = None
        self.tick = 0
        self.next_refresh = 0.0
        self.locks: dict[str, threading.Lock] = {}
        self.reading = set()        # 正在整理新聞的商品
        self.tried = set()          # 這次執行已補算過的 (商品, 起算日, 策略)，算不出來的不再重試
        self.studied = None         # 使用者最後打開的商品，補算過往預測時優先
        self.filling = False        # 已經排了下一批補算
        self.reports = {s: r for s in self.watch if (r := self.store.get(f"report:{s}")) and "right" in r["horizons"][0]}        # 舊版的評分方式不同，重算

    # 對介面 -----------------------------------------------------------------
    def start(self):
        self.event_engine.register(EVENT_TIMER, self._on_timer)
        self.io.submit(self._guard, self.catalog.refresh)
        self.io.submit(self._guard, sessions.refresh_tw, self.store)
        self.refresh()
        if not weights.installed("chronos"):
            self.download("chronos")

    @property
    def watch(self) -> list[str]:
        return self.store.get("watch", DEFAULT_WATCH)

    def set_watch(self, symbols):
        self.store.set("watch", symbols)
        self.put(EVENT_WATCH, symbols)

    def toggle(self, entry):
        symbols = self.watch
        if entry["symbol"] in symbols:
            if len(symbols) > 1:        # 桌面圖示至少要有一項
                symbols.remove(entry["symbol"])
        else:
            self.catalog.remember(entry)
            symbols.append(entry["symbol"])
        self.set_watch(symbols)

    def report(self, symbol):
        return self.reports.get(symbol)

    def refresh(self, symbols=None):
        if symbols is None:
            self.next_refresh = time.time() + REFRESH
        self.jobs.submit(self._guard, self._refresh, symbols)

    def search(self, query):
        found = self.catalog.search(query)
        if not found and len(query.strip()) >= 2:
            self.io.submit(self._guard, self._search_online, query, found)
        return found

    def load_details(self, symbol):
        """開啟詳細頁才抓新聞與財報，省流量也少打擾免費來源。"""
        entry = self.catalog.find(symbol)
        if symbol not in self.reading:
            self.reading.add(symbol)
            self.io.submit(self._news, entry)
        self.io.submit(self._fund, entry)
        self.io.submit(self._odd, entry)

    def load_bars(self, symbol):
        self.io.submit(self._guard, self._bars, symbol)

    def load_past(self, symbol):
        """走勢圖的過往預測。先送出已有的，缺的在背景補算。"""
        self.studied = symbol
        self.io.submit(self._guard, self._send_past, symbol)
        self.fill()

    def fill(self):
        """在背景補齊近一年的逐日預測，評分與走勢圖都用得到。"""
        if not self.filling:
            self.filling = True
            self.jobs.submit(self._guard, self._fill)

    def show(self, *symbols):
        self.main_symbols = tuple(s for s in dict.fromkeys(symbols) if s)

    def download(self, name):
        if name not in self.downloading:
            self.downloading[name] = 0.0
            self.fetcher.submit(self._download, name)

    def unit(self, entry) -> str:
        """價格的單位。指數是點數、殖利率是百分比，其他是幣別。"""
        if entry["kind"] in ("index", "rate"):
            return "點" if entry["kind"] == "index" else "%"
        return (self.store.get(f"info:{entry['symbol']}") or {}).get("currency", "")

    def schedule(self) -> list[tuple[str, str]]:
        """目前各項資料多久更新一次，給設定頁顯示。"""
        rows, keys, q = [], self.quotes.keys, self.quotes
        used = dict.fromkeys(provider_for(self.catalog.find(s), keys) for s in [*self.main_symbols, *self.watch])
        for p in used:
            if p == "yahoo":
                rows.append(("Yahoo 報價", f"每 {FREE} 秒，免費來源，台股約晚 20 分鐘"))
            elif q.problem.get(p):
                rows.append((f"{NAMES[p]} 報價", f"{q.problem[p]}，暫時改用 Yahoo"))
            else:
                rows.append((f"{NAMES[p]} 報價", f"正在看的商品每 {q.pace[p]} 秒，其他每 {FREE} 秒，即時"))
        rows += [("休市中的報價", f"每 {SHUT // 60} 分鐘"), ("收盤與預報", f"每 {REFRESH // 60} 分鐘檢查，有新收盤就重新預報"),
                 ("新聞", f"開啟商品時，超過 {NEWS // 60} 分鐘就更新"), ("財報、異象", "每天")]
        return rows

    def put(self, kind, data):
        if not self.closed.is_set():
            self.event_engine.put(Event(kind, data))

    def close(self):
        self.closed.set()
        if self.worker:
            self.worker.terminate()
        self.llm.close()
        for pool in (self.io, self.jobs, self.think, self.live, self.fetcher):
            pool.shutdown(wait=False, cancel_futures=True)

    # 內部 -------------------------------------------------------------------
    def log(self, text):
        self.main_engine.write_log(text, APP_NAME)

    def _guard(self, func, *args):
        """背景工作失敗只記錄，不讓介面停擺。"""
        try:
            return func(*args)
        except Exception as e:
            if not self.closed.is_set():
                self.log(f"{func.__name__} 失敗：{type(e).__name__}: {e}")

    def _on_timer(self, _):
        self.tick += 1
        if self.tick % 20 == 0:
            self.llm.reap()
        if time.time() > self.next_refresh:
            self.refresh()
        symbols = dict.fromkeys([*self.main_symbols, *self.watch])
        for entry in self.quotes.due([self.catalog.find(s) for s in symbols], self.main_symbols):
            self.live.submit(self._quote, entry)
        if self.quotes.online and (datetime.now() - self.quotes.at).total_seconds() > 2.5 * FREE:
            self._live(False)

    def _live(self, online):
        self.quotes.online = online
        self.put(EVENT_LIVE, dict(online=online, at=self.quotes.at))

    def _quote(self, entry):
        try:
            quote = self.quotes.fetch(entry)
        except HTTPError:
            return          # 來源有回應，只是沒有這個商品
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            if isinstance(e, OSError):
                self._live(False)
            return
        self.put(EVENT_QUOTE, dict(symbol=entry["symbol"], quote=quote))
        self._live(True)

    def _download(self, name):
        told = 0.0

        def progress(p):
            nonlocal told
            self.downloading[name] = p
            if p - told >= .01 or p == 1:
                told = p
                self.put(EVENT_MODEL, dict(name=name, progress=p, error=""))
        try:
            weights.fetch(name, progress, self.closed.is_set)
            error = ""
        except Exception as e:
            error = str(e) if isinstance(e, ValueError) else "下載中斷，再按一次會從中斷處繼續"
            if not self.closed.is_set():
                self.log(f"{name} 下載失敗：{type(e).__name__}: {e}")
        self.downloading.pop(name, None)
        self.put(EVENT_MODEL, dict(name=name, progress=None, error=error))
        if not error:
            self.refresh()

    def _bars(self, symbol):
        rows = self._loaded(symbol)
        self.put(EVENT_BARS, dict(symbol=symbol, bars=[(b.datetime.date().isoformat(), b.open_price, b.high_price, b.low_price,
                                                       b.close_price, b.volume) for b in rows]))

    def _send_past(self, symbol):
        rows, made = self._loaded(symbol), self.store.forecasts(symbol)
        closes, dates = [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]
        self.put(EVENT_PAST, dict(symbol=symbol, past=[forecast.past_lines(closes, dates, made, step)
                                                       for step in forecast.steps_for(self.catalog.find(symbol)["market"])]))

    def _missing(self, symbol, dates, made, models) -> list[int]:
        """還缺預測的起算位置，新到舊。"""
        market = self.catalog.find(symbol)["market"]
        horizon = forecast.steps_for(market)[-1]
        return [i for i in forecast.past_origins(len(dates), market) if any(
            (m, dates[i]) not in made and (symbol, dates[i], m) not in self.tried
            and forecast.usable(m, min(i + 1, forecast.CONTEXT), horizon) for m in models)]

    def _fill(self):
        """打開的商品優先，再依關注清單的順序。一次只算一批再重新排隊，讓例行更新與新打開的商品可以插隊。"""
        self.filling = False        # 從這裡開始，新的要求會另排一批，不會漏掉
        models = available()
        for symbol in dict.fromkeys([self.studied, *self.watch]):
            if self.closed.is_set():
                return
            if symbol not in self.reports:
                continue
            rows, made = self._loaded(symbol), self.store.forecasts(symbol)
            closes, dates = [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]
            missing = self._missing(symbol, dates, made, models)
            if missing:
                break
        else:
            return
        entry, todo = self.catalog.find(symbol), missing[:CHUNK]
        self.tried.update((symbol, dates[i], m) for i in todo for m in models)
        self.put(EVENT_STATUS, dict(busy=True, text=f'補算近一年成績：{entry["name"]}，剩 {len(missing)} 天'))
        try:
            partners = forecast.Partners(closes, dates, {s: m for s, m in self._markets({}).items() if s != symbol})
            self._save(self._jobs(entry, closes, dates, todo, models, partners, made))
            if symbol == self.studied:
                self._send_past(symbol)
            report = self.reports[symbol]
            if report["date"] == dates[-1]:         # 有新收盤時，等例行更新一起算
                self._publish(entry, closes, dates, report["partners"])
        finally:
            self.put(EVENT_STATUS, dict(busy=False, text=""))
        self.fill()

    def _publish(self, entry, closes, dates, partners):
        symbol = entry["symbol"]
        report = forecast.build_report(entry, closes, dates, self.store.forecasts(symbol), self.store.get("holidays.tw", []),
                                       self.unit(entry), partners)
        self.reports[symbol] = report
        self.store.set(f"report:{symbol}", report)
        self.put(EVENT_REPORT, report)

    def _search_online(self, query, found):
        try:
            found = search_online(query)
        finally:
            self.put(EVENT_SEARCH, dict(query=query, items=found))

    def bars(self, symbol) -> tuple[list[float], list[str]]:
        """取最新日線並存進 vnpy 資料庫。斷網時用已存的資料。"""
        exchange, start = exchange_of(symbol), datetime.now(DB_TZ) - timedelta(days=YEARS * 365 + 2)
        try:
            rows = self.feed.query_bar_history(
                HistoryRequest(symbol=symbol, exchange=exchange, start=start, interval=Interval.DAILY), self.log)
            if rows:
                closes, dates = [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]
                self.store.set(f"info:{symbol}", self.feed.info[symbol])
                self.bars_db.save_bar_data(rows)      # 會改寫物件內容，所以先取出收盤
                return closes, dates
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.log(f"{symbol} 日線更新失敗，改用已存資料：{e}")
        rows = self.bars_db.load_bar_data(symbol, exchange, Interval.DAILY, start, datetime.now(DB_TZ))
        return [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]

    def _refresh(self, symbols):
        symbols = list(symbols or self.watch)
        self.put(EVENT_STATUS, dict(busy=True, text="更新收盤資料"))
        text = ""
        try:
            data = dict(zip(symbols, self.io.map(self.bars, symbols)))
            waiting, jobs, models, used = {}, [], available(), {}
            markets = self._markets(data)
            for symbol, (closes, dates) in data.items():
                entry = self.catalog.find(symbol)
                if len(closes) < forecast.MIN_CONTEXT:
                    self._fail(entry, "上市時間太短，資料還不足以預報" if closes else "目前抓不到這個商品的資料")
                    continue
                partners = forecast.Partners(closes, dates, {s: m for s, m in markets.items() if s != symbol})
                waiting[symbol] = (entry, closes, dates)
                used[symbol] = [self.catalog.find(q[0])["name"] for q in partners.pick(len(closes) - 1)]
                jobs += self._jobs(entry, closes, dates, [len(closes) - 1], models, partners,
                                   self.store.forecasts(symbol))
            if jobs:
                self.put(EVENT_STATUS, dict(busy=True, text="模型預報中"))
                self._save(jobs)
            for symbol, (entry, closes, dates) in waiting.items():
                try:
                    self._publish(entry, closes, dates, used[symbol])
                except ValueError as e:
                    self._fail(entry, str(e))
        except Exception as e:
            text = "更新失敗，稍後會自動再試"
            self.next_refresh = min(self.next_refresh, time.time() + 300)
            self.log(f"更新失敗：{type(e).__name__}: {e}")
            for symbol in symbols:
                self._fail(self.catalog.find(symbol), "這次預報沒有完成，稍後會自動再試")
        finally:
            self.put(EVENT_STATUS, dict(busy=False, text=text))
        self.fill()

    @staticmethod
    def _jobs(entry, closes, dates, origins, models, partners, done) -> list[dict]:
        """各起算日還沒算過的策略。"""
        horizon, jobs = forecast.steps_for(entry["market"])[-1], []
        for i in origins:
            values = closes[max(0, i + 1 - forecast.CONTEXT):i + 1]
            todo = [m for m in models if (m, dates[i]) not in done and forecast.usable(m, len(values), horizon)]
            related = []
            if any(m.endswith("+") for m in todo):
                related = [q[2] for q in partners.pick(i)] if partners.ready(i) else []
                if not related:
                    todo = [m for m in todo if not m.endswith("+")]
            if todo:
                jobs.append(dict(id=f'{entry["symbol"]}|{dates[i]}', horizon=horizon, values=values, models=todo, partners=related))
        return jobs

    def _save(self, jobs):
        for model, paths in (self._run_models(jobs) if jobs else {}).items():
            rows = {}
            for key, path in paths.items():
                symbol, origin = key.rsplit("|", 1)
                rows.setdefault(symbol, []).append((model, origin, path))
            for symbol, r in rows.items():
                self.store.save_forecasts(symbol, r)

    def _markets(self, data) -> dict:
        """相關市場的收盤。抓不到的就不參考。"""
        def one(symbol):
            if symbol in data:
                return data[symbol]
            try:
                rows = self._loaded(symbol, age=REFRESH - 300)
                return [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]
            except Exception as e:
                self.log(f"{symbol} 無法作為參考：{e}")
                return [], []
        return dict(zip(oddities.DRIVERS, self.io.map(one, oddities.DRIVERS)))

    def _fail(self, entry, reason):
        # 有舊預報就保留，比空白有用
        if entry["symbol"] not in self.reports:
            self.put(EVENT_REPORT, dict(entry=entry, error=reason))

    def _run_models(self, jobs) -> dict:
        with tempfile.TemporaryDirectory(dir=HOME / ".vntrader") as folder:
            source, target, log = (Path(folder) / n for n in ("in.json", "out.json", "log.txt"))
            source.write_text(json.dumps(jobs), encoding="utf8")
            with log.open("wb") as err:
                self.worker = subprocess.Popen([sys.executable, *(["--worker"] if FROZEN else ["-m", "finbaro.worker"]), str(source), str(target)],
                                               cwd=ROOT, env=os.environ | dict(PYTHONUTF8="1", FINBARO_HOME=str(HOME)), stdout=err, stderr=err, creationflags=HIDE)
                code = self.worker.wait(timeout=1800)
            self.worker = None
            if code:
                raise RuntimeError("模型執行失敗：" + log.read_text("utf8", "replace")[-600:])
            return json.loads(target.read_text("utf8"))

    def _news(self, entry):
        symbol = entry["symbol"]
        try:
            items = self.store.get(f"news:{symbol}", max_age=NEWS)
            if items is None:
                items = news.fetch(entry)
                self.store.set(f"news:{symbol}", items)
            if not items:
                self.reading.discard(symbol)
                self.put(EVENT_NEWS, dict(symbol=symbol, items=[], digest=None))
                return
            key = f"digest:{symbol}:{news.digest_key(items)}:{self.llm.tag}"
            digest = self.store.get(key) if self.llm.enabled else None
            waiting = self.llm.enabled and not digest
            # 先給規則整理，LLM 完成後替換
            self.put(EVENT_NEWS, dict(symbol=symbol, items=items, digest=digest or news.rule_digest(items), pending=waiting))
            if not waiting:
                self.reading.discard(symbol)
            else:
                self.think.submit(self._digest, entry, items, key)
        except Exception as e:
            self.reading.discard(symbol)
            self.log(f"{symbol} 新聞失敗：{type(e).__name__}: {e}")
            old = self.store.get(f"news:{symbol}", [])
            self.put(EVENT_NEWS, dict(symbol=symbol, items=old, digest=news.rule_digest(old) if old else None,
                                      error="新聞來源暫時連不上"))

    def _digest(self, entry, items, key):
        digest = news.rule_digest(items)
        try:
            digest = self.llm.digest(entry, items)
            self.store.set(key, digest)
        except Exception as e:
            self.log(f"{entry['symbol']} 新聞改用規則整理：{type(e).__name__}: {e}")
            digest["why"] = str(e) if isinstance(e, Unavailable) else "AI 回覆格式不符"
        finally:
            self.reading.discard(entry["symbol"])
            self.put(EVENT_NEWS, dict(symbol=entry["symbol"], items=items, digest=digest))

    def _fund(self, entry):
        symbol = entry["symbol"]
        try:
            rows = self._loaded(symbol)
            closes, dates = [b.close_price for b in rows], [b.datetime.date().isoformat() for b in rows]
            info = self.store.get(f"info:{symbol}")         # 必須在價格載入之後讀
            if len(closes) < 2:
                raise ValueError("沒有價格資料")
            if entry["kind"] == "stock":
                raw = self.store.get(f"fund:{symbol}", max_age=86400)
                if raw is None:
                    raw = fundamentals.fetch(symbol)
                    self.store.set(f"fund:{symbol}", raw)
                data = fundamentals.analyse(raw, closes[-1], info["currency"] if info else "")
                if data:
                    return self.put(EVENT_FUND, dict(symbol=symbol, data=data))
            data = fundamentals.profile(closes, dates, info["dividends"] if info else None, entry["kind"])
            self.put(EVENT_FUND, dict(symbol=symbol, data=data))
        except Exception as e:
            self.log(f"{symbol} 財報失敗：{type(e).__name__}: {e}")
            self.put(EVENT_FUND, dict(symbol=symbol, data=None, error="暫時取不到資料"))

    def _loaded(self, symbol, age=6 * 3600) -> list:
        """確保價格與配息都已在本機再讀取。age 秒內抓過就不再抓，同時要求同一商品時只抓一次。"""
        with self.locks.setdefault(symbol, threading.Lock()):
            if self.store.get(f"info:{symbol}", max_age=age) is None:
                self.bars(symbol)
        return self.bars_db.load_bar_data(symbol, exchange_of(symbol), Interval.DAILY,
                                          datetime.now(DB_TZ) - timedelta(days=YEARS * 365), datetime.now(DB_TZ))

    def _series(self, symbol) -> oddities.Series:
        rows = self._loaded(symbol)
        return oddities.Series([b.datetime.date().isoformat() for b in rows], [b.open_price for b in rows],
                               [b.close_price for b in rows])

    def _odd(self, entry):
        symbol = entry["symbol"]
        try:
            series = self._series(symbol)
            if len(series.closes) < 130:
                self.put(EVENT_ODD, dict(symbol=symbol, cards=[], error="歷史資料不到半年，還看不出規律"))
                return
            stamp = f"odd:{symbol}:{series.dates[-1]}"
            cards = self.store.get(stamp, max_age=86400)
            if cards is None:
                names = [s for s in dict.fromkeys(oddities.DRIVERS + self.watch) if s != symbol]
                others = {}
                # 另開執行緒池，避免在同一個池內互等
                with ThreadPoolExecutor(4) as pool:
                    for s, job in [(s, pool.submit(self._series, s)) for s in names]:
                        try:
                            others[self.catalog.find(s)["name"]] = job.result()
                        except Exception as e:
                            self.log(f"{s} 無法用於比對：{e}")
                info = self.store.get(f"info:{symbol}") or {}
                cards = oddities.analyse(entry, series, others, info.get("dividends", []))
                self.store.set(stamp, cards)
            self.put(EVENT_ODD, dict(symbol=symbol, cards=cards))
        except Exception as e:
            self.log(f"{symbol} 異象分析失敗：{type(e).__name__}: {e}")
            self.put(EVENT_ODD, dict(symbol=symbol, cards=[], error="暫時算不出來"))
