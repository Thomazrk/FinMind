"""Kør: python3 -m unittest test_terminal   (ingen netadgang nødvendig)"""
import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import analyst as an
import blend
import dk_drift as dk
import index_drift as ix
import insider as ins
import insider_open as io_
import momentum as mo
import nordic_drift as nd
import nordic_momentum as nm
import orb
import paper_d as pd_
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


class Insider(unittest.TestCase):
    def b(self, day, who, pub, value=20_000):
        return {"day": day, "who": who, "pub": pub and pub + "T22:00:00Z", "value": value}

    def test_cluster_visible_only_after_second_disclosure(self):
        got = ins.signals([self.b("2026-03-02", "A", "2026-03-10"), self.b("2026-03-05", "B", "2026-03-06")])
        self.assertEqual([g["pub"][:10] for g in got], ["2026-03-10"])

    def test_same_person_small_far_or_undated_is_no_cluster(self):
        a = self.b("2026-03-02", "A", "2026-03-03")
        for other in (self.b("2026-03-05", "A", "2026-03-06"), self.b("2026-03-05", "B", "2026-03-06", 5_000),
                      self.b("2026-05-05", "B", "2026-05-06"), self.b("2026-03-05", "B", None)):
            self.assertEqual(ins.signals([a, other]), [])

    def test_pause(self):
        rows = [self.b("2026-03-02", "A", "2026-03-03"), self.b("2026-03-03", "B", "2026-03-04"),
                self.b("2026-03-20", "C", "2026-03-21")]
        self.assertEqual(len(ins.signals(rows)), 1)

    def test_disclosure_uses_latest_match_and_never_guesses(self):
        f = [{"report": "2026-03-02", "accepted": "2026-03-03T21:00:00Z"},
             {"report": "2026-03-02", "accepted": "2026-03-04T21:00:00Z"},
             {"report": "2026-02-01", "accepted": "2026-03-05T21:00:00Z"}]
        self.assertEqual(ins.disclosed("2026-03-02", f), "2026-03-04T21:00:00Z")
        self.assertIsNone(ins.disclosed("2026-06-01", f))

    def test_purchases_filters_awards_and_pure_owners(self):
        def t(text, rel, who="A"):
            return {"transactionText": text, "filerRelation": rel, "filerName": who, "startDate": 1772409600, "value": 6000}
        got = ins.purchases([t("Purchase at price 1", "Director"), t("Purchase at price 2", "Director"),
                             t("Stock Award(Grant)", "Director", "B"),
                             t("Purchase at price 1", "Beneficial Owner of more than 10% of a Class of Security", "C")])
        self.assertEqual([(g["who"], g["value"]) for g in got], [("A", 12000)])

    def test_control_removes_common_rebound(self):
        days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in range(1, 29)]
        flat = {d: 100.0 for d in days}
        reb = {d: (100.0 if i < 100 else 60.0 if i < 135 else 90.0) for i, d in enumerate(days)}
        cut = days[125]
        stocks = {"SPY": {"fund": None, "px": flat}, **{f"P{i}": {"fund": "SPY", "px": reb, "buys": []} for i in range(5)},
                  "X": {"fund": "SPY", "px": reb, "buys": [self.b(cut, "A", cut), self.b(cut, "B", cut)]}}
        x = ins.evaluate(stocks)[0]
        self.assertAlmostEqual(x["idx60"], .5 - ins.COST)
        self.assertAlmostEqual(x["ctl60"], -ins.COST)


class InsiderOpen(unittest.TestCase):
    def test_first_open_strictly_after(self):
        for pub, want in (("2026-12-22T14:29:00Z", "2026-12-22"), ("2026-12-22T14:30:00Z", "2026-12-23"),
                          ("2026-12-22T22:00:00Z", "2026-12-23"), ("2026-12-24T22:00:00Z", "2026-12-28")):
            self.assertEqual(DAYS[io_.open_index(DAYS, utc(pub))], want)

    def test_gap_is_not_counted_as_gain(self):
        flat = {d: [100, 100] for d in DAYS}
        x = {**flat, "2026-12-23": [110, 111.1]}
        b = [{"day": "2026-12-21", "who": w, "pub": "2026-12-22T22:00:00Z", "value": 20_000} for w in "AB"]
        got = io_.evaluate({"SPY": {"fund": None}, "X": {"fund": "SPY", "buys": b}}, {"SPY": flat, "X": x})[0]
        self.assertAlmostEqual(got["gap"], .10)
        self.assertAlmostEqual(got["idx"], .01 - .002)
        self.assertIsNone(got["ctl"])


class DkDrift(unittest.TestCase):
    def market(self, path):
        days = [(datetime(2020, 1, 1) + timedelta(i)).date().isoformat() for i in range(200)]
        px = {f"BIG{i}": {d: [100, 9e6] for d in days} for i in range(25)}
        px.update({f"S{i}": {d: [100, 2e5] for d in days} for i in range(8)})
        px["X"] = {d: [path(i), 2e5] for i, d in enumerate(days)}
        px["TYND"] = {d: [100, 1e3] for d in days}
        return dk.Market(px), days

    def test_enters_day_after_reaction_and_ignores_the_jump(self):
        m, days = self.market(lambda i: 100 if i < 100 else 110 if i < 102 else 121)
        for hour, day in ((8, 100), (18, 99)):
            x = dk.evaluate(m, [("X", datetime.fromisoformat(days[day]).replace(hour=hour))])[0]
            self.assertEqual(x["entry"], days[101])
            self.assertAlmostEqual(x["react"], .10)
            self.assertAlmostEqual(x[60], .10)

    def test_groups_exclude_large_and_illiquid(self):
        m, _ = self.market(lambda i: 100)
        big, small = m.groups(100)
        self.assertEqual((len(big), len(small)), (25, 9))
        self.assertNotIn("TYND", small)

    def test_duplicate_reports_count_once(self):
        rep = [{"co": "A", "t": t} for t in ("2020-02-01 08:00:00", "2020-02-01 08:01:00", "2020-02-10 09:00:00",
                                             "2020-05-01 08:00:00")]
        self.assertEqual([t.month for _, t in dk.events(rep, {"A": "X"})], [2, 5])


class Nordic(unittest.TestCase):
    def test_verdict_needs_every_condition(self):
        def res(mean, t=3, halves=(.01, .01)):
            return {"main": {"mean": mean, "t_cluster": t}, "halves": [{"mean": h} for h in halves]}
        good = [res(.01), res(.01)]
        self.assertEqual(nd.verdict(res(.02), good), "BESTÅET")
        for both, parts in ((res(.02, 1.9), good), (res(.02, 3, (.05, -.01)), good), (res(.02), [res(.03), res(-.01)])):
            self.assertEqual(nd.verdict(both, parts), "DUMPET")


class IndexRemoval(unittest.TestCase):
    def test_entry_is_after_forced_sale_and_bad_tickers_are_missing(self):
        days = [(datetime(2024, 1, 1) + timedelta(n)).date().isoformat() for n in range(200)]
        flat = {"name": "Fund", "px": {d: [100, 1] for d in days}}
        jump = {"name": "Alpha Corp", "px": {d: [50 if n < 30 else 40 if n == 30 else 44, 9 if n == 29 else 1]
                                             for n, d in enumerate(days)}}
        ev = [{"symbol": k, "name": n, "date": days[30]} for k, n in (("A", "Alpha"), ("B", "Beta"), ("C", "Gone"))]
        rows, missing = ix.evaluate(ev, {"IWC": flat, "IJR": flat, "A": jump, "B": jump})
        self.assertEqual([x["symbol"] for x in missing], ["B", "C"])
        self.assertAlmostEqual(rows[0]["IWC"][60], .10)
        self.assertAlmostEqual(rows[0]["day0"], -.20)
        self.assertEqual(rows[0]["volume"], 9)


class Guidance(unittest.TestCase):
    def hit(self, adsh, kind):
        return {"_id": adsh + ":ex99.htm", "_source": {"file_type": "EX-99.1", "ciks": ["1"], "file_date": "2026-11-02",
                                                       "display_names": ["A CORP  (AAA)  (CIK 1)"]}, "kind": kind}

    def ask(self, url, *_):
        hits = []
        for adsh, kind, word in (("1-26-1", "op", "raises"), ("1-26-2", "op", "raises"), ("1-26-2", "ned", "lowers"),
                                 ("1-26-3", "ændret", "updates"), ("1-26-3", "ny", "provides"), ("1-26-4", "ny", "provides")):
            if f"%22{word}+guidance%22" in url:
                hits.append(self.hit(adsh, kind))
        return {"hits": {"hits": hits, "total": {"value": len(hits)}}}

    def test_direction_is_never_guessed(self):
        with mock.patch.object(s, "fetch_json", self.ask), mock.patch.object(s, "_sec_rate"):
            g = s.guidance("2026-11-01", "2026-11-07")
        self.assertEqual({k: v["way"] for k, v in g.items()},
                         {"1-26-1": "op", "1-26-2": "blandet", "1-26-3": "ændret", "1-26-4": "ny"})

    def test_incomplete_search_is_an_error(self):
        def down(url, *_):
            raise s.SourceError("HTTP 429")
        with mock.patch.object(s, "fetch_json", down), mock.patch.object(s, "_sec_rate"), self.assertRaises(s.SourceError):
            s.guidance("2026-11-01", "2026-11-08")


class Momentum(unittest.TestCase):
    def test_reads_only_first_table_and_picks_large_winners(self):
        row = ",".join(str(n) for n in range(25))
        port = mo.table(f"titel\n,a,b\n202001,{row}\n202002,{row.replace('24', '-99.99')}\n\nEqual\n202001,{row}\n")
        self.assertEqual(len(port), 2)
        x = mo.excess(port, {"202001": [.01, 0, 0, .002], "202002": [.01, 0, 0, .002]})
        self.assertEqual(list(x), ["202001"])
        self.assertAlmostEqual(x["202001"], (.19 + .24) / 2 - .012 - .0007)


class NordicMomentum(unittest.TestCase):
    def universe(self):
        start = datetime(2020, 1, 1)
        days = [(start + timedelta(n)).date().isoformat() for n in range(800)]
        px = {f"S{k:02}": {d: [100 * (1 + k / 1e5) ** n, 1e9 if k >= 20 else 1e7] for n, d in enumerate(days)} for k in range(30)}
        return nm.Universe({n: px for n in nm.MARKETS})

    def test_winners_are_bought_small_only_and_traded_a_day_late(self):
        u = self.universe()
        hold = u.hold(.8, .6)
        self.assertEqual({k for n, k in hold[12] if n == "dk"}, {"S16", "S17", "S18", "S19"})
        rows = nm.simulate(u, hold)
        self.assertTrue(all(x[1] > 0 for x in rows))
        self.assertEqual([x[4] for x in rows][1:], [0] * (len(rows) - 1))

    def test_future_prices_do_not_change_the_signal(self):
        u, v = self.universe(), self.universe()
        for m in v.m.values():
            for k in m.close:
                e = v.ends["dk"][15]
                m.close[k][e + 1:] = [1.0] * (len(m.close[k]) - e - 1)
        self.assertEqual(u.rank(15), v.rank(15))


class PaperD(unittest.TestCase):
    def test_books_before_the_trade_once_and_matches_simulation(self):
        full, log = NordicMomentum().universe(), {"signals": [], "periods": [], "spreads": []}
        px = {n: {k: {d: [c, 1e9 if k >= "S20" else 1e7] for d, c in zip(m.days, m.close[k])} for k in m.close} for n, m in full.m.items()}
        with mock.patch.object(pd_, "FIRST", "2021-03"):
            for day in ("2021-04-01", "2021-04-01", "2021-04-08", "2021-05-01", "2021-05-08", "2021-06-01", "2021-06-08", "2021-06-08"):
                u = nm.Universe({n: {k: {d: x for d, x in v.items() if d < day} for k, v in q.items()} for n, q in px.items()})
                pd_.step(log, u, px["dk"]["S00"], datetime.fromisoformat(day))
        self.assertEqual([(x["month"], x["late"]) for x in log["signals"]], [("2021-03", False), ("2021-04", False), ("2021-05", False)])
        hold = {full.months.index(x["month"]): {tuple(k) for k in x["hold"]} for x in log["signals"]}
        want = [x - 2 * c * nm.SIDE for _, x, _, _, c in nm.simulate(full, hold)][:2]
        for a, b in zip(log["periods"], want, strict=True):
            self.assertAlmostEqual(a["excess"], b)

    def test_verdict_is_final_and_log_is_sealed(self):
        p = [{"excess": -.003, "late": False}] * 24
        log = {"signals": [1], "periods": p, "spreads": []}
        self.assertIn("for lavt", pd_.verdict(log))
        log["periods"] = p + [{"excess": .5, "late": False}]
        self.assertIn("for lavt", pd_.verdict(log))
        self.assertEqual(pd_.verdict({"signals": [1], "periods": p[:23], "spreads": []}), "Kører")
        a = pd_.seal(log)
        log["sha"] = a
        self.assertEqual(pd_.seal(log), a)
        log["periods"][0]["excess"] = .01
        self.assertNotEqual(pd_.seal(log), a)


class Blend(unittest.TestCase):
    def test_alpha_ignores_pure_market_exposure(self):
        x = [math.sin(n) / 20 for n in range(120)]
        noise = [math.cos(n * 7) / 200 for n in range(120)]
        a = blend.alpha([.01 + 1.5 * v + e for v, e in zip(x, noise)], x)
        self.assertAlmostEqual(a["alpha_year"], .12, 2)
        self.assertAlmostEqual(a["beta"], 1.5, 1)
        self.assertLess(abs(blend.alpha([2 * v + e for v, e in zip(x, noise)], x)["t"]), 2)


class Analyst(unittest.TestCase):
    CO = {"OGS": "ONE Gas Inc.", "ONON": "ONE Holdings Corp", "AGCO": "AGCO Corporation"}

    def test_finds_reports_not_previews(self):
        titles = ["ONE Gas Announces Third Quarter 2026 Financial Results", "AGCO to Report Third Quarter Results", "AGCO declares dividend",
                  "AGCO Reports Third Quarter Results", "OneMain Reports Third Quarter Results"]
        items = [{"title": x, "url": str(i), "published": str(i)} for i, x in enumerate(titles)]
        self.assertEqual({x["symbol"]: x["url"] for x in an.find(items, self.CO, set())}, {"OGS": "0", "AGCO": "3"})
        self.assertEqual(len(an.find(items, self.CO, {"0"})), 1)
        self.assertTrue(an.is_report("AGCO Reports Third Quarter Results and Declares Dividend"))
        self.assertFalse(an.is_report("AGCO Announces Quarterly Dividend"))

    def book(self, decision, minutes=5):
        now = datetime(2027, 1, 20, 17, tzinfo=timezone.utc)
        case = {"symbol": "AGCO", "title": "x", "url": "u", "published": "p", "surprise": .2, "analysts": 3}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cases.json").write_text(json.dumps({"prepared": now.isoformat(), "all": ["u", "v"], "cases": [case]}))
            (Path(d) / "decisions.json").write_text(json.dumps({"AGCO": decision}))
            log = {"cases": [], "skipped": []}
            an.book(log, Path(d), "m", now + timedelta(minutes=minutes))
            return log

    def test_books_only_consistent_and_fresh_decisions(self):
        good = {"side": "SHORT", "chance": 40, "why": "engangspost"}
        self.assertEqual(self.book(good)["skipped"], ["v"])
        for bad, m in (({**good, "chance": 60}, 5), ({**good, "side": "KØB"}, 5), ({**good, "why": " "}, 5), (good, 200)):
            with self.assertRaises(SystemExit):
                self.book(bad, m)

    def test_settles_from_first_close_after_booking_and_ignores_live_price(self):
        days = [(datetime(2027, 1, 1) + timedelta(n)).date().isoformat() for n in range(60)]
        px = {"AGCO": {d: 100 - max(0, n - 19) for n, d in enumerate(days)}, "MDY": {d: 50 for d in days}}
        log = self.book({"side": "SHORT", "chance": 40, "why": "x"})
        an.settle(log, datetime(2027, 1, 25, 17, tzinfo=timezone.utc), px.get)
        self.assertEqual((log["cases"][0]["entry"], log["cases"][0]["5"]), ("2027-01-20", None))
        an.settle(log, datetime(2027, 2, 25, 17, tzinfo=timezone.utc), px.get)
        self.assertAlmostEqual(an.result(log["cases"])["mean"], .20 - .002)
        self.assertAlmostEqual(an.eps_rule(log["cases"])["mean"], -.20 - .002)

    def test_verdict_falls_once_at_goal(self):
        x = [{"side": "LONG", "20": .02 + n % 3 / 100, "entry": f"2027-{n // 28 + 1:02}-{n % 28 + 1:02}", "surprise": -.2} for n in range(101)]
        self.assertEqual(an.judge({"cases": x[:99]}), "Kører")
        log = {"cases": x[:100]}
        self.assertEqual(an.judge(log), "BESTÅET")
        log["cases"] = [{**q, "20": -q["20"]} for q in x]
        self.assertEqual(an.judge(log), "BESTÅET")
        self.assertEqual(an.judge({"cases": [{**q, "20": -q["20"]} for q in x]}), "STOPPET: gav tab")
        self.assertEqual(an.judge({"cases": [{**x[0], "20": None}] + x}), "Kører")


class Orb(unittest.TestCase):
    def day(self, *after):
        flat = [(100, 101, 99, 100)] * 3 + [(100, 102, 100, 102)]
        return flat + list(after) + [(102, 102.5, 101.5, 102)] * (78 - 4 - len(after))

    def test_breakout_rule(self):
        self.assertIsNone(orb.trade([(100, 101, 99, 100)] * 78))
        self.assertEqual(orb.trade(self.day())[1:], (3, 76, "luk"))
        x = orb.trade(self.day((102, 104, 102, 104)))
        self.assertEqual(x[3], "mål")
        self.assertAlmostEqual(x[0], 2 / 102)
        self.assertEqual(orb.trade(self.day((102, 105, 99, 104)))[3], "stop")  # begge i samme bar
        self.assertAlmostEqual(orb.trade(self.day((98, 98, 97, 98)))[0], -4 / 102)  # gab gennem stoppet

    def test_short_mirrors_long(self):
        down = [(200 - o, 200 - lo, 200 - h, 200 - c) for o, h, lo, c in self.day((102, 104, 102, 104))]
        x = orb.trade(down, -1)
        self.assertEqual(x[3], "mål")
        self.assertAlmostEqual(x[0], 2 / 98)


if __name__ == "__main__":
    unittest.main()
