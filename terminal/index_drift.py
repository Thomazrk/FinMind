"""Retter en aktie sig, når den er smidt ud af S&P SmallCap 600? Låst og committet før kurserne blev hentet.

    python3 index_drift.py collect   # ca. 2 min
    python3 index_drift.py report

IDÉ: indeksfonde skal sælge ved lukket dagen før ændringen, uanset pris. Presser det kursen for langt ned, bør den
rette sig bagefter. Det kræver ikke, at vi er hurtige, for ændringen er annonceret i forvejen.

REGEL (låst):
- Udsmidninger siden 2020 fra index_removals.json. Opkøb, oprykninger, navneskift og konkurser er taget ud på forhånd.
- Køb ved lukket på ændringsdagen (dag 0), altså én handelsdag efter tvangssalget. Behold i 60 handelsdage.
- Afkast minus mikroselskabsfonden IWC, minus 0,50 % i omkostning.
- Navnet hos Yahoo skal dele mindst ét ord med listen, ellers tæller aktien som manglende (genbrugt ticker).
BESTÅET FORELØBIGT kræver alt: middel > 0, t > 2 klynget på måned, middel > 0 før og efter 1. januar 2024,
middel > 0 mod IJR, og middel > 0 når hver manglende aktie sættes til -10 %. Ellers DUMPET.
Alt andet er robusthed og kan ikke redde et dumpet hovedmål.

BIAS: ca. en tredjedel mangler, fordi de siden er afnoteret. Nogle blev opkøbt, mange gik konkurs. Det pynter
sandsynligvis på resultatet. Derfor vejer et nej tungt, mens et ja kun er foreløbigt. Kun fem års data og få signaler:
små effekter kan ikke ses.
"""
import json
import re
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

import insider as ins
import research as r
import sources as s

EVENTS = Path(__file__).parent / "index_removals.json"
COST, MAIN, SPLIT, MISSING = .005, 60, "2024-01-01", -.10
HORIZONS = (5, 20, 60, 120)
NOISE = {"inc", "corp", "corporation", "the", "company", "group", "holdings", "holding", "ltd", "plc", "trust",
         "international", "and"}


def words(name):
    return {w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2 and w not in NOISE}


def prices(sym, start=1561939200):
    d = s.yahoo("/v8/finance/chart/" + sym, crumb=False, period1=start, period2=1798243200, interval="1d")
    x = (d["chart"]["result"] or [{}])[0]
    if not x.get("timestamp") or not x["indicators"].get("adjclose"):
        raise s.SourceError("ingen justerede kurser")
    q, m = x["indicators"]["quote"][0], x["meta"]
    return {"name": m.get("longName") or m.get("shortName") or "",
            "px": {datetime.fromtimestamp(t + m.get("gmtoffset", 0), r.timezone.utc).date().isoformat(): [a, v or 0]
                   for t, a, v in zip(x["timestamp"], x["indicators"]["adjclose"][0]["adjclose"], q["volume"]) if a}}


def collect():
    s._yahoo_rate = s.Throttle(3)
    syms = {x["symbol"] for x in json.loads(EVENTS.read_text())["removed"]} | {"IWC", "IJR"}
    ok, bad = s.many({k: (lambda k=k: prices(k)) for k in sorted(syms)})
    (r.DATA / "index-prices.json").write_text(json.dumps(ok))
    print("kurser", len(ok), "mangler", len(bad), sorted(set(bad.values())))


def evaluate(events, stocks):
    days = sorted(stocks["IWC"]["px"])
    rows, missing = [], []
    for e in events:
        i = next((n for n, d in enumerate(days) if d >= e["date"]), None)
        if i is None:
            continue
        v = stocks.get(e["symbol"])
        if not v or not words(e["name"]) & words(v["name"]) or any(days[j] not in v["px"] for j in range(i - 21, i + 1)):
            missing.append({**e, "entry": days[i], "due": i + MAIN < len(days)})
            continue

        def rel(a, b, bench):
            if not (0 <= a and b < len(days)) or days[a] not in v["px"] or days[b] not in v["px"]:
                return None
            f = stocks[bench]["px"]
            return v["px"][days[b]][0] / v["px"][days[a]][0] - f[days[b]][0] / f[days[a]][0]
        vol = [v["px"][days[j]][1] for j in range(i - 21, i)]
        rows.append({**e, "entry": days[i], "volume": vol[-1] / (st.median(vol[:-1]) or 1), "before": rel(i - 11, i - 1, "IWC"),
                     "day0": rel(i - 1, i, "IWC"), "due": i + MAIN < len(days), "IWC": {h: rel(i, i + h, "IWC") for h in HORIZONS},
                     "IJR": {h: rel(i, i + h, "IJR") for h in HORIZONS}})
    return rows, missing


def table(rows, h=MAIN, bench="IWC", cost=COST):
    return ins.monthly([(x["entry"], x[bench][h] - cost) for x in rows if x[bench][h] is not None])


def verdict(main, halves, ijr, punished):
    ok = all((x.get("mean") or 0) > 0 for x in (main, *halves, ijr, punished)) and (main.get("t_cluster") or 0) > 2
    return "BESTÅET FORELØBIGT" if ok else "DUMPET"


def report():
    rows, missing = evaluate(json.loads(EVENTS.read_text())["removed"], json.loads((r.DATA / "index-prices.json").read_text()))
    main, ijr = table(rows), table(rows, bench="IJR")
    halves = [table([x for x in rows if (x["entry"] >= SPLIT) == late]) for late in (False, True)]
    due = [(x["entry"], MISSING) for x in missing if x["due"]]
    lost = [(x["entry"], MISSING) for x in rows if x["IWC"][MAIN] is None and x["due"]]
    punished = ins.monthly([(x["entry"], x["IWC"][MAIN] - COST) for x in rows if x["IWC"][MAIN] is not None] + due + lost)
    out = {"verdict": verdict(main, halves, ijr, punished), "events": len(rows), "missing": len(missing),
           "control": {"volume_last_day": st.median(x["volume"] for x in rows),
                       "10_days_before": ins.monthly([(x["entry"], x["before"]) for x in rows if x["before"] is not None]),
                       "day0": ins.monthly([(x["entry"], x["day0"]) for x in rows if x["day0"] is not None])},
           "main": main, "halves": halves, "ijr": ijr, "punished": punished,
           "horizons": {h: table(rows, h) for h in HORIZONS}, "cost2": table(rows, cost=.02)}
    (r.DATA / "index-audit.json").write_text(json.dumps({**out, "rows": rows, "missing_list": missing}))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
