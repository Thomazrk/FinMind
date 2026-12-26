"""Terminalens server. Start med: python3 server.py  ->  http://127.0.0.1:8765

Lytter kun på din egen maskine, er skrivebeskyttet og kan ikke sende ordrer.
"""
import json
import re
import sys
import traceback
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import research
import sources as s

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
SYMBOL = re.compile(r"[A-Z0-9^.=\-]{1,20}")
MODULES = {
    "des": "assetProfile,summaryDetail,defaultKeyStatistics,financialData,calendarEvents,price",
    "ee": "earningsHistory,earningsTrend,calendarEvents,recommendationTrend,financialData,price",
    "hds": "majorHoldersBreakdown,institutionOwnership,insiderTransactions"}


def symbol(q):
    v = q.get("s", "").upper()
    if not SYMBOL.fullmatch(v):
        raise s.SourceError("Ugyldigt symbol")
    return v


def config():
    cfg = json.loads((ROOT / "config.json").read_text())
    own = ROOT / "data" / "tests.json"
    cfg["research"] = json.loads(own.read_text()) if own.exists() else None
    return cfg


def universe(name):
    """'MDY' er den aktuelle beholdning; ellers en liste fra config.json."""
    if name == "MDY":
        return [h["symbol"] for h in s.mdy_holdings()["holdings"]]
    lists = config()["lists"]
    if name not in lists:
        raise s.SourceError("Ukendt liste")
    return lists[name]


def news():
    jobs = {"Nasdaq CNS": lambda: s.cns("", 60), **{n: (lambda n=n: s.rss(n)) for n in s.FEEDS}}
    ok, bad = s.many(jobs)
    out = []
    for items in ok.values():
        for i in items:
            out.append({"ts": i["ts"], "title": i["title"], "url": i["url"], "src": i["src"],
                        "company": i.get("company"), "cat": i.get("cat")})
    return {"items": sorted(out, key=lambda i: -i["ts"])[:200], "down": bad}


def catch():
    """Regnskabsmeddelelser (8-K pkt. 2.02) fra MidCap-universet de seneste 7 dage, holdt op mod tærsklen."""
    end = date.today()
    feed = s.sec_feed("8-K", (end - timedelta(7)).isoformat(), end.isoformat(), 99)
    uni, rows = set(universe("MDY")), []
    for r in feed["rows"]:
        ticks = {t.strip() for n in r["names"] for g in re.findall(r"\(([A-Z0-9\-., ]+)\)", n) for t in g.split(",")}
        hit = ticks & uni
        if hit and "2.02" in r["items"]:
            rows.append({"symbol": hit.pop(), "date": r["date"], "items": r["items"], "url": r["url"], "adsh": r["adsh"]})

    def detail(sym):
        fil = [f for f in s.filings(sym)["filings"] if f["form"] == "8-K" and "2.02" in f["items"].split(",")]
        hist = (s.summary(sym, "earningsHistory").get("earningsHistory") or {}).get("history") or []
        last = max((h for h in hist if h and h.get("quarter")), key=lambda h: h["quarter"], default={})
        # Yahoo kan være bagud: sidste kvartal må ikke udgives for at være det netop meldte.
        if not fil or not last or research.parse_utc(fil[0]["accepted"]).timestamp() - last["quarter"] > 80 * 86400:
            last = {}
        return {"accepted": fil[0]["accepted"] if fil else None, "surprise": last.get("surprisePercent"),
                "quarter": last.get("quarter"), "actual": last.get("epsActual"), "est": last.get("epsEstimate")}
    ok, bad = s.many({r["symbol"]: (lambda r=r: detail(r["symbol"])) for r in rows})
    try:
        guide = s.guidance((end - timedelta(7)).isoformat(), end.isoformat())
    except s.SourceError as e:
        guide, bad["guidance"] = None, str(e)
    for r in rows:
        g = (guide or {}).get(r["adsh"])
        r["guidance"] = "ukendt" if guide is None else g["way"] if g else None
        r["url"] = g["url"] if g else r["url"]
    if len(feed["rows"]) < feed["total"]:
        bad["SEC"] = f"kun {len(feed['rows'])} af {feed['total']} meddelelser er læst"
    return {"scanned": len(feed["rows"]), "total": feed["total"], "down": bad,
            "rows": sorted(({**r, **ok.get(r["symbol"], {})} for r in rows), key=lambda r: r["date"], reverse=True)}


def paper():
    """Drift på registrerede signaler efter reglen 'første luk efter publicering'."""
    res = config()["research"] or {}

    def one(sig):
        stock, bench = research.closes(sig["symbol"]), research.closes(sig["benchmark"])
        day, d = research.drift(stock, bench, research.parse_utc(sig["published"]))
        days = [x for x in stock if x in bench]
        sign, cost = (1 if sig["side"] == "LONG" else -1), sig["cost"]
        i = days.index(day) if day else None
        path = [] if i is None else [{"t": x, "v": sign * (stock[x] / stock[day] - bench[x] / bench[day])} for x in days[i:]]
        return {**sig, "entry": day, "days": len(path) - 1, "path": path,
                "net": {h: (None if v is None else sign * v - cost) for h, v in d.items()}}
    ok, bad = s.many({str(i): (lambda x=x: one(x)) for i, x in enumerate(res.get("signals", []))})
    return {"rows": list(ok.values()), "down": bad}


def calendar(name):
    now = datetime.now(timezone.utc).timestamp()
    rows = [{"symbol": q["symbol"], "name": q["shortName"], "ts": q["earningsTimestampStart"] or q["earningsTimestamp"],
             "estimated": q["isEarningsDateEstimate"], "mcap": q["marketCap"]} for q in s.quotes(universe(name))]
    return sorted((r for r in rows if r["ts"] and r["ts"] > now - 86400), key=lambda r: r["ts"])


def audit():
    f = ROOT / "data" / "audit.json"
    if not f.exists():
        raise s.SourceError("Analysen er ikke kørt endnu. Kør: python3 research.py collect")
    return json.loads(f.read_text())


def quote_list(q):
    syms = [x.upper() for x in q.get("s", "").split(",") if SYMBOL.fullmatch(x.upper())][:120]
    return s.quotes(syms)


CHARTS = {"1d": "5m", "5d": "15m", "1mo": "1d", "3mo": "1d", "6mo": "1d", "ytd": "1d", "1y": "1d", "2y": "1d",
          "5y": "1wk", "max": "1mo"}


def chart(q):
    rng = q.get("r", "1y")
    if rng not in CHARTS:
        raise s.SourceError("Ukendt periode")
    return s.chart(symbol(q), rng, CHARTS[rng])


ROUTES = {
    "config": lambda q: config(),
    "quotes": quote_list,
    "list": lambda q: s.quotes(universe(q.get("n", ""))),
    "chart": chart,
    "des": lambda q: s.summary(symbol(q), MODULES["des"]),
    "ee": lambda q: s.summary(symbol(q), MODULES["ee"]),
    "hds": lambda q: s.summary(symbol(q), MODULES["hds"]),
    "fa": lambda q: s.fundamentals(symbol(q), "quarterly" if q.get("f") == "q" else "annual"),
    "search": lambda q: s.search(q.get("q", "")[:60]),
    "options": lambda q: s.options(symbol(q), int(q["e"]) if q.get("e") else None),
    "filings": lambda q: {**s.filings(symbol(q)), "filings": s.filings(symbol(q))["filings"][:120]},
    "short": lambda q: s.short_volume(symbol(q)),
    "cns": lambda q: s.cns(q.get("q", "")[:60], 60),
    "news": lambda q: news(), "curve": lambda q: s.yield_curve(), "eco": lambda q: s.eco_calendar(),
    "catch": lambda q: catch(), "paper": lambda q: paper(), "calendar": lambda q: calendar(q.get("n", "")),
    "audit": lambda q: audit()}


def call(name, q):
    """Returnerer (http-status, objekt). Kildefejl vises som tekst, aldrig som tomme tal."""
    if name not in ROUTES:
        return 404, {"error": "Ukendt funktion"}
    try:
        return 200, ROUTES[name](q)
    except s.SourceError as e:
        return 502, {"error": str(e)}
    except Exception:  # noqa: BLE001 - et panel må ikke vælte serveren
        traceback.print_exc()
        return 500, {"error": "Intern fejl i terminalen. Detaljer står i serverens vindue."}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"):
            return self.reply(403, b"Kun lokal adgang", "text/plain")
        u = urlsplit(self.path)
        if u.path.startswith("/api/"):
            code, obj = call(u.path[5:], {k: v[0] for k, v in parse_qs(u.query).items()})
            return self.reply(code, json.dumps(obj).encode(), "application/json")
        f = (STATIC / (u.path.lstrip("/") or "index.html")).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file() or f.suffix not in TYPES:
            return self.reply(404, b"Findes ikke", "text/plain")
        self.reply(200, f.read_bytes(), TYPES[f.suffix])

    def reply(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"Terminalen kører på http://127.0.0.1:{port}  (Ctrl+C stopper)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
