"""離線測試：python -m unittest discover tests。不需要網路、模型或顯示器。"""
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

from finbaro import forecast, fundamentals, llm, news, oddities, sessions  # noqa: E402
from finbaro.catalog import Catalog, _taiwan, _us, item  # noqa: E402
from finbaro.datafeed import parse_chart  # noqa: E402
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
        for i in forecast.needed_origins(700, "TW"):
            out[("timesfm", self.dates[i])], out[("chronos", self.dates[i])] = path(first), path(second)
        return out

    def test_origins_do_not_overlap_and_cover_five_trials(self):
        self.assertEqual(forecast.trial_offsets(21), [21, 42, 63, 84, 105])
        self.assertIn(699 - 315, forecast.needed_origins(700, "TW"))

    def test_scores_only_use_matured_targets(self):
        for step in forecast.STEPS:
            trials = forecast.score(self.closes, self.dates, self.both(1.01, .99), "timesfm", step)
            self.assertEqual(len(trials), 5)
            self.assertEqual(trials[0]["target"], self.dates[-1])

    def test_direction_wins_then_error(self):
        report = forecast.build_report(self.entry, self.closes, self.dates, self.both(1.01, .999))
        self.assertTrue(all(h["model"] == "timesfm" and h["hits"] == 5 and h["opposed"] for h in report["horizons"]))
        report = forecast.build_report(self.entry, self.closes, self.dates, self.both(1.5, 1.001))
        self.assertTrue(all(h["model"] == "chronos" and not h["opposed"] for h in report["horizons"]))

    def test_each_horizon_chooses_its_own_model(self):
        made = self.both(1.01, .99)
        for off in forecast.trial_offsets(63):
            key = self.dates[699 - off]
            made[("timesfm", key)], made[("chronos", key)] = path(.9), path(1.05)
        chosen = {h["label"]: h["model"] for h in
                  forecast.build_report(self.entry, self.closes, self.dates, made)["horizons"]}
        self.assertEqual((chosen["今日"], chosen["三個月"]), ("timesfm", "chronos"))

    def test_works_with_one_model(self):
        made = {k: v for k, v in self.both(1.01, .99).items() if k[0] == "chronos"}
        report = forecast.build_report(self.entry, self.closes, self.dates, made)
        self.assertTrue(all(h["model"] == "chronos" and not h["opposed"] for h in report["horizons"]))

    def test_weather(self):
        kinds = [forecast.weather(c, .01, 1)[0] for c in (.01, .001, 0, -.001, -.01)]
        self.assertEqual(kinds, ["sun", "partly", "cloud", "rain", "storm"])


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
        model = mock.Mock()
        model.exists.return_value, model.stat.return_value.st_size = True, 23 * 2 ** 30
        with mock.patch.object(llm, "MODEL", model), mock.patch.object(llm, "SERVERS", [sys.executable]), \
                mock.patch.object(llm, "gpu_free", return_value=6 * 2 ** 30), mock.patch.object(llm.subprocess, "Popen") as popen, \
                mock.patch.object(llm.psutil, "virtual_memory", return_value=mock.Mock(available=17 * 2 ** 30)):
            with self.assertRaises(llm.Unavailable):
                llm.LocalLLM()._start()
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

    def test_no_new_model_while_closing(self):
        brain = llm.LocalLLM()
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


if __name__ == "__main__":
    unittest.main()
