"""Getting the data together and running the screen.

Two ways in, one shape out (Inputs):

    live    download() fills a cache folder with today's data, then
            load_cache() reads it. Each source is checked as it arrives.
    sample  load_sample() reads data/sample and data/panel: the December 18,
            2026 run the README describes, so the project runs offline.

The cache (data/cache by default)
    holdings/FUND_YYYYMMDD.json   today's iShares holdings feeds
    history.tsv.gz                month-end holdings since 2014 (for the test)
    sec_tickers.json              SEC ticker to CIK file
    sec_facts.tsv.gz              company facts of every company needed
    esef/*.tsv                    ESEF reports newer than data/panel's
    yahoo_close.csv.gz            monthly closes (split-adjusted)
    yahoo_adjclose.csv.gz         monthly closes (split- and dividend-adjusted)
    fx_daily.csv                  daily EURxxx=X closes
    accounts/SYMBOL.tsv           yearly accounts from Yahoo Finance, for European
                                  companies whose filings can't be used (yahoo.py)
    fred/SERIES.csv               10-year yields
    damodaran/                    ERPbymonth.xlsx and the country risk workbook
    lines.txt                     a code for the lines the stored accounts have
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import pathlib
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import panel, returns as rt, riskpremium, sources, universe, xbrl, yahoo
from .screen import Links, Market, build_accounts, company_table, normalize_ticker, screen

FRED = {
    "USD": ("DGS10", False),
    "EUR": ("IRLTLT01DEM156N", True),
    "GBP": ("IRLTLT01GBM156N", True),
    "CHF": ("IRLTLT01CHM156N", True),
    "SEK": ("IRLTLT01SEM156N", True),
    "DKK": ("IRLTLT01DKM156N", True),
    "NOK": ("IRLTLT01NOM156N", True),
    "PLN": ("IRLTLT01PLM156N", True),
}
HISTORY_START = {"CSPX": "2014-12", "ISF": "2020-12", "EXSA": "2020-12"}
PRICES_START = "2009-11-01"   # five years of returns before the first month end of the test, for betas
ESEF_NEW_PER_RUN = 20
ESEF_MINUTES = 10         # filings.xbrl.org can be slow; the rest follow the next day


@dataclass
class Inputs:
    """Everything one run of the screen reads."""
    as_of: pd.Timestamp
    lines: pd.DataFrame
    links: Links
    sec: pd.DataFrame | None
    esef: pd.DataFrame | None
    fx: pd.DataFrame
    yields: dict
    monthly: set
    erp: pd.DataFrame
    crp: pd.DataFrame
    returns: pd.DataFrame          # monthly total returns by Yahoo symbol, in the listing's currency
    freshness: dict = field(default_factory=dict)
    history: pd.DataFrame | None = None
    notes: dict = field(default_factory=dict)     # figures only the small cap report gives
    yahoo: pd.DataFrame | None = None             # Yahoo Finance's accounts (yahoo.py); the sample has none


# ---------------------------------------------------------------------------
# Reading the small tables
# ---------------------------------------------------------------------------

def read_reference(data: pathlib.Path, cache: pathlib.Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The European SEC filers and the ISIN to LEI table, with the LEIs that
    download() has looked up since for stocks new to the funds."""
    ref = data / "reference"
    isin_lei = pd.read_csv(ref / "isin_lei.csv", keep_default_na=False)
    extra = cache / "isin_lei_new.csv" if cache is not None else None
    if extra is not None and extra.exists():
        new = pd.read_csv(extra, keep_default_na=False)
        isin_lei = pd.concat([isin_lei, new[~new["isin"].isin(isin_lei["isin"])]], ignore_index=True)
    return pd.read_csv(ref / "sec_foreign_filers.csv"), isin_lei


def without_errors(esef: pd.DataFrame, data: pathlib.Path) -> pd.DataFrame:
    """The annual reports without the ones in data/reference/esef_errors.csv,
    whose figures are tagged on the wrong scale."""
    wrong = pd.read_csv(data / "reference" / "esef_errors.csv")
    reports = pd.MultiIndex.from_frame(esef[["lei", "report"]])
    return esef[~reports.isin(list(zip(wrong["lei"], wrong["report"])))].reset_index(drop=True)


def fred_frame(series: dict[str, pd.Series]) -> pd.DataFrame:
    rows = [pd.DataFrame({"currency": c, "date": s.index, "yield": s.values}) for c, s in series.items()]
    return pd.concat(rows, ignore_index=True)


def yields_from_frame(frame: pd.DataFrame) -> dict[str, pd.Series]:
    out = {}
    for c, g in frame.groupby("currency"):
        out[c] = pd.Series(g["yield"].values, index=pd.to_datetime(g["date"])).sort_index()
    return out


def lines_from_holdings(funds: dict) -> pd.DataFrame:
    frames = []
    for name, h in funds.items():
        f = h.frame
        keep = (f["asset_class"] == "Equity") & (f["weight"] > 0) & (f["price"] > 0) & f["isin"].notna()
        out = f.loc[keep, ["isin", "ticker", "name", "sector", "country", "exchange", "currency", "price", "weight"]].copy()
        out.insert(0, "fund", name)
        out.insert(1, "date", h.as_of.strftime("%Y%m%d"))
        frames.append(out)
    return pd.concat(frames, ignore_index=True)


def symbol_for(ticker, exchange, available) -> str | None:
    """The first Yahoo candidate for a listing that has prices."""
    for s in universe.yahoo_candidates(ticker, exchange):
        if s in available:
            return s
    return None


# ---------------------------------------------------------------------------
# Betas
# ---------------------------------------------------------------------------

def company_returns(table: pd.DataFrame, inputs: Inputs, fx_monthly: pd.DataFrame) -> pd.DataFrame:
    """Monthly total returns by company key, in the region's currency
    (dollars for the US, euros for Europe)."""
    cols = {}
    available = set(inputs.returns.columns)
    for r in table.itertuples(index=False):
        sym = symbol_for(r.ticker, r.exchange, available)
        if sym is None:
            continue
        target = rt.MARKET[r.region][1]
        # Yahoo quotes a listing in its trading currency (London in pence,
        # which leaves returns unchanged), so iShares' currency applies.
        cols[r.key] = rt.to_currency(inputs.returns[sym], r.currency, target, fx_monthly)
    return pd.DataFrame(cols)


def market_returns(inputs: Inputs) -> dict[str, pd.Series]:
    out = {}
    for region, (sym, _) in rt.MARKET.items():
        if sym in inputs.returns:
            out[region] = inputs.returns[sym]
    return out


def betas_for(table: pd.DataFrame, inputs: Inputs, as_of) -> pd.Series:
    fx_m = inputs.fx.copy()
    by_key = company_returns(table, inputs, fx_m)
    mkt = market_returns(inputs)
    out = {}
    for r in table.itertuples(index=False):
        if r.key in by_key and r.region in mkt:
            out[r.key] = rt.beta_on(by_key[r.key], mkt[r.region], as_of)
    return pd.Series(out, dtype=float)


def market_for(inputs: Inputs, betas: pd.Series) -> Market:
    return Market(fx=inputs.fx, yields=inputs.yields, monthly=inputs.monthly, erp=inputs.erp, crp=inputs.crp, betas=betas)


# ---------------------------------------------------------------------------
# Sample (offline)
# ---------------------------------------------------------------------------

def load_sample(data: pathlib.Path) -> Inputs:
    """The committed December 18, 2026 inputs (see data/README.md)."""
    s = data / "sample"
    meta = json.loads((s / "sources.json").read_text())
    lines = pd.read_csv(s / "holdings.csv", dtype={"date": str})
    foreign, isin_lei = read_reference(data)
    us = pd.read_csv(s / "us_ciks.csv")
    links = Links(ticker_cik=dict(zip(us["ticker"].map(normalize_ticker), us["cik"].astype(int))),
                  foreign_cik=dict(zip(foreign["isin"], foreign["cik"].astype(int))),
                  isin_lei={i: l for i, l in zip(isin_lei["isin"], isin_lei["lei"]) if l})
    fx = pd.read_csv(s / "fx.csv", index_col=0, parse_dates=True)
    ylds = yields_from_frame(pd.read_csv(s / "yields.csv"))
    erp = pd.read_csv(s / "erp_by_month.csv", parse_dates=["month"])
    crp = pd.read_csv(s / "country_risk.csv")
    rets = pd.read_csv(s / "returns.csv.gz", index_col=0, parse_dates=True)
    return Inputs(as_of=pd.Timestamp(meta["as_of"]), lines=lines, links=links,
                  sec=panel.read_sec(data / "panel" / "sec_facts.tsv.gz"),
                  esef=without_errors(panel.read_esef(data / "panel" / "esef_facts.tsv.gz"), data),
                  fx=fx, yields=ylds, monthly={c for c, (_, m) in FRED.items() if m}, erp=erp, crp=crp,
                  returns=rets, freshness=meta["freshness"])


def save_sample(inputs: Inputs, data: pathlib.Path, table: pd.DataFrame) -> None:
    """Write the inputs of a run as the offline sample (used to make data/sample)."""
    s = data / "sample"
    s.mkdir(parents=True, exist_ok=True)
    inputs.lines.to_csv(s / "holdings.csv", index=False)
    us = inputs.lines[inputs.lines["fund"] == "CSPX"][["isin", "ticker"]].copy()
    us["cik"] = us["ticker"].map(lambda t: inputs.links.ticker_cik.get(normalize_ticker(t)))
    us.dropna(subset=["cik"]).astype({"cik": int}).to_csv(s / "us_ciks.csv", index=False)
    start = inputs.as_of - pd.Timedelta(days=45)
    fx = inputs.fx
    month_ends = fx.index.isin(rt.month_end(fx.index)) | (fx.index >= start)
    fx[month_ends & (fx.index <= inputs.as_of)].to_csv(s / "fx.csv")
    fred_frame(inputs.yields).to_csv(s / "yields.csv", index=False)
    inputs.erp.to_csv(s / "erp_by_month.csv", index=False)
    inputs.crp.to_csv(s / "country_risk.csv", index=False)
    needed = set()
    available = set(inputs.returns.columns)
    for r in table.itertuples(index=False):
        sym = symbol_for(r.ticker, r.exchange, available)
        if sym:
            needed.add(sym)
    needed |= {sym for sym, _ in rt.MARKET.values()} & available
    fx_syms = [c for c in inputs.returns.columns if c.endswith("=X")]
    keep = sorted(needed) + fx_syms
    inputs.returns[keep].round(6).to_csv(s / "returns.csv.gz", compression="gzip")
    freshness = {k: v for k, v in inputs.freshness.items() if k != "yahoo_accounts"}     # the sample has filings only
    (s / "sources.json").write_text(json.dumps({"as_of": inputs.as_of.strftime("%Y-%m-%d"), "freshness": freshness}, indent=2))


# ---------------------------------------------------------------------------
# Live: download into the cache
# ---------------------------------------------------------------------------

def _write(path: pathlib.Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.write_bytes if isinstance(data, bytes) else path.write_text)(data)


def drop_old_accounts(cache: pathlib.Path) -> None:
    """Delete the accounts in the cache when the lines the screen reads have
    changed since they were stored, so that the reports are read again."""
    lines = hashlib.sha256(repr(xbrl.ITEMS).encode()).hexdigest()[:12]
    path = cache / "lines.txt"
    if not path.exists() or path.read_text() != lines:
        small = cache / "small"
        for old in [*(cache / "esef").glob("*.tsv"), *(small / "esef").glob("*.tsv"), small / "sec_facts.tsv.gz", small / "sec_state.json"]:
            old.unlink(missing_ok=True)
        _write(path, lines)


def download(cache: pathlib.Path, data: pathlib.Path, history: bool = True, log=print) -> None:
    """Fetch everything a live run needs into `cache` (see the module notes)."""
    cache.mkdir(parents=True, exist_ok=True)
    drop_old_accounts(cache)
    # iShares holdings today
    funds = {}
    for name, info in universe.FUNDS.items():
        text = sources.ishares_holdings(info["product_id"])
        h = universe.parse_feed(text, name)
        _write(cache / "holdings" / f"{name}_{h.as_of:%Y%m%d}.json", text)
        funds[name] = h
        log(f"iShares {name}: holdings of {h.as_of:%Y-%m-%d}")
    if history:
        update_history(cache, log)
    lines = lines_from_holdings(funds)
    update_isin_lei(cache, data, lines, log)
    # SEC
    tickers = sources.sec_tickers()
    _write(cache / "sec_tickers.json", json.dumps(tickers))
    foreign, _ = read_reference(data)
    links = Links.build(tickers, foreign, pd.DataFrame({"isin": [], "lei": []}))
    ciks = {int(k.split(":")[1]) for k in (links.key(i, t, f)[0] for i, t, f in
                                           zip(lines["isin"], lines["ticker"], lines["fund"])) if k.startswith("cik:")}
    past = data / "reference" / "past_members_cik.csv"
    if past.exists():
        ciks |= set(pd.read_csv(past)["cik"].astype(int))
    frames = []
    for i, cik in enumerate(sorted(ciks)):
        try:
            facts = xbrl.parse_companyfacts(sources.sec_companyfacts(cik))
        except Exception as exc:  # a company without XBRL facts is reported, not fatal
            log(f"SEC CIK {cik}: {exc}")
            continue
        facts.insert(0, "cik", cik)
        frames.append(first_filings(facts))
        if (i + 1) % 100 == 0:
            log(f"SEC company facts: {i + 1} of {len(ciks)}")
    panel.write_sec(pd.concat(frames, ignore_index=True), cache / "sec_facts.tsv.gz")
    log(f"SEC company facts: {len(frames)} companies")
    update_esef(cache, data, log)
    # Market data
    symbols = set()
    for f in ([lines] + ([read_history(cache)] if (cache / "history.tsv.gz").exists() else [])):
        for t, e in zip(f["ticker"], f["exchange"]):
            symbols.update(universe.yahoo_candidates(t, e))
    symbols |= {sym for sym, _ in rt.MARKET.values()} | set(rt.FX_SYMBOLS.values())
    prices = sources.yahoo_prices(sorted(symbols), PRICES_START)
    prices["close"].to_csv(cache / "yahoo_close.csv.gz", compression="gzip")
    prices["adjclose"].to_csv(cache / "yahoo_adjclose.csv.gz", compression="gzip")
    daily = sources.yahoo_prices(sorted(rt.FX_SYMBOLS.values()), (dt.date.today() - dt.timedelta(days=120)).isoformat(), "1d")
    daily["close"].to_csv(cache / "fx_daily.csv")
    log(f"Yahoo: monthly prices for {prices['adjclose'].notna().any().sum()} of {len(symbols)} symbols")
    for ccy, (series, _) in FRED.items():
        s = sources.fred_series(series)
        _write(cache / "fred" / f"{series}.csv", s.to_csv())
    log("FRED: 10-year yields")
    _write(cache / "damodaran" / "ERPbymonth.xlsx", sources.damodaran_erp_by_month())
    wb, url, updated = sources.damodaran_country_risk()
    _write(cache / "damodaran" / "country_risk.xlsx", wb)
    _write(cache / "damodaran" / "country_risk.json", json.dumps({"url": url, "updated": updated}))
    log(f"Damodaran: implied ERP by month and the country risk update of {updated}")
    update_accounts(cache, load_cache(cache, data), log)


def update_accounts(cache: pathlib.Path, inputs: Inputs, log=print) -> None:
    """Yahoo Finance's accounts for the European companies that the screen
    has to leave out when it only has their filings."""
    region = inputs.lines["fund"].map(lambda f: universe.ALL_FUNDS[f]["region"])
    table = company_table(inputs.lines[region != "US"], inputs.links)
    accounts = build_accounts(inputs.sec, inputs.esef, set(table["key"]))
    result = screen(table, accounts, market_for(inputs, pd.Series(dtype=float)), inputs.as_of)
    yahoo.update(cache / "accounts", yahoo.symbols(yahoo.left_out(result), inputs.returns.columns), dt.date.today(), log)


def fx_series(monthly: pd.Series, daily: pd.Series) -> pd.Series:
    """Month-end rates from monthly bars, with daily closes where there are
    any (a daily close wins on the same date)."""
    m = monthly.dropna()
    m.index = rt.month_end(m.index)
    m = m.groupby(level=0).last()
    d = daily.dropna()
    if len(d):
        m = m[m.index <= d.index.max()]   # the month under way is in the daily closes
    s = pd.concat([m, d])
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s[s > 0]


def first_filings(facts: pd.DataFrame) -> pd.DataFrame:
    """Keep each number once per period, with the date it was first filed:
    later filings repeat earlier numbers as comparatives."""
    facts = facts.sort_values("filed")
    return facts.drop_duplicates(["cik", "taxonomy", "concept", "unit", "start", "end", "value"]).reset_index(drop=True)


def read_history(cache: pathlib.Path) -> pd.DataFrame:
    return pd.read_csv(cache / "history.tsv.gz", sep="\t", dtype={"date": str, "ticker": str})


HISTORY_COLUMNS = ["fund", "date", "isin", "ticker", "name", "sector", "country", "exchange", "currency", "price", "weight"]


def update_history(cache: pathlib.Path, log=print, end: str | None = None) -> None:
    """Add any missing month ends to history.tsv.gz: the last business day of
    each month on which iShares has holdings."""
    path = cache / "history.tsv.gz"
    have = read_history(cache) if path.exists() else pd.DataFrame(columns=HISTORY_COLUMNS)
    done = {(f, d[:6]) for f, d in zip(have["fund"], have["date"])}
    last = pd.Timestamp(end) if end else pd.Timestamp.today().normalize().to_period("M").to_timestamp() - pd.Timedelta(days=1)
    new = []
    for fund, start in HISTORY_START.items():
        info = universe.FUNDS[fund]
        for month in pd.period_range(start, last.to_period("M"), freq="M"):
            if (fund, month.strftime("%Y%m")) in done:
                continue
            got = None
            for day in pd.bdate_range(month.start_time, month.end_time)[::-1][:5]:
                try:
                    h = universe.parse_feed(sources.ishares_holdings(info["product_id"], day.strftime("%Y%m%d")), fund)
                except Exception:
                    continue
                if h.as_of == day:
                    got = h
                    break
            if got is None:
                continue
            new.append(lines_from_holdings({fund: got})[HISTORY_COLUMNS])
    if new:
        out = pd.concat([have] + new, ignore_index=True).sort_values(["fund", "date"])
        out.to_csv(path, sep="\t", index=False, compression="gzip")
        log(f"iShares history: {len(new)} month ends added")


def update_isin_lei(cache: pathlib.Path, data: pathlib.Path, lines: pd.DataFrame, log=print) -> None:
    """Look up at GLEIF the LEI of each European stock that is new to the
    funds since data/reference/isin_lei.csv was made, and keep the answers in
    the cache (isin_lei_new.csv), so that index changes are followed. GLEIF's
    ISIN map has no Finnish stocks. One that moves up from the small cap
    funds has its LEI in small_caps.csv."""
    _, known = read_reference(data, cache)
    eu = lines[lines["fund"].isin(["ISF", "EXSA"]) & ~lines["isin"].isin(known["isin"])].drop_duplicates("isin")
    path = data / "reference" / "small_caps.csv"
    small = pd.read_csv(path, keep_default_na=False).set_index("isin") if path.exists() else pd.DataFrame()
    new = []
    for isin, name in zip(eu["isin"], eu["name"]):
        try:
            hits = sources.gleif_lei(isin)
        except Exception as exc:  # GLEIF down: try again tomorrow
            log(f"GLEIF {isin}: {exc}")
            continue
        lei, legal, country = hits[0] if hits else ("", "", "")
        if not lei and isin in small.index:
            lei, legal = small.loc[isin, ["lei", "legal_name"]]
        new.append({"isin": isin, "lei": lei, "legal_name": legal, "lei_country": country, "ishares_name": name})
    if not new:
        return
    path = cache / "isin_lei_new.csv"
    have = pd.read_csv(path, keep_default_na=False) if path.exists() else pd.DataFrame(columns=list(new[0]))
    pd.concat([have, pd.DataFrame(new)], ignore_index=True).to_csv(path, index=False)
    log(f"GLEIF: {len(new)} stocks new to the funds, {sum(1 for r in new if r['lei'])} with an LEI")


def update_esef(cache: pathlib.Path, data: pathlib.Path, log=print) -> None:
    """Fetch ESEF reports newer than the stored panel for the companies in
    the funds (at most ESEF_NEW_PER_RUN a run; the rest follow)."""
    _, isin_lei = read_reference(data, cache)
    leis = {l for l in isin_lei["lei"] if l}
    stored = panel.read_esef(data / "panel" / "esef_facts.tsv.gz")
    have = set(zip(stored["lei"], stored["report"]))
    folder = cache / "esef"
    folder.mkdir(parents=True, exist_ok=True)
    have |= {tuple(p.stem.split("_", 1)) for p in folder.glob("*.tsv")}
    year = dt.date.today().year
    rows = []
    for y in (year - 1, year):
        try:
            rows += [r for r in sources.filings_index(y) if r[0] in leis and r[5]]
        except Exception as exc:
            log(f"filings.xbrl.org index {y}: {exc}")
    best = {}
    for lei, pe, country, pub, added, url, err, fxo in rows:
        filed = (pub or added or "")[:10]
        key = (lei, pe)
        if key in have or not filed:
            continue
        score = (0 if pub else 1, err or 0)
        if key not in best or score < best[key][0]:
            best[key] = (score, url, filed)
    todo = sorted(best.items(), key=lambda kv: kv[0][1], reverse=True)[:ESEF_NEW_PER_RUN]
    stop, done = time.monotonic() + ESEF_MINUTES * 60, 0
    for (lei, pe), (_, url, filed) in todo:
        if time.monotonic() > stop:
            break
        try:
            facts = xbrl.parse_xbrl_json(sources.xbrl_json(url), filed, accn=pe)
        except Exception as exc:
            log(f"ESEF {lei} {pe}: {exc}")
            continue
        lines = esef_lines(facts, lei, pe, filed)
        (folder / f"{lei}_{pe}.tsv").write_text(lines)
        done += 1
    if todo:
        log(f"ESEF: {done} new reports")


def esef_lines(facts: pd.DataFrame, lei: str, report: str, filed: str) -> str:
    """Facts parsed from one report, in the stored panel's line format."""
    def period(s, e):
        end = (e + pd.Timedelta(days=1)).strftime("%Y-%m-%dT00:00:00")
        return end if pd.isna(s) else s.strftime("%Y-%m-%dT00:00:00") + "/" + end
    out = [
        "\t".join([lei, report, filed, t, c, u, period(s, e), repr(float(v))])
        for t, c, u, s, e, v in zip(facts["taxonomy"], facts["concept"], facts["unit"], facts["start"], facts["end"], facts["value"])
    ]
    return "\n".join(out) + ("\n" if out else "")


# ---------------------------------------------------------------------------
# Live: read the cache
# ---------------------------------------------------------------------------

def load_cache(cache: pathlib.Path, data: pathlib.Path) -> Inputs:
    files = sorted((cache / "holdings").glob("*.json"))
    funds = {}
    for name in universe.FUNDS:
        mine = [f for f in files if f.name.startswith(name + "_")]
        if not mine:
            raise FileNotFoundError(f"no {name} holdings in {cache / 'holdings'}: run the download first")
        funds[name] = universe.parse_feed(mine[-1].read_text(), name)
    as_of = max(h.as_of for h in funds.values())
    lines = lines_from_holdings(funds)
    foreign, isin_lei = read_reference(data, cache)
    tickers = json.loads((cache / "sec_tickers.json").read_text())
    links = Links.build(tickers, foreign, isin_lei.replace("", np.nan))
    past = data / "reference" / "past_members_cik.csv"
    if past.exists():
        p = pd.read_csv(past)
        links.isin_cik = dict(zip(p["isin"], p["cik"].astype(int)))
    sec = panel.read_sec(cache / "sec_facts.tsv.gz")
    esef = panel.read_esef(data / "panel" / "esef_facts.tsv.gz")
    extra = [p for p in (cache / "esef").glob("*.tsv")] if (cache / "esef").exists() else []
    if extra:
        buf = io.StringIO("".join(p.read_text() for p in extra))
        more = panel.read_esef_lines(buf)
        esef = pd.concat([esef, more], ignore_index=True).drop_duplicates(
            ["lei", "report", "taxonomy", "concept", "unit", "start", "end", "value"])
    esef = without_errors(esef, data)
    adj = pd.read_csv(cache / "yahoo_adjclose.csv.gz", index_col=0, parse_dates=True)
    rets = rt.monthly_returns(adj, as_of)
    fx_daily = pd.read_csv(cache / "fx_daily.csv", index_col=0, parse_dates=True)
    fx = rt.fx_table({c: fx_series(adj[c], fx_daily[c]) for c in rt.FX_SYMBOLS.values() if c in adj and c in fx_daily})
    ylds = {}
    for ccy, (series, _) in FRED.items():
        f = pd.read_csv(cache / "fred" / f"{series}.csv", index_col=0, parse_dates=True)
        ylds[ccy] = f.iloc[:, 0].dropna()
    erp = riskpremium.parse_erp_by_month((cache / "damodaran" / "ERPbymonth.xlsx").read_bytes())
    crp, meta = riskpremium.parse_country_risk((cache / "damodaran" / "country_risk.xlsx").read_bytes())
    wb = json.loads((cache / "damodaran" / "country_risk.json").read_text())
    freshness = {
        "holdings": as_of.strftime("%Y-%m-%d"),
        "sec": pd.to_datetime(sec["filed"]).max().strftime("%Y-%m-%d"),
        "esef": pd.to_datetime(esef["filed"]).max().strftime("%Y-%m-%d"),
        "prices": rets.index.max().strftime("%Y-%m-%d"),
        "fx": fx.index.max().strftime("%Y-%m-%d"),
        "yields": {c: s.index.max().strftime("%Y-%m-%d") for c, s in ylds.items()},
        "erp": erp["month"].max().strftime("%Y-%m-%d"),
        "country_risk": wb["updated"],
        **yahoo.freshness(cache / "accounts"),
    }
    hist = read_history(cache) if (cache / "history.tsv.gz").exists() else None
    return Inputs(as_of=as_of, lines=lines, links=links, sec=sec, esef=esef, fx=fx, yields=ylds,
                  monthly={c for c, (_, m) in FRED.items() if m}, erp=erp, crp=crp, returns=rets,
                  freshness=freshness, history=hist, yahoo=yahoo.read(cache / "accounts"))
