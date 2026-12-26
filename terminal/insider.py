"""Screening: klynger af insiderkøb i S&P 1500. Reglen er skrevet og committet før første afkast blev beregnet.

    python3 insider.py collect    # ca. 10 min
    python3 insider.py report

REGEL (låst)
- Køb: Yahoo-tekst "Purchase", mindst 10.000 USD pr. person, udført af ledelse eller bestyrelse (ikke rene storaktionærer).
- Signal: mindst 2 forskellige personer køber inden for 30 kalenderdage. Kun køb, der allerede er offentliggjort, tæller.
- Tid: SEC's modtagelse af Form 4. Kan flere Form 4 passe, bruges den seneste, så vi aldrig handler for tidligt.
- Indgang første luk efter det køb, der udløser signalet. Derefter 90 dages pause i samme aktie.
- Hovedmål: 60 handelsdage mod selskabets eget indeks (SPY, MDY, SPSM), minus 0,20 %.
- BESTÅET kræver begge: middel > 0 med t > 2 mod indekset, og middel > 0 med t > 2 mod kontrolaktier.
  Kontrol: de 5 aktier i samme indeks, hvis afkast de forudgående 60 dage ligner mest, og som ikke selv har signal
  inden for 60 handelsdage. t klynges på måned.
- 20 og 120 dage samt varianter er kun robusthed og kan ikke redde et dumpet hovedmål.

BIAS: Kun nuværende indeksmedlemmer (faldne og afnoterede mangler). Kontrolaktierne har samme skævhed, så den
sammenligning er den mest troværdige. Yahoo mærker ikke 10b5-1-planer, og ukendte transaktioner tælles ikke.
"""
import json
import statistics as st
import sys
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import research as r
import sources as s

FUNDS, HORIZONS, MAIN, COST = ("SPY", "MDY", "SPSM"), (20, 60, 120), 60, 0.0020
MIN_VALUE, WINDOW, PAUSE, BUYERS, PEERS, LOOKBACK = 10_000, 30, 90, 2, 5, 60


def is_manager(relation):
    return any(w in (relation or "").lower() for w in ("officer", "director", "chief", "president", "chairman", "counsel"))


def purchases(rows):
    """Køb samlet pr. person og dag, så opdelte ordrer tæller én gang."""
    out = {}
    for t in rows:
        if t and (t.get("transactionText") or "").startswith("Purchase") and is_manager(t.get("filerRelation")):
            k = (datetime.fromtimestamp(t["startDate"], timezone.utc).date().isoformat(), t["filerName"])
            out[k] = out.get(k, 0) + (t.get("value") or 0)
    return [{"day": d, "who": w, "value": v} for (d, w), v in sorted(out.items())]


def disclosed(day, form4):
    """Seneste modtagelse blandt de Form 4, der kan rumme handlen; None hvis ingen passer."""
    d = datetime.fromisoformat(day).date()
    near = [(x["report"], x["accepted"]) for x in form4
            if d <= r.parse_utc(x["accepted"]).date() <= d + timedelta(10)]
    exact = [a for rep, a in near if rep == day]
    close = [a for rep, a in near if rep and 0 <= (d - datetime.fromisoformat(rep).date()).days <= 3]
    return max(exact or close, default=None)


def signals(buys, buyers=BUYERS, min_value=MIN_VALUE):
    """buys skal have 'pub'. Returnerer tidspunkterne, hvor en klynge bliver synlig for offentligheden."""
    known, out, last = [], [], None
    for b in sorted((b for b in buys if b.get("pub") and b["value"] >= min_value), key=lambda b: b["pub"]):
        known.append(b)
        d = datetime.fromisoformat(b["day"])
        who = {k["who"] for k in known if abs((d - datetime.fromisoformat(k["day"])).days) <= WINDOW}
        t = r.parse_utc(b["pub"])
        if len(who) >= buyers and (last is None or t - last >= timedelta(PAUSE)):
            out.append({"pub": b["pub"], "buyers": len(who)})
            last = t
    return out


def form4(sym):
    f = s.fetch_json(f"https://data.sec.gov/submissions/CIK{s.cik_for(sym)}.json", s.SEC_UA)["filings"]
    blocks = [f["recent"]]
    if min(f["recent"]["filingDate"], default="") > "2025-01-01":  # travle udstedere: hent også ældre sider
        for x in f.get("files", []):
            if x["filingTo"] >= "2025-01-01":
                s._sec_rate.wait()
                blocks.append(s.fetch_json("https://data.sec.gov/submissions/" + x["name"], s.SEC_UA))
    return [{"report": b["reportDate"][i], "accepted": b["acceptanceDateTime"][i]}
            for b in blocks for i in range(len(b["form"])) if b["form"][i] == "4"]


def collect():
    fund = {}
    for f in FUNDS:
        for h in s.etf_holdings(f)["holdings"]:
            fund.setdefault(h["symbol"], f)

    def one(sym):
        out = {"fund": fund.get(sym)}
        try:
            out["px"] = {d: round(c, 5) for d, c in r.closes(sym).items()}
            if out["fund"]:
                rows = (s.summary(sym, "insiderTransactions").get("insiderTransactions") or {}).get("transactions") or []
                out["buys"] = purchases(rows)
                if len({b["who"] for b in out["buys"]}) >= BUYERS:
                    s._sec_rate.wait()
                    f4 = form4(sym)
                    for b in out["buys"]:
                        b["pub"] = disclosed(b["day"], f4)
        except (s.SourceError, KeyError, TypeError) as e:
            out["error"] = f"{type(e).__name__}: {e}"
        return out

    names = list(FUNDS) + list(fund)
    with ThreadPoolExecutor(8) as ex:
        res = dict(zip(names, ex.map(one, names)))
    r.DATA.mkdir(exist_ok=True)
    (r.DATA / "insider.json").write_text(json.dumps({"collected": datetime.now(timezone.utc).isoformat(), "stocks": res}))


def monthly(rows):
    """Som research.stats, men klynget på måned, fordi 60-dages vinduer overlapper."""
    return r.stats([(d[:7] + "-15", v) for d, v in rows])


def evaluate(stocks, horizons=HORIZONS, buyers=BUYERS, min_value=MIN_VALUE):
    days = list(stocks["SPY"]["px"])
    idx = {d: i for i, d in enumerate(days)}
    px = {k: [v["px"].get(d) for d in days] for k, v in stocks.items() if v.get("px")}
    sig = []
    for k, v in stocks.items():
        if k in px and v.get("fund"):
            for x in signals(v.get("buys", []), buyers, min_value):
                i = r.entry_index(days, r.parse_utc(x["pub"]))
                if i is not None and px[k][i]:
                    sig.append({**x, "symbol": k, "fund": v["fund"], "i": i, "entry": days[i]})
    busy = {}
    for x in sig:
        busy.setdefault(x["symbol"], []).append(x["i"])

    def ret(k, a, b):
        p = px[k]
        return p[b] / p[a] - 1 if 0 <= a and b < len(days) and p[a] and p[b] else None
    for x in sig:
        i, prior = x["i"], ret(x["symbol"], x["i"] - LOOKBACK, x["i"])
        x["prior"], x["peers"] = prior, []
        if prior is not None:
            pool = [(abs(q - prior), k) for k in px if k not in FUNDS and stocks[k]["fund"] == x["fund"]
                    and not any(abs(j - i) <= LOOKBACK for j in busy.get(k, []))
                    and (q := ret(k, i - LOOKBACK, i)) is not None]
            x["peers"] = [k for _, k in sorted(pool)[:PEERS]]
        for h in horizons:
            own, bench = ret(x["symbol"], i, i + h), ret(x["fund"], i, i + h)
            pr = [q for k in x["peers"] if (q := ret(k, i, i + h)) is not None]
            x[f"idx{h}"] = None if own is None or bench is None else own - bench - COST
            x[f"ctl{h}"] = None if own is None or len(pr) < 3 else own - st.mean(pr) - COST
    return sig


def table(sig, h, kind):
    return monthly([(x["entry"], x[f"{kind}{h}"]) for x in sig if x[f"{kind}{h}"] is not None])


def report():
    raw = json.loads((r.DATA / "insider.json").read_text())
    stocks = raw["stocks"]
    sig = evaluate(stocks)
    buys = [b for v in stocks.values() for b in v.get("buys", [])]
    need = [b for v in stocks.values() if len({b["who"] for b in v.get("buys", [])}) >= BUYERS for b in v["buys"]]
    out = {"collected": raw["collected"], "companies": len(stocks) - len(FUNDS),
           "errors": {k: v["error"] for k, v in stocks.items() if "error" in v},
           "buys": len(buys), "undated": sum(not b.get("pub") for b in need), "datable": len(need), "signals": len(sig),
           "main": {k: table(sig, MAIN, k) for k in ("idx", "ctl")},
           "horizons": {h: {k: table(sig, h, k) for k in ("idx", "ctl")} for h in HORIZONS},
           "prior": st.mean(x["prior"] for x in sig if x["prior"] is not None),
           "funds": {f: {k: table([x for x in sig if x["fund"] == f], MAIN, k) for k in ("idx", "ctl")} for f in FUNDS}}
    half = sorted(x["entry"] for x in sig if x[f"idx{MAIN}"] is not None)
    half = half[len(half) // 2]
    out["halves"] = {"split": half, "first": table([x for x in sig if x["entry"] < half], MAIN, "ctl"),
                     "second": table([x for x in sig if x["entry"] >= half], MAIN, "ctl")}
    out["variants"] = {n: {k: table(v, MAIN, k) for k in ("idx", "ctl")} for n, v in (
        ("mindst 3 personer", evaluate(stocks, buyers=3)), ("mindst 50.000 USD", evaluate(stocks, min_value=50_000)),
        ("1 person er nok", evaluate(stocks, buyers=1)))}
    ok = all((m.get("mean") or 0) > 0 and (m.get("t_cluster") or 0) > 2 for m in out["main"].values())
    out["verdict"] = "BESTÅET" if ok else "DUMPET"
    (r.DATA / "insider-audit.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["collect"]:
        collect()
    print(json.dumps(report(), indent=1, ensure_ascii=False))
