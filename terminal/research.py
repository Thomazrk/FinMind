"""Styrke- og fangstanalyse af Test C's frosne EPS-regel. Læser reglen, ændrer den ikke.

    python3 research.py collect   # ca. 4 min: SEC-tidsstempler, Yahoo-surprise og kurser for 400 selskaber
    python3 research.py report    # regner på det indsamlede
    Tilføj SPY eller SPSM for S&P 500 eller SmallCap 600 med samme regel (MDY er standard).

BIAS, som ikke kan regnes væk her:
- Consensus er Yahoos historik set i dag, ikke et snapshot fra før publicering.
- Universet er den aktuelle MDY-liste, så selskaber der er røget ud mangler (survivorship).
- Kun EPS-delen af reglen; guidance-ændringer findes ikke maskinlæsbart i kilden.
Derfor er dette et grundlag for styrkeberegning, aldrig et bevis for en fordel.
"""
import json
import math
import statistics as st
import sys
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import sources as s

DATA = Path(__file__).parent / "data"
NY = ZoneInfo("America/New_York")
HORIZONS, COST, THRESHOLD = (1, 5, 20), 0.0020, 0.10


def parse_utc(x):
    return datetime.strptime(x[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def pick_report(filings, quarter_end):
    """8-K punkt 2.02 for et kvartal: den sidste op til 10-Q/10-K, så forhåndsmeldinger ikke vælges."""
    lo, hi = quarter_end + timedelta(days=8), quarter_end + timedelta(days=80)
    inside = [(parse_utc(f["accepted"]), f) for f in filings if lo <= parse_utc(f["accepted"]) <= hi]
    ers = sorted(t for t, f in inside if f["form"] == "8-K" and "2.02" in f["items"].split(","))
    if not ers:
        return None
    periodic = min((t for t, f in inside if f["form"] in ("10-Q", "10-K")), default=None)
    before = [t for t in ers if periodic is None or t <= periodic + timedelta(hours=12)]
    return before[-1] if before and periodic else ers[0]


def entry_index(days, accepted):
    """Første luk (16:00 New York) strengt efter publicering."""
    et = accepted.astimezone(NY)
    day = et.date() if et.hour < 16 else et.date() + timedelta(days=1)
    i = bisect_left(days, day.isoformat())
    return i if 0 < i < len(days) else None  # 0: publiceret før kursserien begynder


def drift(stock, bench, accepted, horizons=HORIZONS):
    """Merafkast mod benchmark fra indgangsluk; None hvor horisonten ikke er nået endnu."""
    days = [d for d in stock if d in bench]
    i = entry_index(days, accepted)
    if i is None:
        return None, {h: None for h in horizons}
    a, out = days[i], {}
    for h in horizons:
        b = days[i + h] if i + h < len(days) else None
        out[h] = (stock[b] / stock[a] - bench[b] / bench[a]) if b else None
    return a, out


def reaction(stock, bench, accepted):
    """Positivkontrol: bevægelsen fra sidste luk før til første luk efter publicering."""
    days = [d for d in stock if d in bench]
    i = entry_index(days, accepted)
    return None if i is None else stock[days[i]] / stock[days[i - 1]] - bench[days[i]] / bench[days[i - 1]]


def closes(symbol):
    return {b["t"]: b["c"] for b in s.chart(symbol, "2y")["bars"]}


def path(kind, etf):
    return DATA / (f"{kind}.json" if etf == "MDY" else f"{kind}-{etf}.json")


def collect(etf="MDY"):
    uni = s.etf_holdings(etf)
    bench = closes(etf)

    def one(h):
        sym = h["symbol"]
        try:
            hist = (s.summary(sym, "earningsHistory").get("earningsHistory") or {}).get("history") or []
            fil, px = s.filings(sym)["filings"], closes(sym)
        except s.SourceError as e:
            return {"symbol": sym, "error": str(e)}
        ev = []
        for q in hist:
            if not q or q.get("surprisePercent") is None or q.get("quarter") is None:
                continue
            t = pick_report(fil, datetime.fromtimestamp(q["quarter"], timezone.utc))
            if t:
                day, d = drift(px, bench, t)
                if not day:
                    continue
                ev.append({"symbol": sym, "accepted": t.isoformat(), "entry": day, "actual": q.get("epsActual"),
                           "est": q.get("epsEstimate"), "surprise": q["surprisePercent"], "react": reaction(px, bench, t),
                           "d": {str(k): v for k, v in d.items()}})
        return {"symbol": sym, "quarters": len(hist), "events": ev}

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(one, uni["holdings"]))
    DATA.mkdir(exist_ok=True)
    path("events", etf).write_text(json.dumps(
        {"collected": datetime.now(timezone.utc).isoformat(), "asof": uni["asof"], "result": res}))
    print("selskaber", len(res), "fejl", [(r["symbol"], r["error"]) for r in res if "error" in r][:20],
          "begivenheder", sum(len(r.get("events", [])) for r in res))


def stats(rows):
    """rows: [(indgangsdag, nettoafkast)]. t både naivt og med klyngning på indgangsuge."""
    x = [r for _, r in rows]
    n = len(x)
    if n < 3:
        return {"n": n}
    m, sd = st.mean(x), st.stdev(x)
    cl = {}
    for d, r in rows:
        k = datetime.fromisoformat(d).isocalendar()[:2]
        cl[k] = cl.get(k, 0) + (r - m)
    g = len(cl)
    se = math.sqrt(sum(v * v for v in cl.values()) * g / (g - 1)) / n if g > 1 else 0
    return {"n": n, "mean": m, "median": st.median(x), "sd": sd, "hit": sum(v > 0 for v in x) / n,
            "t": m / (sd / math.sqrt(n)), "t_cluster": m / se if se else None, "weeks": g}


def power(mean, sd, n, crit=2.0):
    """Sandsynlighed for t > crit med n uafhængige signaler, hvis den sande middelværdi er `mean`."""
    return 1 - st.NormalDist().cdf(crit - mean / (sd / math.sqrt(n)))


def needed(mean, sd, target=0.8, crit=2.0):
    return math.ceil(((crit + st.NormalDist().inv_cdf(target)) * sd / mean) ** 2)


def signed(events, h, thr=THRESHOLD, side=0, cost=COST):
    out = []
    for e in events:
        d, sur = e["d"][str(h)], e["surprise"]
        if d is None or abs(sur) < thr or (side and sur * side < 0):
            continue
        out.append((e["entry"], (d if sur > 0 else -d) - cost))
    return out


def report(etf="MDY"):
    raw = json.loads(path("events", etf).read_text())
    ev = [e for r in raw["result"] for e in r.get("events", [])]
    sig = [e for e in ev if abs(e["surprise"]) >= THRESHOLD]
    hours = {"før åbning": 0, "i handelstid": 0, "efter luk, før kl. 17": 0, "efter kl. 17": 0}
    for e in ev:
        t = datetime.fromisoformat(e["accepted"]).astimezone(NY)
        m = t.hour * 60 + t.minute
        hours["før åbning" if m < 570 else "i handelstid" if m < 960 else
              "efter luk, før kl. 17" if m < 1020 else "efter kl. 17"] += 1
    months, days = {}, {}
    for e in sig:
        k = e["accepted"][:7]
        months[k] = months.get(k, 0) + 1
        days[e["accepted"][:10]] = days.get(e["accepted"][:10], 0) + 1
    react = [(e["entry"], e["react"] if e["surprise"] > 0 else -e["react"]) for e in sig]
    ordered = sorted(sig, key=lambda e: e["entry"])
    half = ordered[len(ordered) // 2]["entry"]
    # Hvor hurtigt nås 50 signaler, hvis næste sæson ligner den sidste januar-februar?
    season = [e["entry"] for e in ordered if e["entry"] >= "2026-01-05"]
    main = {str(h): stats(signed(ev, h)) for h in HORIZONS}
    pw = {}
    for h in HORIZONS:
        sd = main[str(h)]["sd"]
        pw[str(h)] = {"sd": sd, "need_mean_50": 2 * sd / math.sqrt(50),
                      "power_1pct": power(.01, sd, 50), "power_2pct": power(.02, sd, 50),
                      "n80_1pct": needed(.01, sd), "n80_2pct": needed(.02, sd)}
    out = {"collected": raw["collected"], "asof": raw["asof"], "companies": len(raw["result"]),
           "covered": sum(bool(r.get("events")) for r in raw["result"]),
           "missing": [r["symbol"] for r in raw["result"] if not r.get("events")],
           "events": len(ev), "signals": len(sig), "long": sum(e["surprise"] > 0 for e in sig),
           "timing": hours, "months": dict(sorted(months.items())),
           "peak_days": sorted(days.items(), key=lambda x: -x[1])[:5], "main": main,
           "reaction": stats(react), "fifty_from_jan": season[49] if len(season) > 49 else None,
           "season_janfeb": sum("2026-01-05" <= d < "2026-03-01" for d in season),
           "halves": {"split": half,
                      "first": {str(h): stats(signed([e for e in sig if e["entry"] < half], h)) for h in HORIZONS},
                      "second": {str(h): stats(signed([e for e in sig if e["entry"] >= half], h)) for h in HORIZONS}},
           "gross": {str(h): stats(signed(ev, h, cost=0)) for h in HORIZONS},
           "long_only": {str(h): stats(signed(ev, h, side=1)) for h in HORIZONS},
           "short_only": {str(h): stats(signed(ev, h, side=-1)) for h in HORIZONS},
           "robust": {str(t): {str(h): stats(signed(ev, h, t)) for h in HORIZONS} for t in (.05, .10, .15, .20, .30)},
           "power": pw}
    path("audit", etf).write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    fund = sys.argv[2].upper() if len(sys.argv) > 2 else "MDY"
    if fund not in ("MDY", "SPY", "SPSM"):
        sys.exit("Vælg MDY, SPY eller SPSM")
    if sys.argv[1:2] == ["collect"]:
        collect(fund)
    print(json.dumps(report(fund), indent=1, ensure_ascii=False))
