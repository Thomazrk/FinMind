"""Hvor stor er momentum uden survivorship-bias, og kan Test B overhovedet måle den? Låst før tallene blev set.

    python3 momentum.py

KILDE: Kenneth Frenchs databibliotek (Dartmouth). Porteføljerne indeholder også aktier, der senere blev afnoteret.
HOVEDTAL (låst): Europa, de to største størrelsesgrupper, femtedelen med stærkest 12-1 momentum, værdivægtet,
minus det europæiske marked, minus 0,07 % om måneden (0,10 % pr. side ved ca. 35 % månedlig udskiftning).
Perioder: hele historikken og fra 2010. USA vises til sammenligning.
STYRKE: udsving i en koncentreret dansk top-5 måles på de 25 mest omsatte aktier i dk-prices.json. Kun udsvinget bruges;
det danske afkast vises ikke, fordi listen kun rummer overlevende.

Afkast er i dollar på begge sider af sammenligningen. Europa er ikke Danmark, og tallene ændrer ikke Test B.
"""
import io
import json
import math
import statistics as st
import urllib.request
import zipfile

import dk_drift as dk
import research as r

BASE, COST = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/", .0007
FILES = {"Europa": ("Europe_25_Portfolios_ME_Prior_12_2_CSV.zip", "Europe_3_Factors_CSV.zip"),
         "USA": ("25_Portfolios_ME_Prior_12_2_CSV.zip", "F-F_Research_Data_Factors_CSV.zip")}


def table(text):
    """Første månedstabel i filen: {ååååmm: [afkast]}. Manglende værdier er -99.99 eller -999."""
    out = {}
    for line in text.splitlines():
        c = [x.strip() for x in line.split(",")]
        if len(c) > 2 and len(c[0]) == 6 and c[0].isdigit():
            out[c[0]] = [None if float(x) <= -99 else float(x) / 100 for x in c[1:] if x]
        elif out:
            break
    return out


def load(name):
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "research-terminal/1.0"})
    with urllib.request.urlopen(req, timeout=30) as f, zipfile.ZipFile(io.BytesIO(f.read())) as z:
        return table(z.read(z.namelist()[0]).decode("latin-1"))


def excess(port, fact, sizes=(3, 4), rank=4):
    """Rækkefølgen er størrelse 1-5 gange momentum 1-5. Marked = (Mkt-RF) + RF."""
    return {m: st.mean(p[s * 5 + rank] for s in sizes) - fact[m][0] - fact[m][-1] - COST
            for m, p in port.items() if m in fact and all(p[s * 5 + rank] is not None for s in sizes)}


def stats(x):
    m, sd = st.mean(x), st.stdev(x)
    return {"months": len(x), "mean_year": m * 12, "sd_year": sd * math.sqrt(12), "t": m / (sd / math.sqrt(len(x))),
            "positive_24m": st.mean(sum(x[i:i + 24]) > 0 for i in range(len(x) - 23)) if len(x) > 23 else None}


def danish_sd(n=5):
    """Årligt udsving i top-5 efter 12-1 momentum mod ligevægt af de 25 mest omsatte."""
    m = dk.Market(json.loads((r.DATA / "dk-prices.json").read_text()))
    ends = [i for i in range(len(m.days) - 1) if m.days[i][:7] != m.days[i + 1][:7]]
    out = []
    for k in range(12, len(ends) - 1):
        a, b, now, nxt = ends[k - 12], ends[k - 1], ends[k], ends[k + 1]
        turn = {s: st.median(v[now - 60:now]) for s, v in m.turn.items() if now >= 60}
        big = [s for s in sorted(turn, key=turn.get, reverse=True)[:25]
               if m.ret(s, a, b) is not None and m.ret(s, now, nxt) is not None]
        if len(big) < 15:
            continue
        top = sorted(big, key=lambda s: -m.ret(s, a, b))[:n]
        out.append(st.mean(m.ret(s, now, nxt) for s in top) - st.mean(m.ret(s, now, nxt) for s in big))
    return {"months": len(out), "sd_year": st.stdev(out) * math.sqrt(12)}


def report():
    out = {}
    for region, (p, f) in FILES.items():
        port, fact = load(p), load(f)
        for name, kw in (("store vindere", {}), ("små vindere", {"sizes": (0, 1)}), ("store tabere", {"rank": 0})):
            x = excess(port, fact, **kw)
            out[f"{region}, {name}"] = {"fra": min(x), "til": max(x), "hele": stats(list(x.values())),
                                        "fra 2010": stats([v for k, v in x.items() if k >= "201001"])}
    d = out["dansk top-5"] = danish_sd()
    mean = out["Europa, store vindere"]["fra 2010"]["mean_year"]
    for years in (1, 2):
        out[f"styrke efter {years} år"] = r.power(mean / 12, d["sd_year"] / math.sqrt(12), years * 12)
    out["år til 80 %"] = r.needed(mean / 12, d["sd_year"] / math.sqrt(12)) / 12 if mean > 0 else None
    return out


if __name__ == "__main__":
    res = report()
    (r.DATA / "momentum.json").write_text(json.dumps(res))
    print(json.dumps(res, indent=1, ensure_ascii=False))
