import gzip
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from value_screener import xbrl
from value_screener.fundamentals import CompanyFacts, derive, revenue_cagr, snapshot

FIX = pathlib.Path(__file__).parent / "fixtures"


def facts(name):
    return xbrl.parse_companyfacts(json.load(gzip.open(FIX / f"sec_companyfacts_{name}.json.gz", "rt")))


def test_coca_cola_trailing_twelve_months_by_hand():
    # Coca-Cola's revenue, from its 10-Qs and 10-K (SEC company facts):
    #   nine months to October 2, 2026   39,232m (10-Q filed October 28, 2026)
    #   year 2025                        47,941m (10-K filed February 20, 2026)
    #   nine months to September 26, 2025 36,119m
    # TTM = 39,232 + 47,941 - 36,119 = 51,054m.
    s = snapshot(facts("ko"), "2026-12-18", quarterly=True)
    assert s.period_end == pd.Timestamp("2026-10-02") and s.basis == "TTM"
    assert s.current["revenue"] == pytest.approx(51_054e6)
    assert s.available == pd.Timestamp("2026-10-28")
    assert s.sources["shares_outstanding"].startswith("dei:")


def test_snapshots_use_only_what_was_filed_by_the_date():
    cf = CompanyFacts(facts("ko"), quarterly=True)
    # On September 1, 2026 the latest 10-Q was the one to July 3, 2026:
    # 25,852 + 47,941 - 23,664 = 50,129m.
    s = cf.snapshot("2026-09-01")
    assert s.period_end == pd.Timestamp("2026-07-03")
    assert s.current["revenue"] == pytest.approx(50_129e6)
    # On February 1, 2026 the 2025 10-K was not out yet (filed February 20).
    s = cf.snapshot("2026-02-01")
    assert s.period_end == pd.Timestamp("2025-09-26")
    assert pd.Timestamp("2025-12-31") not in s.revenue_history


def test_revenue_cagr_by_hand():
    # Apple: fiscal 2026 revenue 478,834m, fiscal 2023 383,285m:
    # (478,834 / 383,285) ^ (1/3) - 1 = 7.701%.
    s = snapshot(facts("aapl"), "2026-12-18", quarterly=True)
    assert s.current["revenue"] == pytest.approx(478_834e6)
    assert revenue_cagr(s.revenue_history, s.period_end, 3) == pytest.approx((478_834 / 383_285) ** (1 / 3) - 1)
    # Free cash flow: operating cash flow 145,097m less capex 9,041m.
    assert s.current["fcf"] == pytest.approx(145_097e6 - 9_041e6)
    assert np.isnan(revenue_cagr({}, s.period_end, 3))
    assert np.isnan(revenue_cagr({pd.Timestamp("2025-12-31"): 10.0, pd.Timestamp("2022-12-31"): -1.0},
                                 pd.Timestamp("2025-12-31"), 3))


def test_derive_fills_items_from_their_parts():
    v = {k: np.nan for k in ("revenue", "gross_profit", "cost_of_revenue", "total_assets", "current_assets",
                              "noncurrent_assets", "sga", "selling", "admin", "operating_income", "pretax_income",
                              "interest_expense", "debt_total", "short_borrowings", "debt_current", "debt_noncurrent",
                              "capex", "capex_intangibles", "cfo", "shares_weighted", "net_income", "eps_basic",
                              "shares_outstanding")}
    v.update(gross_profit=40.0, cost_of_revenue=60.0, current_assets=30.0, noncurrent_assets=70.0, selling=5.0,
             admin=7.0, pretax_income=18.0, interest_expense=2.0, debt_noncurrent=50.0, short_borrowings=10.0,
             capex=8.0, cfo=25.0, net_income=12.0, eps_basic=0.5)
    src = {}
    derive(v, src)
    assert v["revenue"] == 100.0 and v["total_assets"] == 100.0 and v["sga"] == 12.0
    assert v["ebit"] == 20.0                     # pre-tax income + interest
    assert v["debt"] == 60.0                     # non-current + short-term borrowings
    assert v["fcf"] == 17.0                      # 25 - 8
    assert v["shares_weighted"] == 24.0          # 12 / 0.5
    assert v["shares_outstanding"] == 24.0
    assert src["revenue"].startswith("derived")


def test_capex_needs_the_property_line():
    v = {"cfo": 25.0, "capex": np.nan, "capex_intangibles": 3.0}
    base = {k: np.nan for k in ("revenue", "gross_profit", "cost_of_revenue", "total_assets", "current_assets",
                                 "noncurrent_assets", "sga", "selling", "admin", "operating_income", "pretax_income",
                                 "interest_expense", "debt_total", "short_borrowings", "debt_current",
                                 "debt_noncurrent", "shares_weighted", "net_income", "eps_basic", "shares_outstanding")}
    base.update(v)
    derive(base, {})
    assert np.isnan(base["fcf"])


def test_a_change_of_reporting_currency_is_never_mixed():
    # Rentokil Initial reported in pounds until 2024 and in dollars from its
    # 2025 report (filings.xbrl.org, revenue from contracts with customers):
    #   2024 report, filed April 15, 2025: 2022 £3,714m, 2023 £5,375m, 2024 £5,436m
    #   2023 report, filed April 2, 2024:  2021 £2,957m
    #   2025 report, filed April 7, 2026:  2023 $6,385m, 2024 $6,617m, 2025 $6,908m
    from value_screener import panel
    with open(FIX / "esef_rentokil_revenue.tsv") as f:
        rows = panel.read_esef_lines(f)
    cf = CompanyFacts(rows.drop(columns=["lei", "report"]), quarterly=False)
    s = cf.snapshot("2026-12-18")
    assert s.currency == "USD" and s.period_end == pd.Timestamp("2025-12-31")
    assert s.current["revenue"] == pytest.approx(6_908e6)
    assert s.current["net_income"] == pytest.approx(470e6) and s.prior["net_income"] == pytest.approx(392e6)
    # Dollar years only: two years of growth, (6,908 / 6,385) ^ (1/2) - 1 = 4.01%.
    assert sorted(s.revenue_history) == [pd.Timestamp(f"{y}-12-31") for y in (2023, 2024, 2025)]
    assert np.isnan(revenue_cagr(s.revenue_history, s.period_end, 3))
    assert revenue_cagr(s.revenue_history, s.period_end, 2) == pytest.approx((6_908 / 6_385) ** 0.5 - 1)
    # Before the 2025 report, everything was in pounds: (5,436 / 2,957) ^ (1/3) - 1 = 22.50%.
    s = cf.snapshot("2025-12-01")
    assert s.currency == "GBP" and s.period_end == pd.Timestamp("2024-12-31")
    assert s.current["revenue"] == pytest.approx(5_436e6)
    assert revenue_cagr(s.revenue_history, s.period_end, 3) == pytest.approx((5_436 / 2_957) ** (1 / 3) - 1)


def test_a_capital_spending_line_is_not_taken_for_the_total():
    # SEC company facts (us-gaap), Delta Air Lines and Eli Lilly.
    from value_screener.fundamentals import partial_lines
    rows = pd.read_csv(FIX / "sec_capex_delta_lilly.tsv", sep="\t", parse_dates=["start", "end", "filed"])
    capex = [i for i in xbrl.ITEMS if i.name == "capex"][0]
    delta = rows[rows["cik"] == 27904].drop(columns=["cik"]).reset_index(drop=True)
    lilly = rows[rows["cik"] == 59478].drop(columns=["cik"]).reset_index(drop=True)
    # Delta's 2025 10-K: productive assets $4,499m, other productive assets
    # (ground property) $978m. "Other" is one line for Delta.
    assert partial_lines(delta, capex) == {"PaymentsToAcquireOtherProductiveAssets"}
    cf = CompanyFacts(delta, quarterly=True)
    # After its first 10-Q of 2026: 1,200 + 4,499 - 1,224 = 4,475m.
    s = cf.snapshot("2026-05-01")
    assert s.period_end == pd.Timestamp("2026-03-31")
    assert s.current["capex"] == pytest.approx(4_475e6)
    # From the second quarter Delta tags only the ground property line, so
    # its capital spending, and free cash flow, are unknown.
    s = cf.snapshot("2026-12-18")
    assert s.period_end == pd.Timestamp("2026-09-30")
    assert np.isnan(s.current["capex"]) and np.isnan(s.current["fcf"])
    # Lilly reports only "other property, plant and equipment", so it is the
    # total: TTM to September 30, 2026 is 8,437 + 7,841 - 5,294 = 10,984m,
    # and free cash flow (27,420 + 16,813 - 13,588) - 10,984 = 19,661m.
    assert partial_lines(lilly, capex) == set()
    s = CompanyFacts(lilly, quarterly=True).snapshot("2026-12-18")
    assert s.current["capex"] == pytest.approx(10_984e6)
    assert s.current["fcf"] == pytest.approx(19_661e6)
