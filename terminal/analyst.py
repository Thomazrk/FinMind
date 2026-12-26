"""Test E: Claude som analytiker med fiktive penge. Fastfrosset 26-12-2026, før første beslutning.

    python3 analyst.py prepare log.json mappe    # find nye regnskaber og læg en sagsmappe til hvert
    python3 analyst.py book log.json mappe MODEL # bogfør mappe/decisions.json
    python3 analyst.py settle log.json           # gør op efter 5 og 20 handelsdage

FIKTIVE PENGE. Programmet kan ikke sende ordrer og kender ingen broker.

SPØRGSMÅL: vurderer Claude et regnskab bedre end markedet og bedre end en simpel EPS-regel?
REGEL (låst):
- Selskaber i analyst_universe.json, hvis regnskabsmeddelelse ligger på PR Newswire (77 af 400 i oktober og november 2026). De øvrige kan
  ikke læses herfra og indgår ikke.
- Hverdage i januar, februar, april, maj, juli, august, oktober og november, før børsen lukker i New York. Højst 8 regnskaber om dagen: dem, færrest analytikere følger.
- For hvert regnskab bogføres LONG, SHORT eller INGEN, sandsynligheden for at slå MDY over 20 dage, og hvorfor.
  LONG kræver mindst 55 %, SHORT højst 45 %. Kun sagsmappen må bruges.
- Indgang ved første luk efter bogføringen. Udgang efter 20 handelsdage. Afkast mod MDY minus 0,20 %. 5.000 fiktive kr. pr. handel.
- Målestok: samme regnskaber handlet efter fortegnet på EPS-surprise, når den er mindst 10 %. Mangler tallet hos Yahoo ved
  bogføringen, hentes det senere; indgangen er den samme.
DOM, én gang, ved de første 100 afsluttede handler (LONG og SHORT):
- BESTÅET kræver middel > 0, t > 2 klynget på uge, og højere middel end målestokken.
- Ellers IKKE VIST. Er middel under 0, stopper testen.
5 dage, træfsikkerhed på sandsynligheder og resultater pr. model er kun til oplysning.

BIAS: kan ikke prøves på fortiden, fordi Claude kan kende udfaldet. Selskaber på PR Newswire er ikke nødvendigvis som resten.
Lånegebyr ved short er ikke med. Consensus er Yahoos tal samme dag.
"""
import hashlib
import html
import json
import re
import statistics as st
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import research as r
import sources as s

HERE = Path(__file__).parent
COST, HOLD, MAX, GOAL, STAKE, TEXT = .002, 20, 8, 100, 5000, 14_000
UA = "research-terminal/1.0"
NOISE = {"inc", "incorporated", "corp", "corporation", "co", "company", "plc", "ltd", "limited", "group", "holdings", "holding", "class", "cl",
         "a", "b", "c", "trust", "llc", "reit", "nv", "lp", "sa", "com", "the", "new"}
REPORT = re.compile(r"\b(reports?|announces?|reported|posts?|delivers?|releases?|results)\b.*\b(results|earnings|quarter)\b|\b(quarter|year)\b.*\bresults\b", re.I)
PREVIEW = re.compile(r"\b(to (report|host|announce|release|hold|discuss|present|webcast)|schedules?|scheduled|dates?|conference call|webcast|preliminary proxy|"
                     r"clinical|trial|study|phase)\b", re.I)


def key(name):
    return [w for w in re.findall(r"[a-z0-9]+", name.lower().replace("'", "").replace("’", "").replace("&", " and ")) if w not in NOISE]


def match(title, companies):
    """Symbol for det selskab, overskriften begynder med. Hele navnet skal passe, så ONE Gas ikke bliver til OneMain."""
    t = key(title)
    hits = [(len(k), sym) for sym, n in companies.items() if (k := key(n)) and t[:len(k)] == k]
    return max(hits)[1] if hits else None


def releases():
    """Meddelelser de seneste ca. tre dage fra PR Newswires egen oversigt."""
    out = []
    index = s.fetch("https://www.prnewswire.com/sitemap-news.xml", UA)
    for page in re.findall(r"<loc>\s*(\S+?)\s*</loc>", text(index)):
        for b in text(s.fetch(html.unescape(page), UA)).split("<url>")[1:]:
            f = {k: re.search(p, b, re.S) for k, p in (("url", r"<loc>\s*(\S+?)\s*</loc>"), ("published", r"publication_date>\s*(\S+?)\s*<"),
                                                       ("title", r"<news:title>\s*(.*?)\s*</news:title>"))}
            if all(f.values()):
                out.append({k: html.unescape(v.group(1)) for k, v in f.items()})
    if len(out) < 100:
        raise s.SourceError(f"PR Newswires oversigt er ufuldstændig ({len(out)} meddelelser)")
    return out


def text(x):
    return x.decode("utf-8", "ignore") if isinstance(x, bytes) else x


def is_report(title):
    """Et regnskab, ikke en indkaldelse eller et rent udbytte."""
    return bool(REPORT.search(title) and not PREVIEW.search(title) and (re.search(r"results|earnings", title, re.I) or not re.search("dividend", title, re.I)))


def find(items, companies, seen):
    out = {}
    for x in sorted(items, key=lambda x: x["published"]):
        sym = match(x["title"], companies)
        if sym and x["url"] not in seen and is_report(x["title"]):
            out.setdefault(sym, {**x, "symbol": sym})
    return list(out.values())


def numbers(sym, now):
    q = s.summary(sym, "earningsHistory,earningsTrend,financialData,price")
    hist = [h for h in (q.get("earningsHistory") or {}).get("history") or [] if h and h.get("quarter")]
    last = max(hist, key=lambda h: h["quarter"], default={})
    # Ældre kvartal end 80 dage er ikke det netop meldte.
    fresh = last if last and now.timestamp() - last["quarter"] < 80 * 86400 else {}
    fin, bars = q.get("financialData") or {}, s.chart(sym, "3mo")["bars"]
    trend = [{"period": t["period"], "end": t.get("endDate"), "eps_now": (t.get("epsTrend") or {}).get("current"),
              "eps_7_days_ago": (t.get("epsTrend") or {}).get("7daysAgo"), "revenue": (t.get("revenueEstimate") or {}).get("avg")}
             for t in (q.get("earningsTrend") or {}).get("trend") or [] if t["period"] in ("0q", "+1q", "0y", "+1y")]
    return {"analysts": fin.get("numberOfAnalystOpinions"), "eps": fresh.get("epsActual"), "eps_consensus": fresh.get("epsEstimate"),
            "surprise": fresh.get("surprisePercent"), "consensus": trend, "market_cap": (q.get("price") or {}).get("marketCap"),
            "closes": [[b["t"], round(b["c"], 2)] for b in bars[-8:]]}


def body(url):
    """Selve meddelelsen: begyndelsen plus de afsnit, der nævner guidance eller engangsposter."""
    t = re.sub(r"<(script|style|header|footer|nav).*?</\1>", " ", text(s.fetch(url, UA)), flags=re.S)
    p = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip() for x in re.split(r"</(?:p|tr|li|h\d)>", t)]
    p = [x for x in p if len(x) > 20]
    head, size = [], 0
    for x in p:
        if size + len(x) > TEXT * .7:
            break
        head.append(x)
        size += len(x)
    extra = [x for x in p[len(head):] if re.search(r"guidance|outlook|expects?|impairment|one-time|restructuring|excluding|non-recurring|charge", x, re.I)]
    return "\n".join(head) + "\n\n[Uddrag af resten]\n" + "\n".join(extra)[:int(TEXT * .3)]


def prepare(log, folder, now):
    companies = json.loads((HERE / "analyst_universe.json").read_text())["companies"]
    seen = {x["url"] for x in log["cases"]} | set(log["skipped"])
    new = find(releases(), companies, seen)
    ok, bad = s.many({x["symbol"]: (lambda x=x: numbers(x["symbol"], now)) for x in new})
    ready = sorted((x for x in new if x["symbol"] in ok), key=lambda x: (ok[x["symbol"]]["analysts"] or 0, x["symbol"]))
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for x in ready:
        if len(cases) == MAX:
            break
        try:
            cases.append({**x, **ok[x["symbol"]], "text": body(x["url"])})
        except s.SourceError as e:
            bad[x["symbol"]] = str(e)
    (folder / "cases.json").write_text(json.dumps({"prepared": now.isoformat(timespec="seconds"), "all": [x["url"] for x in ready if x["symbol"] not in bad], "cases": cases},
                                                  ensure_ascii=False, indent=1))
    return {"fundet": len(new), "til vurdering": [f"{c['symbol']}: {c['title']}" for c in cases], "fejl": bad}


def book(log, folder, model, now):
    """decisions.json: {symbol: {"side": "LONG|SHORT|INGEN", "chance": 0-100, "why": "...", "flags": "..."}}"""
    f, d = json.loads((folder / "cases.json").read_text()), json.loads((folder / "decisions.json").read_text())
    if set(d) != {c["symbol"] for c in f["cases"]}:
        raise SystemExit("Der skal være præcis én beslutning pr. sag. Intet er bogført.")
    if now - datetime.fromisoformat(f["prepared"]) > timedelta(hours=3):
        raise SystemExit("Sagsmappen er over 3 timer gammel. Forbered igen. Intet er bogført.")
    rows, seen = [], {x["url"] for x in log["cases"]}
    for c in f["cases"]:
        x = d[c["symbol"]]
        right = {"LONG": x["chance"] >= 55, "SHORT": x["chance"] <= 45, "INGEN": True}.get(x["side"], False)
        if not right or not 0 <= x["chance"] <= 100 or not x["why"].strip() or c["url"] in seen:
            raise SystemExit(f"Ugyldig beslutning for {c['symbol']}. Intet er bogført.")
        rows.append({"symbol": c["symbol"], "title": c["title"], "url": c["url"], "published": c["published"], "booked": now.isoformat(timespec="seconds"),
                     "side": x["side"], "chance": x["chance"], "why": x["why"], "flags": x.get("flags", ""), "surprise": c["surprise"],
                     "analysts": c["analysts"], "model": model, "entry": None, "5": None, "20": None})
    log["cases"] += rows
    log["skipped"] = (log["skipped"] + [u for u in f["all"] if u not in {c["url"] for c in f["cases"]}])[-500:]
    return {"bogført": len(rows), "handler": sum(x["side"] != "INGEN" for x in rows)}


def final(closes, now):
    """Kun endelige lukkekurser: dagens tæller først efter 16:15 i New York."""
    et = now.astimezone(r.NY)
    last = (et if (et.hour, et.minute) >= (16, 15) else et - timedelta(1)).date().isoformat()
    return {d: v for d, v in closes.items() if d <= last}


def late_surprise(x, now):
    """EPS-surprise til målestokken, når Yahoo ikke havde den ved bogføringen."""
    hist = (s.summary(x["symbol"], "earningsHistory").get("earningsHistory") or {}).get("history") or []
    pub = datetime.fromisoformat(x["published"].replace("Z", "+00:00")).timestamp()
    fit = [h for h in hist if h and h.get("quarter") and 0 < pub - h["quarter"] < 80 * 86400]
    return max(fit, key=lambda h: h["quarter"]).get("surprisePercent") if fit else None


def settle(log, now, closes=r.closes, surprise=late_surprise):
    todo = [x for x in log["cases"] if x["20"] is None and not x.get("lost")]
    ok, bad = s.many({k: (lambda k=k: final(closes(k), now)) for k in {x["symbol"] for x in todo} | {"MDY"}})
    if "MDY" not in ok:
        raise s.SourceError("MDY mangler; intet er gjort op")
    for x in log["cases"]:
        if x["surprise"] is None and now - datetime.fromisoformat(x["booked"]) < timedelta(days=60):
            try:
                x["surprise"] = surprise(x, now)
            except s.SourceError as e:
                bad[x["symbol"]] = str(e)
    for x in todo:
        if x["symbol"] not in ok:
            continue
        x["entry"], d = r.drift(ok[x["symbol"]], ok["MDY"], datetime.fromisoformat(x["booked"]), (5, HOLD))
        for h in (5, HOLD):
            x[str(h)] = d[h]
        # Opkøbt eller afnoteret før udgang: bogføres åbent i stedet for at forsvinde.
        if x["20"] is None and now - datetime.fromisoformat(x["booked"]) > timedelta(days=45):
            x["lost"] = True
    return bad


def sign(x):
    return {"LONG": 1, "SHORT": -1}.get(x["side"], 0)


def result(rows, h="20"):
    v = [(x["entry"], sign(x) * x[h] - COST) for x in rows if sign(x) and x[h] is not None]
    return r.stats(v) if len(v) > 2 else {"n": len(v), **({"mean": st.mean(q for _, q in v)} if v else {})}


def eps_rule(rows, h="20"):
    return result([{**x, "side": "LONG" if x["surprise"] > 0 else "SHORT"} for x in rows if x["surprise"] is not None and abs(x["surprise"]) >= .1], h)


def judge(log):
    if log.get("final"):
        return log["final"]
    # Beslutninger afsluttes i den rækkefølge, de er truffet, så dommen ikke afhænger af hvilke der bliver gjort op først.
    done, n = [], 0
    for x in log["cases"]:
        if x["20"] is None and not x.get("lost"):
            break
        done.append(x)
        n += bool(sign(x) and x["20"] is not None)
        if n == GOAL:
            a, b = result(done), eps_rule(done)
            log["final"] = ("BESTÅET" if a["mean"] > 0 and (a.get("t_cluster") or 0) > 2 and a["mean"] > b.get("mean", 0)
                            else "STOPPET: gav tab" if a["mean"] < 0 else "IKKE VIST")
            return log["final"]
    return "Kører" if log["cases"] else "Venter på regnskabssæsonen"


def seal(log):
    raw = json.dumps({k: v for k, v in log.items() if k != "sha"}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def load(path):
    log = json.loads(path.read_text()) if path.exists() else {"cases": [], "skipped": []}
    if log.get("sha") not in (None, seal(log)):
        raise SystemExit("Loggen er ændret siden sidste kørsel. Intet er bogført.")
    return log


def save(path, log, now):
    log["verdict"], log["checked"] = judge(log), now.isoformat(timespec="minutes")
    log["stats"] = {"claude": result(log["cases"]), "claude_5": result(log["cases"], "5"), "eps": eps_rule(log["cases"]),
                    "brier": st.mean((x["chance"] / 100 - (x["20"] > 0)) ** 2 for x in v) if (v := [x for x in log["cases"] if x["20"] is not None]) else None,
                    "kroner": sum((sign(x) * x["20"] - COST) * STAKE for x in v if sign(x)) if v else 0}
    log["sha"] = seal(log)
    path.write_text(json.dumps(log, ensure_ascii=False))


def main(a):
    now, path = datetime.now(timezone.utc), Path(a[1])
    log = load(path)
    if a[0] in ("prepare", "book") and log.get("final"):
        return {"status": log["final"], "besked": "Testen er afsluttet. Ingen nye beslutninger."}
    if a[0] == "prepare":
        return prepare(log, Path(a[2]), now)
    out = book(log, Path(a[2]), a[3], now) if a[0] == "book" else {"fejl": settle(log, now)}
    save(path, log, now)
    return {**out, "status": log["verdict"], "resultat": log["stats"]}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:]), indent=1, ensure_ascii=False))
