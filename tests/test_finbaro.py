"""離線測試：python -m unittest discover tests。不需要網路、模型或顯示器。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["FINBARO_HOME"] = tempfile.mkdtemp(prefix="finbaro-test-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import numpy as np  # noqa: E402
import psutil  # noqa: E402

from finbaro import classic, forecast, fundamentals, llm, news, oddities, quotes, sessions, settings  # noqa: E402
from finbaro.catalog import Catalog, _taiwan, _us, item  # noqa: E402
from finbaro.datafeed import FreeDatafeed, exchange_of, parse_chart  # noqa: E402
from finbaro.store import Store  # noqa: E402


def days(n, last=date(2026, 12, 28)):
    out = []
    while len(out) < n:
        if last.weekday() < 5:
            out.append(last.isoformat())
        last -= timedelta(days=1)
    return out[::-1]


def path(value, n=63):
    return [[value * .9, value, value * 1.1]] * n


def origins(n, market="TW"):
    """最新一天，以及評分用到的近一年。"""
    return [n - 1, *forecast.past_origins(n, market)]


class Prices(unittest.TestCase):
    def chart(self, close, now_offset):
        """12/28 台北 09:00 開盤的一根，交易時段到 13:30。"""
        opened = int(datetime(2026, 12, 28, 1, tzinfo=timezone.utc).timestamp())
        end = opened + int(4.5 * 3600)
        meta = dict(symbol="X", gmtoffset=28800, regularMarketTime=end, regularMarketPrice=101.0,
                    currentTradingPeriod=dict(regular=dict(start=opened, end=end)))
        bar = dict(open=[99, 100], high=[101, 102], low=[98, 99], close=[100, close], volume=[1, None])
        result = dict(meta=meta, timestamp=[opened - 4 * 86400, opened], indicators=dict(quote=[bar]))
        return parse_chart(result, end + now_offset)[1]

    def test_half_finished_bar_is_never_used(self):
        self.assertEqual(len(self.chart(100.5, -3600)), 1)
        self.assertEqual(len(self.chart(100.5, 60)), 1)          # 剛收盤，來源可能還沒定稿
        self.assertEqual(len(self.chart(100.5, 3600)), 2)

    def test_missing_index_close_is_filled_from_same_day_summary(self):
        self.assertEqual(self.chart(None, 3600)[-1][4], 101.0)


    def test_yesterdays_missing_index_close_comes_from_the_daily_summary(self):
        """12/29 開盤後，12/28 的收盤暫時是空的。"""
        opened = int(datetime(2026, 12, 29, 1, tzinfo=timezone.utc).timestamp())
        meta = dict(symbol="^TWII", gmtoffset=28800, regularMarketTime=opened + 600, regularMarketPrice=105.0, chartPreviousClose=103.0,
                    currentTradingPeriod=dict(regular=dict(start=opened, end=opened + 16200)))
        bar = {k: [100, None, 105] for k in ("open", "high", "low", "close", "volume")}
        doc = dict(chart=dict(result=[dict(meta=meta, timestamp=[opened - 5 * 86400, opened - 86400, opened], indicators=dict(quote=[bar]))]))
        from vnpy.trader.object import HistoryRequest
        req = HistoryRequest(symbol="^TWII", exchange=exchange_of("^TWII"), start=datetime(2026, 1, 1))
        with mock.patch("finbaro.datafeed.get_json", return_value=doc), mock.patch("finbaro.datafeed.time.time", return_value=opened + 600):
            rows = FreeDatafeed().query_bar_history(req)
            self.assertEqual([(b.datetime.day, b.close_price) for b in rows], [(24, 100), (28, 103.0)])
            meta["chartPreviousClose"] = 100.0          # 與前一筆相同，代表那天休市
            self.assertEqual(len(FreeDatafeed().query_bar_history(req)), 1)


class Sessions(unittest.TestCase):
    def test_new_year(self):
        start = date(2026, 12, 30)
        self.assertEqual(sessions.future("TW", start, 2, ["2027-01-01"]), [date(2026, 12, 31), date(2027, 1, 4)])
        self.assertEqual(sessions.future("US", start, 2), [date(2026, 12, 31), date(2027, 1, 4)])
        self.assertEqual(sessions.future("7D", start, 3)[-1], date(2027, 1, 2))

    def test_first_trading_day_is_not_a_holiday(self):
        rows = [dict(Name="中華民國開國紀念日", Date="1160101"), dict(Name="國曆新年開始交易日", Date="1160104")]
        self.assertEqual(sessions.parse_twse(rows), ["2027-01-01"])


class Scoring(unittest.TestCase):
    def setUp(self):
        self.dates = days(700)
        self.closes = [100.0 + i * .1 for i in range(700)]       # 每天都漲
        self.entry = item("X", "X", "測試", "stock", "TW")

    def both(self, first, second):
        out = {}
        for i in origins(700):
            out[("timesfm", self.dates[i])], out[("chronos", self.dates[i])] = path(first), path(second)
        return out

    def score(self, made, models, step, single=True, closes=None):
        return forecast.score(closes or self.closes, self.dates, made, models, step, "TW", single)

    def test_short_periods_take_the_smallest_error_and_long_ones_the_mean(self):
        report = forecast.build_report(self.entry, self.closes, self.dates, self.both(1.001, 1.2))
        self.assertEqual([h["model"] for h in report["horizons"]], ["timesfm"] * 3 + ["mean"] * 3)
        for h in report["horizons"][3:]:
            self.assertAlmostEqual(h["change"], (1.001 + 1.2) / 2 - 1)
        self.assertTrue(all(h["total"] == 2 for h in report["horizons"]))

    def test_error_beats_direction(self):
        """方向全對但差很多的，輸給方向全錯但差很少的。"""
        report = forecast.build_report(self.entry, self.closes, self.dates, self.both(1.5, .999))
        h = report["horizons"][0]
        self.assertEqual((h["model"], h["agree"]), ("chronos", 1))
        self.assertAlmostEqual(h["right"], 59 / 249)        # 成績滿 60 天以前先用平均，那段方向是對的

    def test_skill_compares_with_an_unchanged_price(self):
        s = self.score(self.both(1.0, 1.0), ["timesfm", "chronos"], 5)
        self.assertAlmostEqual(s["skill"], 0)
        self.assertEqual(s["right"], 0)
        made = {("holt", self.dates[i]): [[1, 1 + (self.closes[min(i + s, 699)] / self.closes[i] - 1) / 2, 2] for s in range(1, 64)]
                for i in origins(700)}
        s = self.score(made, ["holt"], 5)           # 每次都猜中一半的漲幅
        self.assertAlmostEqual(s["skill"], .5)
        self.assertAlmostEqual(s["naive"], 2 * s["error"])
        self.assertEqual((s["right"], s["count"]), (1, forecast.past_days("TW") + 1 - 2 * 5))

    def test_luck_among_many_strategies_is_not_reported_as_skill(self):
        """十種亂猜的策略，事後挑最好的看起來會贏，逐日模擬就不會。"""
        rng, gap = np.random.default_rng(0), []
        for _ in range(12):
            closes = (100 * np.exp(np.cumsum(rng.normal(0, .01, 700)))).tolist()
            made = {(m, self.dates[i]): path(1 + rng.normal(0, .003)) for m in forecast.MODELS for i in origins(700)}
            honest = self.score(made, list(forecast.MODELS), 1, closes=closes)["skill"]
            best = max(self.score(made, [m], 1, closes=closes)["skill"] for m in forecast.MODELS)
            gap.append((honest, best))
        honest, best = np.mean(gap, 0)
        self.assertLess(honest, 0)
        self.assertLess(honest, best - .01)

    def test_choice_never_sees_the_future(self):
        """把最後幾天的結果改掉，只能影響還沒到期的那幾天，之前的選擇不變。"""
        made, step = self.both(1.0005, 1.002), 5
        seen = []
        for closes in (self.closes, self.closes[:-1] + [500.0]):
            seen.append(self.score(made, ["timesfm", "chronos"], step, closes=closes))
        n = seen[0]["count"]
        jump = abs(500 / self.closes[-6] - 1)        # 只有最後一筆的實際漲跌變了，選的策略沒變
        self.assertAlmostEqual((seen[1]["naive"] - seen[0]["naive"]) * n, jump - (self.closes[-1] / self.closes[-6] - 1))
        self.assertAlmostEqual((seen[1]["error"] - seen[0]["error"]) * n, abs(500 / self.closes[-6] - 1.0005) - abs(self.closes[-1] / self.closes[-6] - 1.0005))

    def test_too_little_history_gives_no_score(self):
        for made in ({k: v for k, v in self.both(1.01, .99).items() if k[1] >= self.dates[-50]}, {k: v for k, v in self.both(1.01, .99).items() if k[1] == self.dates[-1]}):
            report = forecast.build_report(self.entry, self.closes, self.dates, made)
            self.assertTrue(all(h["model"] == "mean" and h["skill"] is None for h in report["horizons"]))

    def test_strategy_with_a_short_record_is_not_chosen(self):
        made = self.both(1.02, 1.02)
        made |= {("holt", self.dates[i]): path(1.0005) for i in range(620, 700)}        # 最準，但只有 80 天，不到別人的一半
        report = forecast.build_report(self.entry, self.closes, self.dates, made)
        self.assertNotEqual(report["horizons"][0]["model"], "holt")

    def test_near_days_are_named_by_the_calendar(self):
        from datetime import datetime, timedelta, timezone
        taipei = timezone(timedelta(hours=8))
        def names(now, first, second, market="TW"):
            report = dict(entry=dict(market=market), horizons=[dict(target=first), dict(target=second)])
            return forecast.labels(report, datetime.fromisoformat(now).replace(tzinfo=taipei))[:2]
        self.assertEqual(names("2026-12-29T14:20", "2026-12-30", "2026-12-31"), ["明日", "後天"])       # 收盤後
        self.assertEqual(names("2026-12-30T00:01", "2026-12-30", "2026-12-31"), ["今日", "明日"])       # 過了午夜
        self.assertEqual(names("2026-12-25T14:00", "2026-12-28", "2026-12-29"), ["週一", "週二"])       # 週五收盤後
        self.assertEqual(names("2026-12-27T09:00", "2026-12-28", "2026-12-29"), ["明日", "後天"])
        self.assertEqual(names("2026-12-30T02:00", "2026-12-29", "2026-12-30", "US"), ["今日", "明日"])  # 美股盤中
        self.assertEqual(names("2026-12-30T07:00", "2026-12-30", "2026-12-31", "US"), ["今日", "明日"])  # 美股收盤後
        self.assertEqual(names("2026-12-30T15:00", "2026-12-29", "2026-12-30"), ["昨日", "今日"])       # 還沒更新
        self.assertEqual(len(forecast.labels(forecast.build_report(self.entry, self.closes, self.dates, self.both(1.01, .99)))), 6)

    def test_past_lines_rank_strategies_by_error(self):
        dates, closes = days(100), [100.0] * 100
        names = ("timesfm", "chronos", "lstm", "rnn", "holt")
        made = {(m, dates[90]): path(v) for m, v in zip(names, (1.01, .98, 1.03, .96, 1.05))}       # 誤差 1 到 5
        made |= {(m, dates[80]): path(1.1) for m in names[:3]}      # 策略太少，不畫
        made |= {(m, dates[98]): path(1.1) for m in names}          # 五天後還沒到，不畫
        (day, high, mean, low), = forecast.past_lines(closes, dates, made, 5)
        self.assertEqual(day, dates[95])
        self.assertEqual([round(v, 6) for v in (high, mean, low)], [98, 100.6, 96])

    def test_past_origins_cover_a_year_and_grow_one_a_day(self):
        for market, year in (("TW", 250), ("7D", 365)):
            today, tomorrow = (set(forecast.past_origins(n, market)) for n in (700, 701))
            self.assertEqual((len(today), max(today), min(today)), (year, 698, 699 - year))
            self.assertEqual(tomorrow - today, {699})
            self.assertGreaterEqual(year, 160 + forecast.steps_for(market)[-1])       # 走勢圖最長的 160 天也夠用
        self.assertEqual(len(forecast.past_origins(40, "TW")), 0)

    def test_works_with_one_model(self):
        made = {k: v for k, v in self.both(1.01, .99).items() if k[0] == "chronos"}
        report = forecast.build_report(self.entry, self.closes, self.dates, made)
        self.assertTrue(all(h["model"] == "chronos" and h["total"] == 1 for h in report["horizons"]))

    def test_strategy_without_a_live_forecast_is_not_chosen(self):
        """「＋相關市場」要等各市場收盤才有最新預報，在那之前就算歷史較準也不能採用。"""
        made = self.both(1.02, 1.03)
        made |= {("lstm+", self.dates[i]): path(1.0005) for i in origins(700)}
        pick = lambda: forecast.build_report(self.entry, self.closes, self.dates, made)["horizons"][0]["model"]
        self.assertEqual(pick(), "lstm+")
        del made[("lstm+", self.dates[-1])]
        self.assertNotEqual(pick(), "lstm+")

    def test_weather(self):
        kinds = [forecast.weather(c, .01, 1)[0] for c in (.01, .001, 0, -.001, -.01)]
        self.assertEqual(kinds, ["sun", "partly", "cloud", "rain", "storm"])


class Related(unittest.TestCase):
    def setUp(self):
        self.dates = days(500)
        rng = np.random.default_rng(4)
        moves = rng.normal(0, .01, 501)
        self.lead = (100 * np.exp(np.cumsum(moves[1:]))).tolist()              # 前一天就先動
        self.closes = (100 * np.exp(np.cumsum(moves[:-1]))).tolist()
        self.noise = (100 * np.exp(np.cumsum(rng.normal(0, .01, 500)))).tolist()

    def test_leading_market_ranks_first(self):
        picks = forecast.Partners(self.closes, self.dates, dict(甲=(self.noise, self.dates), 乙=(self.lead, self.dates))).pick(499)
        self.assertEqual(picks[0][0], "乙")
        self.assertGreater(picks[0][1], .99)
        self.assertAlmostEqual(picks[0][2][-1], self.lead[-1])

    def test_never_looks_past_the_origin(self):
        others = dict(甲=(self.noise, self.dates), 乙=(self.lead, self.dates))
        before = forecast.Partners(self.closes, self.dates, others).pick(400)
        broken = {k: (v[:401] + [v[400] * 9] * 99, d) for k, (v, d) in others.items()}
        after = forecast.Partners(self.closes[:401] + [1.0] * 99, self.dates, broken).pick(400)
        self.assertEqual(before, after)

    def test_waits_for_overnight_markets(self):
        p = forecast.Partners(self.closes, self.dates, dict(甲=(self.noise[:-1], self.dates[:-1])))
        self.assertFalse(p.ready(499, datetime(2026, 12, 28, 6, tzinfo=timezone.utc)))
        self.assertTrue(p.ready(499, datetime(2026, 12, 29, 0, 30, tzinfo=timezone.utc)))        # 對方休市，不再等
        p = forecast.Partners(self.closes, self.dates, dict(甲=(self.noise, self.dates)))
        self.assertTrue(p.ready(499, datetime(2026, 12, 28, 22, tzinfo=timezone.utc)))


class Classic(unittest.TestCase):
    def test_same_as_water_lab(self):
        ref = json.loads((Path(__file__).parent / "water_lab.json").read_text("utf8"))
        y = np.array([ref["y"]])
        for name in ("kalman", "holt", "esn"):
            np.testing.assert_allclose(getattr(classic, name)(y, 5)[0] + y[0, -1], ref[name], rtol=1e-9, err_msg=name)

    def test_band_is_ordered_and_limited(self):
        y = np.cumsum(np.random.default_rng(1).normal(0, .01, (2, 200)), 1)
        out = classic.band(y, np.full((2, 63), 5.0))
        self.assertTrue((np.diff(out, axis=2) > 0).all())
        self.assertLess(out[:, -1, 1].max(), 1.15)          # 63 天最多一個標準差，約 8%


class Worker(unittest.TestCase):
    def test_wide_band_is_kept_but_broken_output_is_not(self):
        """波動大的商品，三個月區間的下緣可能是負的。"""
        from finbaro.worker import clean
        self.assertEqual(clean([[-40, 125, 190]] * 2, 100, 2), [[.01, 1.25, 1.9]] * 2)
        self.assertIsNone(clean([[-40, -5, 190]] * 2, 100, 2))
        self.assertIsNone(clean([[1, float("nan"), 2]] * 2, 100, 2))


class Filling(unittest.TestCase):
    """背景補算近一年的預測。模型與行情都用假的。"""

    def engine(self, watch, n=200):
        from types import SimpleNamespace
        from finbaro.engine import FinBaroEngine
        e = FinBaroEngine.__new__(FinBaroEngine)
        d = days(n)
        rows = [SimpleNamespace(datetime=datetime.fromisoformat(day), close_price=100.0 + i % 9) for i, day in enumerate(d)]
        e.store, e.tried, e.studied, e.filling = Store(":memory:"), set(), None, False
        e.store.set("watch", watch)
        e.catalog = SimpleNamespace(find=lambda s: item(s, s, s, "index", "TW"))
        e.closed = SimpleNamespace(is_set=lambda: False)
        for s in "ABC":
            e.store.save_forecasts(s, [(m, d[-1], path(1.01)) for m in ("holt", "esn")])
        e.reports = {s: dict(date=d[-1], partners=[]) for s in "ABC"}
        e._loaded, e._markets = lambda s, age=0: rows, lambda data: {}
        e.sent, e.queue, e.asked = [], [], []
        e.put = lambda kind, data: e.sent.append((kind, data))
        e.jobs = SimpleNamespace(submit=lambda guard, f, *a: e.queue.append(f))

        def run(jobs):
            e.asked.append((jobs[0]["id"][0], len(jobs)))
            return {m: {j["id"]: path(1.01) for j in jobs} for m in ("holt", "esn")}
        e._run_models = run
        return e, d

    def test_opened_symbol_first_then_the_watch_list(self):
        from finbaro import engine as core
        with mock.patch.object(core, "available", lambda: ["holt", "esn"]):
            e, d = self.engine(["A", "B", "Z"])        # Z 還沒有最新預報，先不補
            e.fill()
            e.queue.pop()()
            e.studied = "C"             # 補到一半打開別的商品
            e.fill()
            self.assertEqual(len(e.queue), 1)       # 不重複排隊
            while e.queue:
                e.queue.pop()()
            self.assertEqual(e.asked, [("A", 50), ("C", 50), ("C", 50), ("C", 36), ("A", 50), ("A", 36), ("B", 50), ("B", 50), ("B", 36)])
            self.assertEqual(len(e.store.forecasts("A")), 2 * (200 - 63))
            reports = [data for kind, data in e.sent if kind == core.EVENT_REPORT]
            self.assertEqual(len(reports), 9)       # 每補一批就更新成績
            e.fill()
            e.queue.pop()()
            self.assertEqual((len(e.asked), e.queue), (9, []))         # 補完就停

    def test_scores_are_updated_while_filling(self):
        from finbaro import engine as core
        with mock.patch.object(core, "available", lambda: ["holt", "esn"]):
            e, d = self.engine(["A"])
            e.fill()
            while e.queue:
                e.queue.pop()()
            counts = [data["horizons"][0]["count"] for kind, data in e.sent if kind == core.EVENT_REPORT]
            self.assertEqual(counts, [50, 100, 136])
            self.assertIsNotNone(e.reports["A"]["horizons"][0]["skill"])

    def test_a_strategy_that_cannot_run_is_not_retried(self):
        from finbaro import engine as core
        with mock.patch.object(core, "available", lambda: ["holt", "esn", "rnn"]):       # rnn 一直沒有結果
            e, d = self.engine(["A"])
            e.fill()
            while e.queue:
                e.queue.pop()()
            self.assertEqual(len(e.asked), 3)


class Weights(unittest.TestCase):
    """用本機的假網站測試模型下載。"""

    def setUp(self):
        import hashlib
        import tempfile
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from finbaro import weights
        self.body, self.asked, test = os.urandom(3 << 20), [], self

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                begin = int((self.headers["Range"] or "bytes=0-")[6:-1])
                test.asked.append((self.path.rsplit("/", 1)[1], begin))
                self.send_response(206 if begin else 200)
                self.send_header("Content-Length", str(len(test.body) - begin))
                self.end_headers()
                try:
                    self.wfile.write(test.body[begin:])
                except OSError:
                    pass        # 對方中途停止下載

            def log_message(self, *_):
                pass
        server = HTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        temp = tempfile.TemporaryDirectory()
        real = weights.urlopen

        def local(request, timeout):
            request.full_url = request.full_url.replace("https://huggingface.co", f"http://127.0.0.1:{server.server_port}")
            return real(request, timeout=timeout)
        for patch in (mock.patch.object(weights, "MODELS", Path(temp.name)), mock.patch.object(weights, "urlopen", local),
                      mock.patch.dict(weights.SPECS, chronos=("a/b", "r", hashlib.sha256(self.body).hexdigest()))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(temp.cleanup)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.weights = weights

    def test_stopped_download_continues_where_it_left(self):
        seen = []
        with self.assertRaises(InterruptedError):
            self.weights.fetch("chronos", seen.append, lambda: bool(seen))
        self.assertFalse(self.weights.installed("chronos"))
        self.weights.fetch("chronos", seen.append)
        self.assertTrue(self.weights.installed("chronos"))
        self.assertGreaterEqual(self.asked[-1][1], 1 << 20)
        self.assertEqual((self.weights.folder("chronos") / "model.safetensors").read_bytes(), self.body)
        self.assertEqual(seen[-1], 1)

    def test_damaged_file_is_thrown_away(self):
        self.body = self.body[:-1] + b"?" if self.body[-1:] != b"?" else self.body[:-1] + b"!"
        with self.assertRaisesRegex(ValueError, "核對失敗"):
            self.weights.fetch("chronos")
        self.assertFalse(self.weights.installed("chronos"))
        self.assertFalse(list(self.weights.MODELS.rglob("*.safetensors.part")))


class Quote(unittest.TestCase):
    TW, US, IDX = item("2330.TW", "2330", "台積電", "stock", "TW"), item("NVDA", "NVDA", "輝達", "stock", "US"), item("^TWII", "TAIEX", "加權", "index", "TW")

    def setUp(self):
        self.settings = settings.Settings(Store(":memory:"))
        self.free = dict(price=1.0, prev=1.0, open=1.0, high=1.0, low=1.0, volume=0.0, time="2026-12-29T10:00", open_now=True, source="yahoo")

    def test_source_follows_the_keys(self):
        pick = lambda e, *k: quotes.provider_for(e, dict.fromkeys(k, "x"))
        self.assertEqual([pick(self.TW), pick(self.TW, "fugle"), pick(self.TW, "finnhub"), pick(self.US, "twelve"), pick(self.US, "finnhub", "twelve"),
                          pick(self.IDX, "fugle")], ["yahoo", "fugle", "yahoo", "twelve", "finnhub", "yahoo"])
        self.assertEqual([quotes.twelve_symbol(dict(symbol=s, kind=k)) for s, k in (("TWD=X", "fx"), ("JPYTWD=X", "fx"), ("BTC-USD", "crypto"))],
                         ["USD/TWD", "JPY/TWD", "BTC/USD"])

    def test_bad_key_falls_back_and_stops_asking(self):
        self.settings.set_secret("fugle", "bad")
        q, paid = quotes.Quotes(self.settings), mock.Mock(side_effect=quotes.Rejected("金鑰無效"))
        with mock.patch.dict(quotes.FETCH, fugle=paid), mock.patch.object(quotes, "yahoo", return_value=self.free):
            self.assertEqual(q.every(self.TW, True), quotes.FAST)
            self.assertEqual([q.fetch(self.TW)["source"], q.fetch(self.TW)["source"]], ["yahoo", "yahoo"])
        self.assertEqual((paid.call_count, q.every(self.TW, True)), (1, quotes.FREE))

    def test_slows_down_when_over_the_limit(self):
        self.settings.set_secret("fugle", "x")
        q = quotes.Quotes(self.settings)
        with mock.patch.dict(quotes.FETCH, fugle=mock.Mock(side_effect=quotes.Rejected("超過用量上限"))), mock.patch.object(quotes, "yahoo", return_value=self.free):
            for _ in range(6):
                q.fetch(self.TW)
        self.assertEqual(q.every(self.TW, True), quotes.FREE)

    def test_only_due_symbols_are_asked(self):
        q = quotes.Quotes(self.settings)
        self.assertEqual(len(q.due([self.TW, self.US], ())), 2)
        self.assertEqual(q.due([self.TW, self.US], ()), [])

    def test_fugle_lots_become_shares(self):
        reply = dict(lastPrice=568, previousClose=566, openPrice=574, highPrice=574, lowPrice=564, total=dict(tradeVolume=54538), lastUpdated=1685338200000000)
        with mock.patch.object(quotes, "call", return_value=reply):
            got = quotes.fugle(self.TW, "x")
        self.assertEqual((got["price"], got["volume"], got["time"][:16], got["open_now"]), (568, 54538000, "2023-05-29T13:30", True))


class Secrets(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows 限定")
    def test_keys_are_not_stored_in_plain_text(self):
        store = Store(":memory:")
        s = settings.Settings(store)
        s.set_secret("openai", " sk-測試-123 ")
        self.assertEqual(s.secret("openai"), "sk-測試-123")
        self.assertNotIn("sk-", store.get("secret:openai"))
        s.set_secret("openai", "")
        self.assertEqual(s.secret("openai"), "")


class Saved(unittest.TestCase):
    def test_old_forecast_is_never_rewritten(self):
        store = Store(":memory:")
        store.save_forecasts("X", [("chronos", "2026-01-02", [[1, 2, 3]])])
        store.save_forecasts("X", [("chronos", "2026-01-02", [[7, 8, 9]])])
        self.assertEqual(store.forecasts("X")[("chronos", "2026-01-02")], [[1, 2, 3]])


class Search(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        tw = [dict(Code=c, Name=n) for c, n in (("2330", "台積電"), ("0056", "元大高股息"), ("030001", "某權證"), ("00679B", "元大美債20年"))]
        us = "h\nY|NVDA|NVIDIA Corporation - Common Stock|Q|Q|N|100|N\nY|NVDX|T-Rex 2X Long NVIDIA ETF|Q|Q|Y|100|N\nY|TSM|Taiwan Semiconductor|N| |N|100|N\nY|BRK.B|Berkshire Hathaway Inc.|N| |N|100|N"
        self.store.set("catalog", _taiwan(tw, "Code", "Name", ".TW") + _us(us))
        self.catalog = Catalog(self.store)

    def first(self, query):
        return self.catalog.search(query)[0]["symbol"]

    def test_by_code_name_and_alias(self):
        for query, symbol in (("2330", "2330.TW"), ("台積", "2330.TW"), ("臺積電", "2330.TW"), ("高股息", "0056.TW"),
                              ("輝達", "NVDA"), ("nvidia", "NVDA"), ("berkshire", "BRK-B"), ("金價", "GC=F"), ("0067", "00679B.TW")):
            self.assertEqual(self.first(query), symbol, query)

    def test_warrants_are_hidden(self):
        self.assertEqual(self.catalog.search("某權證"), [])


class News(unittest.TestCase):
    def one(self, title, hours=1, source="報社"):
        when = datetime.now(timezone.utc) - timedelta(hours=hours)
        return dict(title=title, source=source, link="https://x", text="", time=when.isoformat())

    def test_related_deduplicated_newest_ten(self):
        subjects = "營收法說產能股利訂單設備人事訴訟專利廠房匯率電力"
        items = [self.one(f"台積電{subjects[i * 2:i * 2 + 2]}{chr(0x4e00 + i * 97) * 6}", i + 1) for i in range(12)]
        items += [self.one("無關新聞"), self.one(items[0]["title"] + "！", 5), self.one("台積電舊聞", 24 * 40)]
        picked = news.pick(items, ["台積電"])
        self.assertEqual(len(picked), 10)
        self.assertEqual([n["time"] for n in picked], sorted((n["time"] for n in picked), reverse=True))
        self.assertNotIn("無關新聞", [n["title"] for n in picked])

    def test_ticker_must_be_a_whole_word(self):
        self.assertFalse(news.related(self.one("SMART money"), ["ARM"]))
        self.assertTrue(news.related(self.one("安謀(ARM)大漲"), ["ARM"]))

    def test_llm_points_need_real_sources(self):
        doc = dict(tone="中性", summary="摘要", points=[dict(text="有來源", impact="利多", refs=[1, 9]), dict(text="沒來源", impact="利空", refs=[8])])
        self.assertEqual([(p["text"], p["refs"]) for p in llm.validate(doc, 3)["points"]], [("有來源", [1])])
        with self.assertRaises(ValueError):
            llm.validate(dict(tone="中性", summary="摘要", points=[dict(text="x", impact="利多", refs=[7])]), 3)

    def test_llm_never_overcommits_memory(self):
        brain = llm.LLM(dict(llm="local", llm_model=__file__, llama_server=sys.executable))
        with mock.patch.object(llm, "SPARE", 31 * 2 ** 30), mock.patch.object(llm, "gpu_free", return_value=6 * 2 ** 30), mock.patch.object(llm.subprocess, "Popen") as popen, \
                mock.patch.object(llm.psutil, "virtual_memory", return_value=mock.Mock(available=17 * 2 ** 30)):
            with self.assertRaises(llm.Unavailable):
                brain._start()
            popen.assert_not_called()


    @unittest.skipUnless(sys.platform == "win32", "Windows 限定")
    def test_model_dies_with_the_app(self):
        """強制結束主程式，子行程也要消失。"""
        code = ("import subprocess, sys, time; from finbaro.llm import tie_to_me;"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); tie_to_me(c);"
                "print(c.pid, flush=True); time.sleep(60)")
        parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                                  cwd=Path(__file__).resolve().parent.parent)
        child = psutil.Process(int(parent.stdout.readline()))
        self.assertTrue(child.is_running())
        child.parent().kill()       # venv 的 python.exe 會再開一層，要結束的是真正執行的那個
        parent.wait(10)
        parent.stdout.close()
        psutil.wait_procs([child], timeout=5)
        self.assertFalse(child.is_running())

    def service(self, handler, **options):
        """假的 AI 服務。handler(路徑, 標頭, 內容) 回傳 (狀態碼, 回覆)。"""
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        class Fake(BaseHTTPRequestHandler):
            def do_POST(self):
                code, reply = handler(self.path, self.headers, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            def log_message(self, *_):
                pass
        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        s = settings.Settings(Store(":memory:"))
        s.set_secret("openai", "sk-1")
        for k, v in options.items():
            s[k] = v.replace("HOST", f"http://127.0.0.1:{server.server_port}")
        return llm.LLM(s)

    ANSWER = json.dumps(dict(tone="偏多", summary="摘要", points=[dict(text="重點", impact="利多", refs=[1])]), ensure_ascii=False)
    ENTRY, ITEMS = dict(name="台積電", code="2330"), [dict(time="2026-12-29", source="報社", title="標題", text="")]

    def test_openai_compatible_retries_without_schema(self):
        seen = []

        def handler(path, headers, body):
            seen.append((path, headers["Authorization"], "response_format" in body, body["model"]))
            if "response_format" in body:
                self.assertGreater(body["max_tokens"], 4000)
                return 400, dict(error="unsupported")
            self.assertEqual(set(body), {"model", "messages"})
            return 200, dict(choices=[dict(message=dict(content=f"<think>想{{}}</think>好的：```json\n{self.ANSWER}\n```"))])
        got = self.service(handler, llm="openai", openai_url="HOST/v1", openai_model="m").digest(self.ENTRY, self.ITEMS)
        self.assertEqual((got["tone"], got["points"][0]["refs"], got["service"]), ("偏多", [1], "自訂 AI 服務"))
        self.assertEqual(seen, [("/v1/chat/completions", "Bearer sk-1", True, "m"), ("/v1/chat/completions", "Bearer sk-1", False, "m")])

    def test_ollama(self):
        def handler(path, headers, body):
            self.assertEqual((path, headers["Authorization"], body["stream"], body["format"]), ("/api/chat", None, False, llm.SCHEMA))
            return 200, dict(message=dict(content=self.ANSWER))
        self.assertEqual(self.service(handler, llm="ollama", ollama_url="HOST/", ollama_model="q").digest(self.ENTRY, self.ITEMS)["service"], "Ollama")

    def test_service_errors_are_explained(self):
        brain = self.service(lambda *_: (401, {}), llm="openai", openai_url="HOST", openai_model="m")
        with self.assertRaisesRegex(llm.Unavailable, "金鑰無效"):
            brain.digest(self.ENTRY, self.ITEMS)
        with self.assertRaisesRegex(llm.Unavailable, "http"):
            llm.base_url("api.example.com")
        self.assertEqual(llm.base_url("https://a.b/v1/chat/completions"), "https://a.b/v1")

    def test_no_new_model_while_closing(self):
        brain = llm.LLM(dict(llm="local", llm_model=__file__, llama_server=sys.executable))
        brain.close()
        with mock.patch.object(llm.subprocess, "Popen") as popen, self.assertRaises(llm.Unavailable):
            brain._start()
        popen.assert_not_called()


class Fundamentals(unittest.TestCase):
    def test_year_on_year_and_pe(self):
        recent = date.today() - timedelta(days=40)
        rows = [dict(date=(recent - timedelta(days=q * 91)).isoformat(), TotalRevenue=150 - q * 12.5, GrossProfit=60, NetIncome=30, EPS=2.5)
                for q in range(4, -1, -1)]
        got = {c["name"]: c["value"] for c in fundamentals.analyse(dict(currency="TWD", quarters=rows), 200, "TWD")["checks"]}
        self.assertEqual((got["營收年增"], got["毛利率"], got["本益比"]), ("+50.0%", "40.0%", "20.0 倍"))
        got = {c["name"] for c in fundamentals.analyse(dict(currency="TWD", quarters=rows), 200, "USD")["checks"]}
        self.assertNotIn("本益比", got)        # ADR 的幣別不同，不能直接相除


    def test_unknown_dividends_are_not_reported_as_none(self):
        d = days(300)
        names = lambda paid: [c["name"] for c in fundamentals.profile([10.0 + i % 3 for i in range(300)], d, paid, "etf")["checks"]]
        self.assertNotIn("近一年配息", names(None))
        self.assertIn("近一年配息", names([]))


class Oddities(unittest.TestCase):
    def series(self, returns, n=700):
        d = days(n)
        closes = 100 * np.cumprod(1 + np.asarray(returns))
        return oddities.Series(d, closes, closes)

    def test_weekday_effect_is_found_and_noise_is_called_luck(self):
        rng = np.random.default_rng(1)
        noise = rng.normal(0, .01, 700)
        self.assertEqual(oddities.weekday(self.series(noise))["luck"], "多半是巧合")
        tilt = np.array([.02 if date.fromisoformat(d).weekday() == 1 else -.005 for d in days(700)])
        card = oddities.weekday(self.series(noise + tilt))
        self.assertTrue(card["title"].startswith("週二最賺"))
        self.assertEqual(card["luck"], "少見的規律")

    def test_lead_uses_the_previous_day_not_the_same_day(self):
        x = np.random.default_rng(2).normal(0, .01, 701)
        other = self.series(x[1:])
        follows = oddities.lead(self.series(x[:-1]), dict(甲=other))        # 今天等於對方昨天
        self.assertGreater(follows["chart"]["values"][0], .99)
        together = oddities.lead(self.series(x[1:]), dict(甲=other))        # 只有同一天相同，不該算預告
        self.assertLess(abs(together["chart"]["values"][0]), .2)
        self.assertEqual(together["title"], "沒有誰能預告它的隔天")

    def test_holding_value_includes_dividends(self):
        s = self.series([0.0] * 700)
        card = oddities.holding(s, [((date(2026, 12, 28) - timedelta(days=45)).isoformat(), 10.0)], "etf")
        self.assertEqual(len(card["chart"]["values"]), 24)
        self.assertAlmostEqual(card["chart"]["values"][0], 0)
        self.assertAlmostEqual(card["chart"]["values"][1], .1)

    def test_month_arithmetic(self):
        self.assertEqual(oddities.months_before(date(2026, 3, 31), 1), date(2026, 2, 28))
        self.assertEqual(oddities.months_before(date(2026, 1, 15), 13), date(2024, 12, 15))

    def test_full_moon(self):
        self.assertLess(abs(oddities.moon_age(date(2024, 12, 15)) - 14.77), 1)      # 2024-12-15 滿月
        age = oddities.moon_age(date(2024, 12, 30))                                 # 2024-12-30 新月
        self.assertLess(min(age, 29.53 - age), 1)


class Interface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_drag_is_not_a_click(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from finbaro.ui.desktop import Tile
        tile, clicks, moves = Tile(), [], []
        tile.clicked.connect(lambda: clicks.append(1))
        tile.moved.connect(moves.append)
        tile.show()
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
        self.assertEqual((len(clicks), len(moves)), (1, 0))
        QTest.mousePress(tile, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
        QTest.mouseMove(tile, QPoint(90, 90))
        QTest.mouseRelease(tile, Qt.MouseButton.LeftButton, pos=QPoint(50, 50))
        self.assertEqual((len(clicks), len(moves)), (1, 1))


    def window(self, watch):
        """接上假引擎的完整視窗。"""
        from types import SimpleNamespace
        from finbaro.ui.window import MainWindow
        engine = mock.MagicMock()
        engine.watch = watch
        engine.catalog.find = lambda s: item(s, s, s, "stock", "US")
        engine.search = lambda text: [item(s, s, s, "stock", "US") for s in "XYZ"]
        engine.quotes = SimpleNamespace(latest={})
        engine.report = lambda s: None
        engine.set_watch = lambda order: setattr(engine, "watch", order)
        window = MainWindow(engine)
        window.show()
        self.app.processEvents()
        return window, engine

    def test_watchlist_is_sorted_by_dragging(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        window, engine = self.window(list("ABCD"))
        view, left = window.list.viewport(), Qt.MouseButton.LeftButton
        opened = []
        window.open = lambda entry: opened.append(entry["symbol"])
        at = lambda i: window.list.visualItemRect(window.list.item(i)).center()

        def drag(a, b):
            QTest.mousePress(view, left, pos=at(a))
            for k in range(1, 9):
                QTest.mouseMove(view, at(a) + (b - at(a)) * k / 8)
            QTest.mouseRelease(view, left, pos=b)
        drag(0, at(2))
        self.assertEqual((engine.watch, window._order(), opened), (list("BCAD"), list("BCAD"), []))
        drag(3, QPoint(20, -30))        # 拖出上緣就是第一個，拖到空白處就是最後一個
        self.assertEqual(engine.watch, list("DBCA"))
        drag(0, QPoint(20, view.height() + 40))
        self.assertEqual(engine.watch, list("BCAD"))
        QTest.mouseClick(view, left, pos=at(1))
        self.assertEqual(opened, ["C"])                 # 點一下仍是開啟
        window.search.setText("x")
        drag(0, at(2))
        self.assertEqual((window._order(), engine.watch), (list("XYZ"), list("BCAD")))
        window.search.clear()
        self.assertEqual(window._order(), list("BCAD"))
        engine.watch = list("BCADE")                    # 新加入的要出現
        window.show_watch()
        self.assertEqual(window._order(), list("BCADE"))
        window.close()

    def test_price_and_change_in_the_watchlist(self):
        from finbaro.ui import theme
        from finbaro.ui.window import newest
        report = dict(date="2026-12-28", close=110.0, change=.1)
        now, before, live = newest(report, None)
        self.assertEqual((now, round(before, 6), live), (110, 100, False))
        old, new = (dict(time=t, price=120.0, prev=110.0) for t in ("2026-12-28T13:30:00+08:00", "2026-12-29T10:00:00+08:00"))
        self.assertFalse(newest(report, old)[2])
        self.assertEqual(newest(report, new), (120, 110, True))
        self.assertEqual(newest(None, new), (120, 110, True))
        self.assertIsNone(newest(None, None))
        self.assertEqual([theme.points(*v) for v in ((123.4, 28000), (-1234.5, 28000), (-1.5, 200), (.012, .5), (-.001, 200), (0, 200))],
                         ["+123", "-1,234", "-1.50", "+0.0120", "0.00", "0.00"])

    def test_verdict_only_praises_what_beats_an_unchanged_price(self):
        from finbaro.ui import theme
        h = lambda skill, step=1, count=249: dict(skill=skill, step=step, count=count, right=.56)
        self.assertEqual([theme.verdict(h(s)) for s in (.124, .004, 0, -.03, None)],
                         ["比不變準 12%", "參考價值低", "參考價值低", "參考價值低", "成績不足"])
        self.assertEqual(theme.verdict(h(.2, 63, 125)), "樣本太少")
        self.assertEqual(theme.verdict(h(.05, 21, 209)), "比不變準 5%")
        self.assertEqual(theme.record(h(.1)), "近一年 249 次預測，方向對 56%")

    def test_scores_are_explained_for_every_period(self):
        window, engine = self.window(["X"])
        entry = item("X", "X", "X", "stock", "US")
        d, closes = days(700), [100 + i % 8 for i in range(700)]
        made = {(m, d[i]): path(v) for i in origins(700) for m, v in (("holt", 1.01), ("esn", .97), ("lstm+", 1.02))}
        engine.catalog.find = lambda s: entry
        window.open("X")
        for rows, word in ((made, "價格不變"), ({k: v for k, v in made.items() if k[1] == d[-1]}, "滿 60 天才會顯示")):
            report = forecast.build_report(entry, closes, d, rows)
            window.show_report(report)
            for i in range(6):
                window._choose(i)
                self.assertIn(word, window.why.text())
                self.assertFalse(window.cards[i].grab().isNull())

    def test_past_forecasts_are_drawn_for_every_period(self):
        from finbaro.ui.chart import ForecastChart
        d, closes = days(700), [100 + i % 7 for i in range(700)]
        made = {(m, d[i]): path(v) for i in origins(700)
                for m, v in zip(("chronos", "rnn", "esn", "holt"), (1.01, .97, 1.04, .9))}
        chart = ForecastChart()
        chart.resize(800, 320)
        report = forecast.build_report(item("X", "X", "X", "stock", "TW"), closes, d, made)
        for i, step in enumerate(forecast.STEPS):
            chart.show_report(report, i)
            chart.show_past([])
            plain = chart.grab().toImage()
            chart.show_past([forecast.past_lines(closes, d, made, s) for s in forecast.STEPS])
            self.assertGreaterEqual(len([1 for row in chart.past[i] if row[0] in d[-chart.visible_count:]]), 15, step)
            self.assertNotEqual(chart.grab().toImage(), plain)
            for at in range(60, 800, 40):
                chart.cursor_x = at
                self.assertFalse(chart.grab().isNull())
        # 對照線是 step 天前的收盤，灰線有資料時才畫
        chart.show_bars([(a, c, c, c, c, 0) for a, c in zip(d, closes)])
        lines = []          # 只留座標，留住畫筆會讓 Qt 中止
        with mock.patch.object(chart, "_curve", lambda _p, points, *_: lines.append(list(points))):
            for i, step in enumerate(forecast.STEPS):
                chart.show_report(report, i)
                chart.show_past([forecast.past_lines(closes, d, made, s) for s in forecast.STEPS])
                lines.clear()
                chart.grab()
                rows = [r for r in chart.past[i] if r[0] in d[-chart.visible_count:]]
                flat = [closes[d.index(r[0]) - step] for r in rows]
                self.assertEqual([len(line) for line in lines[:4]], [len(rows)] * 4)
                # 畫面座標與價格成直線關係，斜率為負，就代表每一點都畫在對的高度
                ys = [y for _, y in lines[3]]
                slope, base = np.polyfit(flat, ys, 1)
                self.assertLess(slope, 0)
                self.assertTrue(np.allclose(np.array(flat) * slope + base, ys))
        chart.show_report(dict(report, entry=item("Y", "Y", "Y", "stock", "TW")), 0)
        self.assertEqual(chart.past, [])                # 換商品時不留前一個的線

    def test_terms_are_asked_once_and_can_be_declined(self):
        from PySide6.QtCore import QTimer
        from finbaro.ui import terms
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "x.db")
            chosen = settings.Settings(store)
            def answer(button):
                QTimer.singleShot(0, lambda: getattr(self.app.activeModalWidget(), button).click())
                return terms.agreed(chosen)
            self.assertFalse(answer("no"))
            self.assertEqual(chosen["terms"], 0)
            self.assertTrue(answer("yes"))
            with mock.patch.object(terms, "Terms", side_effect=AssertionError("不該再問")):
                self.assertTrue(terms.agreed(chosen))
            with mock.patch.object(terms, "VERSION", terms.VERSION + 1):       # 內容改版要重新同意
                self.assertFalse(answer("no"))
            store.close()

    def test_peek_heads_follow_the_calendar(self):
        from finbaro.ui.desktop import Peek, Tile
        today = datetime.now().date()
        def row(market, *ahead):
            days = [dict(target=(today + timedelta(days=d)).isoformat()) for d in ahead]
            return item(market, market, market, "index", market), dict(entry=dict(market=market), horizons=days)
        peek = Peek(Tile())
        peek.rows = [row("TW", 1, 2)]
        self.assertEqual(peek.heads()[:3], ("明日", "後天", "3天"))
        peek.rows = [row("TW", 1, 2), row("US", 0, 1), (item("X", "X", "X", "stock", "US"), None)]
        self.assertEqual(peek.heads()[:3], ("1天", "2天", "3天"))

    def test_tile_takes_turns_but_waits_while_open(self):
        from finbaro.ui.desktop import STAY, Tile
        tile = Tile()
        self.assertEqual((STAY, tile.turn.interval(), tile.turn.isActive()), (60000, 60000, True))
        tile.set_rows([(item(s, s, s, "stock", "US"), None) for s in "ABC"])
        order = [tile.symbol]
        for _ in range(3):
            tile.advance()
            order.append(tile.symbol)
        self.assertEqual("".join(order), "ABCA")
        tile.hold = lambda: True
        tile.advance()
        self.assertEqual(tile.symbol, "A")
        tile.set_rows([(item("B", "B", "B", "stock", "US"), None)])       # 正在顯示的被移除
        self.assertEqual(tile.symbol, "B")

    def test_weekly_and_monthly_candles(self):
        from finbaro.ui.chart import average, resample
        rows = [("2026-12-24", 10, 12, 9, 11, 5), ("2026-12-28", 11, 15, 10, 14, 6), ("2026-12-29", 14, 14, 8, 9, 7), ("2027-01-04", 9, 10, 9, 10, 1)]
        self.assertEqual(resample(rows, "week")[1], ("2026-12-29", 11, 15, 8, 9, 13))
        self.assertEqual([r[0] for r in resample(rows, "month")], ["2026-12-29", "2027-01-04"])
        self.assertEqual(average([1, 2, 3, 4], 3), [None, None, 2, 3])
        self.assertEqual(average([1, 2], 5), [None, None])

    def test_wheel_zoom_stays_in_range(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from finbaro.ui.chart import ForecastChart
        d = days(700)
        made = {("holt", d[i]): path(1.01) for i in origins(700)}
        closes = [100 + i % 7 for i in range(700)]
        chart = ForecastChart()
        chart.resize(700, 300)
        chart.show_report(forecast.build_report(item("X", "X", "X", "stock", "TW"), closes, d, made), 0)
        chart.show_bars([(a, c, c + 1, c - 1, c, 10) for a, c in zip(d, closes)])

        def wheel(delta, times):
            for _ in range(times):
                chart.wheelEvent(QWheelEvent(QPointF(300, 100), QPointF(300, 100), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                                             Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
                self.assertFalse(chart.grab().isNull())
            return chart.visible_count
        self.assertLess(wheel(120, 1), 30)
        self.assertEqual(wheel(120, 30), 10)
        self.assertEqual(wheel(-120, 40), 700)
        for mode in ("day", "week", "month"):
            chart.set_mode(mode)
            self.assertGreaterEqual(wheel(120, 20), 10)


    def test_forecast_shows_several_future_days(self):
        from finbaro.ui.chart import ForecastChart, forecast_points
        self.assertEqual(forecast_points("holt", 63, 10, 1, 24), list(range(1, 11)))
        self.assertEqual(forecast_points("chronos+", 63, 63, 63, 4), [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 63])
        self.assertEqual(forecast_points("lstm+", 63, 10, 1, 24), [1, 2, 3, 5, 10])        # 內插的日子不標
        self.assertEqual(forecast_points("rnn", 90, 10, 7, 24), [1, 2, 3, 5, 7, 10])       # 所選期間一定保留
        for market, long in (("TW", 63), ("7D", 90)):
            d = days(700)
            made = {("holt", d[i]): [[.99, 1.01, 1.03]] * long for i in origins(700, market)}
            report = forecast.build_report(item("X", "X", "X", "stock", market), [100 + i % 7 for i in range(700)], d, made)
            chart = ForecastChart()
            for width in (420, 900):
                chart.resize(width, 300)
                for i in range(6):
                    chart.show_report(report, i)
                    for at in range(60, width, 40):       # 游標移過每個區段都不能出錯
                        chart.cursor_x = at
                        self.assertFalse(chart.grab().isNull())


if __name__ == "__main__":
    unittest.main()
