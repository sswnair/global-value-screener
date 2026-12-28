"""The report: one self-contained HTML page with inline SVG charts, plus the
CSV files behind it and a short summary.json for the website."""

from __future__ import annotations

import html
import json
import math
import pathlib
import re

import numpy as np
import pandas as pd

from .universe import SMALL_FUNDS, funds_of

INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INDEX_NAME = {"CSPX": "S&P 500", "ISF": "FTSE 100", "EXSA": "STOXX Europe 600",
              "IWM": "Russell 2000", "SPYF": "FTSE SmallCap", "ESCE": "MSCI Europe Small Cap"}
# Each universe's wording, and its groups of companies that are ranked together.
LARGE = {
    "title": "Value screener: S&P 500, FTSE 100 and STOXX Europe 600",
    "reads": "the holdings of three iShares index funds",
    "regions": (("US", "S&P 500"), ("Europe", "FTSE 100 and STOXX Europe 600")),
    "holdings": "iShares holdings and prices",
    "axis": {},
}
SMALL_CAPS = {
    "title": "Value screener, small caps: Russell 2000, FTSE SmallCap and MSCI Europe Small Cap",
    "reads": "the holdings of index funds on the Russell 2000, the FTSE All-Share and the MSCI Europe Small Cap",
    "regions": (("US", "Russell 2000"), ("UK", "FTSE SmallCap"), ("Europe", "MSCI Europe Small Cap")),
    "holdings": "Fund holdings and prices",
    # Small caps' growth rates are spread wider.
    "axis": {"low": -0.5, "high": 0.5, "fewest": 5},
}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def esc(x) -> str:
    return html.escape(str(x), quote=True)


def pct(x, digits=1) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x * 100:.{digits}f}%"


def num(x, digits=2) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x:,.{digits}f}"


def money(x) -> str:
    """Dollars, in billions from a billion up and in millions below it."""
    if x is None or not np.isfinite(x):
        return "n/a"
    return f"${x / 1e9:,.1f}bn" if x >= 999.5e6 else f"${x / 1e6:,.0f}m"


SUFFIXES = {"INC", "CORP", "CORPORATION", "PLC", "CO", "LTD", "SA", "AG", "NV", "SE", "AB", "ASA", "SPA", "REIT",
            "ORD", "SHS", "CLASS", "CLA", "CL", "A", "B", "C", "N", "PAR", "PS", "SERIES", "HOLDINGS", "THE"}
LOWER = {"OF", "AND", "THE", "DE", "DES", "DU", "LA", "LE", "DI", "DEI", "DEL", "UND", "VAN", "VON", "FOR"}
# Short words that are ordinary words, not initials.
WORDS = {"AIR", "OIL", "GAS", "CAR", "NEW", "ONE", "TWO", "ART", "BIO", "SUN", "SEA", "BAY", "RED", "WAY", "TOP",
         "KEY", "WEB", "NET", "AGE", "LAB", "BOX", "SOL", "ON", "BIG", "LAND", "TEA", "ICE", "PAN", "THE"}


def display_name(name: str) -> str:
    """iShares' upper-case name, readable: suffixes like INC, PLC and
    CLASS A dropped; initials (CVS, MGM, M&T) kept in capitals; other words
    in title case. State Street writes names the way the companies do, so
    those only lose their PLC or Ltd."""
    if str(name) != str(name).upper():
        return re.sub(r"\s+(?:P\.?L\.?C\.?|Ltd\.?|Public Limited Company)(?:\s+Class [A-Z])?$", "", str(name), flags=re.I)
    words = str(name).replace("  ", " ").split()
    while len(words) > 1 and words[-1].upper().strip(".,") in SUFFIXES:
        words.pop()
    out = []
    for i, w in enumerate(words):
        core = w.strip(".,()")
        if core.upper() in LOWER and i > 0:
            out.append(w.lower())
        elif (len(core) <= 3 and core.isalpha() and core.upper() not in WORDS) or ("&" in core and len(core) <= 4):
            out.append(w.upper())
        else:
            t = re.sub(r"-(\w)", lambda m: "-" + m.group(1).upper(), w[:1].upper() + w[1:].lower())
            out.append(re.sub(r"\((\w)\)", lambda m: "(" + m.group(1).upper() + ")", t))
    return " ".join(out)


# More ordinary words, from the small caps' names.
SMALL_CAP_WORDS = {"BAR", "BEL", "BIT", "BOW", "BY", "CAL", "CAT", "COM", "CUE", "DEL", "DEX", "DOT", "DR", "DRI", "EL",
                   "END", "ERA", "EVE", "FIX", "FOX", "HUB", "HUT", "IN", "JOE", "MAN", "MAR", "MET", "MID", "OAK", "OLD",
                   "PAR", "PER", "PET", "PRO", "REN", "RUN", "SIX", "SKY", "SON", "ST", "VAN", "VIA", "VOX"}
FORMS = {"INC": "Inc", "CORP": "Corp", "CO": "Co", "PLC": "plc", "LTD": "Ltd", "HOLDINGS": "Holdings", "SPA": "SpA",
         **{x: x for x in ("SA", "AG", "NV", "SE", "AB", "ASA")}}


def shown_name(r) -> str:
    """The name for one row of the screen. A small cap with a one-word name
    keeps its Inc or plc (Gold Inc, Future plc), because few readers would
    know the word is a company."""
    short = display_name(r.name)
    if r.fund not in SMALL_FUNDS:
        return short
    short = " ".join(w.title() if w.strip(".,()") in SMALL_CAP_WORDS else w for w in short.split())
    words = str(r.name).split()
    form = FORMS.get(words[1].upper().strip(".,")) if " " not in short and len(words) > 1 else None
    return f"{short} {form}" if form else short


def month_name(when) -> str:
    t = pd.Timestamp(when)
    return f"{t:%B} {t.year}"


def day(text) -> str:
    """'2026-12-18' as 'December 18, 2026'."""
    t = pd.Timestamp(text)
    return f"{t:%B} {t.day}, {t.year}"


# ---------------------------------------------------------------------------
# Charts (inline SVG)
# ---------------------------------------------------------------------------

def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    span = hi - lo if hi > lo else 1.0
    step = 10 ** math.floor(math.log10(span / n))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    start = math.ceil(lo / step) * step
    out, v = [], start
    while v <= hi + 1e-12:
        out.append(round(v, 10) + 0.0)      # + 0.0 turns -0.0 into 0.0
        v += step
    return out


def growth_chart(cand: pd.DataFrame, title: str, width: int = 640, height: int = 400,
                 low: float = -0.3, high: float = 0.4, fewest: int = 1) -> str:
    """Implied growth (y) against delivered revenue growth (x) for value
    candidates; points under the diagonal ask for less growth than the
    company has delivered. Growth beyond `low` or `high` is drawn at the
    edge, and the axis says for how many companies. No chart for fewer than
    `fewest` companies."""
    d = cand.dropna(subset=["implied_growth", "revenue_cagr"]).copy()
    if len(d) < fewest:
        return ""
    vals = np.concatenate([d["implied_growth"].values, d["revenue_cagr"].values])
    lo = max(low, math.floor(np.nanmin(vals) * 20) / 20 - 0.05)
    hi = min(high, math.ceil(np.nanmax(vals) * 20) / 20 + 0.05)
    d["x"] = d["revenue_cagr"].clip(lo, hi)
    d["y"] = d["implied_growth"].clip(lo, hi)
    beyond = int(((d["x"] != d["revenue_cagr"]) | (d["y"] != d["implied_growth"])).sum())
    edge = f" ({beyond} beyond the scale, drawn at the edge)" if beyond else ""
    left, right, top, bottom = 56, 16, 36, 48
    pw, ph = width - left - right, height - top - bottom
    sx = lambda v: left + (v - lo) / (hi - lo) * pw  # noqa: E731
    sy = lambda v: top + ph - (v - lo) / (hi - lo) * ph  # noqa: E731
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg" '
             f'font-family="system-ui, -apple-system, Segoe UI, sans-serif" font-size="12">',
             f'<text x="{left}" y="18" fill="{INK}" font-size="14" font-weight="600">{esc(title)}</text>']
    for t in _ticks(lo, hi, 6):
        parts.append(f'<line x1="{left}" x2="{left + pw}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{left - 8}" y="{sy(t) + 4:.1f}" text-anchor="end" fill="{INK2}">{t * 100:.0f}%</text>')
        parts.append(f'<text x="{sx(t):.1f}" y="{top + ph + 18}" text-anchor="middle" fill="{INK2}">{t * 100:.0f}%</text>')
    parts.append(f'<line x1="{sx(lo):.1f}" y1="{sy(lo):.1f}" x2="{sx(hi):.1f}" y2="{sy(hi):.1f}" stroke="{AXIS}" stroke-width="1.5" stroke-dasharray="4 4"/>')
    parts.append(f'<text x="{sx(hi) - 4:.1f}" y="{sy(hi) + 16:.1f}" fill="{INK2}" text-anchor="end">same growth</text>')
    parts.append(f'<text x="{sx(hi) - 4:.1f}" y="{sy(lo) - 8:.1f}" fill="{INK2}" text-anchor="end">below the line: the price asks for less growth than delivered</text>')
    for r in d.itertuples(index=False):
        color = BLUE if r.pick else ORANGE
        tip = f"{r.tickers}: implied {r.implied_growth * 100:.1f}%, delivered {r.revenue_cagr * 100:.1f}%"
        parts.append(f'<circle cx="{sx(r.x):.1f}" cy="{sy(r.y):.1f}" r="4.5" fill="{color}" stroke="#ffffff" stroke-width="1.5">'
                     f'<title>{esc(tip)}</title></circle>')
    parts.append(f'<text x="{left + pw / 2:.1f}" y="{height - 8}" text-anchor="middle" fill="{INK2}">Revenue growth delivered, three-year CAGR{edge}</text>')
    parts.append(f'<text transform="translate(14 {top + ph / 2:.1f}) rotate(-90)" text-anchor="middle" fill="{INK2}">Growth the price implies, next ten years</text>')
    lx = left + 12
    parts.append(f'<circle cx="{lx}" cy="{top + 10}" r="4.5" fill="{BLUE}"/><text x="{lx + 10}" y="{top + 14}" fill="{INK}">pick</text>')
    parts.append(f'<circle cx="{lx + 60}" cy="{top + 10}" r="4.5" fill="{ORANGE}"/><text x="{lx + 70}" y="{top + 14}" fill="{INK}">cheap and sound, but the price asks for more growth than delivered</text>')
    parts.append("</svg>")
    return "".join(parts)


def line_chart(series: dict[str, pd.Series], title: str, colors: dict[str, str], width: int = 640, height: int = 360,
               log: bool = True) -> str:
    """Growth of 1 for each series, with names at the line ends."""
    data = {k: (1 + v.fillna(0)).cumprod() for k, v in series.items() if len(v)}
    if not data:
        return ""
    idx = sorted(set().union(*[set(v.index) for v in data.values()]))
    start = idx[0] - pd.offsets.MonthEnd(1)
    for k in data:
        data[k] = pd.concat([pd.Series([1.0], index=[start]), data[k]])
    allv = np.concatenate([v.values for v in data.values()])
    lo, hi = float(np.nanmin(allv)), float(np.nanmax(allv))
    left, right, top, bottom = 52, 110, 36, 36
    pw, ph = width - left - right, height - top - bottom
    t0, t1 = start.value, idx[-1].value
    f = (lambda v: math.log(v)) if log else (lambda v: v)
    flo, fhi = f(lo * 0.95), f(hi * 1.05)
    sx = lambda t: left + (t.value - t0) / (t1 - t0) * pw  # noqa: E731
    sy = lambda v: top + ph - (f(v) - flo) / (fhi - flo) * ph  # noqa: E731
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg" '
             f'font-family="system-ui, -apple-system, Segoe UI, sans-serif" font-size="12">',
             f'<text x="{left}" y="18" fill="{INK}" font-size="14" font-weight="600">{esc(title)}</text>']
    ticks = [v for v in (0.5, 0.75, 1, 1.5, 2, 3, 4, 5, 6, 8, 10) if lo * 0.95 <= v <= hi * 1.05]
    for v in ticks:
        parts.append(f'<line x1="{left}" x2="{left + pw}" y1="{sy(v):.1f}" y2="{sy(v):.1f}" stroke="{GRID}"/>')
        parts.append(f'<text x="{left - 8}" y="{sy(v) + 4:.1f}" text-anchor="end" fill="{INK2}">{v:g}</text>')
    years = sorted({t.year for t in idx})
    step = max(1, len(years) // 6)
    for y in years[::step]:
        t = pd.Timestamp(f"{y}-01-01")
        if start <= t <= idx[-1]:
            parts.append(f'<text x="{sx(t):.1f}" y="{top + ph + 18}" text-anchor="middle" fill="{INK2}">{y}</text>')
    ends = []
    for name, v in data.items():
        pts = " ".join(f"{sx(t):.1f},{sy(x):.1f}" for t, x in v.items())
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{colors[name]}" stroke-width="2" stroke-linejoin="round">'
                     f'<title>{esc(name)}: {v.iloc[-1]:.2f}</title></polyline>')
        ends.append([sy(v.iloc[-1]), name, v.iloc[-1]])
    ends.sort()
    for i in range(1, len(ends)):
        if ends[i][0] - ends[i - 1][0] < 14:
            ends[i][0] = ends[i - 1][0] + 14
    for y, name, last in ends:
        parts.append(f'<text x="{left + pw + 6}" y="{y + 4:.1f}" fill="{INK}">{esc(name)} {last:.2f}</text>')
    parts.append("</svg>")
    return "".join(parts)


def bar_chart(values: dict[str, float], title: str, reference: float | None = None, ref_label: str = "",
              width: int = 640, height: int = 300) -> str:
    """Bars for annualized returns, one per value quintile."""
    items = [(k, v) for k, v in values.items() if v is not None and np.isfinite(v)]
    if not items:
        return ""
    vals = [v for _, v in items] + ([reference] if reference is not None and np.isfinite(reference) else [])
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    lo, hi = lo - 0.01 if lo < 0 else 0.0, hi * 1.18 + 0.005
    left, right, top, bottom = 52, 16, 36, 40
    pw, ph = width - left - right, height - top - bottom
    sy = lambda v: top + ph - (v - lo) / (hi - lo) * ph  # noqa: E731
    bw = pw / len(items)
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg" '
             f'font-family="system-ui, -apple-system, Segoe UI, sans-serif" font-size="12">',
             f'<text x="{left}" y="18" fill="{INK}" font-size="14" font-weight="600">{esc(title)}</text>']
    for t in _ticks(lo, hi, 5):
        parts.append(f'<line x1="{left}" x2="{left + pw}" y1="{sy(t):.1f}" y2="{sy(t):.1f}" stroke="{GRID}"/>')
        parts.append(f'<text x="{left - 8}" y="{sy(t) + 4:.1f}" text-anchor="end" fill="{INK2}">{t * 100:.0f}%</text>')
    for i, (k, v) in enumerate(items):
        x = left + i * bw + bw * 0.2
        y0, y1 = sy(max(v, 0)), sy(min(v, 0))
        parts.append(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{bw * 0.6:.1f}" height="{max(y1 - y0, 1):.1f}" rx="2" fill="{BLUE}">'
                     f'<title>{esc(k)}: {v * 100:.1f}% a year</title></rect>')
        inside = (y1 - y0) > 28
        ty = y0 + 18 if inside else y0 - 6
        parts.append(f'<text x="{x + bw * 0.3:.1f}" y="{ty:.1f}" text-anchor="middle" fill="{"#ffffff" if inside else INK}" '
                     f'font-weight="600">{v * 100:.1f}%</text>')
        parts.append(f'<text x="{x + bw * 0.3:.1f}" y="{top + ph + 18}" text-anchor="middle" fill="{INK2}">{esc(k)}</text>')
    parts.append(f'<line x1="{left}" x2="{left + pw}" y1="{sy(0):.1f}" y2="{sy(0):.1f}" stroke="{AXIS}"/>')
    if reference is not None and np.isfinite(reference):
        parts.append(f'<line x1="{left}" x2="{left + pw}" y1="{sy(reference):.1f}" y2="{sy(reference):.1f}" stroke="{ORANGE}" stroke-width="2" stroke-dasharray="6 4"/>')
        parts.append(f'<text x="{left + pw}" y="{sy(reference) - 6:.1f}" text-anchor="end" fill="{INK}">{esc(ref_label)} {reference * 100:.1f}%</text>')
    parts.append("</svg>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

def from_yahoo(screen: pd.DataFrame) -> pd.Series:
    """The companies scored on Yahoo Finance's accounts."""
    return (screen["source"] == "Yahoo") & (screen["excluded"] == "")


def coverage_table(screen: pd.DataFrame) -> pd.DataFrame:
    """Per index: companies, how many were scored and how many of those on
    Yahoo's accounts, the share of index weight scored, the picks, and each
    reason for leaving a company out (count and share of index weight)."""
    reasons = sorted(r for r in screen["excluded"].unique() if r)
    cols = {}
    for fund in funds_of(screen):
        sel = screen[screen[f"in_{fund.lower()}"]]
        w = sel[f"weight_{fund.lower()}"]
        total = w.sum()
        col = {"Companies": f"{len(sel):,}",
               "Scored": f"{int((sel['excluded'] == '').sum()):,}",
               "Share of index weight scored": pct(float(w[sel["excluded"] == ""].sum() / total)) if total else "n/a",
               "Picks": f"{int(sel['pick'].sum())}"}
        groups = {"Scored on Yahoo Finance's accounts": sel[from_yahoo(sel)]} if from_yahoo(screen).any() else {}
        groups.update({"Left out: " + reason: sel[sel["excluded"] == reason] for reason in reasons})
        for label, g in groups.items():
            col[label] = f"{len(g)} ({g[f'weight_{fund.lower()}'].sum() / total * 100:.1f}%)" if len(g) else ""
        cols[INDEX_NAME[fund]] = col
    out = pd.DataFrame(cols)
    out.index.name = ""
    return out.reset_index()


def _number(v) -> float | None:
    """A float for JSON, None when missing."""
    v = float(v)
    return v if np.isfinite(v) else None


def coverage_numbers(screen: pd.DataFrame) -> dict:
    """Per index: companies, scored, how many of those on Yahoo's accounts,
    the share of index weight scored and the picks (the numbers behind
    coverage_table, for summary.json)."""
    out = {}
    for fund in funds_of(screen):
        sel = screen[screen[f"in_{fund.lower()}"]]
        w = sel[f"weight_{fund.lower()}"]
        scored = sel["excluded"] == ""
        out[INDEX_NAME[fund]] = {"companies": int(len(sel)), "scored": int(scored.sum()), "from_yahoo": int(from_yahoo(sel).sum()),
                                 "weight_scored": _number(w[scored].sum() / w.sum()) if w.sum() else None,
                                 "picks": int(sel["pick"].sum())}
    return out


def region_numbers(screen: pd.DataFrame, region: str, largest: int = 3) -> dict:
    """How a region's companies fall through the three checks, the growth the
    picks' prices imply, and the picks with the most room between the growth
    delivered and the growth priced in."""
    sel = screen[(screen["region"] == region) & (screen["excluded"] == "")]
    cheap = sel[sel["value_score"] >= 0.8]
    sound = cheap[cheap["quality_pass"]]
    picks = sound[sound["pick"]]
    growth = picks[~picks["financial"] & np.isfinite(picks["implied_growth"]) & np.isfinite(picks["revenue_cagr"])]
    top = growth.sort_values("growth_gap", ascending=False).head(largest)
    return {
        "scored": int(len(sel)), "cheap": int(len(cheap)), "sound": int(len(sound)), "picks": int(len(picks)),
        "growth_failed": int((sound["valuation_check"] == "fail").sum()),
        "growth_unchecked": int((sound["valuation_check"] == "n/a").sum()),
        "growth_checked": int(len(growth)),
        "median_implied_growth": _number(growth["implied_growth"].median()) if len(growth) else None,
        "median_revenue_cagr": _number(growth["revenue_cagr"].median()) if len(growth) else None,
        "largest_gaps": [{"name": shown_name(r), "ticker": r.tickers, "implied_growth": _number(r.implied_growth),
                          "revenue_cagr": _number(r.revenue_cagr)} for r in top.itertuples(index=False)],
    }


YAHOO_NOTE = ("<p>* Accounts from Yahoo Finance. This company's own filings can't be read by a program, are out of date "
              "or don't show all of its debt.</p>")


def marked_name(r) -> str:
    """The name for a table, with an asterisk for a company read from Yahoo."""
    return esc(shown_name(r)) + ("*" if r.source == "Yahoo" else "")


def picks_html(sel: pd.DataFrame) -> str:
    if sel.empty:
        return "<p>No company passes all three checks today.</p>"
    head = ("<tr><th>Ticker</th><th>Company</th><th>Sector</th><th>Country</th><th>Market cap</th><th>Value score</th>"
            "<th>E/P</th><th>EBIT/EV</th><th>B/P</th><th>FCF yield</th><th>Piotroski</th><th>Beneish M</th>"
            "<th>Growth implied</th><th>Growth delivered</th></tr>")
    body = []
    for r in sel.sort_values("value_score", ascending=False).itertuples(index=False):
        if r.financial:
            implied, delivered = f"ROE {pct(r.implied_roe)}", f"ROE {pct(r.roe)}"
        else:
            implied, delivered = pct(r.implied_growth), pct(r.revenue_cagr)
        body.append(
            f"<tr><td>{esc(r.tickers)}</td><td>{marked_name(r)}</td><td>{esc(r.sector)}</td><td>{esc(r.country)}</td>"
            f"<td class=n>{money(r.market_cap_usd)}</td><td class=n>{num(r.value_score)}</td>"
            f"<td class=n>{pct(r.earnings_yield)}</td><td class=n>{pct(r.ebit_yield)}</td><td class=n>{pct(r.book_yield, 0)}</td>"
            f"<td class=n>{pct(r.fcf_yield)}</td><td class=n>{int(r.f_score)} of {int(r.f_signals)}</td>"
            f"<td class=n>{num(r.m_score)}</td><td class=n>{implied}</td><td class=n>{delivered}</td></tr>")
    return f"<table>{head}{''.join(body)}</table>" + (YAHOO_NOTE if from_yahoo(sel).any() else "")


def unchecked_html(sel: pd.DataFrame) -> str:
    head = "<tr><th>Ticker</th><th>Company</th><th>Sector</th><th>Country</th><th>Value score</th><th>Why the growth check can't run</th></tr>"
    body = [f"<tr><td>{esc(r.tickers)}</td><td>{marked_name(r)}</td><td>{esc(r.sector)}</td><td>{esc(r.country)}</td>"
            f"<td class=n>{num(r.value_score)}</td><td>{esc(r.valuation_note)}</td></tr>"
            for r in sel.sort_values("value_score", ascending=False).itertuples(index=False)]
    return f"<table>{head}{''.join(body)}</table>" + (YAHOO_NOTE if from_yahoo(sel).any() else "")


def frame_html(frame: pd.DataFrame, formats: dict | None = None) -> str:
    formats = formats or {}
    head = "".join(f"<th>{esc(c)}</th>" for c in frame.columns)
    rows = []
    for _, r in frame.iterrows():
        cells = []
        for c in frame.columns:
            v = r[c]
            text = formats[c](v) if c in formats else ("" if isinstance(v, float) and not np.isfinite(v) else v)
            cls = " class=n" if isinstance(v, (int, float, np.integer, np.floating)) else ""
            cells.append(f"<td{cls}>{esc(text)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><tr>{head}</tr>{''.join(rows)}</table>"


CSS = """
:root{--ink:#191919;--ink2:#666666;--grid:#e7e7e7;--bg:#ffffff;--plane:#f9f9f9}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--plane);margin:0}
main{max-width:1080px;margin:0 auto;padding:32px 24px;background:var(--bg)}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 8px}p,li{line-height:1.5;max-width:780px}
.sub{color:var(--ink2);margin:0 0 20px}
table{border-collapse:collapse;font-size:13px;margin:8px 0 16px;width:100%}
th,td{border-bottom:1px solid var(--grid);padding:5px 8px;text-align:left;vertical-align:top}
th{color:var(--ink2);font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}
figure{margin:16px 0}svg{max-width:100%;height:auto;background:var(--bg)}
footer{color:var(--ink2);margin-top:40px;font-size:13px}
"""


def layout_of(screen: pd.DataFrame) -> dict:
    """The wording and the regions of the universe a screen is of."""
    return SMALL_CAPS if funds_of(screen) is SMALL_FUNDS else LARGE


def small_cap_notes(trusts: int | None) -> str:
    """Where the FTSE SmallCap's members come from, and why the small caps
    have no test of past picks."""
    count = f"{trusts} " if trusts else "its "
    return (
        "<p>No fund follows the FTSE SmallCap on its own. Its companies here are the stocks in State Street's FTSE All-Share fund "
        f"that are not in iShares' FTSE 100 and FTSE 250 funds, without {count}investment trusts, which trade on their net asset "
        "value. State Street holds a sample of the index, so some of the smallest companies are missing.</p>"
        "<p>There is no test of past picks for small caps. Small companies are often bought or delisted, and free price data "
        "drops them, so a test would miss many of the stocks the screen would have held.</p>")


def build(screen: pd.DataFrame, freshness: dict, backtest: dict | None, out: pathlib.Path, notes: dict | None = None) -> dict:
    """Write report.html, the CSV files and summary.json into `out`; return the summary."""
    out.mkdir(parents=True, exist_ok=True)
    funds, layout, notes = funds_of(screen), layout_of(screen), notes or {}
    as_of = pd.Timestamp(screen["as_of"].iloc[0])
    cov = coverage_table(screen)
    screen.to_csv(out / "screen.csv", index=False)
    picks = screen[screen["pick"]]
    picks.to_csv(out / "picks.csv", index=False)
    cov.to_csv(out / "coverage.csv", index=False)

    scored, others = int((screen["excluded"] == "").sum()), int(from_yahoo(screen).sum())
    yahoo = f" For {others} European companies the accounts come from Yahoo Finance, because their own filings can't be used." if others else ""
    sections = []
    sections.append(
        f"<p>Every weekday this screen reads {layout['reads']}, the companies' own filed "
        f"accounts and the day's prices. It ranks each stock's value yields against its sector, removes stocks whose "
        f"earnings look weak or doubtful, and checks what growth the price implies. Of {len(screen):,} companies, "
        f"{scored:,} could be scored and {len(picks)} pass every check.{yahoo}</p>")
    if layout is SMALL_CAPS:
        sections.append(small_cap_notes(notes.get("investment_trusts")))
    for fund in funds:
        sel = picks[picks[f"in_{fund.lower()}"]]
        sections.append(f"<h2>{INDEX_NAME[fund]}: {len(sel)} picks</h2>" + picks_html(sel))
    unchecked = screen[(screen["excluded"] == "") & (screen["value_score"] >= 0.8) & screen["quality_pass"]
                       & (screen["valuation_check"] == "n/a")]
    if len(unchecked):
        sections.append(
            f"<h2>Cheap and sound, growth not checked: {len(unchecked)}</h2>"
            "<p>These pass the value and quality checks, but the growth check could not be run, so they are not picks.</p>"
            + unchecked_html(unchecked))
    for region, label in layout["regions"]:
        cand = screen[(screen["region"] == region) & (screen["value_score"] >= 0.8) & screen["quality_pass"] & ~screen["financial"]]
        svg = growth_chart(cand, f"Cheap, sound {label} stocks: growth the price asks for", **layout["axis"])
        if svg:
            sections.append(f"<figure>{svg}</figure>")
    sections.append("<h2>Coverage</h2><p>Left out counts give the share of each index's weight in brackets.</p>" + frame_html(cov))
    if backtest:
        sections.append(backtest_html(backtest))
    fresh = [(layout["holdings"], freshness.get("holdings")), ("SEC filings, latest", freshness.get("sec")),
             ("ESEF reports, latest", freshness.get("esef")),
             *([("Yahoo Finance accounts, last read", freshness["yahoo_accounts"])] if others and "yahoo_accounts" in freshness else []),
             ("Yahoo monthly returns, to", freshness.get("prices")), ("Exchange rates", freshness.get("fx")),
             ("Damodaran implied ERP, month of", freshness.get("erp")), ("Damodaran country risk update", freshness.get("country_risk"))]
    for ccy, d in (freshness.get("yields") or {}).items():
        fresh.append((f"10-year yield, {ccy}", d))
    rows = "".join(f"<tr><td>{esc(a)}</td><td>{esc(day(b)) if b else 'n/a'}</td></tr>" for a, b in fresh)
    sections.append(f"<h2>How current each source is</h2><table><tr><th>Source</th><th>Date</th></tr>{rows}</table>")
    page = (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Value screener, {day(as_of)}</title><style>{CSS}</style></head><body><main>"
            f"<h1>{esc(layout['title'])}</h1>"
            f"<p class=sub>Prices of {day(as_of)}. Sanjay Nair, CFA</p>{''.join(sections)}"
            f"<footer>Sanjay Nair, CFA · <a href='https://sswnair.github.io'>sswnair.github.io</a></footer></main></body></html>")
    (out / "report.html").write_text(page, encoding="utf-8")
    summary = {
        "as_of": as_of.strftime("%Y-%m-%d"),
        "companies": int(len(screen)),
        "scored": scored,
        "from_yahoo": others,
        "picks": {INDEX_NAME[f]: picks.loc[picks[f"in_{f.lower()}"], "tickers"].tolist() for f in funds},
        "coverage": coverage_numbers(screen),
        "regions": {region: region_numbers(screen, region) for region, _ in layout["regions"]},
        "freshness": freshness,
        **notes,
    }
    if backtest:
        summary["backtest"] = {k: v for k, v in backtest.get("headline", {}).items()}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


PORTFOLIO_NAMES = {
    "picks": "Picks",
    "value": "Value score 0.8 or more, no quality or growth check",
    "scored": "Every scored company",
    "Q1": "Q1, dearest fifth by value score",
    "Q2": "Q2", "Q3": "Q3", "Q4": "Q4",
    "Q5": "Q5, cheapest fifth",
    "index": "Index fund",
}
SUMMARY_NAMES = {"portfolio": "Portfolio", "months": "Months", "annual_return": "Return a year",
                 "volatility": "Volatility", "active_return": "Against the index, a year",
                 "tracking_error": "Tracking error", "information_ratio": "Information ratio",
                 "t_stat": "t-stat", "hit_rate": "Months ahead", "max_drawdown": "Largest fall",
                 "growth_of_1": "Growth of 1"}


def summary_table(summ: pd.DataFrame) -> pd.DataFrame:
    t = summ.reset_index()
    t["portfolio"] = t["portfolio"].map(lambda p: PORTFOLIO_NAMES.get(p, p))
    return t.rename(columns=SUMMARY_NAMES)


def backtest_figures(port: pd.DataFrame, summ: pd.DataFrame) -> dict[str, str]:
    """The two charts of the test: growth of one dollar, and return by fifth."""
    growth = line_chart({"Picks": port["picks"], "Index fund": port["index"], "All scored": port["scored"]},
                        "Growth of 1 dollar, monthly rebalancing",
                        {"Picks": BLUE, "Index fund": ORANGE, "All scored": AQUA})
    q = {f"Q{i}": summ.loc[f"Q{i}", "annual_return"] for i in range(1, 6) if f"Q{i}" in summ.index}
    fifths = bar_chart(q, "Return a year by value score fifth (Q1 dearest, Q5 cheapest)",
                       reference=summ.loc["index", "annual_return"], ref_label="Index fund")
    return {"backtest": growth, "quintiles": fifths}


def backtest_html(bt: dict) -> str:
    parts = [f"<h2>The test of past picks: {esc(bt['label'])}</h2>"] + [f"<p>{esc(t)}</p>" for t in bt["text"]]
    if bt.get("chart"):
        parts.append(f"<figure>{bt['chart']}</figure>")
    if bt.get("quintiles"):
        parts.append(f"<figure>{bt['quintiles']}</figure>")
    if bt.get("table") is not None:
        fm = {SUMMARY_NAMES[c]: pct for c in ("annual_return", "volatility", "active_return", "tracking_error",
                                              "max_drawdown", "hit_rate")}
        fm.update({SUMMARY_NAMES["information_ratio"]: num, SUMMARY_NAMES["t_stat"]: num, SUMMARY_NAMES["growth_of_1"]: num})
        parts.append(frame_html(summary_table(bt["table"]), fm))
    return "".join(parts)
