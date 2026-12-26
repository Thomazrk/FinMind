"""Forbedrer små vindere en portefølje, der mest er verdensindekset? Låst før tallene blev set.

    python3 blend.py

HOVEDMÅL (låst): alfa, dvs. det afkast der er tilbage, når udsvinget med verdensmarkedet er trukket fra
(regression på månedsafkast over den korte rente). Er alfa positiv, forbedrer en lille andel forholdet mellem afkast og risiko.
- A: europæiske små vindere (Kenneth French, afnoterede med) mod det udviklede verdensmarked, fra 2010, i dollar.
  Omkostning 0,49 % om måneden: 35 % skiftes, 0,70 % pr. handel.
- B: vores egen regel (nordic_momentum.py) mod MSCI World-fonden EUNL.DE, fra 2012, i kroner, efter 0,70 % pr. handel.
JA kræver alt: alfa > 0 og t > 2 i både A og B, og alfa > 0 i begge fra 2021. Ellers NEJ.
Illustration: 80 % verden og 20 % små vindere, genafstemt månedligt. Den kan ikke ændre dommen.

BIAS: B mangler afnoterede aktier. Dollarrenten bruges som kort rente i begge. Euro regnes som fast mod kroner
for fonden. Tallene ændrer ikke Test D.
"""
import json
import math
import statistics as st

import momentum as mo
import nordic_momentum as nm
import research as r
import sources as s

COST_A = 2 * .35 * .007


def alpha(y, x):
    """Alfa pr. år, t-værdi og beta fra en almindelig regression."""
    n, mx, my = len(x), st.mean(x), st.mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    beta = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx
    a0 = my - beta * mx
    var = sum((b - a0 - beta * a) ** 2 for a, b in zip(x, y)) / (n - 2)
    return {"months": n, "alpha_year": a0 * 12, "t": a0 / math.sqrt(var * (1 / n + mx * mx / sxx)), "beta": beta}


def summary(rows, start):
    """rows: [(måned ååååmm, kandidat, verden, rente)]"""
    v = [x for x in rows if x[0] >= start]
    w, mix = [x[2] for x in v], [.8 * x[2] + .2 * x[1] for x in v]

    def one(z):
        ex = [a - b[3] for a, b in zip(z, v)]
        return {**nm.growth(z), "sharpe": st.mean(ex) / st.stdev(ex) * math.sqrt(12)}
    return {**alpha([x[1] - x[3] for x in v], [x[2] - x[3] for x in v]), "from": v[0][0], "to": v[-1][0],
            "correlation": st.correlation([x[1] for x in v], w), "world": one(w), "mix": one(mix), "alone": one([x[1] for x in v])}


def history(sym):
    x = s.yahoo("/v8/finance/chart/" + sym, crumb=False, period1=1306886400, period2=1798243200, interval="1d")["chart"]["result"][0]
    c = (x["indicators"].get("adjclose") or [{}])[0].get("adjclose") or x["indicators"]["quote"][0]["close"]
    return sorted((s.datetime.fromtimestamp(t, s.timezone.utc).date().isoformat(), v) for t, v in zip(x["timestamp"], c) if v)


def between(h, a, b):
    p = [next(v for d, v in reversed(h) if d <= x) for x in (a, b)]
    return p[1] / p[0] - 1


def european(ranks=(4,)):
    port, dev = mo.load(mo.FILES["Europa"][0]), mo.load("Developed_3_Factors_CSV.zip")
    return [(m, st.mean(p[z * 5 + k] for z in (0, 1) for k in ranks) - (COST_A if ranks == (4,) else 0), dev[m][0] + dev[m][3], dev[m][3])
            for m, p in sorted(port.items()) if m in dev and None not in p]


def nordic(rf):
    u = nm.load()
    hold, world, prev, out = u.hold(nm.BUY, nm.KEEP), history("EUNL.DE"), set(), []
    fx = {"stockholm": history("SEKDKK=X"), "helsinki": history("EURDKK=X")}
    for t in sorted(hold):
        if t + 1 >= len(u.months) or any(u.ends[n][t + 1] + 1 >= len(m.days) for n, m in u.m.items()):
            continue
        z, money = [], {}
        for n, k in hold[t]:
            m, a, b = u.m[n], u.ends[n][t] + 1, u.ends[n][t + 1] + 1
            if n not in money:
                money[n] = between(fx[n], m.days[a], m.days[b]) if n in fx else 0
            v = m.ret(k, a, b)
            if v is not None:
                z.append((1 + min(v, nm.CAP)) * (1 + money[n]) - 1)
        m, traded = u.m["dk"], 1 - len(prev & hold[t]) / len(hold[t]) if prev else .5
        month = u.months[t + 1].replace("-", "")
        out.append((month, st.mean(z) - 2 * traded * nm.SIDE,
                    between(world, m.days[u.ends["dk"][t] + 1], m.days[u.ends["dk"][t + 1] + 1]), rf.get(month, rf[max(rf)])))
        prev = hold[t]
    return out


def verdict(parts, recent):
    return "JA" if all(p["alpha_year"] > 0 and p["t"] > 2 for p in parts) and all(p["alpha_year"] > 0 for p in recent) else "NEJ"


def report():
    a = european()
    b = nordic({x[0]: x[3] for x in a})
    main, recent = [summary(a, "201001"), summary(b, "201201")], [summary(a, "202101"), summary(b, "202101")]
    return {"verdict": verdict(main, recent), "A": main[0], "B": main[1], "A 2021": recent[0], "B 2021": recent[1],
            "A hele": summary(a, "199011"), "A små uden momentum": summary(european(range(5)), "201001")}


if __name__ == "__main__":
    res = report()
    (r.DATA / "blend.json").write_text(json.dumps(res))
    print(json.dumps(res, indent=1, ensure_ascii=False))
