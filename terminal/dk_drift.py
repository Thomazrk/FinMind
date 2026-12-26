"""Screening: fortsætter små danske aktier i samme retning efter et stærkt modtaget regnskab?
Regel og aktieliste (dk_universe.json) er låst og committet før kurshistorikken blev hentet.

    python3 dk_drift.py collect   # ca. 2 min
    python3 dk_drift.py report

REGEL (låst)
- Begivenheder: års-, halvårs- og kvartalsrapporter på Nasdaq CNS, København, fra 2012. Samme selskab inden for
  20 dage tæller én gang (første meddelelse), så sprogversioner og gentagelser ikke dobbelttælles.
- Små aktier, afgjort på dagen: uden for de 25 mest omsatte (median af de 60 forudgående dage) og mindst
  100.000 kr. i median daglig omsætning.
- Reaktion: første luk efter offentliggørelsen mod sidste luk før, minus gennemsnittet af de øvrige små aktier.
  Meddelelser efter 16:30 hører til næste handelsdag.
- Signal: reaktion på mindst +5 %. Kun køb.
- Indgang ved luk DAGEN EFTER reaktionsdagen, så reaktionen er kendt. Kræver handel i aktien den dag.
- Hovedmål: 60 handelsdage mod ligevægtet gennemsnit af de øvrige små aktier, minus 1,00 % i samlet omkostning.
- BESTÅET kræver alt: middel > 0, t > 2 klynget på måned, og middel > 0 både før og efter 1. juli 2019.
- Andre horisonter, tærskler, omkostninger og de store aktier er robusthed og kan ikke redde et dumpet hovedmål.

BIAS: Yahoo mangler de fleste afnoterede selskaber (opkøbte som konkursramte). Sammenligningsgruppen har samme
skævhed. CNS har én tidsangivelse pr. meddelelse; en tidligere pressemeddelelse ses ikke.
"""
import json
import statistics as st
import sys
from datetime import datetime, timedelta
from pathlib import Path

import insider as n
import research as r
import sources as s

HORIZONS, MAIN, COST, MOVE, FLOOR, TOP, LOOK, SPLIT = (5, 20, 60, 120), 60, .01, .05, 100_000, 25, 60, "2019-07-01"
UNIVERSE = Path(__file__).parent / "dk_universe.json"


def prices(sym):
    d = s.yahoo("/v8/finance/chart/" + sym, crumb=False, period1=1306886400, period2=1798243200, interval="1d")
    x = (d["chart"]["result"] or [{}])[0]
    if not x.get("timestamp") or not x["indicators"].get("adjclose"):
        raise s.SourceError("ingen justerede kurser")
    q, adj, off = x["indicators"]["quote"][0], x["indicators"]["adjclose"][0]["adjclose"], x["meta"].get("gmtoffset", 0)
    return {datetime.fromtimestamp(t + off, r.timezone.utc).date().isoformat(): [a, c * (v or 0)]
            for t, a, c, v in zip(x["timestamp"], adj, q["close"], q["volume"]) if a and c}


def collect():
    s._yahoo_rate = s.Throttle(2)
    syms = sorted(set(json.loads(UNIVERSE.read_text()).values()))
    ok, bad = s.many({k: (lambda k=k: prices(k)) for k in syms})
    (r.DATA / "dk-prices.json").write_text(json.dumps(ok))
    print("kurser", len(ok), "fejl", bad)


def events(reports, universe):
    """Første rapport pr. selskab i hvert 20-dages vindue."""
    out, last = [], {}
    for x in sorted(reports, key=lambda x: x["t"]):
        k, t = universe.get(x["co"]), datetime.fromisoformat(x["t"])
        if k and (k not in last or t - last[k] > timedelta(20)):
            out.append((k, t))
        if k:
            last[k] = t
    return out


class Market:
    def __init__(self, px, floor=FLOOR):
        self.floor = floor
        count = {}
        for v in px.values():
            for d in v:
                count[d] = count.get(d, 0) + 1
        self.days = sorted(d for d, c in count.items() if c >= max(2, len(px) * .2))
        self.close, self.turn, self._mem, self._ret = {}, {}, {}, {}
        for k, v in px.items():
            c, last = [], None
            for d in self.days:
                last = v[d][0] if d in v else last
                c.append(last)
            self.close[k], self.turn[k] = c, [v[d][1] if d in v else 0 for d in self.days]

    def groups(self, i):
        """(store, små) på dag i, ud fra omsætning før dag i."""
        if i not in self._mem:
            med = {k: st.median(t[i - LOOK:i]) for k, t in self.turn.items() if i >= LOOK and self.close[k][i - LOOK]}
            rank = sorted(med, key=lambda k: -med[k])
            self._mem[i] = set(rank[:TOP]), {k for k in rank[TOP:] if med[k] >= self.floor}
        return self._mem[i]

    def ret(self, k, a, b):
        c = self.close[k]
        return c[b] / c[a] - 1 if 0 <= a and b < len(c) and c[a] else None

    def excess(self, k, i, a, b, group):
        own = self.ret(k, a, b)
        rest = [q for p in self.groups(i)[group] if p != k and (q := self.ret(p, a, b)) is not None]
        return None if own is None or len(rest) < 5 else own - st.mean(rest)


def evaluate(m, ev, group=1, cutoff=(16, 30)):
    out = []
    for k, t in ev:
        d = t.date() if (t.hour, t.minute) < cutoff else t.date() + timedelta(1)
        e = r.bisect_left(m.days, d.isoformat())
        if k not in m.close or not LOOK < e < len(m.days) - 1 or k not in m.groups(e)[group] or not m.turn[k][e]:
            continue
        x = {"symbol": k, "entry": m.days[e + 1], "react": m.excess(k, e, e - 1, e, group),
             "calm": m.excess(k, e, e - 11, e - 10, group), "traded": bool(m.turn[k][e + 1])}
        for h in HORIZONS:
            x[h] = m.excess(k, e, e + 1, e + 1 + h, group)
        if x["react"] is not None:
            out.append(x)
    return out


def table(rows, h, move=MOVE, cost=COST, down=False):
    return n.monthly([(x["entry"], x[h] - cost) for x in rows if x[h] is not None and x["traded"]
                      and (x["react"] <= -move if down else x["react"] >= move)])


def report():
    uni = json.loads(UNIVERSE.read_text())
    ev = events(json.loads((r.DATA / "dk-reports.json").read_text()), uni)
    m = Market(json.loads((r.DATA / "dk-prices.json").read_text()))
    rows, large = evaluate(m, ev), evaluate(m, ev, 0)
    first, second = [x for x in rows if x["entry"] < SPLIT], [x for x in rows if x["entry"] >= SPLIT]
    calm = [abs(x["calm"]) for x in rows if x["calm"] is not None]
    out = {"events_all": len(ev), "events_small": len(rows), "companies": len({x["symbol"] for x in rows}),
           "span": [rows[0]["entry"], rows[-1]["entry"]], "small_group_now": len(m.groups(len(m.days) - 1)[1]),
           "control": {"report_day": st.mean(abs(x["react"]) for x in rows), "normal_day": st.mean(calm)},
           "main": table(rows, MAIN), "halves": [table(first, MAIN), table(second, MAIN)],
           "gross": table(rows, MAIN, cost=0), "horizons": {h: table(rows, h) for h in HORIZONS},
           "moves": {q: table(rows, MAIN, q) for q in (0, .03, .08, .10)}, "cost2": table(rows, MAIN, cost=.02),
           "down_gross": {h: table(rows, h, cost=0, down=True) for h in HORIZONS},
           "large_gross": {h: table(large, h, cost=0) for h in HORIZONS}}
    a, b, c = out["main"], *out["halves"]
    ok = a.get("mean", 0) > 0 and (a.get("t_cluster") or 0) > 2 and b.get("mean", 0) > 0 and c.get("mean", 0) > 0
    out["verdict"] = "BESTÅET" if ok else "DUMPET"
    (r.DATA / "dk-audit.json").write_text(json.dumps({**out, "rows": rows}, indent=1))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
