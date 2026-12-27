"""Tjener 'opening range breakout' fra day-trader-skill penge efter omkostninger? Låst før tallene blev set.

    python3 orb.py

REGEL (fra skillens eget eksempel, låst): første 5-minutters luk over toppen af de første 15 minutter købes. Stop midt i
åbningsintervallet, mål lige så langt over købet som stoppet er under, og salg senest ved luk af baren kl. 15:50-15:55.
Rammes stop og mål i samme bar, tæller stop. Åbner baren under stoppet, sælges der til åbningen.
UNIVERS: MidCap 400 (analyst_universe.json), hele børsdage i de seneste ca. 60 dage, 5-minutters kurser fra Yahoo.
OMKOSTNING: 0,10 % for køb og salg tilsammen. Et skøn; break-even vises.
BESTÅET kræver: middel > 0 efter omkostning, t > 2 på dagsgennemsnit, og middel > 0 i begge halvdele af perioden.
Kun til oplysning: merafkast mod MDY i samme minutter, short-udgaven og 0,05 % omkostning.
BIAS: kort periode og ét marked. Køb præcis til barens luk er pænere end virkeligheden.
"""
import json
import math
import statistics as st
from collections import defaultdict
from datetime import datetime, timezone

import research as r
import sources as s

COST, BARS, RANGE, LAST = .001, 78, 3, 76


def sessions(symbol):
    """{dag: [78 barer]} for hele børsdage."""
    shift = datetime.now(r.NY).utcoffset().total_seconds()  # chart() lægger dagens forskel til alle barer, også før sommertid slutter
    days = defaultdict(dict)
    for b in s.chart(symbol, "60d", "5m")["bars"]:
        t = datetime.fromtimestamp(b["t"] - shift, timezone.utc).astimezone(r.NY)
        days[t.date().isoformat()][(t.hour * 60 + t.minute - 570) // 5] = (b["o"], b["h"], b["l"], b["c"])
    return {d: [v[i] for i in range(BARS)] for d, v in days.items() if all(i in v for i in range(BARS))}


def trade(bars, side=1):
    """(afkast, indgangsbar, udgangsbar, udfald) eller None. Short regnes ved at spejle kurserne."""
    b = bars if side == 1 else [(-o, -lo, -h, -c) for o, h, lo, c in bars]
    top, low = max(x[1] for x in b[:RANGE]), min(x[2] for x in b[:RANGE])
    k = next((i for i in range(RANGE, LAST) if b[i][3] > top), None)
    if k is None:
        return None
    buy = b[k][3]
    stop = (top + low) / 2
    goal = 2 * buy - stop
    for i in range(k + 1, LAST + 1):
        o, h, lo, c = b[i]
        if lo <= stop:
            return (min(o, stop) - buy) / abs(buy), k, i, "stop"
        if h >= goal:
            return (goal - buy) / abs(buy), k, i, "mål"
    return (b[LAST][3] - buy) / abs(buy), k, LAST, "luk"


def daily(v, cost):
    """Gennemsnit pr. dag først: handler samme dag følges ad."""
    d = defaultdict(list)
    for day, x in v:
        d[day].append(x - cost)
    m = [st.mean(d[k]) for k in sorted(d)]
    h = len(m) // 2
    return {"days": len(m), "mean": st.mean(m), "t": st.mean(m) / (st.stdev(m) / math.sqrt(len(m))), "halves": [st.mean(m[:h]), st.mean(m[h:])]}


def report(data, bench):
    out = {}
    for name, side in (("long", 1), ("short", -1)):
        rows = [(d, *x, bench[d]) for q in data.values() for d, b in q.items() if d in bench and (x := trade(b, side))]
        v = [(x[0], x[1]) for x in rows]
        out[name] = {"trades": len(v), "gross": daily(v, 0), "net": daily(v, COST), "cheap": daily(v, COST / 2),
                     "excess": daily([(d, x - side * (m[j][3] / m[i][3] - 1)) for d, x, i, j, _, m in rows], COST),
                     "outcome": {k: sum(x[4] == k for x in rows) / len(rows) for k in ("mål", "stop", "luk")},
                     "wins_net": sum(x > COST for _, x in v) / len(v)}
    n = out["long"]["net"]
    return {"verdict": "BESTÅET" if n["mean"] > 0 and n["t"] > 2 and min(n["halves"]) > 0 else "IKKE BESTÅET", **out}


if __name__ == "__main__":
    names = json.loads((r.DATA.parent / "analyst_universe.json").read_text())["companies"]
    ok, bad = s.many({k: (lambda k=k: sessions(k)) for k in [*names, "MDY"]})
    bench = ok.pop("MDY")
    res = {"stocks": len(ok), "missing": len(bad), "from": min(bench), "to": max(bench), **report(ok, bench)}
    (r.DATA / "orb.json").write_text(json.dumps(res))
    print(json.dumps(res, indent=1, ensure_ascii=False))
