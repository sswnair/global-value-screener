"""The screen: for every company in the three indexes on one date, its value
yields against its sector peers, its earnings quality, what growth its price
implies, and whether it makes the list of picks.

Steps
    1  companies   the funds' stock lines, one row per company (share classes
                   of one company are combined)
    2  accounts    the company's figures as known on the date (fundamentals.py)
    3  price       market cap = price x shares, converted from the fund's
                   currency (iShares' prices are in it) to the reporting
                   currency; checked against the company's index weight
    4  value       four yields, ranked within region and sector (valuation.py)
    5  quality     Piotroski, Beneish, accruals (quality.py)
    6  reverse DCF the growth the price implies, against the growth delivered
    7  picks       value score of at least 0.8, quality passed, and a price
                   that does not ask for more growth than the company has shown

A company is left out, with the reason recorded, when the screen can't value
it fairly: closed-end funds, companies with no filings in the sources used
(most German and Swiss companies; see the README), accounts too old, or a
market cap that does not fit the index weight (a sign of a share count the
filings report in a way this project can't read).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import quality, riskpremium, valuation
from .fundamentals import CompanyFacts, Snapshot, revenue_cagr
from .universe import ALL_FUNDS, FUND_NAME, SMALL_FUNDS, funds_of

# Whole words, because of BrightSpire Capital; and CVR Energy is a refiner.
RIGHTS = re.compile(r"\bRIGHTS\b|DERECHOS|SUBSCRIPTION|PAID SUBS|\bCVR\b(?! ENERGY)|WARRANT", re.I)

VALUE_CUTOFF = 0.8             # value score needed for a pick
TERMINAL_GROWTH_CAP = 0.03     # long-run growth: the risk-free rate, at most 3%
GROWTH_YEARS = 3               # delivered growth: revenue CAGR over three fiscal years (two when only two are on file)
GROWTH_AGE = 380               # days: it must run to the last fiscal year before the latest quarter
STALE_DAYS = {"TTM": 250, "FY": 550}   # oldest period end allowed: about 8 months (TTM) or 18 months (annual)
# A market cap from the filings, per point of index weight, against the fund's
# median: outside these bands the share count is likely misread.
MCAP_BAND = {"US": (0.5, 3.0), "Europe": (0.35, 8.0)}
MAIN_FUND = {"US": "CSPX", "Europe": "EXSA"}
# Small caps more often have a founder or a parent with most of the shares, and
# index weights count only the shares that trade, so their bands are wider.
SMALL_MCAP_BAND = {"US": (0.4, 6.0), "UK": (0.35, 8.0), "Europe": (0.35, 8.0)}
SMALL_MAIN_FUND = {info["region"]: name for name, info in SMALL_FUNDS.items()}
# When a company's interest says it has more debt than was read (debt_in_doubt).
# Interest of 0.5% of the market cap means debt of 5% to 10% of it, at rates of 5% to 10%.
MIN_INTEREST = 0.005
MAX_INTEREST_RATE = 0.25
MAX_INTEREST_RATE_PART = 0.09  # when the filings show no borrowings, or only short-term ones
DEBT_NOTE = "pays more interest than the debt in its accounts explains"
NOT_COMPANIES = ("closed-end fund (trades on its net asset value)", "subscription rights line")


def normalize_ticker(ticker) -> str:
    """A ticker without spaces, dots, slashes or dashes, upper case:
    "BRK B", "BRK.B" and "BRK-B" all become "BRKB"."""
    return re.sub(r"[\s./-]", "", str(ticker).upper())


# ---------------------------------------------------------------------------
# 1  Companies
# ---------------------------------------------------------------------------

@dataclass
class Links:
    """How a fund line finds its company's filings."""
    ticker_cik: dict[str, int] = field(default_factory=dict)   # US ticker -> SEC CIK
    foreign_cik: dict[str, int] = field(default_factory=dict)  # ISIN -> CIK, European SEC filers
    isin_lei: dict[str, str] = field(default_factory=dict)     # ISIN -> LEI (ESEF filers)
    isin_cik: dict[str, int] = field(default_factory=dict)     # ISIN -> CIK, checked matches for past members

    @classmethod
    def build(cls, sec_tickers: dict, foreign: pd.DataFrame, isin_lei: pd.DataFrame) -> "Links":
        """From the SEC's company_tickers_exchange.json, the table of European
        companies that file with the SEC, and the ISIN to LEI table. A ticker
        listed on NYSE, Nasdaq or Cboe wins over the same ticker over the counter."""
        rows = pd.DataFrame(sec_tickers["data"], columns=sec_tickers["fields"])
        rows["key"] = rows["ticker"].map(normalize_ticker)
        rows["order"] = rows["exchange"].map({"NYSE": 0, "Nasdaq": 0, "CBOE": 0}).fillna(1)
        rows = rows.sort_values(["order"], kind="stable").drop_duplicates("key")
        ticker_cik = dict(zip(rows["key"], rows["cik"].astype(int)))
        foreign_cik = dict(zip(foreign["isin"], foreign["cik"].astype(int)))
        lei = isin_lei.dropna(subset=["lei"])
        return cls(ticker_cik, foreign_cik, dict(zip(lei["isin"], lei["lei"])))

    def key(self, isin: str, ticker, fund: str) -> tuple[str, str]:
        """(company key, source): ("cik:320193", "SEC"), ("lei:...", "ESEF"),
        or ("isin:...", "") when no source covers the line."""
        if isin in self.isin_cik:
            return f"cik:{self.isin_cik[isin]}", "SEC"
        if ALL_FUNDS[fund]["region"] == "US":
            cik = self.ticker_cik.get(normalize_ticker(ticker)) if isinstance(ticker, str) else None
            return (f"cik:{cik}", "SEC") if cik else (f"isin:{isin}", "")
        if isin in self.foreign_cik:
            return f"cik:{self.foreign_cik[isin]}", "SEC"
        if isin in self.isin_lei:
            return f"lei:{self.isin_lei[isin]}", "ESEF"
        return f"isin:{isin}", ""


def company_table(lines: pd.DataFrame, links: Links) -> pd.DataFrame:
    """One row per company: the line with the largest weight gives the name,
    ticker, sector, country, trading currency and price; weights are summed
    over a company's share classes within each fund."""
    lines, funds = lines.copy(), funds_of(lines)
    lines["price_currency"] = lines["fund"].map(lambda f: funds[f]["currency"])
    keys = [links.key(i, t, f) for i, t, f in zip(lines["isin"], lines["ticker"], lines["fund"])]
    lines["key"] = [k for k, _ in keys]
    lines["source"] = [s for _, s in keys]
    lines["region"] = lines["fund"].map(lambda f: funds[f]["region"])
    # A European company that is also in the S&P 500 (none today) would be
    # two rows: one per region.
    lines["company"] = lines["region"] + "|" + lines["key"]
    top = lines.sort_values("weight", ascending=False).drop_duplicates("company").set_index("company")
    out = top[["key", "source", "region", "fund", "isin", "ticker", "name", "sector", "country", "exchange", "currency",
               "price", "price_currency"]].copy()
    tickers = lines.groupby("company")["ticker"].agg(lambda s: " / ".join(dict.fromkeys(str(x) for x in s)))
    out["tickers"] = tickers.reindex(out.index)
    out["lines"] = lines.groupby("company").size().reindex(out.index)
    for fund in funds:
        w = lines[lines["fund"] == fund].groupby("company")["weight"].sum()
        out[f"weight_{fund.lower()}"] = w.reindex(out.index)
        out[f"in_{fund.lower()}"] = out[f"weight_{fund.lower()}"].notna()
    names = out["name"].astype(str).str.upper()
    out["closed_end_fund"] = names.str.contains(FUND_NAME) & (out["region"] == "Europe")
    out["rights"] = names.str.contains(RIGHTS)
    return out.reset_index()


# ---------------------------------------------------------------------------
# 2  Accounts
# ---------------------------------------------------------------------------

def build_accounts(sec_facts: pd.DataFrame | None, esef_facts: pd.DataFrame | None,
                   keys: set[str] | None = None) -> dict[str, CompanyFacts]:
    """CompanyFacts for every company key ("cik:N" or "lei:X") in the panels.
    SEC filers with 10-Q reports are read quarterly (TTM); everyone else
    annually."""
    out = {}
    if sec_facts is not None and len(sec_facts):
        for cik, g in sec_facts.groupby("cik", sort=False):
            key = f"cik:{int(cik)}"
            if keys is not None and key not in keys:
                continue
            quarterly = bool(g["form"].astype(str).str.startswith("10-Q").any())
            out[key] = CompanyFacts(g.drop(columns=["cik"]).reset_index(drop=True), quarterly)
    if esef_facts is not None and len(esef_facts):
        for lei, g in esef_facts.groupby("lei", sort=False):
            key = f"lei:{lei}"
            if keys is not None and key not in keys:
                continue
            cols = [c for c in g.columns if c not in ("lei", "report")]
            out[key] = CompanyFacts(g[cols].reset_index(drop=True), quarterly=False)
    return out


# ---------------------------------------------------------------------------
# Market inputs
# ---------------------------------------------------------------------------

@dataclass
class Market:
    """Market data the screen needs besides prices.

    fx       units of each currency per euro, by date (column EUR = 1)
    yields   10-year government yields by currency (decimals), by date
    monthly  currencies whose yield series is monthly
    erp      Damodaran's implied ERP by month (riskpremium.parse_erp_by_month)
    crp      Damodaran's country table (riskpremium.parse_country_risk)
    betas    raw (unadjusted) beta by company key
    """
    fx: pd.DataFrame
    yields: dict
    monthly: set
    erp: pd.DataFrame
    crp: pd.DataFrame
    betas: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------

def _snapshot_row(snap: Snapshot | None) -> dict:
    if snap is None or snap.period_end is None:
        return {}
    cur, pri = snap.current, snap.prior
    row = {f"cur_{k}": v for k, v in cur.items()}
    row.update({f"pri_{k}": v for k, v in pri.items()})
    row.update(period_end=snap.period_end, available=snap.available, basis=snap.basis,
               reporting_currency=snap.currency)
    row["revenue_cagr"], row["growth_years"] = np.nan, np.nan
    for years in (GROWTH_YEARS, GROWTH_YEARS - 1):
        g = revenue_cagr(snap.revenue_history, snap.period_end, years, GROWTH_AGE)
        if np.isfinite(g):
            row["revenue_cagr"], row["growth_years"] = g, years
            break
    return row


def screen(table: pd.DataFrame, accounts: dict[str, CompanyFacts], market: Market, as_of) -> pd.DataFrame:
    """The full screen on `as_of` (see the module notes). `table` comes from
    company_table() with prices on that date."""
    as_of, small = pd.Timestamp(as_of), funds_of(table) is SMALL_FUNDS
    rows = []
    for r in table.itertuples(index=False):
        snap = accounts[r.key].snapshot(as_of) if r.key in accounts else None
        row = r._asdict()
        row.update(_snapshot_row(snap))
        rows.append(row)
    out = pd.DataFrame(rows)
    for col in ("period_end", "available", "basis", "reporting_currency", "cur_net_income", "cur_shares_outstanding",
                "cur_current_assets", "cur_equity", "cur_ebit", "cur_fcf", "cur_debt", "cur_cash", "cur_minority_interest"):
        if col not in out:
            out[col] = np.nan
    out["as_of"] = as_of
    # Banks and insurers present a balance sheet without current assets;
    # payment and data companies in GICS Financials present a classified one
    # and are valued like other companies. Real estate is always valued on
    # earnings and book.
    out["financial"] = (out["sector"] == "Real Estate") | ((out["sector"] == "Financials") & out["cur_current_assets"].isna())

    # -- exclusions that need no prices -------------------------------------
    reason = pd.Series("", index=out.index, dtype=object)

    def mark(mask, text):
        nonlocal reason
        reason = reason.where(~(mask & (reason == "")), text)

    age = (as_of - pd.to_datetime(out["period_end"])).dt.days
    limit = out["basis"].map(STALE_DAYS)
    have = out["key"].isin(list(accounts))
    mark(out["closed_end_fund"], NOT_COMPANIES[0])
    mark(out["rights"], NOT_COMPANIES[1])
    mark(out["source"] == "", "no LEI or SEC filer to find its accounts")
    mark((out["source"] == "ESEF") & ~have, "no annual report on filings.xbrl.org")
    mark((out["source"] == "SEC") & ~have, "no XBRL facts at the SEC")
    mark(out["period_end"].isna(), "no usable accounts in the filings")
    mark(age > limit, "latest accounts on file are too old")
    mark(~(out["cur_shares_outstanding"] > 0), "no share count in the filings")

    # -- 3  market cap ----------------------------------------------------------
    fx_rep, fx_eur, fx_usd = [], [], []
    for cur, rep in zip(out["price_currency"], out["reporting_currency"]):
        fx_rep.append(valuation.fx_rate(market.fx, as_of, cur, rep) if isinstance(rep, str) else np.nan)
        fx_eur.append(valuation.fx_rate(market.fx, as_of, cur, "EUR"))
        fx_usd.append(valuation.fx_rate(market.fx, as_of, cur, "USD"))
    out["fx_to_reporting"] = fx_rep
    out["market_cap"] = [valuation.market_cap(p, s, f) for p, s, f in
                         zip(out["price"], out["cur_shares_outstanding"], out["fx_to_reporting"])]
    out["market_cap_eur"] = out["price"] * out["cur_shares_outstanding"] * pd.Series(fx_eur, index=out.index)
    out["market_cap_usd"] = out["price"] * out["cur_shares_outstanding"] * pd.Series(fx_usd, index=out.index)
    mark(out["fx_to_reporting"].isna() & (reason == ""), "no exchange rate for the reporting currency")
    out["mcap_check"] = np.nan
    for region, fund in (SMALL_MAIN_FUND if small else MAIN_FUND).items():
        sel = (out["region"] == region) & (reason == "")
        weight = out[f"weight_{fund.lower()}"]
        if fund == "EXSA":              # a FTSE 100 company outside the STOXX 600
            weight = weight.fillna(out["weight_isf"])
        per_point = out.loc[sel, "market_cap_eur"] / weight[sel]
        out.loc[sel, "mcap_check"] = per_point / per_point.median()
        lo, hi = (SMALL_MCAP_BAND if small else MCAP_BAND)[region]
        bad = sel & ~out["mcap_check"].between(lo, hi)
        mark(bad, "market cap from the filings does not fit the index weight")

    doubt = debt_in_doubt(out) & ~out["financial"] & (reason == "")
    out["debt_note"] = np.where(doubt, DEBT_NOTE, "")

    # -- 4  value -----------------------------------------------------------------
    out["enterprise_value"] = [valuation.enterprise_value(m, d, c, mi) for m, d, c, mi in
                               zip(out["market_cap"], out["cur_debt"], out["cur_cash"], out["cur_minority_interest"])]
    out["enterprise_value"] = out["enterprise_value"].where(~doubt)
    ylds = [valuation.yields({"net_income": ni, "equity": eq, "ebit": eb, "fcf": fc}, m, ev, fin)
            for ni, eq, eb, fc, m, ev, fin in zip(out["cur_net_income"], out["cur_equity"], out["cur_ebit"],
                                                  out["cur_fcf"], out["market_cap"], out["enterprise_value"],
                                                  out["financial"])]
    for m in valuation.METRICS:
        out[m] = [y[m] for y in ylds]
    # A value score needs two yields. A company with fewer (often a new
    # registrant, such as a spin-off, whose filings don't yet give a year of
    # figures) is left out rather than counted as scored.
    applicable = [valuation.FINANCIAL_METRICS if fin else valuation.METRICS for fin in out["financial"]]
    n_yields = pd.Series([sum(np.isfinite(y[m]) for m in ms) for y, ms in zip(ylds, applicable)], index=out.index)
    mark(n_yields < 2, "too few figures in the filings for a value score")
    out["excluded"] = reason
    ok = reason == ""
    pcts = valuation.peer_percentiles(out[ok], ["region", "sector"])
    for m in valuation.METRICS:
        out[f"pct_{m}"] = pcts[m].reindex(out.index)
    out["value_score"] = valuation.value_score(out[[f"pct_{m}" for m in valuation.METRICS]]
                                               .rename(columns=lambda c: c[4:]), out["financial"])
    out.loc[~ok, "value_score"] = np.nan

    # -- 5  quality -----------------------------------------------------------------
    qrows = []
    for r in out.itertuples(index=False):
        cur = {k[4:]: getattr(r, k) for k in out.columns if k.startswith("cur_")}
        pri = {k[4:]: getattr(r, k) for k in out.columns if k.startswith("pri_")}
        q = quality.piotroski(cur, pri, bool(r.financial))
        if not r.financial:
            q.update(quality.beneish(cur, pri))
            q["accruals"] = quality.accruals(cur)
        q["cash_conversion"] = quality.cash_conversion(cur)
        qrows.append(q)
    qf = pd.DataFrame(qrows, index=out.index)
    for col in qf.columns:
        out[col] = qf[col]
    for col in ("m_score", "m_filled", "m_flag", "accruals"):
        if col not in out:
            out[col] = np.nan
    out["accrual_flag"] = False
    for region in out["region"].unique():
        sel = ok & (out["region"] == region) & ~out["financial"] & out["accruals"].notna()
        if sel.sum() >= 10:
            cut = out.loc[sel, "accruals"].quantile(0.9)
            out.loc[sel, "accrual_flag"] = out.loc[sel, "accruals"] > cut
    passes = [quality.passes(f, n, m, a, fin) for f, n, m, a, fin in
              zip(out["f_score"], out["f_signals"], out["m_flag"], out["accrual_flag"], out["financial"])]
    out["quality_pass"] = [p for p, _ in passes]
    out["quality_note"] = [n for _, n in passes]

    # -- 6  reverse DCF ---------------------------------------------------------------
    dcf = [reverse_dcf(r, market, as_of) for r in out.itertuples(index=False)]
    dcf = pd.DataFrame(dcf, index=out.index)
    for col in dcf.columns:
        out[col] = dcf[col]

    # -- 7  picks ---------------------------------------------------------------------
    # A pick passes all three checks. Cheap, sound companies whose growth
    # check can't be run (valuation_note says why) are not picks; the report
    # lists them separately.
    out["pick"] = (ok & (out["value_score"] >= VALUE_CUTOFF) & out["quality_pass"]
                   & (out["valuation_check"] == "pass"))
    return out


def debt_in_doubt(rows: pd.DataFrame) -> pd.Series:
    """Whether a company pays too much interest for the debt its filings
    show. Some of it is then tagged in a way this project can't read, so the
    enterprise value is not known: no EBIT yield and no implied growth.

        interest > 0.5% of the market cap, and
        interest > 25% of the year's average borrowings (this balance sheet
                   and the one a year before) + lease liabilities

    The limit is 9% when the filings show no borrowings at all or only
    short-term ones, because the long-term ones are then probably missing.
    The average keeps a company that has just paid off its debt. Interest is
    the expense, else the interest paid, else the net interest cost."""
    def col(name):
        return rows[name] if name in rows else pd.Series(np.nan, index=rows.index)
    debt = col("cur_debt")
    interest = col("cur_interest_expense").fillna(col("cur_interest_paid")).fillna(-col("cur_interest_net"))
    average = ((debt + col("pri_debt")) / 2).fillna(debt).fillna(0.0)
    leases = col("cur_lease_liabilities").fillna(col("cur_lease_noncurrent").fillna(0.0) + col("cur_lease_current").fillna(0.0))
    part = (debt != 0) & ~(col("cur_debt_noncurrent") > 0) & ~(col("cur_debt_total") > 0)
    limit = part.map({True: MAX_INTEREST_RATE_PART, False: MAX_INTEREST_RATE})
    return (interest > MIN_INTEREST * rows["market_cap"]) & (interest > limit * (average + leases))


def reverse_dcf(r, market: Market, as_of) -> dict:
    """The discount rate, the growth the price implies and the check against
    delivered growth, for one screen row (see docs/formulas.md).

    Non-financials: implied growth g solves
        EV = sum_{t=1..10} FCFF (1+g)^t / (1+WACC)^t + terminal value
    and passes when g is below the three-year revenue CAGR.
    Financials: the ROE the price-to-book implies, P/B x (ke - g_T) + g_T,
    passes when below the company's latest ROE.
    """
    out = {"beta_raw": np.nan, "beta": np.nan, "beta_note": "", "rf": np.nan, "erp": np.nan, "crp": np.nan,
           "ke": np.nan, "kd": np.nan, "tax_rate": np.nan, "wacc": np.nan, "g_terminal": np.nan,
           "fcff": np.nan, "implied_growth": np.nan, "growth_gap": np.nan, "roe": np.nan,
           "implied_roe": np.nan, "valuation_check": "n/a", "valuation_note": ""}
    rep = getattr(r, "reporting_currency", None)
    if getattr(r, "excluded", "") or not isinstance(rep, str) or not np.isfinite(getattr(r, "market_cap", np.nan)):
        return out
    series = market.yields.get(rep)
    rf = riskpremium.yield_on(series, as_of, rep in market.monthly) if series is not None else np.nan
    crp = riskpremium.country_premium(market.crp, r.country)
    erp = riskpremium.mature_erp(market.erp, as_of)
    raw = market.betas.get(r.key, np.nan) if len(market.betas) else np.nan
    out.update(beta_raw=raw, rf=rf, erp=erp, crp=crp)
    if not np.isfinite(raw):
        out["valuation_note"] = "no five-year beta"
        return out
    beta = valuation.blume(raw)
    total_erp = erp + (crp if np.isfinite(crp) else 0.0)
    ke = valuation.capm(rf, beta, total_erp)
    g_t = min(rf, TERMINAL_GROWTH_CAP) if np.isfinite(rf) else np.nan
    out.update(beta=beta, ke=ke, g_terminal=g_t)
    if not (np.isfinite(ke) and np.isfinite(g_t)):
        out["valuation_note"] = "no 10-year yield in the reporting currency"
        return out
    if r.financial:
        equity, ni = getattr(r, "cur_equity", np.nan), getattr(r, "cur_net_income", np.nan)
        if not (np.isfinite(equity) and equity > 0):
            out["valuation_note"] = "no positive book equity"
            return out
        pb = r.market_cap / equity
        roe = ni / equity if np.isfinite(ni) else np.nan
        implied = valuation.implied_roe(pb, ke, g_t)
        out.update(roe=roe, implied_roe=implied)
        if np.isfinite(roe) and np.isfinite(implied):
            out["valuation_check"] = "pass" if roe > implied else "fail"
        else:
            out["valuation_note"] = "no return on equity"
        return out
    if getattr(r, "debt_note", ""):
        out["valuation_note"] = r.debt_note
        return out
    tax = valuation.tax_rate(getattr(r, "cur_income_tax", np.nan), getattr(r, "cur_pretax_income", np.nan))
    debt = getattr(r, "cur_debt", np.nan)
    kd = valuation.cost_of_debt(getattr(r, "cur_interest_expense", np.nan), debt, rf)
    w = valuation.wacc(ke, kd, tax, r.market_cap, debt)
    flow = valuation.fcff(getattr(r, "cur_fcf", np.nan), getattr(r, "cur_interest_expense", np.nan), tax)
    g = valuation.implied_growth(r.enterprise_value, flow, w, g_t)
    delivered = getattr(r, "revenue_cagr", np.nan)
    gap = delivered - g if np.isfinite(delivered) and np.isfinite(g) else np.nan
    out.update(kd=kd, tax_rate=tax, wacc=w, fcff=flow, implied_growth=g, growth_gap=gap)
    if np.isfinite(gap):
        out["valuation_check"] = "pass" if gap > 0 else "fail"
    elif not np.isfinite(getattr(r, "cur_fcf", np.nan)):
        out["valuation_note"] = ("no operating cash flow in the accounts" if not np.isfinite(getattr(r, "cur_cfo", np.nan))
                                 else "no capital spending line for free cash flow")
    elif not (np.isfinite(flow) and flow > 0):
        out["valuation_note"] = "free cash flow not positive"
    elif not np.isfinite(g):
        out["valuation_note"] = "no growth rate fits the price"
    else:
        out["valuation_note"] = "no revenue growth history"
    return out
