"""Små nordiske vindere: kan momentum betale for sine egne handler?

    python3 nordic_momentum.py cost      # udskiftning og omkostning, viser aldrig afkast
    python3 nordic_momentum.py report    # afkast efter reglen herunder

REGEL (låst og committet, efter omkostningen var målt, men før noget afkast blev regnet):
- Små aktier i København, Stockholm og Helsinki: uden for den mest omsatte tredjedel på egen børs og mindst
  300.000 kr. i median daglig omsætning. Momentum er afkast fra 12 til 1 måned før, rangeret på egen børs.
- Ved månedens slutning købes top 20 %. En aktie beholdes, til den falder under top 40 %. Lige store andele.
- Handel ved lukket DAGEN EFTER månedens slutning.
- Hovedmål: månedligt afkast minus ligevægtet snit af små aktier på samme børs, minus 0,70 % pr. handel.
- Et månedsafkast over +100 % sættes til +100 %, så enkelte datafejl ikke bærer resultatet.
BESTÅET kræver alt: middel > 0, t > 2, middel > 0 før og efter 1. januar 2019, og middel > 0 ved 1,00 % pr. handel.
Alt andet er robusthed og kan ikke redde et dumpet hovedmål.

BIAS: afnoterede aktier mangler i både portefølje og sammenligning. Omkostningen er et statistisk skøn ud fra
høj, lav og luk i det seneste år, ikke målte købs- og salgskurser. Aktierne er delvist set i dk_drift og nordic_drift,
men aldrig sorteret på momentum.
"""
import json
import math
import statistics as st
import sys

import dk_drift as dk
import research as r

MARKETS = {"dk": 1.0, "stockholm": .67, "helsinki": 7.46}  # omtrentlig kurs til danske kroner
FLOOR, FEE = 300_000, .0025
SIDE, STRESS, BUY, KEEP, SPLIT, CAP = .007, .01, .8, .6, "2019-01", 1.0


class Universe:
    """Alle tre børser på fælles månedsafslutninger. Små = uden for den mest omsatte tredjedel på egen børs."""

    def __init__(self, prices):
        self.m = {n: dk.Market(p, FLOOR / MARKETS[n]) for n, p in prices.items()}
        months = sorted(set.intersection(*({d[:7] for d in m.days} for m in self.m.values())))
        self.ends = {n: [max(i for i, d in enumerate(m.days) if d[:7] == k) for k in months] for n, m in self.m.items()}
        self.months, self.ranks = months, {}

    def rank(self, t):
        """{(børs, aktie): percentil} for 12-1 momentum blandt små aktier på egen børs. 1 er stærkest."""
        if t not in self.ranks:
            out = {}
            for n, m in self.m.items():
                a, b, now = self.ends[n][t - 12], self.ends[n][t - 1], self.ends[n][t]
                med = {k: st.median(v[now - 60:now]) for k, v in m.turn.items() if m.close[k][a]}
                order = sorted(med, key=lambda k: -med[k])
                small = [k for k in order[len(order) // 3:] if med[k] >= m.floor]
                small.sort(key=lambda k: m.ret(k, a, b))
                out |= {(n, k): (j + 1) / len(small) for j, k in enumerate(small)}
            self.ranks[t] = out
        return self.ranks[t]

    def hold(self, buy=.8, keep=.8, every=1, start=12):
        """Beholdning pr. måned. Køb over `buy`, behold så længe aktien er over `keep`."""
        now, out = set(), {}
        for t in range(start, len(self.months)):
            if (t - start) % every == 0:
                p = self.rank(t)
                now = {k for k, v in p.items() if v > buy or (k in now and v > keep)}
            out[t] = now
        return out


def spread(rows):
    """Abdi og Ranaldo (2017): effektiv forskel mellem købs- og salgskurs ud fra høj, lav og luk."""
    v = [(math.log(c), (math.log(h) + math.log(lo)) / 2) for h, lo, c, q in rows if h and lo and c and q]
    if len(v) < 60:
        return None
    return math.sqrt(max(4 * st.mean((a[0] - a[1]) * (a[0] - b[1]) for a, b in zip(v, v[1:])), 0))


def churn(hold):
    """Andel af porteføljen, der skiftes pr. måned."""
    h = list(hold.values())
    return st.mean(1 - len(a & b) / len(b) for a, b in zip(h, h[1:]) if a and b)


def load():
    return Universe({n: json.loads((r.DATA / f"{n}-prices.json").read_text()) for n in MARKETS})


VARIANTS = {"månedlig, top 20 %": {}, "månedlig, sælg under top 40 %": {"keep": .6}, "månedlig, sælg under top 50 %": {"keep": .5},
            "kvartalsvis, top 20 %": {"every": 3}, "kvartalsvis, sælg under top 40 %": {"every": 3, "keep": .6}}


def cost():
    u, o = load(), json.loads((r.DATA / "nordic-ohlc.json").read_text())
    sp = {k: spread(v) for k, v in o.items()}
    t = len(u.months) - 1
    for n, m in u.m.items():
        now = u.ends[n][t]
        med = sorted(((st.median(v[now - 60:now]), k) for k, v in m.turn.items() if sp.get(k) is not None), reverse=True)
        for name, part in (("top 10", med[:10]), ("små", [x for x in med if (n, x[1]) in u.rank(t)])):
            print(n, name, len(part), "median spread %.2f %%" % (100 * st.median(sp[k] for _, k in part)))
    for name, kw in VARIANTS.items():
        h = u.hold(**kw)
        s = [sp[k] for _, k in h[t] if sp.get(k) is not None]
        c, side = churn(h), st.mean(s) / 2 + FEE
        print(f"{name}: {len(h[t])} aktier, skifter {c:.0%} pr. måned, {side:.2%} pr. handel, {2 * c * 12 * side:.1%} om året")


def simulate(u, hold):
    """Pr. måned: (måned, merafkast, afkast, sammenligning, andel handlet pr. side). Alt før omkostning."""
    out, prev = [], set()
    for t in sorted(hold):
        p, ret = u.rank(t), {}
        if t + 1 >= len(u.months) or not hold[t] or any(u.ends[n][t + 1] + 1 >= len(m.days) for n, m in u.m.items()):
            continue
        for n, k in set(p) | hold[t]:
            v = u.m[n].ret(k, u.ends[n][t] + 1, u.ends[n][t + 1] + 1)
            ret[n, k] = None if v is None else min(v, CAP)
        base = {n: st.mean(ret[x] for x in p if x[0] == n and ret[x] is not None) for n in u.m}
        own = [(ret[x], base[x[0]]) for x in hold[t] if ret[x] is not None]
        a, b = st.mean(x for x, _ in own), st.mean(x for _, x in own)
        out.append((u.months[t + 1], a - b, a, b, 1 - len(prev & hold[t]) / len(hold[t]) if prev else .5))
        prev = hold[t]
    return out


def net(rows, side):
    return [(d, x - 2 * c * side) for d, x, _, _, c in rows]


def stats(rows):
    x = [v for _, v in rows]
    m, sd = st.mean(x), st.stdev(x)
    return {"months": len(x), "year": m * 12, "sd_year": sd * math.sqrt(12), "t": m / (sd / math.sqrt(len(x)))}


def verdict(main, halves, stress):
    return "BESTÅET" if min(main["year"], stress["year"], *(h["year"] for h in halves)) > 0 and main["t"] > 2 else "DUMPET"


def growth(x):
    w = top = 1
    fall = 0
    for v in x:
        w *= 1 + v
        top = max(top, w)
        fall = min(fall, w / top - 1)
    return {"year": w ** (12 / len(x)) - 1, "worst_fall": fall}


def report():
    u = load()
    rows = simulate(u, u.hold(BUY, KEEP))
    main, stress = stats(net(rows, SIDE)), stats(net(rows, STRESS))
    halves = [stats([x for x in net(rows, SIDE) if (x[0] >= SPLIT) == late]) for late in (False, True)]
    low = simulate(u, {t: {k for k, v in u.rank(t).items() if v <= .2} for t in range(12, len(u.months))})
    out = {"verdict": verdict(main, halves, stress), "main": main, "halves": halves, "stress": stress,
           "gross": stats(net(rows, 0)), "losers_gross": stats(net(low, 0)),
           "since_2021": stats([x for x in net(rows, SIDE) if x[0] >= "2021"]),
           "portfolio": growth([a - 2 * c * SIDE for _, _, a, _, c in rows]), "small_stocks": growth([b for *_, b, _ in rows]),
           "markets": {}, "variants": {k: stats(net(simulate(u, u.hold(**kw)), SIDE)) for k, kw in VARIANTS.items()}}
    for n in MARKETS:
        out["markets"][n] = stats(net(simulate(u, {t: {x for x in h if x[0] == n} for t, h in u.hold(BUY, KEEP).items()}), SIDE))
    (r.DATA / "nordic-momentum.json").write_text(json.dumps({**out, "rows": rows}))
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["cost"]:
        cost()
    else:
        print(json.dumps(report(), indent=1, ensure_ascii=False))
