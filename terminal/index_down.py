"""Femdages rebound efter nedrykning fra S&P MidCap 400. Låst og committet før kurserne blev hentet.

    python3 index_down.py collect   # ca. 2 min
    python3 index_down.py report

BAGGRUND: index_drift.py dumpede på 60 dage, men sidemålet på 5 dage gav +3,1 % (t = 2,7). Det er fundet bagefter og
tæller ikke. Her prøves det som en ny, selvstændig hypotese på aktier, der ikke er set på før.

REGEL (låst):
- Aktier, der har forladt MidCap 400 nedad siden 2012, fra index_downgrades.json. De fleste rykker til SmallCap 600.
- Køb ved lukket på ændringsdagen, én handelsdag efter tvangssalget. Behold i 5 handelsdage.
- Afkast minus SmallCap 600-fonden IJR, minus 0,50 % i omkostning.
BESTÅET FORELØBIGT kræver alt: middel > 0, t > 2 klynget på måned, middel > 0 før og efter 1. januar 2020,
og middel > 0 når hver manglende aktie sættes til -2 %. Ellers DUMPET. Alt andet er robusthed.

BIAS: afnoterede selskaber mangler, men over 5 dage betyder det mindre end over 60. Efter en nedrykning køber
SmallCap 600-fonde aktien, så nettosalget er mindre end ved en fuld udsmidning.
"""
import json
import statistics as st
import sys
from pathlib import Path

import index_drift as ix
import insider as ins
import research as r
import sources as s

EVENTS = Path(__file__).parent / "index_downgrades.json"
MAIN, SPLIT, MISSING, START = 5, "2020-01-01", -.02, 1306886400


def collect():
    s._yahoo_rate = s.Throttle(3)
    syms = {x["symbol"] for x in json.loads(EVENTS.read_text())["removed"]} | {"IWC", "IJR"}
    ok, bad = s.many({k: (lambda k=k: ix.prices(k, START)) for k in sorted(syms)})
    (r.DATA / "index-down-prices.json").write_text(json.dumps(ok))
    print("kurser", len(ok), "mangler", len(bad), sorted(set(bad.values())))


def report():
    stocks = json.loads((r.DATA / "index-down-prices.json").read_text())
    rows, missing = ix.evaluate(json.loads(EVENTS.read_text())["removed"], stocks)
    main = ix.table(rows, MAIN, "IJR")
    halves = [ix.table([x for x in rows if (x["entry"] >= SPLIT) == late], MAIN, "IJR") for late in (False, True)]
    punished = ins.monthly([(x["entry"], x["IJR"][MAIN] - ix.COST) for x in rows if x["IJR"][MAIN] is not None]
                           + [(x["entry"], MISSING) for x in missing])
    out = {"verdict": ix.verdict(main, halves, main, punished), "events": len(rows), "missing": len(missing),
           "control": {"volume_last_day": st.median(x["volume"] for x in rows),
                       "10_days_before": ins.monthly([(x["entry"], x["before"]) for x in rows if x["before"] is not None])},
           "main": main, "halves": halves, "punished": punished,
           "horizons": {h: ix.table(rows, h, "IJR") for h in ix.HORIZONS}, "iwc": ix.table(rows, MAIN, "IWC")}
    (r.DATA / "index-down-audit.json").write_text(json.dumps({**out, "rows": rows, "missing_list": missing}))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
