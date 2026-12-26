"""Gentagelse af dk_drift.py på Sverige og Finland. Låst og committet før kurshistorikken blev hentet.

    python3 nordic_drift.py collect   # ca. 5 min
    python3 nordic_drift.py report

REGEL (låst): præcis som dk_drift.py. Kun det, der følger af markedet, er oversat:
- Omsætningskrav 100.000 kr. svarer til 150.000 SEK og 13.400 EUR.
- Skæringstid 30 minutter før luk, dansk tid: Stockholm 17:00, Helsinki 17:00.
- "Financial Statement Release" tæller med, fordi årsregnskabet offentliggøres i den kategori dér.
- De små aktier sammenlignes kun med små aktier på samme børs.
Hovedmål: Sverige og Finland samlet, 60 handelsdage, reaktion mindst +5 %, minus 1,00 %.
BESTÅET kræver alt: middel > 0, t > 2 klynget på måned, middel > 0 før og efter 1. juli 2019, og middel > 0 i begge
lande hver for sig. Danmark indgår ikke. Alt andet er robusthed og kan ikke redde et dumpet hovedmål.

BIAS: som i dk_drift.py. Afnoterede selskaber mangler, og navnekoblingen til Yahoo er automatisk.
"""
import json
import statistics as st
import sys
from pathlib import Path

import dk_drift as dk
import research as r
import sources as s

MARKETS = {"stockholm": {"floor": 150_000, "cutoff": (17, 0)}, "helsinki": {"floor": 13_400, "cutoff": (17, 0)}}
UNIVERSE = Path(__file__).parent / "nordic_universe.json"


def collect():
    s._yahoo_rate = s.Throttle(2)
    uni = json.loads(UNIVERSE.read_text())
    for name in MARKETS:
        ok, bad = s.many({k: (lambda k=k: dk.prices(k)) for k in sorted(set(uni[name].values()))})
        (r.DATA / f"{name}-prices.json").write_text(json.dumps(ok))
        print(name, "kurser", len(ok), "fejl", bad, flush=True)


def summary(rows):
    first = [x for x in rows if x["entry"] < dk.SPLIT]
    second = [x for x in rows if x["entry"] >= dk.SPLIT]
    return {"events": len(rows), "companies": len({x["symbol"] for x in rows}),
            "control": {"report_day": st.mean(abs(x["react"]) for x in rows),
                        "normal_day": st.mean(abs(x["calm"]) for x in rows if x["calm"] is not None)},
            "main": dk.table(rows, dk.MAIN), "halves": [dk.table(first, dk.MAIN), dk.table(second, dk.MAIN)],
            "horizons": {h: dk.table(rows, h) for h in dk.HORIZONS},
            "moves": {q: dk.table(rows, dk.MAIN, q) for q in (0, .03, .08, .10)},
            "cost2": dk.table(rows, dk.MAIN, cost=.02),
            "down_gross": {h: dk.table(rows, h, cost=0, down=True) for h in dk.HORIZONS}}


def verdict(both, parts):
    means = [both["main"], *both["halves"], *(p["main"] for p in parts)]
    return "BESTÅET" if all(x.get("mean", 0) > 0 for x in means) and (both["main"].get("t_cluster") or 0) > 2 else "DUMPET"


def report():
    uni, rows, large = json.loads(UNIVERSE.read_text()), {}, []
    for name, p in MARKETS.items():
        ev = dk.events(json.loads((r.DATA / f"{name}-reports.json").read_text()), uni[name])
        m = dk.Market(json.loads((r.DATA / f"{name}-prices.json").read_text()), p["floor"])
        rows[name] = dk.evaluate(m, ev, 1, p["cutoff"])
        large += dk.evaluate(m, ev, 0, p["cutoff"])
    parts = {k: summary(v) for k, v in rows.items()}
    both = summary([x for v in rows.values() for x in v])
    out = {"verdict": verdict(both, parts.values()), "both": both, **parts,
           "large_gross": {h: dk.table(large, h, cost=0) for h in dk.HORIZONS}}
    (r.DATA / "nordic-audit.json").write_text(json.dumps({**out, "rows": rows}))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
