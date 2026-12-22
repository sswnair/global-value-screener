"""Valuation: what the market pays for each company, against its peers and
against the growth its price implies. Pure functions.

Conventions
    Amounts are in the company's reporting currency. The share price is
    converted from its trading currency at the ECB reference rates.
    Multiples are written as yields (earnings / price rather than price /
    earnings), so that higher is cheaper and a loss gives a low value rather
    than a meaningless one.

    market cap  = price x shares outstanding x FX(trading -> reporting)
    EV          = market cap + debt + minority interest - cash

    earnings yield  = net income / market cap               (E/P)
    EBIT yield      = EBIT / EV
    book yield      = equity / market cap                   (B/P)
    FCF yield       = (operating cash flow - capex) / market cap

Banks and insurers (GICS Financials that present a balance sheet without
current assets) and real estate companies are compared on E/P and B/P only:
their debt is their raw material, so EV and free cash flow do not mean the
same thing. Payment and exchange companies in GICS Financials present a
classified balance sheet and are valued like other companies.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import brentq

METRICS = ("earnings_yield", "ebit_yield", "book_yield", "fcf_yield")
FINANCIAL_METRICS = ("earnings_yield", "book_yield")
MIN_PEERS = 5


def market_cap(price: float, shares: float, fx: float = 1.0) -> float:
    """Price x shares, in the reporting currency (fx: reporting units per
    trading unit)."""
    if not (price > 0 and shares > 0 and fx > 0):
        return np.nan
    return price * shares * fx


def enterprise_value(mcap: float, debt: float, cash: float, minority: float = 0.0) -> float:
    """Market cap + debt + minority interest - cash. Missing debt, cash or
    minority interest count as zero only when the others are present."""
    if not np.isfinite(mcap):
        return np.nan
    parts = [0.0 if not np.isfinite(x) else x for x in (debt, minority)]
    c = 0.0 if not np.isfinite(cash) else cash
    return mcap + sum(parts) - c


def yields(cur: dict, mcap: float, ev: float, financial: bool) -> dict:
    """The four value yields (see the module notes); NaN where an input is
    missing or the denominator is not positive."""
    def ratio(num, den):
        return num / den if np.isfinite(num) and np.isfinite(den) and den > 0 else np.nan
    out = {
        "earnings_yield": ratio(cur.get("net_income", np.nan), mcap),
        "book_yield": ratio(cur.get("equity", np.nan), mcap),
        "ebit_yield": np.nan,
        "fcf_yield": np.nan,
    }
    if not financial:
        out["ebit_yield"] = ratio(cur.get("ebit", np.nan), ev)
        out["fcf_yield"] = ratio(cur.get("fcf", np.nan), mcap)
    return out


def peer_percentiles(frame: pd.DataFrame, group: list[str], metrics=METRICS, min_peers: int = MIN_PEERS) -> pd.DataFrame:
    """Each metric's percentile rank within its peer group, from 0 (dearest)
    to 1 (cheapest). A peer group needs `min_peers` values; smaller groups
    are ranked within the region instead.

        percentile = (rank - 1) / (n - 1), rank 1 = lowest yield
    """
    out = pd.DataFrame(index=frame.index)
    region_key = group[0]
    for m in metrics:
        col = frame[m]
        ranked = pd.Series(np.nan, index=frame.index)
        sizes = frame.groupby(group)[m].transform("count")
        big = sizes >= min_peers
        if big.any():
            r = frame[big].groupby(group)[m].rank(method="average")
            n = frame[big].groupby(group)[m].transform("count")
            ranked[big] = ((r - 1) / (n - 1)).where(n > 1)
        small = (~big) & col.notna()
        if small.any():
            r = frame.loc[col.notna()].groupby(region_key)[m].rank(method="average")
            n = frame.loc[col.notna()].groupby(region_key)[m].transform("count")
            pct = ((r - 1) / (n - 1)).where(n > 1)
            ranked[small] = pct.reindex(frame.index)[small]
        out[m] = ranked
    return out


def value_score(pcts: pd.DataFrame, financial: pd.Series, min_metrics: int = 2) -> pd.Series:
    """The average of a company's percentiles over the metrics that apply to
    it (two for financials, four for the rest), when at least `min_metrics`
    are available."""
    fin = pcts[list(FINANCIAL_METRICS)]
    allm = pcts[list(METRICS)]
    score = allm.mean(axis=1).where(allm.notna().sum(axis=1) >= min_metrics)
    score_fin = fin.mean(axis=1).where(fin.notna().sum(axis=1) >= min_metrics)
    return score.where(~financial, score_fin)


# ---------------------------------------------------------------------------
# Reverse DCF
# ---------------------------------------------------------------------------

def blume(beta: float) -> float:
    """Blume's adjustment toward one: 0.67 x beta + 0.33 (Blume, 1971)."""
    return 0.67 * beta + 0.33 if np.isfinite(beta) else np.nan


def capm(rf: float, beta: float, erp: float) -> float:
    """Cost of equity = risk-free rate + beta x equity risk premium."""
    return rf + beta * erp


def wacc(ke: float, kd: float, tax: float, equity_value: float, debt: float) -> float:
    """Weighted average cost of capital at market weights:

        WACC = E/V x ke + D/V x kd x (1 - t)

    Without a cost of debt, debt is charged the cost of equity."""
    if not (np.isfinite(equity_value) and equity_value > 0):
        return np.nan
    d = debt if np.isfinite(debt) and debt > 0 else 0.0
    v = equity_value + d
    if not np.isfinite(kd):
        return ke
    t = tax if np.isfinite(tax) else 0.0
    return equity_value / v * ke + d / v * kd * (1 - t)


def dcf_value(fcf0: float, g: float, r: float, g_terminal: float, years: int = 10) -> float:
    """Value of a cash flow fcf0 growing at g for `years` years, then at
    g_terminal for ever, discounted at r:

        V = sum_{t=1..N} fcf0 (1+g)^t / (1+r)^t
            + fcf0 (1+g)^N (1+g_T) / (r - g_T) / (1+r)^N
    """
    if r <= g_terminal:
        return np.nan
    t = np.arange(1, years + 1)
    flows = fcf0 * (1 + g) ** t / (1 + r) ** t
    terminal = fcf0 * (1 + g) ** years * (1 + g_terminal) / (r - g_terminal) / (1 + r) ** years
    return float(flows.sum() + terminal)


def implied_growth(ev: float, fcf0: float, r: float, g_terminal: float, years: int = 10,
                   low: float = -0.5, high: float = 1.0) -> float:
    """The growth rate g for the next `years` years at which dcf_value equals
    the enterprise value. NaN when cash flow is not positive, the discount
    rate is not above terminal growth, or no g in [low, high] fits."""
    if not (np.isfinite(ev) and ev > 0 and np.isfinite(fcf0) and fcf0 > 0 and np.isfinite(r)) or r <= g_terminal:
        return np.nan
    f = lambda g: dcf_value(fcf0, g, r, g_terminal, years) - ev  # noqa: E731
    lo, hi = f(low), f(high)
    if not (np.isfinite(lo) and np.isfinite(hi)) or lo * hi > 0:
        return np.nan
    return float(brentq(f, low, high, xtol=1e-10))


def tax_rate(income_tax: float, pretax: float) -> float:
    """Effective tax rate, income tax / pre-tax income, kept within 0 to 40%."""
    if not (np.isfinite(income_tax) and np.isfinite(pretax)) or pretax <= 0:
        return np.nan
    return float(min(max(income_tax / pretax, 0.0), 0.40))


def cost_of_debt(interest: float, debt: float, rf: float, cap: float = 0.06) -> float:
    """Interest expense / debt, kept between the risk-free rate and the
    risk-free rate plus `cap`; NaN without both inputs."""
    if not (np.isfinite(interest) and np.isfinite(debt)) or debt <= 0 or interest < 0:
        return np.nan
    return float(min(max(interest / debt, rf), rf + cap))


def fcff(fcf: float, interest: float, tax: float) -> float:
    """Free cash flow to the firm: FCF + interest x (1 - t). Interest paid is
    inside operating cash flow under US GAAP and for most IFRS filers, so it
    is added back to put the flow on the same footing as EV."""
    if not np.isfinite(fcf):
        return np.nan
    if np.isfinite(interest) and interest > 0:
        return fcf + interest * (1 - (tax if np.isfinite(tax) else 0.0))
    return fcf


def implied_roe(price_to_book: float, ke: float, g: float) -> float:
    """The return on equity a bank's or insurer's price implies, from the
    justified price-to-book ratio P/B = (ROE - g) / (ke - g):

        ROE implied = P/B x (ke - g) + g
    """
    if not (np.isfinite(price_to_book) and price_to_book > 0 and np.isfinite(ke) and np.isfinite(g)) or ke <= g:
        return np.nan
    return price_to_book * (ke - g) + g


def beta(stock: pd.Series, market: pd.Series, min_months: int = 24) -> float:
    """OLS slope of monthly stock returns on market returns over the months
    both have; NaN with fewer than `min_months`."""
    both = pd.concat([stock, market], axis=1).dropna()
    if len(both) < min_months:
        return np.nan
    x, y = both.iloc[:, 1].values, both.iloc[:, 0].values
    vx = np.var(x, ddof=1)
    return float(np.cov(y, x, ddof=1)[0, 1] / vx) if vx > 0 else np.nan


def fx_rate(rates: pd.DataFrame, date, from_ccy: str, to_ccy: str) -> float:
    """Units of `to_ccy` per unit of `from_ccy` on or before `date`, from ECB
    euro reference rates (units per euro):

        rate = (to per EUR) / (from per EUR)
    """
    if from_ccy == to_ccy:
        return 1.0
    known = rates.loc[:pd.Timestamp(date)]
    if from_ccy not in known or to_ccy not in known:
        return np.nan
    a, b = known[from_ccy].dropna(), known[to_ccy].dropna()
    if a.empty or b.empty:
        return np.nan
    return float(b.iloc[-1] / a.iloc[-1])
