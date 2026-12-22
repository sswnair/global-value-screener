import math

import numpy as np
import pandas as pd
import pytest

from value_screener import valuation as v


def test_market_cap_and_enterprise_value_by_hand():
    # 100 shares at 20 pounds, reported in dollars at 1.25 dollars a pound: 2,500 dollars.
    assert v.market_cap(20.0, 100.0, 1.25) == pytest.approx(2500.0)
    assert np.isnan(v.market_cap(20.0, 0.0)) and np.isnan(v.market_cap(-1.0, 10.0))
    # EV = 2,500 + 600 debt + 50 minority - 150 cash = 3,000.
    assert v.enterprise_value(2500.0, 600.0, 150.0, 50.0) == pytest.approx(3000.0)
    # Missing debt, cash or minority interest count as zero.
    assert v.enterprise_value(2500.0, np.nan, np.nan, np.nan) == pytest.approx(2500.0)
    assert np.isnan(v.enterprise_value(np.nan, 1.0, 1.0))


def test_yields_by_hand():
    cur = {"net_income": 200.0, "equity": 1000.0, "ebit": 330.0, "fcf": 150.0}
    y = v.yields(cur, mcap=2500.0, ev=3000.0, financial=False)
    # E/P 200/2,500 = 8%; B/P 1,000/2,500 = 40%; EBIT/EV 330/3,000 = 11%; FCF/P 150/2,500 = 6%.
    assert y == pytest.approx({"earnings_yield": 0.08, "book_yield": 0.40, "ebit_yield": 0.11, "fcf_yield": 0.06})
    fin = v.yields(cur, 2500.0, 3000.0, financial=True)
    assert np.isnan(fin["ebit_yield"]) and np.isnan(fin["fcf_yield"]) and fin["earnings_yield"] == pytest.approx(0.08)
    # A loss gives a negative yield; a negative EV gives none.
    assert v.yields({"net_income": -50.0}, 2500.0, -10.0, False)["earnings_yield"] == pytest.approx(-0.02)
    assert np.isnan(v.yields({"ebit": 10.0}, 2500.0, -10.0, False)["ebit_yield"])


def test_peer_percentiles_by_hand():
    frame = pd.DataFrame({
        "region": ["US"] * 6 + ["US", "US"],
        "sector": ["Energy"] * 6 + ["Utilities", "Utilities"],
        "earnings_yield": [0.01, 0.02, 0.03, 0.04, 0.05, np.nan, 0.07, 0.10],
    })
    p = v.peer_percentiles(frame, ["region", "sector"], metrics=("earnings_yield",), min_peers=5)["earnings_yield"]
    # Energy has five values: ranks 1..5 give (rank - 1) / 4 = 0, .25, .5, .75, 1.
    assert p.iloc[:5].tolist() == pytest.approx([0.0, 0.25, 0.5, 0.75, 1.0])
    assert np.isnan(p.iloc[5])
    # Utilities has two values, too few, so they are ranked within the region's
    # seven values: 0.07 is 6th and 0.10 is 7th, (6 - 1) / 6 and (7 - 1) / 6.
    assert p.iloc[6] == pytest.approx(5 / 6) and p.iloc[7] == pytest.approx(1.0)


def test_value_score_uses_the_metrics_that_apply():
    pcts = pd.DataFrame({"earnings_yield": [0.9, 0.9, 0.2], "ebit_yield": [0.7, np.nan, np.nan],
                         "book_yield": [0.5, 0.5, np.nan], "fcf_yield": [0.3, np.nan, np.nan]})
    fin = pd.Series([False, True, False])
    s = v.value_score(pcts, fin)
    assert s.iloc[0] == pytest.approx(0.6)       # (0.9 + 0.7 + 0.5 + 0.3) / 4
    assert s.iloc[1] == pytest.approx(0.7)       # financial: (0.9 + 0.5) / 2
    assert np.isnan(s.iloc[2])                   # one metric is not enough


def test_cost_of_capital_by_hand():
    assert v.blume(1.3) == pytest.approx(0.67 * 1.3 + 0.33)   # 1.201
    assert v.capm(0.04, 1.201, 0.05) == pytest.approx(0.10005)
    # E = 800, D = 200, ke 10%, kd 5%, tax 25%: 0.8 x 10% + 0.2 x 5% x 0.75 = 8.75%.
    assert v.wacc(0.10, 0.05, 0.25, 800.0, 200.0) == pytest.approx(0.0875)
    assert v.wacc(0.10, np.nan, 0.25, 800.0, 200.0) == pytest.approx(0.10)
    assert np.isnan(v.wacc(0.10, 0.05, 0.25, 0.0, 200.0))
    assert v.tax_rate(30.0, 100.0) == pytest.approx(0.30)
    assert v.tax_rate(60.0, 100.0) == pytest.approx(0.40)     # capped
    assert v.tax_rate(-5.0, 100.0) == pytest.approx(0.0)
    assert np.isnan(v.tax_rate(5.0, -100.0))
    # Interest 30 on debt 1,000 is 3%, below rf 4%: floored at 4%. 150 on 1,000 is
    # 15%, above rf + 6% = 10%: capped.
    assert v.cost_of_debt(30.0, 1000.0, 0.04) == pytest.approx(0.04)
    assert v.cost_of_debt(150.0, 1000.0, 0.04) == pytest.approx(0.10)
    assert v.cost_of_debt(70.0, 1000.0, 0.04) == pytest.approx(0.07)
    assert v.fcff(100.0, 20.0, 0.25) == pytest.approx(115.0)
    assert v.fcff(100.0, np.nan, 0.25) == pytest.approx(100.0)


def test_dcf_value_and_its_inverse_by_hand():
    # Two years at 10% growth, then 2% for ever, discounted at 8%:
    # 100 x 1.1 / 1.08 = 101.8519; 100 x 1.21 / 1.1664 = 103.7380;
    # terminal 121 x 1.02 / 0.06 / 1.1664 = 2057 / 1.1664 = 1763.5460.
    value = v.dcf_value(100.0, 0.10, 0.08, 0.02, years=2)
    assert value == pytest.approx(101.85185 + 103.73800 + 1763.54595, rel=1e-6)
    g = v.implied_growth(value, 100.0, 0.08, 0.02, years=2)
    assert g == pytest.approx(0.10, abs=1e-8)
    assert np.isnan(v.implied_growth(1000.0, -5.0, 0.08, 0.02))     # no positive cash flow
    assert np.isnan(v.implied_growth(1000.0, 100.0, 0.02, 0.02))     # rate not above growth
    assert np.isnan(v.dcf_value(100.0, 0.1, 0.02, 0.03))


def test_implied_roe_by_hand():
    # P/B 1.5, ke 10%, g 3%: 1.5 x 7% + 3% = 13.5%.
    assert v.implied_roe(1.5, 0.10, 0.03) == pytest.approx(0.135)
    assert np.isnan(v.implied_roe(1.5, 0.03, 0.03))


def test_beta_by_hand():
    market = pd.Series([0.01, -0.02, 0.03, 0.00] * 6)
    stock = 2 * market + 0.001
    assert v.beta(stock, market) == pytest.approx(2.0)
    assert np.isnan(v.beta(stock.iloc[:10], market.iloc[:10]))   # fewer than 24 months


def test_fx_rate_by_hand():
    rates = pd.DataFrame({"USD": [1.10, 1.07], "GBP": [0.85, 0.80], "EUR": [1.0, 1.0]},
                         index=pd.to_datetime(["2026-12-17", "2026-12-18"]))
    # Dollars per pound on the 18th: 1.07 / 0.80 = 1.3375.
    assert v.fx_rate(rates, "2026-12-18", "GBP", "USD") == pytest.approx(1.3375)
    assert v.fx_rate(rates, "2026-12-17", "USD", "EUR") == pytest.approx(1 / 1.10)
    assert v.fx_rate(rates, "2026-12-18", "SEK", "SEK") == 1.0
    assert math.isnan(v.fx_rate(rates, "2026-12-18", "SEK", "EUR"))
