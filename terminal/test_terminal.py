"""Kør: python3 -m unittest test_terminal   (ingen netadgang nødvendig)"""
import math
import unittest
from datetime import datetime, timezone
from unittest import mock

import research as r
import server
import sources as s

DAYS = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"]


def utc(x):
    return r.parse_utc(x)


class Entry(unittest.TestCase):
    def test_after_close_enters_next_trading_day(self):
        self.assertEqual(DAYS[r.entry_index(DAYS, utc("2026-12-22T21:15:29.000Z"))], "2026-12-23")

    def test_before_open_and_intraday_enter_same_day(self):
        self.assertEqual(DAYS[r.entry_index(DAYS, utc("2026-12-22T11:30:00Z"))], "2026-12-22")
        self.assertEqual(DAYS[r.entry_index(DAYS, utc("2026-12-22T20:59:00Z"))], "2026-12-22")

    def test_exactly_at_close_is_too_late(self):
        self.assertEqual(DAYS[r.entry_index(DAYS, utc("2026-12-22T21:00:00Z"))], "2026-12-23")

    def test_summer_time(self):
        d = ["2026-07-01", "2026-07-02", "2026-07-06"]
        self.assertEqual(d[r.entry_index(d, utc("2026-07-02T20:05:00Z"))], "2026-07-06")

    def test_outside_price_history(self):
        self.assertIsNone(r.entry_index(DAYS, utc("2022-02-01T12:00:00Z")))
        self.assertIsNone(r.entry_index(DAYS, utc("2026-12-28T22:00:00Z")))


class Drift(unittest.TestCase):
    def test_excess_and_unreached_horizon(self):
        stock = dict(zip(DAYS, [100, 100, 80, 76, 72]))
        bench = dict(zip(DAYS, [50, 50, 50, 51, 50]))
        day, d = r.drift(stock, bench, utc("2026-12-22T21:15:00Z"), (1, 2, 5))
        self.assertEqual(day, "2026-12-23")
        self.assertAlmostEqual(d[1], -0.05 - 0.02)
        self.assertAlmostEqual(d[2], -0.10)
        self.assertIsNone(d[5])
        self.assertAlmostEqual(r.reaction(stock, bench, utc("2026-12-22T21:15:00Z")), -0.20)

    def test_direction_and_cost(self):
        ev = [{"entry": "2026-01-05", "surprise": x, "d": {"5": -0.03}} for x in (-0.2, 0.2, 0.05)]
        got = [round(v, 6) for _, v in r.signed(ev, 5)]
        self.assertEqual(got, [0.028, -0.032])


class Report(unittest.TestCase):
    END = datetime(2025, 12, 31, tzinfo=timezone.utc)

    def f(self, day, form="8-K", items="2.02,9.01"):
        return {"accepted": day + "T21:00:00Z", "form": form, "items": items}

    def test_skips_preannouncement(self):
        got = r.pick_report([self.f("2026-01-12"), self.f("2026-02-04"), self.f("2026-02-05", "10-Q", ""),
                             self.f("2026-03-10")], self.END)
        self.assertEqual(got.date().isoformat(), "2026-02-04")

    def test_requires_item_202(self):
        self.assertIsNone(r.pick_report([self.f("2026-02-04", items="8.01")], self.END))


class Stats(unittest.TestCase):
    def test_same_week_signals_do_not_inflate_t(self):
        rows = [("2026-02-02", .05)] * 20 + [("2026-02-09", -.01)] * 20 + [("2026-02-16", .02)] * 20
        x = r.stats(rows)
        self.assertGreater(x["t"], 5)
        self.assertLess(x["t_cluster"], 2)

    def test_power(self):
        self.assertAlmostEqual(r.power(0, .1, 50), 0.02275, 4)
        self.assertAlmostEqual(r.power(.01, .1, r.needed(.01, .1)), .8, 2)


class Api(unittest.TestCase):
    def test_bad_symbol_and_unknown_route(self):
        self.assertEqual(server.call("chart", {"s": "../X"})[0], 502)
        self.assertEqual(server.call("nope", {})[0], 404)

    def test_chart_adjusts_and_skips_holes(self):
        fake = {"chart": {"result": [{"meta": {"gmtoffset": -18000}, "timestamp": [1798036200, 1798122600], "indicators": {
            "quote": [{"open": [10, None], "high": [12, None], "low": [8, None], "close": [10, None], "volume": [5, None]}],
            "adjclose": [{"adjclose": [5, None]}]}}]}}
        with mock.patch.object(s, "yahoo", return_value=fake):
            b = s.chart("TESTX", "1y", "1d")["bars"]
        self.assertEqual(len(b), 1)
        self.assertTrue(math.isclose(b[0]["h"], 6) and b[0]["raw"] == 10)

    def test_revenue_prefers_income_statement(self):
        ts = {"timeseries": {"result": [{"meta": {"type": ["annual" + k]}, "annual" + k: [
            {"asOfDate": "2025-12-31", "reportedValue": {"raw": v}}]} for k, v in (("GrossProfit", 70), ("CostOfRevenue", 30))]}}
        for inc, want in (([{"endDate": 1767139200, "totalRevenue": 101}], 101), ([], 100)):
            s._cache.clear()
            with mock.patch.object(s, "yahoo", return_value=ts), mock.patch.object(
                    s, "summary", return_value={"incomeStatementHistory": {"incomeStatementHistory": inc}}):
                self.assertEqual(s.fundamentals("TESTX")["rows"][1]["v"], [want])
        s._cache.clear()


if __name__ == "__main__":
    unittest.main()
