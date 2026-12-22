import numpy as np
import pandas as pd
import pytest

from value_screener import backtest as bt
from value_screener import returns as rt


def test_monthly_returns_from_month_bars():
    # Yahoo labels a monthly bar with the month's first trading day.
    adj = pd.DataFrame({"X": [100.0, 110.0, 99.0, 120.0]},
                       index=pd.to_datetime(["2026-09-01", "2026-10-01", "2026-11-02", "2026-12-01"]))
    r = rt.monthly_returns(adj, as_of="2026-12-18")
    # December is not over, so it is dropped: October +10%, November -10%.
    assert r.index.tolist() == [pd.Timestamp("2026-10-31"), pd.Timestamp("2026-11-30")]
    assert r["X"].tolist() == pytest.approx([0.10, -0.10])


def test_returns_restated_in_another_currency_by_hand():
    # A pound stock up 2% in a month when the pound went from 0.85 to 0.80 per euro
    # (the pound rose): in euros (1.02) x 0.85 / 0.80 - 1 = 8.375%.
    fx = pd.DataFrame({"GBP": [0.85, 0.80], "EUR": [1.0, 1.0]}, index=pd.to_datetime(["2026-10-30", "2026-11-30"]))
    r = pd.Series([0.02], index=pd.to_datetime(["2026-11-30"]))
    assert rt.to_currency(r, "GBP", "EUR", fx).iloc[0] == pytest.approx(1.02 * 0.85 / 0.80 - 1)
    assert rt.to_currency(r, "EUR", "EUR", fx).iloc[0] == pytest.approx(0.02)
    assert np.isnan(rt.to_currency(r, "SEK", "EUR", fx).iloc[0])


def test_beta_uses_the_months_before_the_date():
    idx = pd.date_range("2022-01-31", periods=48, freq="ME")
    market = pd.Series(np.tile([0.02, -0.01, 0.03, -0.02], 12), index=idx)
    stock = 1.5 * market
    stock.iloc[-1] = 0.9   # a month after the date must not count
    assert rt.beta_on(stock, market, "2025-12-15") == pytest.approx(1.5)


def test_check_listing_accepts_splits_and_rejects_another_company():
    idx = pd.to_datetime(["2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30", "2026-10-30"])
    ishares = pd.Series([400.0, 420.0, 100.0, 104.0, 102.0], index=idx)   # a 4-for-1 split in August
    yahoo = pd.Series([100.0, 105.0, 100.0, 104.0, 102.0], index=idx)     # split-adjusted
    assert rt.check_listing(yahoo, ishares)
    other = pd.Series([10.0, 14.0, 9.0, 13.0, 8.0], index=idx)
    assert not rt.check_listing(other, ishares)
    assert not rt.check_listing(yahoo.iloc[:2], ishares.iloc[:2])


def monthly(date, keys, picks, scores):
    t = pd.DataFrame({"key": keys, "value_score": scores, "quality_pass": True, "valuation_check": "pass",
                      "pick": picks, "excluded": "", "f_score": 7.0, "f_signals": 9.0, "tickers": keys,
                      "name": keys, "sector": "x"})
    return bt.Monthly(pd.Timestamp(date), t)


def test_portfolio_returns_hold_the_last_portfolio():
    keys = [f"k{i}" for i in range(30)]
    scores = np.linspace(0, 1, 30)
    picks = [k in ("k28", "k29") for k in keys]
    months = pd.to_datetime(["2026-01-31", "2026-02-28", "2026-03-31"])
    rets = pd.DataFrame(0.01, index=months, columns=keys)
    rets.loc["2026-02-28", "k29"] = 0.05
    rets.loc["2026-03-31", "k28"] = np.nan          # no return that month
    index = pd.Series([0.02, 0.0, 0.01], index=months)
    port, cover = bt.portfolio_returns([monthly("2025-12-31", keys, picks, scores)], rets, index)
    # January: both picks 1%. February: (1% + 5%) / 2 = 3%. March: k29 alone, 1%,
    # with half the picks covered.
    assert port["picks"].tolist() == pytest.approx([0.01, 0.03, 0.01])
    assert cover.loc["2026-03-31", "picks"] == pytest.approx(0.5)
    assert port["index"].tolist() == [0.02, 0.0, 0.01]
    assert port["formed"].nunique() == 1
    # Q5 holds the six highest scores.
    assert port.loc["2026-02-28", "n_Q5"] == 6


def test_statistics_by_hand():
    port = pd.DataFrame({"picks": [0.02, -0.01, 0.03, 0.00], "index": [0.01, -0.02, 0.01, 0.01]},
                        index=pd.date_range("2026-01-31", periods=4, freq="ME"))
    s = bt.summary(port, columns=("picks", "index"))
    # Growth 1.02 x 0.99 x 1.03 x 1.00 = 1.040094; annualized 1.040094 ^ 3 - 1.
    assert s.loc["picks", "growth_of_1"] == pytest.approx(1.040094)
    assert s.loc["picks", "annual_return"] == pytest.approx(1.040094 ** 3 - 1)
    # Active returns 1%, 1%, 2%, -1%: mean 0.75% a month, 9% a year; 3 of 4 months ahead.
    assert s.loc["picks", "active_return"] == pytest.approx(0.09)
    assert s.loc["picks", "hit_rate"] == pytest.approx(0.75)
    # Drawdown: 1.02 to 1.0098 is -1%.
    assert s.loc["picks", "max_drawdown"] == pytest.approx(-0.01)


def test_newey_west_with_no_lags_is_the_ordinary_t_stat():
    x = pd.Series([0.01, 0.03, -0.01, 0.02, 0.00, 0.01])
    # With zero lags: mean / sqrt(population variance / n).
    e = x - x.mean()
    expected = x.mean() / np.sqrt((e @ e / len(x)) / len(x))
    assert bt.newey_west_t(x, lags=0) == pytest.approx(expected)
    assert np.isnan(bt.newey_west_t(x.iloc[:3], lags=6))


def test_information_coefficient_is_a_rank_correlation():
    keys = [f"k{i}" for i in range(25)]
    m = monthly("2025-12-31", keys, [False] * 25, np.arange(25, dtype=float))
    rets = pd.DataFrame([np.arange(25) * 0.001], index=pd.to_datetime(["2026-01-31"]), columns=keys)
    ic = bt.information_coefficients([m], rets)
    assert ic.iloc[0] == pytest.approx(1.0)


def test_a_portfolio_formed_on_the_last_business_day_earns_the_next_month():
    # iShares' May 2015 holdings are dated Friday May 29; returns are filed under
    # May 31. The portfolio formed on May 29 must earn June, not May.
    keys = [f"k{i}" for i in range(30)]
    m = monthly("2015-05-29", keys, [True] * 30, np.linspace(0, 1, 30))
    june = np.linspace(-0.02, 0.04, 30)      # rises with the value score
    rets = pd.DataFrame({k: [0.50, june[i]] for i, k in enumerate(keys)}, index=pd.to_datetime(["2015-05-31", "2015-06-30"]))
    port, _ = bt.portfolio_returns([m], rets, pd.Series([0.0, 0.0], index=rets.index))
    assert port.index.tolist() == [pd.Timestamp("2015-06-30")]
    assert port["picks"].iloc[0] == pytest.approx(june.mean())
    ic = bt.information_coefficients([m], rets)
    assert ic.index.tolist() == [pd.Timestamp("2015-06-30")] and ic.iloc[0] == pytest.approx(1.0)
