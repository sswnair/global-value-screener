import numpy as np
import pytest

from value_screener import quality as q

CUR = {"net_income": 120.0, "total_assets": 1000.0, "cfo": 150.0, "debt_noncurrent": 200.0,
       "current_assets": 400.0, "current_liabilities": 250.0, "gross_profit": 420.0, "revenue": 1050.0,
       "shares_weighted": 100.0, "receivables": 105.0, "ppe": 300.0, "depreciation": 60.0, "sga": 210.0,
       "total_liabilities": 600.0}
PRI = {"net_income": 100.0, "total_assets": 950.0, "cfo": 130.0, "debt_noncurrent": 220.0,
       "current_assets": 360.0, "current_liabilities": 250.0, "gross_profit": 400.0, "revenue": 1000.0,
       "shares_weighted": 100.5, "receivables": 90.0, "ppe": 310.0, "depreciation": 62.0, "sga": 200.0,
       "total_liabilities": 580.0}


def test_piotroski_by_hand():
    s = q.piotroski(CUR, PRI)
    # ROA 12% > 0; CFO 150 > 0; ROA up from 100/950 = 10.5%; CFO 150 > NI 120;
    # leverage 20% down from 23.2%; current ratio 1.6 up from 1.44; shares 100
    # not above 100.5 x 1.01; gross margin 40% equal to 40%, not up;
    # turnover 1.05 down from 1.0526. Seven of nine.
    assert s["f_score"] == 7 and s["f_signals"] == 9
    assert s["gross_margin_up"] == 0 and s["turnover_up"] == 0 and s["leverage_down"] == 1


def test_piotroski_for_a_bank_by_hand():
    s = q.piotroski(CUR, PRI, financial=True)
    # Four signals: ROA > 0, ROA up, leverage (liabilities / assets) 60% vs
    # 61.05% down, shares not up. All four pass.
    assert s["f_score"] == 4 and s["f_signals"] == 4
    assert "gross_margin_up" not in s


def test_piotroski_counts_only_signals_it_can_score():
    cur = dict(CUR, gross_profit=np.nan)
    s = q.piotroski(cur, PRI)
    assert s["f_signals"] == 8 and np.isnan(s["gross_margin_up"])


def test_beneish_by_hand():
    m = q.beneish(CUR, PRI)
    # DSRI (105/1050) / (90/1000) = 0.1 / 0.09 = 1.11111
    # GMI  (400/1000) / (420/1050) = 0.4 / 0.4 = 1
    # AQI  (1 - 700/1000) / (1 - 670/950) = 0.3 / 0.29474 = 1.01786
    # SGI  1050 / 1000 = 1.05
    # DEPI (62/372) / (60/360) = 0.166667 / 0.166667 = 1
    # SGAI (210/1050) / (200/1000) = 0.2 / 0.2 = 1
    # LVGI (450/1000) / (470/950) = 0.45 / 0.49474 = 0.90957
    # TATA (120 - 150) / 1000 = -0.03
    assert m["dsri"] == pytest.approx(1.111111, rel=1e-5)
    assert m["aqi"] == pytest.approx(0.3 / (1 - 670 / 950), rel=1e-9)
    assert m["lvgi"] == pytest.approx(0.45 / (470 / 950), rel=1e-9)
    expected = (-4.84 + 0.920 * (0.1 / 0.09) + 0.528 * 1 + 0.404 * (0.3 / (1 - 670 / 950)) + 0.892 * 1.05
                + 0.115 * 1 - 0.172 * 1 + 4.679 * -0.03 - 0.327 * (0.45 / (470 / 950)))
    assert m["m_score"] == pytest.approx(expected)
    # -4.84 + 1.02222 + 0.528 + 0.41121 + 0.9366 + 0.115 - 0.172 - 0.14037 - 0.29743 = -2.43677,
    # below the -1.78 cut-off.
    assert m["m_score"] == pytest.approx(-2.43677, abs=1e-5)
    assert m["m_flag"] == 0 and m["m_filled"] == 0


def test_beneish_fills_missing_indices_with_one():
    cur = dict(CUR, gross_profit=np.nan, sga=np.nan)
    m = q.beneish(cur, PRI)
    full = q.beneish(CUR, PRI)
    # GMI and SGAI were 1 anyway, so the score is unchanged; two were filled.
    assert m["m_filled"] == 2 and m["m_score"] == pytest.approx(full["m_score"])
    # Without receivables (DSRI) there is no score.
    assert np.isnan(q.beneish(dict(CUR, receivables=np.nan), PRI)["m_score"])
    # More than three filled: no score.
    many = dict(CUR, gross_profit=np.nan, sga=np.nan, ppe=np.nan, depreciation=np.nan)
    assert np.isnan(q.beneish(many, PRI)["m_score"])


def test_accruals_cash_conversion_and_the_filter():
    assert q.accruals(CUR) == pytest.approx(-0.03)
    assert q.cash_conversion(CUR) == pytest.approx(1.25)
    assert np.isnan(q.cash_conversion(dict(CUR, net_income=-1.0)))
    assert q.passes(7, 9, 0.0, False, False) == (True, "")
    assert q.passes(4, 9, 0.0, False, False) == (False, "Piotroski 4 of 9")
    assert q.passes(5, 8, 0.0, False, False) == (True, "")       # 5/8 is above 5/9
    assert q.passes(7, 9, 1.0, False, False) == (False, "Beneish flag")
    assert q.passes(7, 9, np.nan, True, False) == (False, "high accruals")
    assert q.passes(3, 4, np.nan, True, True) == (True, "")       # banks: no Beneish or accrual test
    assert q.passes(2, 4, np.nan, False, True) == (False, "Piotroski 2 of 4")
    assert q.passes(6, 6, 0.0, False, False) == (False, "too few Piotroski signals")
