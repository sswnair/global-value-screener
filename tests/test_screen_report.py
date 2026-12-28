import gzip
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

from value_screener import pipeline, report, returns as rt, universe, valuation, xbrl
from value_screener.screen import Links, Market, build_accounts, company_table, screen

FIX = pathlib.Path(__file__).parent / "fixtures"
SAMPLE = pathlib.Path(__file__).parents[1] / "data" / "sample"
CIKS = {"AAPL": 320193, "KO": 21344, "JPM": 19617, "XOM": 2115436}


@pytest.fixture(scope="module")
def run():
    """The screen on December 18, 2026 for Apple, Coca-Cola, JPMorgan and
    ExxonMobil, from their real filings, iShares' prices, and the sample's FX,
    yields and premiums."""
    funds = {f: universe.parse_feed((FIX / f"holdings_{f}_20261218.json").read_text(), f) for f in ("CSPX",)}
    lines = pipeline.lines_from_holdings(funds)
    links = Links(ticker_cik={k: v for k, v in CIKS.items()})
    table = company_table(lines, links)
    frames = []
    for name, cik in CIKS.items():
        f = xbrl.parse_companyfacts(json.load(gzip.open(FIX / f"sec_companyfacts_{name.lower()}.json.gz", "rt")))
        f.insert(0, "cik", cik)
        frames.append(f)
    accounts = build_accounts(pd.concat(frames, ignore_index=True), None)
    fx = pd.read_csv(SAMPLE / "fx.csv", index_col=0, parse_dates=True)
    ylds = pipeline.yields_from_frame(pd.read_csv(SAMPLE / "yields.csv"))
    erp = pd.read_csv(SAMPLE / "erp_by_month.csv", parse_dates=["month"])
    crp = pd.read_csv(SAMPLE / "country_risk.csv")
    rets = pd.read_csv(SAMPLE / "returns.csv.gz", index_col=0, parse_dates=True)
    apple_beta = rt.beta_on(rets["AAPL"], rets["CSPX.L"], "2026-12-18")
    market = Market(fx=fx, yields=ylds, monthly={c for c in ylds if c != "USD"}, erp=erp, crp=crp,
                    betas=pd.Series({"cik:320193": apple_beta}))
    out = screen(table, accounts, market, "2026-12-18").set_index("tickers")
    return out, apple_beta


def test_market_cap_is_price_times_the_cover_page_count(run):
    out, _ = run
    aapl = out.loc["AAPL"]
    # 337.76 dollars x 14,532,182,000 shares (cover page of Apple's 10-K).
    assert aapl["market_cap"] == pytest.approx(337.76 * 14_532_182_000)
    assert aapl["basis"] == "TTM" and aapl["excluded"] == ""


def test_banks_are_valued_on_earnings_and_book_only(run):
    out, _ = run
    jpm = out.loc["JPM"]
    assert jpm["financial"] and np.isnan(jpm["ebit_yield"]) and np.isnan(jpm["fcf_yield"])
    assert not out.loc["KO", "financial"]


def test_companies_without_facts_are_left_out_with_a_reason(run):
    out, _ = run
    # Alphabet and Berkshire have no CIK in these links, so no accounts (and
    # Alphabet's two share classes can't be joined).
    assert out.loc["GOOGL", "excluded"] == "no LEI or SEC filer to find its accounts"
    assert out.loc["BRK B", "excluded"] == "no LEI or SEC filer to find its accounts"


def test_a_new_registrant_without_a_year_of_figures_is_left_out(run):
    # ExxonMobil Holdings Corporation (CIK 2115436) became the listed parent
    # in 2026. By December 18 it had filed only 10-Qs, so there is no full
    # year to build trailing twelve months from: of the four yields only book
    # yield can be worked out, and a value score needs two.
    out, _ = run
    xom = out.loc["XOM"]
    assert np.isfinite(xom["book_yield"])
    assert np.isnan(xom["earnings_yield"]) and np.isnan(xom["ebit_yield"]) and np.isnan(xom["fcf_yield"])
    assert xom["excluded"] == "too few figures in the filings for a value score"
    assert np.isnan(xom["value_score"]) and not xom["pick"]


def test_value_yields_and_ranks(run):
    out, _ = run
    ko = out.loc["KO"]
    assert ko["earnings_yield"] == pytest.approx(ko["cur_net_income"] / ko["market_cap"])
    # Three companies in three sectors: each yield is ranked across the three.
    ranks = out.loc[["AAPL", "KO", "JPM"], "pct_earnings_yield"]
    assert sorted(ranks.tolist()) == pytest.approx([0.0, 0.5, 1.0])


def test_cost_of_equity_from_the_sample_inputs(run):
    out, beta = run
    aapl = out.loc["AAPL"]
    # rf: the 10-year Treasury on December 18, 2026; ERP: Damodaran's for
    # December 2026; the US country premium from his July 2026 table.
    assert aapl["rf"] == pytest.approx(0.0498)
    assert aapl["erp"] == pytest.approx(0.0397)
    assert aapl["ke"] == pytest.approx(0.0498 + valuation.blume(beta) * (0.0397 + aapl["crp"]))
    assert aapl["valuation_check"] in ("pass", "fail")
    # Coca-Cola has no beta in this run, so no DCF, and so it can't be a pick.
    assert out.loc["KO", "valuation_check"] == "n/a"
    assert out.loc["KO", "valuation_note"] == "no five-year beta"
    assert not out.loc["KO", "pick"]


def test_report_files_and_wording(run, tmp_path):
    out, _ = run
    frame = out.reset_index()
    summary = report.build(frame, {"holdings": "2026-12-18"}, None, tmp_path)
    for name in ("report.html", "screen.csv", "picks.csv", "coverage.csv", "summary.json"):
        assert (tmp_path / name).exists()
    page = (tmp_path / "report.html").read_text()
    assert "December 18, 2026" in page and "\u2014" not in page and "\u2013" not in page
    assert summary["companies"] == len(frame)
    # The numbers the website reads: three companies in the S&P 500 sample,
    # all scored or left out for a stated reason, and no Europe.
    cov = summary["coverage"]["S&P 500"]
    assert cov["companies"] == int(frame["in_cspx"].sum())
    assert cov["scored"] == int((frame.loc[frame["in_cspx"], "excluded"] == "").sum())
    us = summary["regions"]["US"]
    assert us["scored"] >= us["cheap"] >= us["sound"] >= us["picks"] >= us["growth_checked"]
    assert summary["regions"]["Europe"]["scored"] == 0
    assert json.loads((tmp_path / "summary.json").read_text())["regions"]["US"] == us


def test_display_names():
    assert report.display_name("CVS HEALTH CORP") == "CVS Health"
    assert report.display_name("DELTA AIR LINES INC") == "Delta Air Lines"
    assert report.display_name("SAINSBURY(J) PLC") == "Sainsbury(J)"
    assert report.display_name("COGNIZANT TECHNOLOGY SOLUTIONS CLA") == "Cognizant Technology Solutions"
    assert report.display_name("MERCEDES-BENZ GROUP N AG") == "Mercedes-Benz Group"
    assert report.display_name("PAN AFRICAN RESOURCES PLC") == "Pan African Resources"


def test_growth_beyond_the_scale_is_drawn_at_the_edge():
    # December 18, 2026: Nvidia's revenue has doubled each year, and the large caps' chart ends at 40%.
    rows = pd.DataFrame({"tickers": ["NVDA", "CMCSA"], "implied_growth": [0.141, -0.133], "revenue_cagr": [1.000, 0.006],
                         "pick": [False, True]})
    assert "(1 beyond the scale, drawn at the edge)" in report.growth_chart(rows, "Growth")
    assert "beyond the scale" not in report.growth_chart(rows.iloc[1:], "Growth")
