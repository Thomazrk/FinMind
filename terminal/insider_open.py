"""Screening: kan bevægelsen ved offentliggjorte insiderkøb nås? Låst og committet før åbningskurser blev hentet.

    python3 insider_open.py collect   # ca. 5 min, kræver data fra insider.py collect
    python3 insider_open.py report

REGEL (låst)
- Signaler: præcis dem fra insider.py, uændret.
- Køb ved første åbning (09:30 New York) strengt efter SEC's modtagelse. Sælg ved luk samme dag.
- Afkast åbning-til-luk minus indeksfondens åbning-til-luk samme dag, minus 0,20 %.
- BESTÅET kræver begge: middel > 0 med t > 2 mod indekset, og middel > 0 med t > 2 mod 5 kontrolaktier
  (samme indeks, nærmeste afkast over de 60 dage FØR købsdagen, intet eget signal inden for 60 dage). t klynges på måned.
- 0,40 % omkostning, delindeks og halvdele er robusthed og kan ikke redde et dumpet hovedmål.

BIAS: Idéen opstod på samme data, så BESTÅET giver kun ret til en forward-test. Yahoos åbning er første handel eller
auktion; den reelle spread ved åbning er ukendt. Kun nuværende indeksmedlemmer.
"""
import json
import statistics as st
import sys
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import insider as n
import research as r
import sources as s

COST = 0.0020


def open_index(days, accepted):
    """Første åbning strengt efter publicering."""
    et = accepted.astimezone(r.NY)
    day = et.date() if (et.hour, et.minute) < (9, 30) else et.date() + timedelta(days=1)
    i = bisect_left(days, day.isoformat())
    return i if 0 < i < len(days) else None


def collect():
    names = list(json.loads((r.DATA / "insider.json").read_text())["stocks"])

    def one(k):
        try:
            return {b["t"]: [b["o"], b["c"]] for b in s.chart(k, "2y")["bars"]}
        except s.SourceError:
            return {}
    with ThreadPoolExecutor(8) as ex:
        res = dict(zip(names, ex.map(one, names)))
    (r.DATA / "opens.json").write_text(json.dumps(res))


def evaluate(stocks, bars, cost=COST):
    days = list(bars["SPY"])
    sig = []
    for k, v in stocks.items():
        for x in n.signals(v.get("buys", [])) if v.get("fund") and bars.get(k) else []:
            i = open_index(days, r.parse_utc(x["pub"]))
            if i is not None:
                sig.append({**x, "symbol": k, "fund": v["fund"], "i": i, "entry": days[i]})
    busy = {}
    for x in sig:
        busy.setdefault(x["symbol"], []).append(x["i"])

    def intra(k, i):
        b = bars[k].get(days[i])
        return b[1] / b[0] - 1 if b and b[0] else None

    def span(k, a, b, field=1):
        p, q = bars[k].get(days[a]) if a >= 0 else None, bars[k].get(days[b])
        return q[field] / p[1] - 1 if p and q and p[1] else None
    for x in sig:
        k, i, f = x["symbol"], x["i"], x["fund"]
        own, idx = intra(k, i), intra(f, i)
        x["idx"] = None if own is None or idx is None else own - idx - cost
        gap, g0 = span(k, i - 1, i, 0), span(f, i - 1, i, 0)
        x["gap"] = None if gap is None or g0 is None else gap - g0
        prior, pool = span(k, i - 1 - n.LOOKBACK, i - 1), []
        if prior is not None:
            pool = [(abs(q - prior), p) for p, v in stocks.items() if v.get("fund") == f and bars.get(p)
                    and not any(abs(j - i) <= n.LOOKBACK for j in busy.get(p, []))
                    and (q := span(p, i - 1 - n.LOOKBACK, i - 1)) is not None]
        pr = [q for _, p in sorted(pool)[:n.PEERS] if (q := intra(p, i)) is not None]
        x["ctl"] = None if own is None or len(pr) < 3 else own - st.mean(pr) - cost
    return sig


def table(sig, k):
    return n.monthly([(x["entry"], x[k]) for x in sig if x[k] is not None])


def report():
    stocks = json.loads((r.DATA / "insider.json").read_text())["stocks"]
    bars = json.loads((r.DATA / "opens.json").read_text())
    sig, dear = evaluate(stocks, bars), evaluate(stocks, bars, .004)
    mid = sorted(x["entry"] for x in sig)[len(sig) // 2]
    out = {"signals": len(sig), "main": {k: table(sig, k) for k in ("idx", "ctl")}, "gap_before_open": table(sig, "gap"),
           "cost_040": {k: table(dear, k) for k in ("idx", "ctl")},
           "funds": {f: {k: table([x for x in sig if x["fund"] == f], k) for k in ("idx", "ctl")} for f in n.FUNDS},
           "halves": {"split": mid, "first": table([x for x in sig if x["entry"] < mid], "idx"),
                      "second": table([x for x in sig if x["entry"] >= mid], "idx")}}
    ok = all((m.get("mean") or 0) > 0 and (m.get("t_cluster") or 0) > 2 for m in out["main"].values())
    out["verdict"] = "BESTÅET" if ok else "DUMPET"
    (r.DATA / "insider-open-audit.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
