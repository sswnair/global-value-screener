"""Yahoo Finance's accounts, for companies whose filings can't be used.

Yahoo's data can't be passed on, so the figures here are from the companies'
own results for 2025, under the names Yahoo gives them. They are in millions,
except those per share."""

import datetime as dt
import pathlib
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from value_screener import pipeline, report, sources, yahoo
from value_screener.fundamentals import CompanyFacts
from value_screener.screen import Links, Market, company_table, screen

SAMPLE = pathlib.Path(__file__).parents[1] / "data" / "sample"
NESTLE = {
    "2025-12-31": {"TotalRevenue": 89_490, "NetIncome": 9_033, "BasicEPS": 3.51, "StockholdersEquity": 32_810, "TotalAssets": 127_151,
                   "TotalDebt": 57_852, "LongTermDebt": 46_246},
    "2024-12-31": {"TotalRevenue": 91_354, "NetIncome": 10_884, "BasicEPS": 4.19, "StockholdersEquity": 35_917, "TotalAssets": 139_264},
}
# Earnings are per participation certificate, which is a tenth of a registered
# share. The year-end count is in registered shares, the average in certificates.
LINDT = {"2025-12-31": {"NetIncome": 727.2, "BasicEPS": 316.4, "BasicAverageShares": 727.2 / 316.4, "OrdinarySharesNumber": 0.229955,
                        "StockholdersEquity": 4_957, "TotalAssets": 9_099}}


def figures(symbol, years, currency="CHF", seen="2026-12-28"):
    """The shape yahoo.read() gives."""
    return pd.DataFrame([(symbol, name, pd.Timestamp(end), currency, value * (1.0 if name == "BasicEPS" else 1e6), pd.Timestamp(seen))
                         for end, lines in years.items() for name, value in lines.items()],
                        columns=["symbol", "name", "end", "currency", "value", "seen"])


def on(day, *args, **kwargs):
    return CompanyFacts(yahoo.to_facts(figures(*args, **kwargs)), quarterly=False).snapshot(day)


def test_a_year_is_public_after_four_months_or_when_first_seen():
    assert on("2026-04-29", "NESN.SW", NESTLE).period_end == pd.Timestamp("2024-12-31")
    snap = on("2026-04-30", "NESN.SW", NESTLE)          # 120 days after the year end
    assert snap.period_end == pd.Timestamp("2025-12-31") and snap.currency == "CHF" and snap.basis == "FY"
    assert snap.current["revenue"] == 89_490e6 and snap.prior["net_income"] == 10_884e6
    assert on("2026-03-02", "NESN.SW", NESTLE, seen="2026-03-02").period_end == pd.Timestamp("2025-12-31")
    # Without a share count, net income / earnings per share: 9,033m / 3.51.
    assert snap.current["shares_outstanding"] == pytest.approx(2_573.5e6, rel=1e-4)
    assert snap.current["debt"] == 57_852e6 and snap.current["debt_noncurrent"] == 46_246e6


def test_debt_without_leases():
    def debt(**lines):
        year = NESTLE["2025-12-31"] | {"LongTermDebt": np.nan} | lines
        return on("2026-12-28", "X", {"2025-12-31": year}).current["debt"]
    # Marks & Spencer, March 28, 2026: 3,419.4 of borrowings and leases, 2,750.0 of them leases.
    assert debt(TotalDebt=3_419.4, CapitalLeaseObligations=2_750.0) == pytest.approx(669.4e6)
    # Yahoo's total for Orange is its leases, though it also owes 35bn on bonds and loans: no figure rather than none.
    assert np.isnan(debt(TotalDebt=7_366.0, CapitalLeaseObligations=7_366.0))
    # For Carrefour the total is wrong in the same way, but the two parts are there: 7,044 + 3,289.
    assert debt(TotalDebt=5_259.0, CapitalLeaseObligations=5_259.0, LongTermDebt=7_044.0, CurrentDebt=3_289.0) == pytest.approx(10_333e6)


def test_share_counts_in_another_class_of_share_are_not_used():
    lindt = on("2026-12-28", "LISP.SW", LINDT)
    assert lindt.current["shares_outstanding"] == pytest.approx(2.2983e6, rel=1e-4)
    # Nestlé's two counts are in the same share, so the one at the year end is used.
    nestle = {"2025-12-31": NESTLE["2025-12-31"] | {"BasicAverageShares": 2_573, "OrdinarySharesNumber": 2_572.2}}
    assert on("2026-12-28", "NESN.SW", nestle).current["shares_outstanding"] == pytest.approx(2_572.2e6)


def test_equity_certificates_own_part_of_a_savings_bank():
    # SpareBank 1 Nord-Norge, 2025: 3,421m kroner of profit and 15.29 for each of its 100.4m certificates,
    # which are entitled to 45% of it. At 223.7m certificates they would own the whole bank.
    bank = {"2025-12-31": {"NetIncome": 3_421, "BasicEPS": 15.29, "BasicAverageShares": 100.398, "OrdinarySharesNumber": 100.398,
                           "StockholdersEquity": 20_521, "TotalAssets": 144_303}}
    facts = yahoo.to_facts(figures("NONG.OL", bank, "NOK"), certificates=True)
    assert CompanyFacts(facts, quarterly=False).snapshot("2026-12-28").current["shares_outstanding"] == pytest.approx(223.74e6, rel=1e-4)


def test_a_year_with_only_a_few_figures_waits():
    # A new year first comes with revenue and earnings per share alone.
    years = NESTLE | {"2026-12-31": {"TotalRevenue": 90_000, "BasicEPS": 3.6}}
    assert on("2027-06-01", "NESN.SW", years).period_end == pd.Timestamp("2025-12-31")


# -- the download -------------------------------------------------------------------

def test_the_cache_is_read_again_after_a_month(tmp_path, monkeypatch):
    asked, latest = [], {"2025-12-31": NESTLE["2025-12-31"]}

    def answer(symbol, names):
        asked.append(symbol)
        return [(name, end, "CHF", value) for end, lines in latest.items() for name, value in lines.items()]

    monkeypatch.setattr(sources, "yahoo_accounts", answer)
    monkeypatch.setattr(sources, "Pace", lambda gap: SimpleNamespace(wait=lambda: None))
    folder = tmp_path / "accounts"
    for day in (dt.date(2026, 12, 28), dt.date(2027, 1, 26), dt.date(2027, 1, 27)):
        yahoo.update(folder, ["NESN.SW", "NESN.SW"], day, log=lambda m: None)
        latest = NESTLE                                 # 2024 turns up in the second answer
    assert asked == ["NESN.SW", "NESN.SW"]              # not on January 26, 29 days after the first
    seen = yahoo.read(folder).groupby("end")["seen"].first()
    assert seen[pd.Timestamp("2025-12-31")] == pd.Timestamp("2026-12-28") and seen[pd.Timestamp("2024-12-31")] == pd.Timestamp("2027-01-27")
    assert yahoo.freshness(folder) == {"yahoo_accounts": "2027-01-27"}
    assert yahoo.freshness(tmp_path / "none") == {} and yahoo.read(tmp_path / "none").empty


def test_a_run_reads_only_some_of_the_old_accounts_again(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "yahoo_accounts", lambda symbol, names: asked.append(symbol) or [("NetIncome", "2025-12-31", "CHF", 9_033e6)])
    monkeypatch.setattr(sources, "Pace", lambda gap: SimpleNamespace(wait=lambda: None))
    monkeypatch.setattr(yahoo, "AGAIN", 2)
    first = ["NESN.SW", "ROG.SW", "NOVN.SW"]
    yahoo.update(tmp_path, first, dt.date(2026, 12, 28), log=lambda m: None)
    yahoo.update(tmp_path, ["ZURN.SW"] + first, dt.date(2027, 2, 1), log=lambda m: None)
    yahoo.update(tmp_path, ["ZURN.SW"] + first, dt.date(2027, 2, 2), log=lambda m: None)
    assert asked == first + ["ZURN.SW", "NESN.SW", "ROG.SW"] + ["NOVN.SW"]


def test_the_download_stops_when_yahoo_turns_it_away(tmp_path, monkeypatch):
    asked, log = [], []

    def refuse(symbol, names):
        asked.append(symbol)
        raise RuntimeError("Too Many Requests")

    monkeypatch.setattr(sources, "yahoo_accounts", refuse)
    monkeypatch.setattr(sources, "Pace", lambda gap: SimpleNamespace(wait=lambda: None))
    yahoo.update(tmp_path, [f"S{i}.SW" for i in range(9)], dt.date(2026, 12, 28), log.append)
    assert len(asked) == yahoo.FAILURES and log[-1].endswith("9 left for the next run")


def test_yahoo_s_answer(monkeypatch):
    def point(value, day="2025-12-31"):
        return {"asOfDate": day, "currencyCode": "CHF", "reportedValue": {"raw": value}}
    answer = {"timeseries": {"result": [
        {"meta": {}, "timestamp": [1], "annualNetIncome": [None, point(9_033e6)]},
        {"meta": {}, "annualTotalRevenue": [point(89_490e6)]},
        {"meta": {}, "EQ2CG_12M": [point(1.0), point(91_354e6, "2024-12-31")]},    # another name for revenue: only fills gaps
        {"meta": {}, "annualBasicEPS": [{"asOfDate": "2025-12-31", "currencyCode": "CHF", "reportedValue": {}}]},
    ]}}
    asked = []
    data = SimpleNamespace(YfData=lambda: SimpleNamespace(get_raw_json=lambda url: asked.append(url) or answer))
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(data=data))
    monkeypatch.setitem(sys.modules, "yfinance.data", data)
    assert sources.yahoo_accounts("NESN.SW", ["NetIncome", "TotalRevenue", "BasicEPS"]) == [
        ("NetIncome", "2025-12-31", "CHF", 9_033e6), ("TotalRevenue", "2024-12-31", "CHF", 91_354e6),
        ("TotalRevenue", "2025-12-31", "CHF", 89_490e6)]
    assert "/NESN.SW?symbol=NESN.SW&type=annualNetIncome,annualTotalRevenue,annualBasicEPS,EQ2CG_12M" in asked[0]


# -- the screen ------------------------------------------------------------------------

@pytest.fixture(scope="module")
def swiss():
    """Nestlé, Lindt and UBS in the STOXX Europe 600 fund on December 18, 2026, and the market data of that day."""
    lines = pd.read_csv(SAMPLE / "holdings.csv", dtype={"date": str})
    lines = lines[lines["ticker"].isin(["NESN", "LISP", "UBSG"]) & (lines["fund"] == "EXSA")]
    yields = pipeline.yields_from_frame(pd.read_csv(SAMPLE / "yields.csv"))
    market = Market(fx=pd.read_csv(SAMPLE / "fx.csv", index_col=0, parse_dates=True), yields=yields,
                    monthly={c for c in yields if c != "USD"}, crp=pd.read_csv(SAMPLE / "country_risk.csv"),
                    erp=pd.read_csv(SAMPLE / "erp_by_month.csv", parse_dates=["month"]))
    leis = {"CH0038863350": "KY37LUS27QQX7BB93L28", "CH0010570767": "529900D9YOPRXQCQ8Z27"}
    return company_table(lines, Links(isin_lei=leis)), market


def test_companies_the_filings_leave_out(swiss, tmp_path):
    table, market = swiss
    first = screen(table, {}, market, "2026-12-18")
    assert set(first["excluded"]) == {"no annual report on filings.xbrl.org", "no LEI or SEC filer to find its accounts"}
    assert yahoo.symbols(yahoo.left_out(first), ["NESN.SW", "LISP.SW"]) == ["NESN.SW", "UBSG.SW", "LISP.SW"]
    # UBS's accounts here are three years old, so it stays out for the first reason.
    old = {"2022-12-31": {"NetIncome": 7_630, "StockholdersEquity": 56_876, "TotalAssets": 1_104_364, "OrdinarySharesNumber": 3_108}}
    rows = pd.concat([figures("NESN.SW", NESTLE), figures("LISP.SW", LINDT), figures("UBSG.SW", old, "USD")])
    out = yahoo.screen_with(table, {}, market, "2026-12-18", rows)
    by = out.set_index("ticker")
    assert by["source"].to_dict() == {"NESN": "Yahoo", "UBSG": "", "LISP": "Yahoo"}
    assert by.loc["UBSG", "excluded"] == "no LEI or SEC filer to find its accounts" and pd.isna(by.loc["UBSG", "period_end"])
    # Nestlé: 91.68 euros x 2,573.5m shares, in francs; 9,033m of profit.
    franc = market.fx.loc[:"2026-12-18", "CHF"].dropna().iloc[-1]
    assert by.loc["NESN", "earnings_yield"] == pytest.approx(9_033e6 / (91.68 * franc * 9_033e6 / 3.51))
    assert by["value_score"].notna().tolist() == [True, False, True]
    assert yahoo.screen_with(table, {}, market, "2026-12-18", None)["excluded"].tolist() == first["excluded"].tolist()
    # The report marks them and counts them.
    summary = report.build(out.assign(pick=out["ticker"] == "NESN", f_score=5, f_signals=9), {"yahoo_accounts": "2026-12-28"}, None, tmp_path)
    page = (tmp_path / "report.html").read_text()
    assert summary["from_yahoo"] == summary["coverage"]["STOXX Europe 600"]["from_yahoo"] == 2 and summary["coverage"]["S&P 500"]["from_yahoo"] == 0
    assert "Nestle*" in page and report.YAHOO_NOTE in page and "Scored on Yahoo Finance&#x27;s accounts" in page
    assert "Yahoo Finance accounts, last read" in page


def test_companies_whose_debt_is_in_doubt(swiss):
    table, market = swiss
    table = table[table["ticker"] == "NESN"]

    def accounts(**lines):
        year = NESTLE["2025-12-31"] | {"CurrentAssets": 31_969, "InterestExpense": 1_823, "TotalOperatingIncomeAsReported": 12_277,
                                       "OperatingCashFlow": 15_904, "CapitalExpenditure": -4_911} | lines
        return {"2025-12-31": year}

    # Filings that show no borrowings, and Yahoo's accounts that do.
    key = table["key"].iloc[0]
    filed = {key: CompanyFacts(yahoo.to_facts(figures("NESN.SW", accounts(TotalDebt=np.nan, LongTermDebt=np.nan))), quarterly=False)}
    alone = screen(table, filed, market, "2026-12-18").iloc[0]
    assert alone["excluded"] == "" and alone["debt_note"] and np.isnan(alone["enterprise_value"])
    better = yahoo.screen_with(table, filed, market, "2026-12-18", figures("NESN.SW", accounts())).iloc[0]
    assert better["source"] == "Yahoo" and not better["debt_note"] and better["cur_debt"] == 57_852e6
    # When Yahoo doesn't show the borrowings either, the filings stay.
    none = figures("NESN.SW", accounts(TotalDebt=np.nan, LongTermDebt=np.nan))
    same = yahoo.screen_with(table, filed, market, "2026-12-18", none).iloc[0]
    assert same["source"] == "ESEF" and same["debt_note"]
