"use strict";
// Terminalens skærm. Hver funktion i FN tegner ét panel ud fra data fra /api/.
{
const $ = (q, el = document) => el.querySelector(q);
const esc = x => String(x ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const link = u => /^https?:\/\//.test(u || "") ? esc(u) : "#";
const store = { get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } }, set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* privat vindue */ } } };

const SNAP = document.documentElement.dataset.snap;

// ---------- tal
const nf = {};
const num = (x, d = 2) => x == null || !isFinite(x) ? "–" : (nf[d] ||= new Intl.NumberFormat("da-DK", { minimumFractionDigits: d, maximumFractionDigits: d })).format(x);
const price = x => num(x, x != null && Math.abs(x) < 10 ? 4 : 2);
const sign = (x, d = 2, suf = "") => x == null || !isFinite(x) ? "–" : (x > 0 ? "+" : "") + num(x, d) + suf;
const cls = x => x > 0 ? "up" : x < 0 ? "dn" : "";
const chg = (x, d = 2, suf = " %") => `<span class="${cls(x)}">${sign(x, d, suf)}</span>`;
const big = x => { if (x == null) return "–"; const a = Math.abs(x); for (const [n, s] of [[1e12, " bio."], [1e9, " mia."], [1e6, " mio."]]) if (a >= n) return num(x / n, 2) + s; return num(x, a < 100 ? 2 : 0); };
const pct = (x, d = 1) => x == null ? "–" : num(x * 100, d) + " %";
const day = ts => ts == null ? "–" : new Date(ts * 1000).toLocaleDateString("da-DK", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" });
const DKT = { timeZone: "Europe/Copenhagen" }, dkDay = d => d.toLocaleDateString("da-DK", { ...DKT, day: "2-digit", month: "2-digit" });
const when = ts => { const d = new Date(ts * 1000), t = d.toLocaleTimeString("da-DK", { ...DKT, hour: "2-digit", minute: "2-digit" }); return !SNAP && dkDay(d) === dkDay(new Date()) ? t : dkDay(d) + " " + t; };

// ---------- data
let snap = null;
async function api(name, q = {}) {
  const key = name + (Object.keys(q).length ? "?" + new URLSearchParams(q) : "");
  if (SNAP) {
    if (key in snap.data) return snap.data[key];
    throw Error("Ikke med i øjebliksbilledet. Prøv KBH eller NOVO-B.CO, eller kør terminalen lokalt.");
  }
  let r;
  try { r = await fetch("/api/" + key); } catch { throw Error("Terminalens server svarer ikke. Er den startet?"); }
  const d = await r.json();
  if (!r.ok) throw Error(d.error);
  return d;
}

// ---------- byggesten
const table = (heads, rows, left = 1) => `<table><thead><tr>${heads.map((h, i) => `<th class="${i < left ? "l" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
const row = (cells, sym, fn = "GP", left = 1) => `<tr ${sym ? `class="go" tabindex="0" data-go="${esc(sym)} ${fn}"` : ""}>${cells.map((c, i) => `<td class="${i < left ? "l" : ""}">${c}</td>`).join("")}</tr>`;
const src = t => `<p class="dim">Kilde: ${t}</p>`;
const kv = o => `<div class="kv">${Object.entries(o).map(([k, v]) => `<div><span>${k}</span><span>${v}</span></div>`).join("")}</div>`;
const last = {};
function px(q) {
  const p = last[q.symbol], n = q.regularMarketPrice; last[q.symbol] = n;
  return `<span class="${p == null || p === n ? "" : n > p ? "fu" : "fd"}">${price(n)}</span>`;
}
const name = q => esc(NAMES[q.symbol] || q.shortName || q.symbol);
const NAMES = { "^OMXC25": "OMXC25", "^OMX": "OMX Stockholm 30", "OSEBX.OL": "Oslo Børs", "^OMXH25": "OMX Helsinki 25", "^MID": "S&P MidCap 400", "^TNX": "USA 10 år, %", "BDRY": "Tørlast, fragt-ETF", "BZ=F": "Brent", "CL=F": "WTI", "NG=F": "Naturgas, USA", "TTF=F": "Naturgas, TTF", "GC=F": "Guld", "SI=F": "Sølv", "HG=F": "Kobber", "ZW=F": "Hvede", "ZC=F": "Majs", "KC=F": "Kaffe", "XLK": "Teknologi", "XLF": "Finans", "XLV": "Sundhed", "XLY": "Forbrug, cyklisk", "XLC": "Kommunikation", "XLI": "Industri", "XLP": "Forbrug, stabilt", "XLE": "Energi", "XLU": "Forsyning", "XLRE": "Ejendomme", "XLB": "Materialer" };
const delay = q => (q.exchangeDataDelayedBy || 0) + " min.";

function quoteTable(qs) {
  return '<div class="mon">' + table(["Navn", "Symbol", "Kurs", "Dag", "I 52-ugers spænd", "Forsinkelse"], qs.map(q => {
    const lo = q.fiftyTwoWeekLow, hi = q.fiftyTwoWeekHigh, p = (q.regularMarketPrice - lo) / (hi - lo) * 100, pos = p >= 0 && p <= 100 ? p : null; // uden for 0-100 er Yahoos yderpunkter forkerte
    return row([name(q), esc(q.symbol), px(q), chg(q.regularMarketChangePercent), pos == null ? "–" : `<span title="Placering mellem årets laveste og højeste">${num(pos, 0)} %</span>`, delay(q)], q.symbol, "GP", 2);
  }), 2) + "</div>";
}

// Linjegraf i SVG med trådkors; kun til små serier (rentekurve, volatilitet, drift).
function lineChart(el, series, { x = v => v, y = v => num(v), marks } = {}) {
  const box = document.createElement("div"); box.className = "chart"; el.append(box);
  const xs = [...new Set(series.flatMap(s => s.pts.map(p => p[0])))].sort((a, b) => a - b);
  const ys = series.flatMap(s => s.pts.map(p => p[1]));
  let lo = Math.min(...ys, ...(marks || [])), hi = Math.max(...ys, ...(marks || [])); const pad = (hi - lo || 1) * .08; lo -= pad; hi += pad;
  const draw = () => {
    const W = box.clientWidth, H = box.clientHeight; if (!W || !H) return;
    const X = v => 58 + (xs.length < 2 ? 0 : (v - xs[0]) / (xs.at(-1) - xs[0])) * (W - 78), Y = v => 10 + (hi - v) / (hi - lo) * (H - 38);
    const step = Math.max(1, Math.ceil(xs.length / (W / 75)));
    box.innerHTML = `<svg height="${H}" role="img" aria-label="Graf">${[0, .25, .5, .75, 1].map(f => { const v = lo + (hi - lo) * f; return `<line x1="58" x2="${W - 20}" y1="${Y(v)}" y2="${Y(v)}" stroke="#262a2b"/><text x="52" y="${Y(v) + 4}" text-anchor="end">${y(v)}</text>`; }).join("")}
      ${(marks || []).map(v => `<line x1="58" x2="${W - 20}" y1="${Y(v)}" y2="${Y(v)}" stroke="#a0a7a8"/>`).join("")}
      ${xs.map((v, i) => i % step ? "" : `<text x="${X(v)}" y="${H - 7}" text-anchor="middle">${esc(x(v))}</text>`).join("")}
      ${series.map(s => `<polyline fill="none" stroke="${s.color}" stroke-width="2" points="${s.pts.map(p => X(p[0]) + "," + Y(p[1])).join(" ")}"/>`).join("")}<line id="ch" y1="10" y2="${H - 28}" stroke="#a0a7a8" visibility="hidden"/></svg><div class="tip" hidden></div>`;
    box.onpointermove = e => {
      const mx = e.clientX - box.getBoundingClientRect().left, v = xs.reduce((a, b) => Math.abs(X(b) - mx) < Math.abs(X(a) - mx) ? b : a);
      const t = $(".tip", box), l = $("line#ch", box); l.setAttribute("x1", X(v)); l.setAttribute("x2", X(v)); l.setAttribute("visibility", "visible");
      t.innerHTML = `${esc(x(v))}${series.map(s => { const p = s.pts.find(p => p[0] === v); return p ? `<br>${esc(s.name)} <b>${y(p[1])}</b>` : ""; }).join("")}`;
      t.hidden = false; t.style.top = "12px"; t.style.left = Math.min(X(v) + 10, W - t.offsetWidth - 4) + "px";
    };
    box.onpointerleave = () => { $(".tip", box).hidden = true; $("line#ch", box).setAttribute("visibility", "hidden"); };
  };
  new ResizeObserver(draw).observe(box);
  if (series.length > 1) el.insertAdjacentHTML("beforeend", `<div class="legend">${series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>`);
}
const GUIDE = { op: "<b>Hævet</b>", ned: "<b>Sænket</b>", blandet: "<b>Blandet</b>", "ændret": "<b>Ændret, retning uklar</b>", ny: "Ny guidance", ukendt: "Ikke hentet" };
const COL = ["#338ced", "#e76624", "#00a888"];

function lwc(el) {
  const box = document.createElement("div"); box.className = "chart"; el.append(box);
  const L = LightweightCharts, c = L.createChart(box, {
    autoSize: true, layout: { background: { color: "#151718" }, textColor: "#a0a7a8", fontFamily: getComputedStyle(document.body).fontFamily, panes: { separatorColor: "#303435" } },
    grid: { vertLines: { color: "#1d2021" }, horzLines: { color: "#1d2021" } }, crosshair: { mode: 0 },
    rightPriceScale: { borderColor: "#303435" }, timeScale: { borderColor: "#303435" }, localization: { locale: "da-DK", priceFormatter: price } });
  return [c, L];
}
const sma = (b, n) => { let s = 0; return b.flatMap((x, i) => { s += x.c - (i >= n ? b[i - n].c : 0); return i >= n - 1 ? [{ time: x.t, value: s / n }] : []; }); };
function rsi(b, n = 14) {
  let g = 0, l = 0; const out = [];
  for (let i = 1; i < b.length; i++) {
    const d = b[i].c - b[i - 1].c, u = Math.max(d, 0), v = Math.max(-d, 0);
    if (i <= n) { g += u / n; l += v / n; } else { g = (g * (n - 1) + u) / n; l = (l * (n - 1) + v) / n; }
    if (i >= n) out.push({ time: b[i].t, value: l ? 100 - 100 / (1 + g / l) : 100 });
  }
  return out;
}

async function head(el, s) {
  const [q] = await api("quotes", { s }); if (!q) throw Error(`Yahoo kender ikke ${s}. Søg på navnet i kommandolinjen.`);
  el.insertAdjacentHTML("beforeend", `<div class="quote"><strong>${price(q.regularMarketPrice)}</strong><span>${esc(q.currency || "")}</span><span class="${cls(q.regularMarketChange)}">${sign(q.regularMarketChange)} (${sign(q.regularMarketChangePercent, 2, " %")})</span><span class="dim">${esc(q.longName || q.shortName)}, ${esc(q.fullExchangeName)}, ${when(q.regularMarketTime)}</span></div>`);
  return q;
}

// Treemap (skiveopdelt): arealet er vægten, farven dagens bevægelse, tallet står altid på feltet.
function treemap(el, items) {
  const box = document.createElement("div"); box.className = "map"; el.append(box);
  const shade = p => { const a = Math.min(Math.abs(p || 0) / 3, 1), n = [58, 63, 65], t = p > 0 ? [20, 122, 82] : [176, 52, 56]; return `rgb(${n.map((c, i) => Math.round(c + (t[i] - c) * a))})`; };
  const draw = () => {
    box.innerHTML = "";
    const cut = (list, x, y, w, h) => {
      if (!list.length) return;
      if (list.length === 1) {
        const q = list[0], show = w > 40 && h > 28, b = document.createElement("button");
        b.style.cssText = `left:${x}px;top:${y}px;width:${w}px;height:${h}px;background:${shade(q.p)};font-size:${Math.max(12, Math.min(17, w / 7))}px`;
        b.dataset.go = q.s + " GP"; b.title = `${q.n} ${sign(q.p, 2, " %")}`; b.innerHTML = show ? `<b>${esc(q.l)}</b>${sign(q.p, 1, " %")}` : ""; b.setAttribute("aria-label", b.title);
        return box.append(b);
      }
      const tot = list.reduce((a, q) => a + q.w, 0); let acc = 0, i = 0;
      do acc += list[i++].w; while (i < list.length - 1 && acc + list[i].w / 2 < tot / 2);
      const f = acc / tot;
      if (w > h) { cut(list.slice(0, i), x, y, w * f, h); cut(list.slice(i), x + w * f, y, w * (1 - f), h); }
      else { cut(list.slice(0, i), x, y, w, h * f); cut(list.slice(i), x, y + h * f, w, h * (1 - f)); }
    };
    cut([...items].sort((a, b) => b.w - a.w), 0, 0, box.clientWidth, box.clientHeight);
  };
  new ResizeObserver(draw).observe(box);
}

function buttons(el, opts, cur, pick) {
  const t = document.createElement("div"); t.className = "tools"; el.append(t);
  for (const [v, l] of opts) { const b = document.createElement("button"); b.textContent = l; b.className = v === cur ? "sel" : ""; b.setAttribute("aria-pressed", v === cur); b.onclick = () => pick(v); t.append(b); }
  return t;
}
const groups = async (el, g) => {
  const qs = Object.fromEntries((await api("quotes", { s: Object.values(g).flat().join(",") })).map(q => [q.symbol, q]));
  el.innerHTML = table(["Navn", "Kurs", "Ændring", "Dag", "Siden 52-ugers top", "Forsinkelse"], Object.entries(g).flatMap(([k, v]) => [`<tr class="head"><td colspan="6">${esc(k)}</td></tr>`, ...v.filter(s => qs[s]).map(s => { const q = qs[s]; return row([name(q), px(q), chg(q.regularMarketChange, 2, ""), chg(q.regularMarketChangePercent), chg((q.regularMarketPrice / q.fiftyTwoWeekHigh - 1) * 100, 1), delay(q)], s); })])) + src("Yahoo");
};
const newsList = items => `<div class="news">${items.map(n => `<a href="${link(n.url)}" target="_blank" rel="noopener"><span>${when(n.ts ?? n.t)}</span><span>${esc(n.src)}</span><div>${n.company ? `<em>${esc(n.company)}</em> ` : ""}${esc(n.title)}</div></a>`).join("")}</div>`;
const down = d => Object.keys(d || {}).length ? `<p class="warn">Svarer ikke: ${Object.entries(d).map(([k, v]) => `${esc(k)} (${esc(v)})`).join(", ")}</p>` : "";
const statRow = (label, s) => row([label, s.n, ...(s.mean == null ? ["–", "–", "–", "–"] : [chg(s.mean * 100), chg(s.median * 100), pct(s.hit, 0), num(s.t_cluster, 2)])]);

// ---------- funktioner: [titel, kræver symbol, tegn(el, symbol, panel), opdatér hvert n. sekund]
const FN = {
  MON: ["Overvågning", 0, async el => { el.innerHTML = quoteTable(await api("quotes", { s: CFG.monitor.join(",") })) + src("Yahoo. Listen redigeres i config.json"); }, 20],
  WEI: ["Verdens indeks", 0, el => groups(el, CFG.indices), 30],
  CMD: ["Råvarer og fragt", 0, el => groups(el, CFG.commodities), 30],
  FX: ["Valutakryds", 0, async el => {
    const C = ["DKK", "EUR", "USD", "GBP", "SEK", "NOK", "CHF", "JPY"], qs = await api("quotes", { s: C.filter(c => c !== "USD").map(c => `USD${c}=X`).join(",") });
    const r = { USD: 1 }; for (const q of qs) r[q.symbol.slice(3, 6)] = q.regularMarketPrice;
    el.innerHTML = table(["1 enhed i", ...C], C.map(a => row([a, ...C.map(b => a === b ? "·" : price(r[b] / r[a]))]))) + src("Yahoo, krydset over USD");
  }, 60],
  IMAP: ["Heatmap", 0, async (el, s, p) => {
    const m = p.opt.map || "DK"; buttons(el, [["DK", "Danmark"], ["MDY", "MidCap 400"], ["SEKTOR", "USA-sektorer"]], m, v => { p.opt.map = v; p.draw(); });
    const qs = await api("list", { n: m });
    treemap(el, qs.filter(q => q.regularMarketChangePercent != null).map(q => ({ s: q.symbol, l: m === "SEKTOR" ? NAMES[q.symbol] : q.symbol.replace(".CO", ""), n: q.shortName, w: m === "SEKTOR" ? 1 : Math.max(q.marketCap || 0, 1e8), p: q.regularMarketChangePercent })));
  }, 60],
  GC: ["Amerikansk rentekurve", 0, async el => {
    const { rows } = await api("curve"), T = { "1 Mo": 1 / 12, "3 Mo": .25, "6 Mo": .5, "1 Yr": 1, "2 Yr": 2, "3 Yr": 3, "5 Yr": 5, "7 Yr": 7, "10 Yr": 10, "20 Yr": 20, "30 Yr": 30 }, K = Object.keys(T);
    const n = rows.at(-1), at = d => rows.findLast(r => r.date <= d) || rows[0], back = m => { const d = new Date(n.date); d.setUTCMonth(d.getUTCMonth() - m); return d.toISOString().slice(0, 10); };
    const S = [n, at(back(3)), at(back(12))], da = k => k.replace(" Mo", " md.").replace(" Yr", " år");
    const sp = (n["10 Yr"] - n["2 Yr"]) * 100;
    el.innerHTML = `<div class="stat"><div><strong>${num(n["2 Yr"])} %</strong><span>2 år</span></div><div><strong>${num(n["10 Yr"])} %</strong><span>10 år</span></div><div><strong>${sign(sp, 0)} bp</strong><span>10 år minus 2 år</span></div></div>`;
    lineChart(el, S.map((r, i) => ({ name: r.date, color: COL[i], pts: K.map((k, j) => [j, r[k]]).filter(p => p[1] != null) })), { x: i => da(K[i]), y: v => num(v) });
    el.insertAdjacentHTML("beforeend", src("US Treasury, daglige pari-renter"));
  }],
  ECO: ["Økonomisk kalender", 0, async el => {
    const d = (await api("eco")).filter(e => e.impact !== "Low"); const im = { High: "Høj", Medium: "Mellem", Holiday: "Lukket" };
    el.innerHTML = table(["Tid (dansk)", "Valuta", "Begivenhed", "Vægt", "Forventet", "Forrige"], d.map(e => row([when(Date.parse(e.date) / 1000), esc(e.country), esc(e.title), e.impact === "High" ? "<b>Høj</b>" : im[e.impact] || "", esc(e.forecast) || "–", esc(e.previous) || "–"], null, "", 3)), 3) + src("Forex Factory, denne uge. Lav vægt er skjult; feeden har ikke faktiske tal");
  }],
  TOP: ["Nyheder", 0, async (el, s, p) => {
    const d = await api("news"), k = p.opt.src || ""; buttons(el, [["", "Alle"], ...[...new Set(d.items.map(i => i.src))].sort().map(x => [x, x])], k, v => { p.opt.src = v; p.draw(); });
    el.insertAdjacentHTML("beforeend", down(d.down) + newsList(d.items.filter(i => !k || i.src === k)));
  }, 120],
  EVTS: ["Regnskabskalender", 0, async (el, s, p) => {
    const m = p.opt.ev || "MDY"; buttons(el, [["MDY", "MidCap 400"], ["DK", "Danmark"]], m, v => { p.opt.ev = v; p.draw(); });
    const d = await api("calendar", { n: m });
    el.insertAdjacentHTML("beforeend", table(["Dato", "Symbol", "Selskab", "Status", "Markedsværdi"], d.slice(0, 250).map(e => row([day(e.ts), esc(e.symbol), esc(e.name), e.estimated ? '<span class="dim">Anslået</span>' : "Bekræftet", big(e.mcap)], e.symbol, "EE", 3)), 3) + src("Yahoo"));
  }],
  EQS: ["Aktiesøger", 0, async (el, s, p) => {
    const f = p.opt.eqs ||= { list: "MDY", pe: "", mom: "", cap: "", top: "", sort: "fiftyTwoWeekChangePercent" };
    const all = await api("list", { n: f.list }), t = document.createElement("div"); t.className = "tools";
    t.innerHTML = `<label>Univers <select name="list"><option value="MDY">MidCap 400</option><option value="DK">Danmark</option></select></label><label>P/E under <input name="pe" inputmode="decimal"></label><label>52 uger over, % <input name="mom" inputmode="decimal"></label><label>Værdi over, mia. <input name="cap" inputmode="decimal"></label><label>Under top, højst % <input name="top" inputmode="decimal"></label>`;
    for (const i of t.querySelectorAll("[name]")) i.value = f[i.name];
    const out = document.createElement("div"); el.append(t, out);
    const COLS = [["trailingPE", "P/E"], ["forwardPE", "P/E frem"], ["priceToBook", "K/I"], ["marketCap", "Værdi"], ["regularMarketChangePercent", "Dag"], ["fiftyTwoWeekChangePercent", "52 uger"], ["off", "Fra top"]];
    const show = () => {
      const n = k => f[k].trim() === "" ? null : parseFloat(f[k].replace(",", "."));
      const r = all.map(q => ({ ...q, off: (q.regularMarketPrice / q.fiftyTwoWeekHigh - 1) * 100 })).filter(q => (n("pe") == null || (q.trailingPE > 0 && q.trailingPE < n("pe"))) && (n("mom") == null || q.fiftyTwoWeekChangePercent > n("mom")) && (n("cap") == null || q.marketCap > n("cap") * 1e9) && (n("top") == null || q.off > -n("top"))).sort((a, b) => (b[f.sort] ?? -1e99) - (a[f.sort] ?? -1e99));
      out.innerHTML = `<p class="dim">${r.length} af ${all.length} selskaber. Klik på en kolonne for at sortere.</p>` + table(["Selskab", "Symbol", "Kurs", ...COLS.map(([k, l]) => `<button data-sort="${k}">${l}${k === f.sort ? " ↓" : ""}</button>`)], r.map(q => row([name(q), esc(q.symbol), price(q.regularMarketPrice), num(q.trailingPE, 1), num(q.forwardPE, 1), num(q.priceToBook, 1), big(q.marketCap), chg(q.regularMarketChangePercent, 1), chg(q.fiftyTwoWeekChangePercent, 0), chg(q.off, 0)], q.symbol, "DES", 2)), 2) + src("Yahoo. En søgning er en idéliste, ikke et testet signal");
      for (const b of out.querySelectorAll("[data-sort]")) b.onclick = () => { f.sort = b.dataset.sort; show(); };
    };
    t.oninput = e => { f[e.target.name] = e.target.value; e.target.name === "list" ? p.draw() : show(); }; show();
  }],

  GP: ["Kursgraf", 1, async (el, s, p) => {
    const r = p.opt.range || "1y"; await head(el, s);
    const t = buttons(el, [["1d", "1D"], ["5d", "5D"], ["3mo", "3M"], ["6mo", "6M"], ["ytd", "ÅTD"], ["1y", "1Å"], ["2y", "2Å"], ["5y", "5Å"], ["max", "Alt"]], r, v => { p.opt.range = v; p.draw(); });
    const rs = document.createElement("button"); rs.textContent = "RSI"; rs.className = p.opt.rsi ? "sel" : ""; rs.setAttribute("aria-pressed", !!p.opt.rsi); rs.onclick = () => { p.opt.rsi = !p.opt.rsi; p.draw(); }; t.append(rs);
    const { bars: b, currency } = await api("chart", { s, r }), leg = document.createElement("div"); leg.className = "legend"; el.append(leg);
    const [c, L] = lwc(el); p.chart = c; c.applyOptions({ timeScale: { timeVisible: r === "1d" || r === "5d" } });
    const k = c.addSeries(L.CandlestickSeries, { upColor: "#3cc48a", downColor: "#ff7a78", wickUpColor: "#3cc48a", wickDownColor: "#ff7a78", borderVisible: false });
    k.setData(b.map(x => ({ time: x.t, open: x.o, high: x.h, low: x.l, close: x.c })));
    if (b.some(x => x.v)) {
      const v = c.addSeries(L.HistogramSeries, { priceScaleId: "v", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
      v.setData(b.map(x => ({ time: x.t, value: x.v, color: x.c >= x.o ? "#1f5f48" : "#7a4040" }))); c.priceScale("v").applyOptions({ scaleMargins: { top: .84, bottom: 0 } });
    }
    const ma = [[50, COL[0]], [200, COL[1]]].filter(([n]) => b.length > n);
    for (const [n, color] of ma) c.addSeries(L.LineSeries, { color, lineWidth: 2, lastValueVisible: false, priceLineVisible: false }).setData(sma(b, n));
    if (p.opt.rsi && b.length > 15) { const q = c.addSeries(L.LineSeries, { color: COL[2], lineWidth: 2 }, 1); q.setData(rsi(b)); for (const y of [30, 70]) q.createPriceLine({ price: y, color: "#a0a7a8", lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); c.panes()[1].setHeight(90); }
    const show = x => { leg.innerHTML = `<span>Å ${price(x.o)}  H ${price(x.h)}  L ${price(x.l)}  S ${price(x.c)}  Vol. ${big(x.v)}</span>` + ma.map(([n, col]) => `<span><i style="background:${col}"></i>Gns. ${n}</span>`).join("") + `<span>${esc(currency)}, udbyttejusteret</span>`; };
    show(b.at(-1)); const by = new Map(b.map(x => [x.t, x])); c.subscribeCrosshairMove(e => show(by.get(e.time) || b.at(-1))); c.timeScale().fitContent();
  }],
  DES: ["Selskabsprofil", 1, async (el, s) => {
    const q = await head(el, s), d = await api("des", { s }), a = d.assetProfile || {}, k = d.defaultKeyStatistics || {}, f = d.financialData || {}, y = d.summaryDetail || {}, e = d.calendarEvents?.earnings || {};
    el.insertAdjacentHTML("beforeend", kv({ Branche: esc(a.industry || "–"), Ansatte: num(a.fullTimeEmployees, 0), Markedsværdi: big(q.marketCap), Virksomhedsværdi: big(k.enterpriseValue), "P/E": num(q.trailingPE, 1), "P/E fremadrettet": num(q.forwardPE, 1), "EV/EBITDA": num(k.enterpriseToEbitda, 1), "Kurs/indre værdi": num(q.priceToBook, 1), "EBIT-margin": pct(f.operatingMargins), "Egenkapitalforrentning": pct(f.returnOnEquity), "Vækst i omsætning": pct(f.revenueGrowth), Direkte: pct(y.dividendYield, 2), Beta: num(y.beta), "Short af free float": pct(k.shortPercentOfFloat), "52 ugers spænd": price(q.fiftyTwoWeekLow) + " – " + price(q.fiftyTwoWeekHigh), "Næste regnskab": day(e.earningsDate?.[0]) + (e.isEarningsDateEstimate ? " (anslået)" : ""), Analytikere: num(f.numberOfAnalystOpinions, 0), "Regnskabsvaluta": esc(f.financialCurrency || "–") }) + (a.longBusinessSummary ? `<h2>Forretning</h2><p>${esc(a.longBusinessSummary)}</p>` : "") + src("Yahoo"));
  }],
  FA: ["Regnskabstal", 1, async (el, s, p) => {
    const f = p.opt.fa || "a"; await head(el, s); buttons(el, [["a", "År"], ["q", "Kvartal"]], f, v => { p.opt.fa = v; p.draw(); });
    const d = await api("fa", { s, f });
    el.insertAdjacentHTML("beforeend", table(["Regnskabsvaluta", ...d.periods], d.rows.map(r => r.head ? `<tr class="head"><td colspan="${d.periods.length + 1}">${r.label}</td></tr>` : row([r.label, ...r.v.map(big)]))) + src("Yahoo. En streg betyder, at tallet ikke er oplyst"));
  }],
  EE: ["Forventninger og surprise", 1, async (el, s) => {
    await head(el, s); const d = await api("ee", { s }), h = (d.earningsHistory?.history || []).filter(Boolean), t = (d.earningsTrend?.trend || []).filter(Boolean), e = d.calendarEvents?.earnings || {};
    const P = { "0q": "Dette kvartal", "+1q": "Næste kvartal", "0y": "Dette år", "+1y": "Næste år" };
    el.insertAdjacentHTML("beforeend", `<h2>Næste regnskab ${day(e.earningsDate?.[0])}${e.isEarningsDateEstimate ? ", anslået" : ""}</h2><h2>Rapporteret mod consensus</h2>` + table(["Kvartal", "EPS", "Consensus", "Surprise"], h.map(x => row([day(x.quarter), num(x.epsActual), num(x.epsEstimate), x.surprisePercent == null ? "–" : chg(x.surprisePercent * 100, 1)]))) + "<h2>Consensus nu og for 30 dage siden</h2>" + table(["Periode", "EPS", "30 dage før", "Op/ned 30 d.", "Omsætning", "Analytikere"], t.filter(x => P[x.period]).map(x => row([P[x.period], num(x.earningsEstimate?.avg), num(x.epsTrend?.["30daysAgo"]), `${num(x.epsRevisions?.upLast30days, 0)} / ${num(x.epsRevisions?.downLast30days, 0)}`, big(x.revenueEstimate?.avg), num(x.earningsEstimate?.numberOfAnalysts, 0)]))) + src("Yahoo set i dag. Til testsignaler gælder kun dine egne snapshots fra før publicering"));
  }],
  CN: ["Selskabsnyheder", 1, async (el, s) => {
    const q = await head(el, s), word = (q.longName || q.shortName || s).split(/[\s,.]+/).filter(w => !/^(A|H|D|S|P|A\/S|D\/S|Inc)$/i.test(w)).slice(0, 1).join(" ");
    if (/\.CO$/.test(s)) { const d = await api("cns", { q: word }); el.insertAdjacentHTML("beforeend", "<h2>Selskabsmeddelelser, Nasdaq CNS</h2>" + newsList(d.filter(n => (n.company || "").toLowerCase().includes(word.toLowerCase())).map(n => ({ ...n, src: n.cat })))); }
    const d = await api("search", { q: s }); el.insertAdjacentHTML("beforeend", "<h2>Presse, Yahoo</h2>" + (d.news.length ? newsList(d.news) : '<p class="dim">Ingen nyheder.</p>'));
  }, 180],
  FIL: ["SEC-indberetninger", 1, async (el, s, p) => {
    const d = await api("filings", { s }), k = p.opt.fil || ""; buttons(el, [["", "Alle"], ["8-K", "8-K"], ["10-", "10-K/Q"], ["4", "Form 4"], ["13", "13D/G"]], k, v => { p.opt.fil = v; p.draw(); });
    const r = d.filings.filter(f => !k || (k === "4" ? /^4(\/A)?$/.test(f.form) : k === "13" ? /13[DG]/.test(f.form) : f.form.startsWith(k)));
    el.insertAdjacentHTML("beforeend", table(["Modtaget (dansk tid)", "Type", "8-K-punkter", "Dokument"], r.map(f => row([when(Date.parse(f.accepted) / 1000), esc(f.form), f.items.includes("2.02") ? `<b>${esc(f.items)}</b> regnskab` : esc(f.items), `<a href="${link(f.url)}" target="_blank" rel="noopener">Åbn</a>`], null, "", 3)), 3) + src("SEC EDGAR"));
  }],
  HDS: ["Ejere og insidere", 1, async (el, s) => {
    const d = await api("hds", { s }), i = (d.institutionOwnership?.ownershipList || []).filter(Boolean), t = (d.insiderTransactions?.transactions || []).filter(Boolean), m = d.majorHoldersBreakdown || {};
    el.innerHTML = kv({ "Ejet af insidere": pct(m.insidersPercentHeld), "Ejet af institutioner": pct(m.institutionsPercentHeld) }) + "<h2>Insiderhandler</h2>" + (t.length ? table(["Dato", "Navn", "Rolle", "Handel", "Antal", "Værdi"], t.slice(0, 30).map(x => row([day(x.startDate), esc(x.filerName), esc(x.filerRelation), esc(x.transactionText || "Ikke oplyst"), num(x.shares, 0), big(x.value)], null, "", 4)), 4) : '<p class="dim">Ingen hos Yahoo. For danske aktier: brug CN og se Managers\' Transactions.</p>') + "<h2>Største institutioner</h2>" + (i.length ? table(["Ejer", "Andel", "Ændring", "Pr."], i.map(x => row([esc(x.organization), pct(x.pctHeld, 2), x.pctChange == null ? "–" : chg(x.pctChange * 100, 1), day(x.reportDate)]))) : '<p class="dim">Ikke oplyst.</p>') + src("Yahoo");
  }],
  SI: ["Shortsalg, daglig andel", 1, async (el, s) => {
    const { rows } = await api("short", { s }), v = rows.map(r => r.short / r.total), avg = v.reduce((a, b) => a + b, 0) / v.length;
    el.innerHTML = `<div class="stat"><div><strong>${pct(v.at(-1))}</strong><span>Seneste dag, ${rows.at(-1).date}</span></div><div><strong>${pct(avg)}</strong><span>Gennemsnit, ${v.length} dage</span></div></div>`;
    lineChart(el, [{ name: "Short-andel", color: COL[0], pts: v.map((x, i) => [i, x * 100]) }], { x: i => rows[i].date.slice(5), y: x => num(x, 1) + " %" });
    el.insertAdjacentHTML("beforeend", src("FINRA Reg SHO. Andel af dagens rapporterede handel, ikke udestående short-positioner; 40-50 % er normalt, fordi market makers tæller med"));
  }],
  OMON: ["Optioner", 1, async (el, s, p) => {
    const q = await head(el, s), d = await api("options", { s, ...(p.opt.exp ? { e: p.opt.exp } : {}) }), t = document.createElement("div"); t.className = "tools";
    t.innerHTML = `<label>Udløb <select name="exp">${d.expiries.map(e => `<option value="${e}" ${e === d.expiry ? "selected" : ""}>${day(e)}</option>`).join("")}</select></label>`; $("select", t).onchange = e => { p.opt.exp = +e.target.value; p.draw(); }; el.append(t);
    const K = [...new Set([...d.calls, ...d.puts].map(o => o.strike))].sort((a, b) => a - b), at = K.reduce((a, b, i) => Math.abs(b - d.spot) < Math.abs(K[a] - d.spot) ? i : a, 0), S = K.slice(Math.max(0, at - 12), at + 13);
    const c = Object.fromEntries(d.calls.map(o => [o.strike, o])), u = Object.fromEntries(d.puts.map(o => [o.strike, o])), side = o => o ? [num(o.bid), num(o.ask), num(o.openInterest, 0), pct(o.impliedVolatility, 0)] : ["–", "–", "–", "–"];
    el.insertAdjacentHTML("beforeend", table(["Call bud", "Udbud", "Åbne", "IV", "Strike", "Put bud", "Udbud", "Åbne", "IV"], S.map(k => row([...side(c[k]), `<b class="${k === K[at] ? "warn" : ""}">${num(k)}</b>`, ...side(u[k])], null, "", 0)), 0) + src(`Yahoo, forsinket. Strike nærmest kursen ${price(d.spot)} er fremhævet`));
  }],
  HP: ["Historiske kurser", 1, async (el, s) => {
    const { bars } = await api("chart", { s, r: "1y" }); const b = bars.toReversed();
    el.innerHTML = table(["Dato", "Åbning", "Høj", "Lav", "Luk", "Dag", "Volumen"], b.map((x, i) => row([x.t, price(x.o), price(x.h), price(x.l), price(x.c), b[i + 1] ? chg((x.c / b[i + 1].c - 1) * 100) : "–", big(x.v)]))) + src("Yahoo, udbyttejusteret");
  }],
  COMP: ["Sammenlign afkast", 1, async (el, s, p) => {
    const vs = p.opt.vs || (/\.CO$/.test(s) ? "^OMXC25" : "MDY"), r = p.opt.range || "1y"; const t = buttons(el, [["3mo", "3M"], ["6mo", "6M"], ["ytd", "ÅTD"], ["1y", "1Å"], ["2y", "2Å"]], r, v => { p.opt.range = v; p.draw(); });
    const i = document.createElement("input"); i.value = vs; i.setAttribute("aria-label", "Sammenlign med"); i.onchange = () => { p.opt.vs = i.value.toUpperCase().trim(); p.draw(); }; t.append("mod", i);
    const [a, b] = await Promise.all([s, vs].map(x => api("chart", { s: x, r }))), B = new Map(b.bars.map(x => [x.t, x.c])), A = a.bars.filter(x => B.has(x.t)); if (A.length < 30) throw Error("For få fælles handelsdage til at sammenligne.");
    const S = [[s, A.map(x => x.c)], [vs, A.map(x => B.get(x.t))]], ret = v => v.slice(1).map((x, j) => Math.log(x / v[j])), m = v => v.reduce((q, x) => q + x, 0) / v.length, R = S.map(x => ret(x[1])), M = R.map(m), cov = (x, y) => R[x].reduce((q, v, j) => q + (v - M[x]) * (R[y][j] - M[y]), 0) / (R[x].length - 1);
    const tot = S.map(x => x[1].at(-1) / x[1][0] - 1);
    el.insertAdjacentHTML("beforeend", `<div class="stat">${S.map((x, j) => `<div><strong class="${cls(tot[j])}">${sign(tot[j] * 100, 1, " %")}</strong><span><i style="display:inline-block;width:12px;height:3px;background:${COL[j]}"></i> ${esc(x[0])}</span></div>`).join("")}<div><strong>${num(cov(0, 1) / cov(1, 1))}</strong><span>Beta</span></div><div><strong>${num(cov(0, 1) / Math.sqrt(cov(0, 0) * cov(1, 1)))}</strong><span>Korrelation</span></div><div><strong>${pct(Math.sqrt(cov(0, 0) * 252), 0)}</strong><span>Årlig volatilitet</span></div></div>`);
    const [c, L] = lwc(el); p.chart = c; c.applyOptions({ localization: { priceFormatter: v => sign(v, 1, " %") } }); S.forEach((x, j) => c.addSeries(L.LineSeries, { color: COL[j], lineWidth: 2 }).setData(A.map((d, n) => ({ time: d.t, value: (x[1][n] / x[1][0] - 1) * 100 })))); c.timeScale().fitContent();
  }],

  TEST: ["Forward-tests", 0, async el => {
    const R = CFG.research; if (!R) throw Error("Ingen testlog fundet. Læg den i terminal/data/tests.json.");
    el.innerHTML = R.tests.map(t => `<h2>Test ${esc(t.id)}: ${esc(t.name)}</h2>` + (t.target ? `<p>${t.count} af ${t.target} signaler</p><div class="meter"><div style="width:${t.count / t.target * 100}%"></div></div>` : "") + `<p>${esc(t.signal)}. ${esc(t.universe)}. <span class="dim">${esc(t.measure)}. ${esc(t.verdict)}.</span></p>`).join("") + `<p class="dim">${esc(R.note)}</p>`;
    const held = R.tests.flatMap(t => t.holdings || []); if (held.length) el.insertAdjacentHTML("beforeend", "<h2>Test B, aktuel top 5</h2>" + quoteTable(await api("quotes", { s: held.join(",") })));
  }],
  PORT: ["Paper-signaler", 0, async el => {
    const d = await api("paper"); if (!d.rows.length) throw Error("Ingen registrerede signaler endnu.");
    el.innerHTML = down(d.down) + table(["Signal", "Side", "Indgangsluk", "Dage", "1 dag", "5 dage", "20 dage"], d.rows.map(r => row([`${esc(r.symbol)}, test ${esc(r.test)}`, r.side === "SHORT" ? "Paper short" : "Paper long", esc(r.entry || "afventer"), Math.max(r.days, 0), ...["1", "5", "20"].map(h => r.net[h] == null ? '<span class="dim">ikke nået</span>' : chg(r.net[h] * 100))], r.symbol))) + d.rows.map(r => `<p><b>${esc(r.symbol)}</b> ${esc(r.why)}. <span class="dim">${esc(r.caveat)}</span></p>`).join("");
    const r = d.rows.at(-1); if (r.path.length > 2) lineChart(el, [{ name: r.symbol, color: COL[0], pts: r.path.map((p, i) => [i, p.v * 100]) }], { x: i => "dag " + i, y: v => sign(v, 1, " %"), marks: [0] });
    el.insertAdjacentHTML("beforeend", src("Yahoo-luk. Merafkast mod benchmark i signalets retning, minus 0,20 %. Terminalens kontrolregning, ikke den officielle log"));
  }],
  FNG: ["Fangst til Test C", 0, async el => {
    const d = await api("catch"); el.innerHTML = down(d.down) + `<p>Regnskabsmeddelelser fra universet på 7 dage: ${d.rows.length}. Gennemgået: ${num(d.scanned, 0)} 8-K. Hold listen op mod din egen aftenpoll.</p>` + table(["Modtaget (dansk tid)", "Symbol", "EPS", "Consensus", "Surprise", "EPS-tærskel", "Guidance", "8-K"], d.rows.map(r => row([r.accepted ? when(Date.parse(r.accepted) / 1000) : esc(r.date), esc(r.symbol), num(r.actual), num(r.est), r.surprise == null ? "–" : chg(r.surprise * 100, 1), r.surprise == null ? "Afventer tal" : Math.abs(r.surprise) >= .1 ? "<b>Over 10 %</b>" : "Under", GUIDE[r.guidance] || "–", `<a href="${link(r.url)}" target="_blank" rel="noopener">Åbn</a>`], r.symbol, "EE", 2)), 2) + src("SEC EDGAR og Yahoo. Aktuel MDY-liste, ikke din frosne. Consensus er set bagud, så listen udpeger kandidater og afgør ikke signaler. Guidance er fundet på ordvalg i meddelelsen, ikke på tal: åbn den og regn selv efter mod dit snapshot. Ny årsguidance tæller i Test C, når midtpunktet ligger mindst 5 % fra snapshottet. Når EPS og guidance begge når grænsen, men peger hver sin vej, er der intet signal: notér det som modstridende. En streg er ikke bevis for, at guidance er uændret");
  }],
  AUD: ["Styrkeanalyse af Test C", 0, async el => {
    const a = await api("audit"), m = a.main["20"], w = a.power["20"], H = { 1: "1 dag", 5: "5 dage", 20: "20 dage" };
    const T = ["Efter 0,20 % omkostning", "Antal", "Middel", "Median", "Træf", "t, klynget"];
    el.innerHTML = `<h2>Reglens EPS-del gav ${Math.abs(m.t_cluster) < 2 ? "ingen målelig drift" : "målelig drift"} det seneste år</h2><div class="stat"><div><strong>${num(m.n, 0)}</strong><span>signaler med 20 dages udfald</span></div><div><strong class="${cls(m.mean)}">${sign(m.mean * 100, 2, " %")}</strong><span>middel efter 20 dage, t ${num(m.t_cluster, 1)}</span></div><div><strong>${pct(w.power_1pct, 0)}</strong><span>chance for at opdage en ægte fordel på 1 % med 50 signaler</span></div><div><strong>${num(w.n80_1pct, 0)}</strong><span>signaler for 80 % chance</span></div></div>`
      + table(T, Object.keys(H).map(h => statRow(H[h], a.main[h])))
      + "<h2>Holder det på tværs? 20 dage</h2>" + table(T, [statRow("Kun positive surprises", a.long_only["20"]), statRow("Kun negative surprises", a.short_only["20"]), statRow("Første halvdel", a.halves.first["20"]), statRow("Anden halvdel", a.halves.second["20"]), ...Object.entries(a.robust).map(([k, v]) => statRow(`Tærskel ${num(k * 100, 0)} %`, v["20"]))])
      + "<h2>Positivkontrol</h2>" + table(["Bevægelse ved selve regnskabet", ...T.slice(1)], [statRow("Sidste luk før til første luk efter", a.reaction)])
      + "<p>Reaktionen skal være klart positiv, ellers er tidspunkter og surprises koblet forkert.</p><h2>Hvornår kommer regnskaberne? New York-tid</h2>" + table(["Tidspunkt", "Antal", "Andel"], Object.entries(a.timing).map(([k, v]) => row([k, v, pct(v / a.events, 0)])))
      + `<p>${a.season_janfeb} signaler lå i januar og februar 2026. Signal nr. 50 fra årets start kom ${a.fifty_from_jan}.</p><h2>Forbehold</h2><p>Consensus er Yahoos tal set bagud, ikke snapshots. Universet er den aktuelle MDY-liste pr. ${esc(a.asof)}, så selskaber, der er røget ud, mangler. Guidance-delen er ikke med. ${a.companies - a.covered} selskaber manglede data (${a.missing.map(esc).join(", ")}). Ét års data er ét markedsregime. Analysen ændrer ikke Test C.</p>` + src("SEC EDGAR, Yahoo, State Street");
  }],
  HELP: ["Hjælp", 0, async el => {
    const ex = { GP: "KBH GP", COMP: "NOVO-B.CO COMP" };
    el.innerHTML = "<p>Skriv symbol og funktion, tryk Enter. Uden funktion åbnes kursgrafen; uden symbol bruges panelets aktuelle. Du kan også skrive et selskabsnavn.</p><p>Tasterne: <b>/</b> kommandolinje, <b>Alt+1 til Alt+4</b> skift panel, <b>Alt+M</b> maksimér, <b>pil op</b> forrige kommando.</p>" + table(["Kode", "Funktion", "Eksempel"], Object.entries(FN).map(([k, f]) => `<tr class="go" tabindex="0" data-go="${k}"><td class="l"><b>${k}</b></td><td class="l">${f[0]}</td><td class="l dim">${ex[k] || (f[1] ? "KBH " + k : k)}</td></tr>`), 3);
  }],
};
const GROUPS = [["MON", "WEI", "CMD", "FX", "GC", "ECO", "IMAP", "TOP", "EVTS", "EQS"], ["GP", "DES", "FA", "EE", "CN", "FIL", "HDS", "SI", "OMON", "COMP", "HP"], ["TEST", "PORT", "FNG", "AUD"], ["HELP"]];

// ---------- paneler
let CFG, active = 0; const panels = [];
class Panel {
  constructor(i, st) {
    Object.assign(this, { i, fn: "MON", sym: "KBH", opt: {}, run: 0 }, st);
    this.el = document.createElement("section"); this.el.innerHTML = `<div class="bar"><b></b><span></span><button data-a="re" title="Opdatér" aria-label="Opdatér">↻</button><button data-a="max" title="Maksimér (Alt+M)" aria-label="Maksimér">⛶</button></div><div class="body"></div>`;
    this.el.addEventListener("pointerdown", () => focus(i)); this.el.addEventListener("focusin", () => focus(i));
    $("[data-a=re]", this.el).onclick = () => this.draw(); $("[data-a=max]", this.el).onclick = () => { focus(i); max(); };
    $("#grid").append(this.el);
  }
  open(fn, sym) { if (sym && sym !== this.sym) delete this.opt.exp; if (sym) this.sym = sym; this.fn = fn; save(); return this.draw(); }
  async draw(quiet) {
    const run = ++this.run, f = FN[this.fn], body = $(".body", this.el), next = document.createElement("div"); clearTimeout(this.timer);
    $(".bar b", this.el).textContent = f[1] ? this.sym + " " + this.fn : this.fn; $(".bar span", this.el).textContent = f[0];
    if (!quiet) body.innerHTML = '<div class="err">Henter…</div>';
    next.className = "body"; const old = this.chart; this.chart = null;
    try { await f[2](next, this.sym, this); } catch (e) { if (run !== this.run) return; next.innerHTML = `<div class="err"><b>${esc(this.fn)} kan ikke vises</b>${esc(e.message)}</div>`; }
    if (run !== this.run) return;
    const y = quiet ? body.scrollTop : 0; body.replaceWith(next); next.scrollTop = y; old?.remove();
    if (this.chart) requestAnimationFrame(() => requestAnimationFrame(() => this.chart?.timeScale().fitContent()));
    if (f[3] && !SNAP) this.timer = setTimeout(() => document.hidden ? this.wake = true : this.draw(true), f[3] * 1000);
  }
}
const save = () => store.set("layout", panels.map(({ fn, sym, opt }) => ({ fn, sym, opt })));
function focus(i) { active = i; panels.forEach((p, j) => p.el.classList.toggle("on", j === i)); }
function max() { $("#grid").classList.toggle("max"); }
document.addEventListener("visibilitychange", () => { if (!document.hidden) for (const p of panels) if (p.wake) { p.wake = false; p.draw(true); } });

// ---------- kommandolinje
const cmd = $("#cmd"), sug = $("#sug"); let hist = store.get("hist", []), hi = -1, items = [], sel = -1, tick = 0;
const isSym = t => /^[A-Z0-9^.=\-]{1,15}$/.test(t);
async function go(text) {
  const w = text.trim().toUpperCase().split(/\s+/).filter(Boolean); if (!w.length) return;
  const p = panels[active]; hist = [text.trim().toUpperCase(), ...hist.filter(h => h !== text.trim().toUpperCase())].slice(0, 40); store.set("hist", hist); hi = -1; close();
  if (w.length === 1 && FN[w[0]]) return p.open(w[0]);
  const fn = FN[w.at(-1)] ? w.pop() : "GP"; let s = w.join(" ");
  if (w.length === 1 && isSym(s)) { if (SNAP) return p.open(fn, s); const q = await api("quotes", { s }).catch(() => []); if (q[0]?.regularMarketPrice != null) return p.open(fn, s); }
  const r = await api("search", { q: s }).catch(() => null), best = r?.quotes.find(q => /\.CO$/.test(q.symbol)) || r?.quotes[0];
  if (best) return p.open(FN[fn][1] ? fn : "GP", best.symbol);
  p.el.querySelector(".body").innerHTML = `<div class="err"><b>Fandt ikke “${esc(s)}”</b>Prøv selskabets navn, eller skriv HELP for alle funktioner.</div>`;
}
function close() { sug.hidden = true; items = []; sel = -1; cmd.setAttribute("aria-expanded", "false"); }
function show(list) { items = list; sel = -1; sug.innerHTML = list.map((x, i) => `<li role="option" id="s${i}" data-i="${i}"><b>${esc(x[0])}</b><span>${esc(x[1])}</span><span>${esc(x[2])}</span></li>`).join(""); sug.hidden = !list.length; cmd.setAttribute("aria-expanded", String(!!list.length)); }
cmd.oninput = () => {
  const v = cmd.value.trim().toUpperCase(), n = ++tick; if (!v) return close();
  const w = v.split(/\s+/), t = w.at(-1), pre = w.length > 1 ? w.slice(0, -1).join(" ") + " " : "";
  const f = Object.entries(FN).filter(([k, x]) => (k.startsWith(t) || x[0].toUpperCase().includes(t)) && (!pre || x[1])).slice(0, 6).map(([k, x]) => [pre + k, x[0], "Funktion"]); show(f);
  if (!SNAP && v.length > 1 && !(w.length > 1 && FN[t])) setTimeout(async () => { if (n !== tick) return; const r = await api("search", { q: v }).catch(() => null); if (n === tick && r) show([...f, ...r.quotes.map(q => [q.symbol, q.name || "", q.exch || ""])]); }, 220);
};
cmd.onkeydown = e => {
  if (e.key === "Escape") { close(); cmd.blur(); }
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return; e.preventDefault(); const d = e.key === "ArrowDown" ? 1 : -1;
  if (items.length) { sel = (sel + d + items.length) % items.length; [...sug.children].forEach((l, i) => l.setAttribute("aria-selected", i === sel)); cmd.setAttribute("aria-activedescendant", "s" + sel); }
  else { hi = Math.max(-1, Math.min(hist.length - 1, hi - d)); cmd.value = hist[hi] || ""; }
};
const submit = t => { tick++; cmd.value = ""; go(t); };
$("#cmdform").onsubmit = e => { e.preventDefault(); submit(sel >= 0 ? items[sel][0] : cmd.value); };
sug.onpointerdown = e => { const l = e.target.closest("li"); if (l) { e.preventDefault(); submit(items[l.dataset.i][0]); } };
cmd.onblur = close;
document.addEventListener("keydown", e => {
  if (e.key === "/" && !/INPUT|SELECT/.test(e.target.tagName)) { e.preventDefault(); cmd.focus(); }
  if (e.altKey && /^Digit[1-4]$/.test(e.code)) { e.preventDefault(); focus(+e.code.at(-1) - 1); }
  if (e.altKey && e.code === "KeyM") { e.preventDefault(); max(); }
  if (e.key === "Enter" && e.target.dataset?.go && e.target.tagName === "TR") goRow(e.target);
});
// Klik på en række åbner i nabopanelet, så listen bliver stående.
function goRow(t) { const g = t.dataset.go, own = panels.findIndex(p => p.el.contains(t)); if (FN[g] || $("#grid").classList.contains("max") || matchMedia("(max-width:820px)").matches) return go(g); const [s, f] = g.split(" "), to = panels[own % 2 ? own - 1 : own + 1]; focus(to.i); to.open(f, s); }
document.addEventListener("click", e => { const t = e.target.closest("[data-go]"); if (t && !e.target.closest("a")) goRow(t); });

// ---------- ur, bånd og opstart
function clock() { const t = z => new Date().toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit", timeZone: z }); $("#clock").innerHTML = SNAP ? "" : `København <b>${t("Europe/Copenhagen")}</b><span class="far">New York <b>${t("America/New_York")}</b>Tokyo <b>${t("Asia/Tokyo")}</b></span>`; }
async function tape() { try { $("#tape").innerHTML = (await api("quotes", { s: CFG.monitor.join(",") })).map(q => `<span><b>${name(q)}</b>${price(q.regularMarketPrice)} ${chg(q.regularMarketChangePercent)}</span>`).join(""); } catch (e) { $("#tape").textContent = e.message; } }
(async () => {
  try {
    if (SNAP) { snap = await (await fetch(SNAP)).json(); $("#snapnote").hidden = false; $("#snapnote").textContent = `Øjebliksbillede fra ${snap.taken}. Tallene er ægte, men opdateres ikke her. Den lokale terminal er live.`; }
    CFG = await api("config");
  } catch (e) { $("#grid").innerHTML = `<section><div class="err"><b>Terminalen kan ikke starte</b>${esc(e.message)}</div></section>`; return; }
  const start = [{ fn: "MON" }, { fn: "GP", sym: "KBH" }, { fn: CFG.research ? "AUD" : "WEI" }, { fn: "TOP" }], st = SNAP ? start : store.get("layout", start);
  start.forEach((d, i) => { const x = st[i] || d; panels.push(new Panel(i, FN[x.fn] ? x : d)); });
  $("#keys").innerHTML = GROUPS.map(g => g.map(k => `<button data-go="${k}" title="${FN[k][0]}"><b>${k}</b>${FN[k][0]}</button>`).join("")).join("<i></i>");
  focus(0); for (const p of panels) p.draw(); tape(); clock(); setInterval(clock, 10000); if (!SNAP) setInterval(() => document.hidden || tape(), 30000);
})();
}
