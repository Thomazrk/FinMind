"""Datakilder til terminalen. Kun standardbibliotek, ingen API-nøgler.

Hver funktion returnerer rå fakta fra én navngiven kilde. Manglende værdier er None;
de bliver aldrig gættet eller udfyldt.
"""
import csv
import gzip
import html
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0"
# SEC beder automatiske klienter om kontaktinfo. Sæt selv SEC_USER_AGENT, hvis du vil oplyse den.
SEC_UA = os.environ.get("SEC_USER_AGENT", "research-terminal/1.0")

_cache, _locks, _guard = {}, {}, threading.Lock()


class SourceError(Exception):
    """Kilden svarede ikke brugbart. Vises i terminalen i stedet for et tomt felt."""


def cached(ttl):
    """Cache pr. argumentsæt; samtidige kald på samme nøgle deler ét opslag."""
    def deco(fn):
        def wrap(*a):
            key = (fn.__name__, a)
            with _guard:
                lock = _locks.setdefault(key, threading.Lock())
            with lock:
                hit = _cache.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
                val = fn(*a)
                _cache[key] = (time.time(), val)
                return val
        wrap.__name__ = fn.__name__
        return wrap
    return deco


class Throttle:
    def __init__(self, per_sec):
        self.gap, self.next, self.lock = 1 / per_sec, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.time()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(max(0, at - now))


_yahoo_rate, _sec_rate = Throttle(6), Throttle(7)
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))


def fetch(url, ua=UA, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip"})
    host = urllib.parse.urlsplit(url).netloc
    try:
        with _opener.open(req, timeout=timeout) as r:
            body = r.read()
            return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body
    except urllib.error.HTTPError as e:
        raise SourceError(f"{host} svarede HTTP {e.code}") from e
    except (OSError, EOFError) as e:
        raise SourceError(f"{host} kunne ikke nås ({e.__class__.__name__})") from e


def fetch_json(url, ua=UA):
    try:
        return json.loads(fetch(url, ua))
    except ValueError as e:
        raise SourceError(f"{urllib.parse.urlsplit(url).netloc} gav ugyldig JSON") from e


# ---------------------------------------------------------------- Yahoo
_crumb = {"v": None, "t": 0}
_crumb_lock = threading.Lock()


def _get_crumb(force=False):
    with _crumb_lock:
        if force and time.time() - _crumb["t"] > 30:
            _crumb["v"] = None
        if not _crumb["v"]:
            try:
                fetch("https://fc.yahoo.com")
            except SourceError:
                pass  # svarer 404, men sætter den cookie vi skal bruge
            v = fetch("https://query2.finance.yahoo.com/v1/test/getcrumb").decode()
            if not v or " " in v or "<" in v:
                raise SourceError("Yahoo gav ingen adgangskode (rate limit)")
            _crumb.update(v=v, t=time.time())
        return _crumb["v"]


def yahoo(path, crumb=True, **params):
    for attempt in range(3):
        q = dict(params)
        if crumb:
            q["crumb"] = _get_crumb(force=attempt > 0)
        _yahoo_rate.wait()
        try:
            return fetch_json(f"https://query2.finance.yahoo.com{path}?{urllib.parse.urlencode(q)}")
        except SourceError as e:
            if "HTTP 404" in str(e):
                raise SourceError("Yahoo kender ikke symbolet eller har ingen data for det") from e
            if attempt == 2:
                raise
            time.sleep(1.5 * (attempt + 1))


def raw(x):
    """Yahoo pakker tal som {raw, fmt}; tomme objekter betyder 'ikke oplyst'."""
    return x.get("raw") if isinstance(x, dict) else x


def clean(obj):
    if isinstance(obj, dict):
        if "raw" in obj:
            return obj["raw"]
        return {k: clean(v) for k, v in obj.items() if k != "maxAge"} or None
    return [clean(v) for v in obj] if isinstance(obj, list) else obj


QUOTE_FIELDS = ("symbol shortName longName currency exchange fullExchangeName marketState quoteType "
                "regularMarketPrice regularMarketChange regularMarketChangePercent regularMarketTime "
                "regularMarketPreviousClose regularMarketOpen regularMarketDayHigh regularMarketDayLow "
                "regularMarketVolume averageDailyVolume3Month marketCap trailingPE forwardPE priceToBook "
                "fiftyTwoWeekHigh fiftyTwoWeekLow fiftyDayAverage twoHundredDayAverage bid ask bidSize askSize "
                "fiftyTwoWeekChangePercent epsTrailingTwelveMonths epsForward dividendYield "
                "earningsTimestamp earningsTimestampStart isEarningsDateEstimate exchangeDataDelayedBy "
                "postMarketPrice postMarketChangePercent preMarketPrice preMarketChangePercent").split()


@cached(12)
def _quotes(symbols):
    out = []
    for i in range(0, len(symbols), 100):
        d = yahoo("/v7/finance/quote", symbols=",".join(symbols[i:i + 100]))
        out += [{k: q.get(k) for k in QUOTE_FIELDS} for q in d["quoteResponse"]["result"]]
    return out


def quotes(symbols):
    return _quotes(tuple(symbols)) if symbols else []


@cached(45)
def chart(symbol, rng="1y", interval="1d"):
    """Justerede kurser: OHLC skaleres med adjclose, så udbytter ikke ligner kursfald."""
    d = yahoo("/v8/finance/chart/" + urllib.parse.quote(symbol), crumb=False, range=rng,
              interval=interval, events="div,splits")
    r = (d["chart"]["result"] or [None])[0]
    if not r or not r.get("timestamp"):
        raise SourceError("Yahoo har ingen kurser for det valg")
    q = r["indicators"]["quote"][0]
    adj = (r["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    daily, off, bars = interval in ("1d", "1wk", "1mo"), r["meta"].get("gmtoffset", 0), []
    for i, t in enumerate(r["timestamp"]):
        o, h, lo, c = (q[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, lo, c):
            continue
        f = adj[i] / c if daily and adj and adj[i] and c else 1
        bars.append({"t": datetime.fromtimestamp(t + off, timezone.utc).strftime("%Y-%m-%d") if daily else t + off,
                     "o": o * f, "h": h * f, "l": lo * f, "c": c * f, "raw": c, "v": q["volume"][i] or 0})
    if daily:  # Yahoo kan gentage dagens bar
        bars = list({b["t"]: b for b in bars}.values())
    m = r["meta"]
    return {"bars": bars, "currency": m.get("currency"), "tz": m.get("exchangeTimezoneName"), "source": "Yahoo"}


@cached(1800)
def summary(symbol, modules):
    d = yahoo("/v10/finance/quoteSummary/" + urllib.parse.quote(symbol), modules=modules)
    return clean((d["quoteSummary"]["result"] or [{}])[0])


FA_ROWS = [
    ("Resultat", None), ("TotalRevenue", "Omsætning"), ("GrossProfit", "Bruttoresultat"),
    ("OperatingIncome", "Driftsresultat"), ("NormalizedEBITDA", "EBITDA, normaliseret"),
    ("NetIncome", "Nettoresultat"), ("Balance", None), ("TotalAssets", "Aktiver"),
    ("CashAndCashEquivalents", "Likvider"), ("TotalDebt", "Gæld"), ("StockholdersEquity", "Egenkapital"),
    ("Pengestrøm", None), ("OperatingCashFlow", "Drift"), ("CapitalExpenditure", "Anlægsinvesteringer"),
    ("FreeCashFlow", "Fri pengestrøm"), ("RepurchaseOfCapitalStock", "Tilbagekøb"),
    ("CashDividendsPaid", "Betalt udbytte")]


@cached(3600)
def fundamentals(symbol, freq="annual"):
    keys = [k for k, label in FA_ROWS if label] + ["CostOfRevenue"]
    now = int(time.time())
    d = yahoo("/ws/fundamentals-timeseries/v1/finance/timeseries/" + urllib.parse.quote(symbol),
              type=",".join(freq + k for k in keys), period1=now - 6 * 366 * 86400, period2=now)
    table = {}
    for s in d["timeseries"]["result"]:
        name = s["meta"]["type"][0]
        for p in s.get(name) or []:
            if p:
                table.setdefault(name[len(freq):], {})[p["asOfDate"]] = p["reportedValue"]["raw"]
    periods = sorted({p for v in table.values() for p in v})[-6:]
    if not periods:
        raise SourceError("Yahoo har ingen regnskabstal for symbolet")
    # Yahoo leverer ikke længere TotalRevenue her, og OperatingRevenue er forkert (Novo 2025: 729 mod 309 mia.).
    mod = "incomeStatementHistory" + ("Quarterly" if freq == "quarterly" else "")
    inc = (summary(symbol, mod).get(mod) or {}).get("incomeStatementHistory") or []
    rev = {datetime.fromtimestamp(x["endDate"], timezone.utc).strftime("%Y-%m-%d"): x.get("totalRevenue") for x in inc if x}
    gp, cogs = table.get("GrossProfit", {}), table.get("CostOfRevenue", {})
    table["TotalRevenue"] = {p: rev.get(p) or (gp[p] + cogs[p] if p in gp and p in cogs else None) for p in periods}
    return {"periods": periods, "source": "Yahoo", "rows": [
        {"label": label or k, "head": not label,
         "v": [table.get(k, {}).get(p) for p in periods]} for k, label in FA_ROWS]}


@cached(120)
def search(q):
    d = yahoo("/v1/finance/search", crumb=False, q=q, quotesCount=8, newsCount=15)
    return {"quotes": [{"symbol": x["symbol"], "name": x.get("longname") or x.get("shortname"),
                        "type": x.get("typeDisp"), "exch": x.get("exchDisp")}
                       for x in d.get("quotes", []) if x.get("symbol")],
            "news": [{"t": n.get("providerPublishTime"), "title": n["title"], "src": n.get("publisher"),
                      "url": n.get("link"), "tickers": n.get("relatedTickers") or []} for n in d.get("news", [])]}


@cached(300)
def options(symbol, expiry=None):
    d = yahoo("/v7/finance/options/" + urllib.parse.quote(symbol), **({"date": expiry} if expiry else {}))
    r = (d["optionChain"]["result"] or [None])[0]
    if not r or not r.get("options"):
        raise SourceError("Yahoo har ingen optioner på symbolet (gælder næsten alle danske aktier)")
    keep = ("strike", "lastPrice", "bid", "ask", "volume", "openInterest", "impliedVolatility")
    o = r["options"][0]
    return {"spot": r["quote"].get("regularMarketPrice"), "expiries": r["expirationDates"],
            "expiry": o["expirationDate"], "source": "Yahoo",
            **{side: [{k: x.get(k) for k in keep} for x in o[side]] for side in ("calls", "puts")}}


# ---------------------------------------------------------------- Univers
@cached(6 * 3600)
def etf_holdings(etf):
    """Aktuel beholdning i en State Street-ETF. NB: MDY er ikke nødvendigvis lig den frosne liste i Test C."""
    z = zipfile.ZipFile(io.BytesIO(fetch("https://www.ssga.com/library-content/products/fund-data/etfs/us/"
                                         f"holdings-daily-us-en-{etf.lower()}.xlsx")))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter(ns + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
    rows = []
    for r in ET.fromstring(z.read("xl/worksheets/sheet1.xml")).iter(ns + "row"):
        cells = {}
        for c in r.iter(ns + "c"):
            v, inline = c.find(ns + "v"), c.find(ns + "is")
            txt = "".join(t.text or "" for t in inline.iter(ns + "t")) if inline is not None else (v.text if v is not None else "")
            cells[re.sub(r"\d", "", c.get("r"))] = shared[int(txt)] if c.get("t") == "s" and txt else txt
        rows.append(cells)
    head = next(i for i, r in enumerate(rows) if "Ticker" in r.values())
    col = {v: k for k, v in rows[head].items()}
    asof = next((v for r in rows[:head] for v in r.values() if "As of" in str(v)), "")
    out = []
    for r in rows[head + 1:]:
        t = (r.get(col["Ticker"]) or "").strip()
        if re.fullmatch(r"[A-Z]{1,5}([./][A-Z])?", t) and t != "USD":
            out.append({"symbol": re.sub(r"[./]", "-", t), "name": r.get(col["Name"]),
                        "weight": float(r.get(col["Weight"]) or 0)})
    return {"asof": asof.replace("As of", "").strip(), "holdings": out, "source": "State Street"}


def mdy_holdings():
    return etf_holdings("MDY")


# ---------------------------------------------------------------- SEC
@cached(30 * 86400)
def cik_for(ticker):
    _sec_rate.wait()
    d = fetch_json("https://efts.sec.gov/LATEST/search-index?keysTyped=" + urllib.parse.quote(ticker), SEC_UA)
    for h in d.get("hits", {}).get("hits", []):
        names = [t.strip() for t in (h["_source"].get("tickers") or "").split(",")]
        if ticker.upper() in names:
            return h["_id"].zfill(10)
    return None


@cached(600)
def filings(ticker):
    """Alle seneste indberetninger med tidsstempel (UTC) og 8-K-punkter."""
    cik = cik_for(ticker)
    if not cik:
        raise SourceError("SEC har ingen udsteder med den ticker (kun amerikansk noterede)")
    _sec_rate.wait()
    d = fetch_json(f"https://data.sec.gov/submissions/CIK{cik}.json", SEC_UA)
    r = d["filings"]["recent"]
    return {"name": d["name"], "cik": cik, "source": "SEC EDGAR", "filings": [
        {"form": r["form"][i], "date": r["filingDate"][i], "accepted": r["acceptanceDateTime"][i],
         "items": r["items"][i], "desc": r["primaryDocDescription"][i],
         "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{r['accessionNumber'][i].replace('-', '')}/{r['primaryDocument'][i]}"}
        for i in range(len(r["form"]))]}


@cached(300)
def sec_feed(forms, start, end, pages=6):
    """Dagens indberetninger på tværs af alle selskaber via EDGAR fuldtekstsøgning."""
    out = {}
    for p in range(pages):
        _sec_rate.wait()
        q = {"q": "", "forms": forms, "dateRange": "custom", "startdt": start, "enddt": end, "from": p * 100}
        h = fetch_json("https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(q), SEC_UA)["hits"]
        for x in h["hits"]:
            s = x["_source"]
            out[s["adsh"]] = {"date": s["file_date"], "form": s["form"], "items": s.get("items") or [],
                              "names": s["display_names"], "ciks": s["ciks"], "adsh": s["adsh"],
                              "url": f"https://www.sec.gov/Archives/edgar/data/{int(s['ciks'][0])}/{s['adsh'].replace('-', '')}/"}
        if (p + 1) * 100 >= h["total"]["value"]:
            break
    return {"total": h["total"]["value"], "rows": list(out.values()), "source": "SEC EDGAR"}


VERBS = {"op": "raises raised raising increases increased increasing",
         "ned": "lowers lowered lowering reduces reduced reducing cuts cutting withdraws withdrawing withdrew",
         "ændret": "updates updated updating revises revised revising narrows narrowed narrowing",
         "ny": "provides provided providing issues issued issuing introduces introduced introducing initiates initiated "
               "initiating establishes established announces"}


def guidance_phrases(kind, year):
    what = ["guidance", "outlook", "annual guidance", "earnings guidance", "full year guidance", "full year outlook"]
    what += [f"{a}{y}{b}" for y in (year, year + 1) for a, b in (("full year ", ""), ("fiscal ", ""), ("", " guidance"), ("", " outlook"))]
    return [f'"{v} {p}{w}"' for v in VERBS[kind].split() for p in ("", "its ", "our ") for w in what]


@cached(600)
def guidance(start, end):
    """8-K'er, hvor selskabet selv skriver, at guidance er ændret. Nøgle: SEC's sagsnummer.

    Læser ordvalg, ikke tal: hverken størrelsen eller tærsklen på 5 % kan afgøres her. Rammer begge retninger,
    bliver det 'blandet'. 'ændret' betyder, at retningen ikke fremgår af formuleringen. 'ny' er guidance uden ord om en
    ændring, typisk årsguidance i januar og februar.
    """
    def ask(kind, phrases):
        rows, at = [], 0
        while True:
            _sec_rate.wait()
            q = {"q": " OR ".join(phrases), "forms": "8-K", "dateRange": "custom", "startdt": start, "enddt": end, "from": at}
            url = "https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(q)
            try:
                h = fetch_json(url, SEC_UA)["hits"]
            except SourceError as e:
                if "HTTP 5" not in str(e):
                    raise
                time.sleep(2)  # SEC's søgning giver spredte serverfejl
                h = fetch_json(url, SEC_UA)["hits"]
            rows += h["hits"]
            at += 100
            if at >= h["total"]["value"] or not h["hits"]:
                return kind, rows
    jobs = {}
    for kind in VERBS:
        p = guidance_phrases(kind, int(end[:4]))
        jobs |= {(kind, i): (lambda k=kind, x=p[i:i + 40]: ask(k, x)) for i in range(0, len(p), 40)}
    ok, bad = many(jobs)
    if bad:
        raise SourceError(f"SEC-søgningen efter guidance er ufuldstændig: {next(iter(bad.values()))}")
    out = {}
    for kind, rows in ok.values():
        for x in rows:
            s, (adsh, doc) = x["_source"], x["_id"].split(":", 1)
            r = out.setdefault(adsh, {"kinds": set(), "url": None, "date": s["file_date"], "names": s["display_names"]})
            r["kinds"].add(kind)
            if r["url"] is None or s.get("file_type") == "EX-99.1":
                r["url"] = f"https://www.sec.gov/Archives/edgar/data/{int(s['ciks'][0])}/{adsh.replace('-', '')}/{doc}"
    for r in out.values():
        k = r.pop("kinds")
        r["way"] = "blandet" if {"op", "ned"} <= k else next(x for x in VERBS if x in k)
    return out


# ---------------------------------------------------------------- Nyheder
@cached(120)
def cns(company="", limit=60):
    """Nasdaq CNS: den primære børsfeed for danske selskabsmeddelelser."""
    q = {"type": "json", "showAttachments": "false", "showCnsSpecific": "true", "showCompany": "true",
         "countResults": "false", "freeText": company, "market": "Main Market, Copenhagen",
         "globalGroup": "exchangeNotice", "globalName": "NordicMainMarkets", "displayLanguage": "en",
         "timeZone": "CET", "dateMask": "yyyy-MM-dd HH:mm:ss", "limit": limit, "start": 0, "dir": "DESC"}
    d = fetch_json("https://api.news.eu.nasdaq.com/news/query.action?" + urllib.parse.urlencode(q))
    cph = ZoneInfo("Europe/Copenhagen")
    return [{"ts": int(datetime.strptime(i["published"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=cph).timestamp()), "company": i.get("company"), "cat": i.get("cnsCategory"),
             "title": i["headline"].strip(), "url": i.get("messageUrl"), "src": "Nasdaq CNS"}
            for i in d["results"]["item"]]


FEEDS = {"PR Newswire": "https://www.prnewswire.com/rss/news-releases-list.rss",
         "GlobeNewswire": "https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies",
         "Business Wire": "https://feed.businesswire.com/rss/home/?rss=G1QFDERJXkJeEFpRWg==",
         "Fed": "https://www.federalreserve.gov/feeds/press_all.xml",
         "ECB": "https://www.ecb.europa.eu/rss/press.html"}


@cached(120)
def rss(name):
    out = []
    try:
        root = ET.fromstring(fetch(FEEDS[name], timeout=10))
    except ET.ParseError as e:
        raise SourceError(f"{name} gav ugyldig RSS") from e
    for it in root.iter("item"):
        def tx(tag):
            return html.unescape((it.findtext(tag) or "").strip())
        try:
            ts = int(parsedate_to_datetime(tx("pubDate")).timestamp())
        except (ValueError, TypeError):
            continue
        out.append({"ts": ts, "title": tx("title"), "url": tx("link"), "src": name})
    return out


def many(jobs):
    """Kør {navn: funktion} parallelt; fejl samles pr. kilde i stedet for at vælte alt."""
    ok, bad = {}, {}
    with ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(f) for k, f in jobs.items()}
        for k, f in futs.items():
            try:
                ok[k] = f.result()
            except SourceError as e:
                bad[k] = str(e)
    return ok, bad


# ---------------------------------------------------------------- Makro
@cached(3600)
def yield_curve():
    y, rows = date.today().year, []
    for yr in (y - 1, y):
        try:
            b = fetch("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                      f"daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve"
                      f"&field_tdr_date_value={yr}&page&_format=csv")
            rows += list(csv.DictReader(io.StringIO(b.decode("utf-8-sig"))))
        except SourceError:
            if yr == y and not rows:
                raise
    out = []
    for r in rows:
        if r.get("Date"):
            out.append({"date": datetime.strptime(r["Date"], "%m/%d/%Y").strftime("%Y-%m-%d"),
                        **{k: float(v) for k, v in r.items() if k != "Date" and v}})
    return {"rows": sorted(out, key=lambda r: r["date"]), "source": "US Treasury"}


@cached(1800)
def eco_calendar():
    return fetch_json("https://nfs.faireconomy.media/ff_calendar_thisweek.json")


@cached(12 * 3600)
def _short_day(ymd):
    out = {}
    for line in fetch(f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{ymd}.txt").decode().splitlines()[1:]:
        p = line.split("|")
        if len(p) >= 5 and float(p[4]):
            out[p[1].replace("/", "-")] = (float(p[2]), float(p[4]))
    return out


def short_volume(symbol, days=20):
    """Dagligt shortsalg i pct. af FINRA-rapporteret volumen. Det er omsætning, ikke short interest."""
    d, want = date.today(), []
    while len(want) < days + 6:
        if d.weekday() < 5:
            want.append(d.strftime("%Y%m%d"))
        d -= timedelta(1)
    ok, _ = many({w: (lambda w=w: _short_day(w)) for w in want})
    rows = [{"date": f"{w[:4]}-{w[4:6]}-{w[6:]}", "short": ok[w][symbol][0], "total": ok[w][symbol][1]}
            for w in sorted(ok) if symbol in ok[w]]
    if not rows:
        raise SourceError("FINRA har ingen short-volumen på symbolet (kun amerikanske aktier)")
    return {"rows": rows[-days:], "source": "FINRA Reg SHO"}
