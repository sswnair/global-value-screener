"""The test of past picks: run the screen on each past month end with only
what was known then, hold the picks for a month, and compare them with the
index fund and with every stock the screen could score.

Point in time
    membership  the fund's holdings on that month end (iShares publishes past
                holdings), so companies that later left the index are in it
    accounts    figures filed on or before the date (fundamentals.py)
    price       the price iShares reports for that date
    betas       the 60 months before the date
    rates       the yield and Damodaran's implied ERP known on the date

Portfolios, equal weighted and rebalanced monthly
    picks       the screen's picks
    value       value score of at least 0.8, without the quality and growth checks
    scored      every company the screen could score
    Q1..Q5      value score quintiles (Q5 cheapest)
    index       the iShares fund itself (CSPX or EXSA), total return

A month with no published holdings, or holdings without prices (January and
February 2015), keeps the portfolio formed at the last month end that has them. A stock's return that Yahoo does not have (some
companies that were taken over or delisted) is left out of that month's
average, and the report shows how much of each portfolio had a return.

Statistics
    annualized return  (prod(1 + r))^(12 / n) - 1
    volatility         sd(r) x sqrt(12)
    active return      portfolio minus index, each month
    information ratio  mean(active) / sd(active) x sqrt(12)
    t-stat             mean(active) / Newey-West standard error (6 lags)
    max drawdown       largest fall from a running peak of cumulative value
    IC                 Spearman correlation of value score with next month's return
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import returns as rt
from .screen import Market, company_table, screen

QUINTILES = 5


def _month_end(d) -> pd.Timestamp:
    return pd.Timestamp(d).to_period("M").to_timestamp("M")


@dataclass
class Monthly:
    """One month end's screen, reduced to what the test needs."""
    date: pd.Timestamp
    table: pd.DataFrame  # key, value_score, quality_pass, valuation_check, pick, excluded, weight


def screens(lines: pd.DataFrame, links, accounts: dict, market: Market, region: str,
            stock_returns: pd.DataFrame, market_returns: pd.Series, start=None, end=None,
            progress=None) -> list[Monthly]:
    """Run the screen on every month end in `lines` (one fund's history).

    stock_returns: monthly returns by month end, one column per company key,
    in the region's currency; used for betas before each date.
    """
    out = []
    dates = sorted(pd.to_datetime(lines["date"].unique()))
    for d in dates:
        if (start is not None and d < pd.Timestamp(start)) or (end is not None and d > pd.Timestamp(end)):
            continue
        day = lines[pd.to_datetime(lines["date"]) == d]
        if day["price"].notna().mean() < 0.5:   # iShares published no prices that day
            continue
        day = day[day["price"] > 0]
        table = company_table(day, links)
        table = table[table["region"] == region]
        betas = {}
        for key in table["key"]:
            if key in stock_returns:
                betas[key] = rt.beta_on(stock_returns[key], market_returns, d)
        m = Market(fx=market.fx, yields=market.yields, monthly=market.monthly, erp=market.erp,
                   crp=market.crp, betas=pd.Series(betas, dtype=float))
        res = screen(table, accounts, m, d)
        keep = ["key", "tickers", "name", "sector", "value_score", "quality_pass", "valuation_check", "pick",
                "excluded", "f_score", "f_signals"]
        out.append(Monthly(d, res[keep].copy()))
        if progress:
            progress(d, res)
    return out


def portfolio_returns(monthly: list[Monthly], stock_returns: pd.DataFrame, index_returns: pd.Series,
                      end=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Monthly returns of the portfolios (see the module notes) and, for each,
    the share of its stocks that had a return that month."""
    if not monthly:
        raise ValueError("no month ends to test")
    # Holdings dates are the last business day of a month; returns are filed
    # under the calendar month end. A portfolio formed in a month earns the
    # following month's returns.
    formed = {_month_end(m.date): m for m in monthly}
    dates = sorted(formed)
    months = stock_returns.index[stock_returns.index > dates[0]]
    if end is not None:
        months = months[months <= pd.Timestamp(end)]
    rows, cover = [], []
    for month in months:
        prior = [d for d in dates if d < month]
        if not prior:
            continue
        m = formed[prior[-1]].table
        scored = m[m["excluded"] == ""]
        r = stock_returns.loc[month]
        groups = {
            "picks": scored.loc[scored["pick"], "key"],
            "value": scored.loc[scored["value_score"] >= 0.8, "key"],
            "scored": scored.loc[scored["value_score"].notna(), "key"],
        }
        ranked = scored.dropna(subset=["value_score"])
        if len(ranked) >= QUINTILES * 5:
            q = pd.qcut(ranked["value_score"].rank(method="first"), QUINTILES, labels=False) + 1
            for i in range(1, QUINTILES + 1):
                groups[f"Q{i}"] = ranked.loc[q == i, "key"]
        row, cov = {"month": month, "formed": prior[-1]}, {"month": month}
        for name, keys in groups.items():
            vals = r.reindex(keys.values)
            row[name] = vals.mean() if vals.notna().any() else np.nan
            cov[name] = vals.notna().mean() if len(vals) else np.nan
            row[f"n_{name}"] = int(vals.notna().sum())
        row["index"] = index_returns.get(month, np.nan)
        rows.append(row)
        cover.append(cov)
    return pd.DataFrame(rows).set_index("month"), pd.DataFrame(cover).set_index("month")


def information_coefficients(monthly: list[Monthly], stock_returns: pd.DataFrame, column: str = "value_score") -> pd.Series:
    """Spearman rank correlation, each month end, between a score and the
    next month's returns of the scored companies."""
    out = {}
    for m in monthly:
        nxt = stock_returns.index[stock_returns.index > _month_end(m.date)]
        if not len(nxt):
            continue
        month = nxt[0]
        t = m.table[(m.table["excluded"] == "") & m.table[column].notna()]
        r = stock_returns.loc[month].reindex(t["key"].values)
        both = pd.DataFrame({"s": t[column].values, "r": r.values}).dropna()
        if len(both) >= 20:
            out[month] = both["s"].rank().corr(both["r"].rank())
    return pd.Series(out, dtype=float)


def newey_west_t(x: pd.Series, lags: int = 6) -> float:
    """t-statistic of the mean of x with a Newey-West (Bartlett) standard error."""
    x = pd.Series(x).dropna().values
    n = len(x)
    if n < lags + 2:
        return np.nan
    e = x - x.mean()
    var = e @ e / n
    for k in range(1, lags + 1):
        w = 1 - k / (lags + 1)
        var += 2 * w * (e[k:] @ e[:-k]) / n
    se = np.sqrt(var / n)
    return float(x.mean() / se) if se > 0 else np.nan


def max_drawdown(r: pd.Series) -> float:
    """Largest fall from a running peak of cumulative value (a negative number)."""
    value = (1 + r.dropna()).cumprod()
    return float((value / value.cummax() - 1).min()) if len(value) else np.nan


def summary(port: pd.DataFrame, columns=("picks", "value", "scored", "Q1", "Q2", "Q3", "Q4", "Q5", "index")) -> pd.DataFrame:
    """The statistics in the module notes, one row per portfolio."""
    rows = []
    bench = port["index"]
    for c in columns:
        if c not in port:
            continue
        r = port[c]
        both = pd.concat([r, bench], axis=1).dropna()
        n = len(both)
        if n == 0:
            continue
        rr = both.iloc[:, 0]
        active = rr - both.iloc[:, 1]
        growth = float((1 + rr).prod())
        rows.append({
            "portfolio": c,
            "months": n,
            "annual_return": growth ** (12 / n) - 1,
            "volatility": float(rr.std(ddof=1) * np.sqrt(12)),
            "active_return": float(active.mean() * 12) if c != "index" else 0.0,
            "tracking_error": float(active.std(ddof=1) * np.sqrt(12)) if c != "index" else 0.0,
            "information_ratio": float(active.mean() / active.std(ddof=1) * np.sqrt(12)) if c != "index" and active.std(ddof=1) > 0 else np.nan,
            "t_stat": newey_west_t(active) if c != "index" else np.nan,
            "hit_rate": float((active > 0).mean()) if c != "index" else np.nan,
            "max_drawdown": max_drawdown(rr),
            "growth_of_1": growth,
        })
    return pd.DataFrame(rows).set_index("portfolio")


# ---------------------------------------------------------------------------
# Wiring: from the pipeline's inputs to the report's numbers
# ---------------------------------------------------------------------------

REGION_FUND = {"US": "CSPX", "Europe": "EXSA"}


def returns_by_key(lines: pd.DataFrame, links, inputs, region: str, close: pd.DataFrame | None = None) -> pd.DataFrame:
    """Monthly total returns for every company in a fund's history, by
    company key, in the region's currency. Each company uses the Yahoo
    symbol of its latest listing; with `close` (Yahoo's split-adjusted
    month-end closes) a symbol is used only if it passes check_listing
    against the prices iShares reported."""
    from .pipeline import symbol_for  # local import: pipeline imports this module's neighbours
    target = rt.MARKET[region][1]
    lines = lines.copy()
    keys = [links.key(i, t, f)[0] for i, t, f in zip(lines["isin"], lines["ticker"], lines["fund"])]
    lines["key"] = keys
    latest = lines.sort_values("date").drop_duplicates("key", keep="last")
    available = set(inputs.returns.columns)
    cols = {}
    for r in latest.itertuples(index=False):
        sym = symbol_for(r.ticker, r.exchange, available)
        if sym is None:
            continue
        if close is not None and sym in close:
            own = lines[lines["key"] == r.key]
            prices = pd.Series(own["price"].values, index=pd.to_datetime(own["date"]))
            if not rt.check_listing(close[sym], prices):
                continue
        cols[r.key] = rt.to_currency(inputs.returns[sym], r.currency, target, inputs.fx)
    return pd.DataFrame(cols)


def run(inputs, accounts: dict, region: str = "US", close: pd.DataFrame | None = None, start=None, log=print) -> dict:
    """The full test for one region: monthly screens, portfolio returns,
    statistics and information coefficients."""
    fund = REGION_FUND[region]
    if inputs.history is None:
        raise ValueError("no holdings history in the inputs: download it first")
    lines = inputs.history[inputs.history["fund"] == fund].copy()
    if region == "Europe":  # FTSE 100 members are in the STOXX 600 history too
        lines = inputs.history[inputs.history["fund"].isin(["EXSA", "ISF"])].copy()
    stock = returns_by_key(lines, inputs.links, inputs, region, close)
    sym = rt.MARKET[region][0]
    index = inputs.returns[sym]
    market = Market(fx=inputs.fx, yields=inputs.yields, monthly=inputs.monthly, erp=inputs.erp, crp=inputs.crp)
    monthly = screens(lines[lines["fund"] == fund], inputs.links, accounts, market, region, stock, index, start=start,
                      progress=lambda d, res: log(f"{region} {d:%Y-%m}: {int((res['excluded'] == '').sum())} scored, {int(res['pick'].sum())} picks")
                      if d.month == 12 else None)
    port, cover = portfolio_returns(monthly, stock, index)
    ic = information_coefficients(monthly, stock)
    ic_f = information_coefficients(monthly, stock, "f_score")
    return {"region": region, "monthly": monthly, "returns": port, "coverage": cover, "summary": summary(port),
            "ic": ic, "ic_fscore": ic_f}
