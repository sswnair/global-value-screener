"""Monthly returns, exchange rates and betas from Yahoo Finance prices.

Yahoo's monthly bars carry two closes: "Close", adjusted for splits only,
and "Adj Close", adjusted for splits and dividends. Total returns come from
Adj Close:

    r(t) = AdjClose(t) / AdjClose(t-1) - 1

A month's bar is labelled with its first trading day; its close is the last
close of the month, so it is filed under the month end. The current month
is left out until it is over.

Exchange rates are Yahoo's EURxxx=X closes: units of the currency per euro,
the same convention as the ECB's reference rates. A return in currency C
becomes a euro return as

    r_EUR(t) = (1 + r_C(t)) x FX_C(t-1) / FX_C(t) - 1

Beta is the slope of a stock's monthly returns on its market's, over the
60 months before the date (at least 24), in one currency: dollars for the
US against CSPX (iShares Core S&P 500), euros for Europe against EXSA
(iShares STOXX Europe 600). valuation.blume() then pulls it toward one.

A Yahoo symbol is only trusted for a stock when its Close moves with the
price iShares reports for the stock (check_listing): a ticker can belong to
another company after a merger or a delisting.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import valuation

MARKET = {"US": ("CSPX.L", "USD"), "Europe": ("EXSA.DE", "EUR"), "UK": ("EXSA.DE", "EUR")}   # UK: the FTSE SmallCap
FX_SYMBOLS = {c: f"EUR{c}=X" for c in ("USD", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "CZK", "HUF")}
WINDOW = 60
MIN_MONTHS = 24


def month_end(index) -> pd.DatetimeIndex:
    """Dates moved to the last day of their month."""
    return pd.DatetimeIndex(pd.to_datetime(index)).to_period("M").to_timestamp("M")


def monthly_returns(adjclose: pd.DataFrame, as_of=None) -> pd.DataFrame:
    """Total returns by month end from month-end adjusted closes. With
    `as_of`, the month containing it is dropped (it is not over)."""
    prices = adjclose.copy()
    prices.index = month_end(prices.index)
    # Listings on different exchanges label a month with different first
    # trading days; within a month the last value of each column counts.
    prices = prices.groupby(level=0).last().sort_index()
    if as_of is not None:
        prices = prices[prices.index < pd.Timestamp(as_of).to_period("M").to_timestamp()]
    rets = prices.pct_change(fill_method=None)
    return rets.iloc[1:]


def fx_table(closes: dict[str, pd.Series], symbols: dict[str, str] = FX_SYMBOLS) -> pd.DataFrame:
    """Units of each currency per euro by date, from Yahoo EURxxx=X closes;
    EUR itself is 1."""
    cols = {}
    for ccy, sym in symbols.items():
        if sym in closes:
            s = closes[sym].dropna()
            cols[ccy] = s[s > 0]
    out = pd.DataFrame(cols).sort_index()
    out["EUR"] = 1.0
    return out


def to_currency(returns: pd.Series, currency: str, target: str, fx_monthly: pd.DataFrame) -> pd.Series:
    """Monthly returns in `currency` restated in `target` with month-end
    exchange rates (units per euro)."""
    if currency == target:
        return returns
    if currency not in fx_monthly or target not in fx_monthly:
        return pd.Series(np.nan, index=returns.index)
    rate = (fx_monthly[target] / fx_monthly[currency]).dropna()   # target units per unit of `currency`
    rate.index = month_end(rate.index)
    rate = rate.groupby(level=0).last()
    growth = rate / rate.shift(1)
    return (1 + returns) * growth.reindex(returns.index) - 1


def beta_on(stock: pd.Series, market: pd.Series, as_of, window: int = WINDOW, min_months: int = MIN_MONTHS) -> float:
    """OLS beta over the `window` months ending before the month of `as_of`."""
    end = pd.Timestamp(as_of).to_period("M").to_timestamp() - pd.Timedelta(days=1)
    s = stock[stock.index <= end].tail(window)
    m = market.reindex(s.index)
    return valuation.beta(s, m, min_months)


def check_listing(yahoo_close: pd.Series, ishares_price: pd.Series, tol: float = 0.05) -> bool:
    """Whether a Yahoo series is the stock iShares holds: on the month ends
    both have, Yahoo's split-adjusted close divided by iShares' price may
    only change at splits or a change of quote unit (pence for pounds).
    The month-on-month change in that ratio must stay within `tol` except
    in at most one month in ten (and at least one month), with at least
    three month ends to compare."""
    a = yahoo_close.copy()
    a.index = month_end(a.index)
    b = ishares_price.copy()
    b.index = month_end(b.index)
    both = pd.concat([a.groupby(level=0).last(), b.groupby(level=0).last()], axis=1).dropna()
    both = both[(both.iloc[:, 0] > 0) & (both.iloc[:, 1] > 0)]
    if len(both) < 3:
        return False
    ratio = np.log(both.iloc[:, 0] / both.iloc[:, 1])
    steps = ratio.diff().dropna().abs()
    return bool((steps > tol).sum() <= max(1, int(0.1 * len(steps))))
