"""Test D: automatisk paper-handel med små nordiske vindere. Fastfrosset 26-12-2026, før første signal.

    python3 paper_d.py [log.json]     # kan køres når som helst; den samme handel bogføres aldrig to gange

FIKTIVE PENGE. Programmet kan ikke sende ordrer og kender ingen broker.

REGEL: præcis som nordic_momentum.py (top 20 %, behold til under top 40 %, handel ved luk dagen efter månedens
slutning, 0,70 % pr. handel). Aktielisten er paper_d_universe.json. Første signal er december 2026.
MÅL: månedligt afkast minus ligevægtede små aktier på samme børs. MSCI World (EUNL.DE) vises ved siden af.
DOM, som aldrig flyttes:
- Efter præcis 24 måneder, én gang: samlet merafkast under -5 % stopper testen. (Er fordelen ægte, sker det i ca. 5 % af tilfældene.)
- Målte købs- og salgskurser: er median af halv forskel plus 0,25 % over 1,00 % pr. handel efter 12 måneder, stopper den.
- "Bevist" kræver t > 2 efter mindst 60 måneder. Forventet ventetid er 6-13 år. Kortere tid kan kun afvise.
Et signal bogført efter handelsdagens luk mærkes "sent" og tæller ikke med i dommen.
"""
import hashlib
import json
import statistics as st
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import nordic_momentum as nm
import research as r
import sources as s

HERE, FIRST, WORLD = Path(__file__).parent, "2026-12", "EUNL.DE"
CPH = ZoneInfo("Europe/Copenhagen")


def prices(sym, now):
    x = (s.yahoo("/v8/finance/chart/" + sym, crumb=False, range="2y", interval="1d")["chart"]["result"] or [{}])[0]
    if not x.get("timestamp") or not x["indicators"].get("adjclose"):
        raise s.SourceError("ingen justerede kurser")
    q, adj, off = x["indicators"]["quote"][0], x["indicators"]["adjclose"][0]["adjclose"], x["meta"].get("gmtoffset", 0)
    # Dagens kurs er først endelig efter luk.
    last = (now if now.hour >= 19 else now - timedelta(1)).date().isoformat()
    out = {datetime.fromtimestamp(t + off, r.timezone.utc).date().isoformat(): [a, c * (v or 0)]
           for t, a, c, v in zip(x["timestamp"], adj, q["close"], q["volume"]) if a and c}
    return {d: v for d, v in out.items() if d <= last}


def fetch(now):
    uni = json.loads((HERE / "paper_d_universe.json").read_text())
    s._yahoo_rate = s.Throttle(4)
    ok, bad = s.many({k: (lambda k=k: prices(k, now)) for n in uni for k in uni[n]} | {WORLD: lambda: prices(WORLD, now)})
    if WORLD not in ok or len(bad) > .1 * sum(map(len, uni.values())):
        raise s.SourceError(f"for mange kurser mangler ({len(bad)}); intet er bogført")
    return {n: {k: ok[k] for k in uni[n] if k in ok} for n in uni}, ok[WORLD], sorted(bad)


def spreads(symbols):
    """Halv forskel mellem købs- og salgskurs, kun når børsen er åben."""
    out = []
    for i in range(0, len(symbols), 50):
        d = s.yahoo("/v7/finance/quote", symbols=",".join(symbols[i:i + 50]), fields="bid,ask,marketState")
        for q in d["quoteResponse"]["result"]:
            b, a = q.get("bid") or 0, q.get("ask") or 0
            if q.get("marketState") == "REGULAR" and 0 < b < a < b * 1.2:
                out.append((a - b) / (a + b))
    return out


def day(m, u, n, t):
    """Handelsdagen efter månedens slutning, eller None hvis den ikke er lukket endnu."""
    i = u.ends[n][t] + 1
    return i if i < len(m.days) else None


def step(log, u, world, now, bad=()):
    """Bogfør nye signaler og afsluttede perioder. Gamle linjer ændres aldrig."""
    for t, month in enumerate(u.months):
        if month < FIRST or month >= now.strftime("%Y-%m") or t < 12:
            continue
        at = {n: day(m, u, n, t) for n, m in u.m.items()}
        done = all(v is not None for v in at.values())
        if month not in [x["month"] for x in log["signals"]]:
            old = {tuple(x) for x in log["signals"][-1]["hold"]} if log["signals"] else set()
            p = u.rank(t)
            new = {k for k, v in p.items() if v > nm.BUY or (k in old and v > nm.KEEP)}
            log["signals"].append({"month": month, "recorded": now.isoformat(timespec="minutes"), "late": any(v is not None for v in at.values()),
                                   "hold": sorted(new), "no_data": list(bad)})
        i = [x["month"] for x in log["signals"]].index(month)
        if i and done and month not in [x["month"] for x in log["periods"]]:
            sig, prev = log["signals"][i - 1], log["signals"][i - 2] if i > 1 else None
            log["periods"].append({"month": month, "late": sig["late"], **period(u, world, sig, prev, u.months.index(sig["month"]), t)})
    return log


def period(u, world, sig, prev, a, b):
    """Afkast fra handelsdagen efter måned a til handelsdagen efter måned b (eller seneste luk, hvis b er None)."""
    ret, gone, peers = {}, [], set(u.rank(a))
    hold, old = {tuple(x) for x in sig["hold"]}, {tuple(x) for x in prev["hold"]} if prev else set()
    for n, k in sorted(hold | peers):
        m = u.m[n]
        end = len(m.days) - 1 if b is None else day(m, u, n, b)
        v = m.ret(k, day(m, u, n, a), end) if k in m.close else None
        ret[n, k] = None if v is None else min(v, nm.CAP)
        if v is None:
            gone.append(k)
    base = {n: st.mean(v for x, v in ret.items() if x[0] == n and x in peers and v is not None) for n in u.m}
    own = [(ret[x], base[x[0]]) for x in sorted(hold) if ret[x] is not None]
    traded = 1 - len(old & hold) / len(hold) if prev else .5
    m = u.m["dk"]
    d0, d1 = m.days[day(m, u, "dk", a)], m.days[-1 if b is None else day(m, u, "dk", b)]
    w = [world[max(d for d in world if d <= x)][0] for x in (d0, d1)]
    gross, group = st.mean(x for x, _ in own), st.mean(x for _, x in own)
    return {"from": d0, "to": d1, "gross": gross, "net": gross - 2 * traded * nm.SIDE, "group": group,
            "excess": gross - group - 2 * traded * nm.SIDE, "world": w[1] / w[0] - 1, "traded": traded,
            "missing": [k for k in gone if k in {x[1] for x in hold}]}


def open_period(log, u, world):
    """Foreløbig stilling siden seneste handel. Bogføres ikke."""
    if not log["signals"] or log["signals"][-1]["month"] not in u.months:
        return None
    sig, prev, t = log["signals"][-1], log["signals"][-2] if len(log["signals"]) > 1 else None, u.months.index(log["signals"][-1]["month"])
    return period(u, world, sig, prev, t, None) if all(day(m, u, n, t) is not None for n, m in u.m.items()) else None


def verdict(log):
    x, sp = [p["excess"] for p in log["periods"] if not p["late"]], [v["half"] for v in log["spreads"]]
    if not log.get("stopped"):
        if len(x) >= 12 and sp and st.median(sp) + nm.FEE > nm.STRESS:
            log["stopped"] = "STOPPET: handel er for dyr"
        elif len(x) >= 24 and sum(x[:24]) < -.05:
            log["stopped"] = "STOPPET: merafkastet er for lavt"
    if log.get("stopped"):
        return log["stopped"]
    if len(x) >= 60 and nm.stats([("", v) for v in x])["t"] > 2:
        return "BESTÅET"
    return "Kører" if log["signals"] else "Venter på første signal"


def seal(log):
    """Kontrolsum over alt bogført, så en afskrivningsfejl eller rettelse i loggen opdages."""
    body = json.dumps({k: v for k, v in log.items() if k != "sha"}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def run(path, now=None):
    now = now or datetime.now(CPH)
    log = json.loads(path.read_text()) if path.exists() else {"signals": [], "periods": [], "spreads": []}
    if log.get("sha") not in (None, seal(log)):
        raise SystemExit("Loggen er ændret siden sidste kørsel. Intet er bogført.")
    px, world, bad = fetch(now)
    u = nm.Universe(px)
    before = len(log["signals"]), len(log["periods"])
    if not log.get("stopped"):
        step(log, u, world, now, bad)
    held = [k for _, k in log["signals"][-1]["hold"]] if log["signals"] else [k for (_, k) in u.rank(len(u.months) - 1)]
    try:
        half = spreads(held)
    except s.SourceError:
        half = []
    if len(half) >= 10:
        log["spreads"].append({"at": now.isoformat(timespec="minutes"), "half": st.median(half), "stocks": len(half)})
    log["open"], log["checked"], log["verdict"] = open_period(log, u, world), now.isoformat(timespec="minutes"), verdict(log)
    log["sha"] = seal(log)
    path.write_text(json.dumps(log, ensure_ascii=False))
    return {"nye signaler": len(log["signals"]) - before[0], "nye perioder": len(log["periods"]) - before[1],
            "status": log["verdict"], "mangler data": bad, "spreads": log["spreads"][-1:], "open": log["open"]}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]) if len(sys.argv) > 1 else r.DATA / "test-d.json"), indent=1, ensure_ascii=False))
