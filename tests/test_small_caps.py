"""The small cap screen: its members, its downloads and its rules."""

import datetime as dt
import gzip
import io
import json
import pathlib
import urllib.error
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from value_screener import panel, pipeline, report, small, sources, universe, xbrl
from value_screener.fundamentals import CompanyFacts, revenue_cagr, small_cap_debt
from value_screener.screen import DEBT_NOTE, Links, Market, build_accounts, company_table, debt_in_doubt, screen

FIX = pathlib.Path(__file__).parent / "fixtures"
SAMPLE = pathlib.Path(__file__).parents[1] / "data" / "sample"
TODAY = dt.date(2026, 12, 27)


@pytest.fixture
def folder(tmp_path):
    """A cache with a few lines of the real fund files of December 24, 2026."""
    holdings = tmp_path / "small" / "holdings"
    holdings.mkdir(parents=True)
    for path in FIX.glob("holdings_*_20261224.*"):
        (holdings / path.name.removeprefix("holdings_")).write_bytes(path.read_bytes())
    return tmp_path / "small"


def reference(**symbols):
    return pd.DataFrame([{"isin": i, "name": "", "lei": "", "legal_name": "", "yahoo": s} for i, s in symbols.items()],
                        columns=small.REFERENCE_COLUMNS)


# -- members -----------------------------------------------------------------

def test_the_us_site_names_the_currency_differently():
    h = universe.parse_feed((FIX / "holdings_IWM_20261224.json").read_text(), "IWM")
    eat = h.frame.set_index("ticker").loc["EAT"]
    assert h.as_of == pd.Timestamp("2026-12-24")
    assert eat["currency"] == "USD" and eat["price"] == 219.72 and eat["weight"] == pytest.approx(0.32774)
    assert "portfolioId=239710" in universe.feed_url(239710, site="us") and "targetSite=us-ishares" in universe.feed_url(239710, site="us")
    assert "targetSite=ch" in universe.feed_url(348766)


def test_what_takeovers_leave_in_the_fund_is_not_a_member():
    frame = universe.parse_feed((FIX / "holdings_IWM_20261224.json").read_text(), "IWM").frame
    kept = set(universe.drop_leftovers(frame)["ticker"])
    # Inhibrx's contingent value right and Enovix's warrants go. CVR Energy
    # is a refiner, and International Bancshares trades on the Texas Stock
    # Exchange (TXE).
    assert kept == {"CTRE", "EAT", "XTSLA", "RUSHA", "RUSHB", "HP", "IBOC", "CVI", "ENVX"}
    assert universe.yahoo_symbol("IBOC", "TXE") == "IBOC"


def test_the_ftse_smallcap_is_what_is_left_of_the_all_share():
    as_of, stocks = universe.parse_all_share((FIX / "holdings_SPYF_20261224.xlsx").read_bytes())
    assert as_of == pd.Timestamp("2026-12-24") and len(stocks) == 9
    mears = stocks.set_index("isin").loc["GB0005630420"]
    # 27,141 Mears shares worth 120,641.75 pounds: 4.445 each.
    assert mears["price"] == pytest.approx(4.445) and mears["currency"] == "GBP"
    # FTSE Russell's industries are renamed to the GICS sectors iShares uses.
    assert stocks.set_index("isin").loc["GB0008711763", "sector"] == "Information Technology"
    ftse_350 = {"GB00BP6MXD84", "GB00BLDYK618", "GB00BGDT3G23", "GB0001990497"}   # Shell, Scottish Mortgage, Rightmove, City of London
    left = universe.ftse_small_cap(stocks, ftse_350)
    # JPMorgan UK Small Cap Growth & Income is an investment trust.
    assert list(left["name"]) == ["Sabre Insurance Group Plc", "Mears Group PLC", "TT Electronics plc", "Vistry Group PLC"]


def test_members_come_from_five_fund_files(folder):
    m = small.read_members(folder, reference(GB0005630420="MER.L", GB00BYWVDP49="SBRE.L"))
    assert m.as_of == pd.Timestamp("2026-12-24")
    assert m.lines.groupby("fund").size().to_dict() == {"ESCE": 7, "IWM": 8, "SPYF": 4}
    # JPMorgan UK Small Cap Growth & Income is in neither iShares fund. City of
    # London Investment Trust is in the FTSE 250 one, filed under "Other".
    assert m.trusts == 1
    uk = m.lines[m.lines["fund"] == "SPYF"].set_index("isin")
    assert uk.loc["GB0005630420", "ticker"] == "MER" and uk.loc["GB0008711763", "ticker"] == ""
    assert universe.yahoo_candidates("MER", uk.loc["GB0005630420", "exchange"]) == ["MER.L"]
    assert universe.yahoo_candidates("", uk.loc["GB0005630420", "exchange"]) == []


def test_each_index_is_a_region_of_its_own(folder):
    lines = small.read_members(folder, reference()).lines
    links = Links(ticker_cik={"RUSHA": 1012019, "RUSHB": 1012019}, foreign_cik={"GB00BZ3CNK81": 1655891},
                  isin_lei={"GB0001859296": "2138001KOWN7CG9SLK53"})
    t = company_table(lines, links)
    rush = t[t["key"] == "cik:1012019"].iloc[0]
    # Rush Enterprises' two classes: 0.14322 + 0.02377 = 0.16699. The larger gives the price.
    assert rush["weight_iwm"] == pytest.approx(0.16699) and rush["price"] == 43.83 and rush["region"] == "US"
    # TORM files with the SEC; iShares' price for it is in euros.
    torm = t[t["key"] == "cik:1655891"].iloc[0]
    assert torm["region"] == "Europe" and torm["price_currency"] == "EUR" and torm["currency"] == "DKK"
    # Vistry is in the FTSE SmallCap and the MSCI Europe Small Cap: one company in each.
    vistry = t[t["key"] == "lei:2138001KOWN7CG9SLK53"].set_index("region")
    assert set(vistry.index) == {"UK", "Europe"}
    assert vistry.loc["UK", "price_currency"] == "GBP" and vistry.loc["Europe", "price"] == 0.59
    assert t.loc[t["ticker"] == "SERN", "rights"].item() and not t.loc[t["ticker"] == "CVI", "rights"].item()


# -- SEC filings ---------------------------------------------------------------

MASTER = """Description:           Daily Index of EDGAR Dissemination Feed

CIK|Company Name|Form Type|Date Filed|File Name
--------------------------------------------------------------------------------
19617|JPMORGAN CHASE & CO|10-Q|20261103|edgar/data/19617/0001628280-26-069523.txt
320193|Apple Inc.|10-K|20261103|edgar/data/320193/0000320193-26-000026.txt
19617|JPMORGAN CHASE & CO|DEF 14A|20260406|edgar/data/19617/0000019617-26-000096.txt
2115436|ExxonMobil Holdings Corporation|424B2|20260925|edgar/data/2115436/0001193125-26-401391.txt
"""


def test_the_daily_index_gives_the_companies_with_new_accounts():
    assert sources.parse_master_index(MASTER) == {19617, 320193}


def test_index_days_skip_a_quarter_that_has_not_started(monkeypatch):
    def get(url, headers=None):
        if "2027/QTR1" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        names = ["form.20261230.idx", "master.20261223.idx", "master.20261230.idx", "master.20261231.idx"]
        return json.dumps({"directory": {"item": [{"name": n} for n in names]}}).encode()
    monkeypatch.setattr(sources, "get", get)
    monkeypatch.setenv("SEC_USER_AGENT", "Jane Doe jane@example.com")
    assert sources.sec_index_days(dt.date(2026, 12, 28), dt.date(2027, 1, 2)) == [dt.date(2026, 12, 30), dt.date(2026, 12, 31)]


def test_only_companies_that_have_filed_are_fetched_again(tmp_path, monkeypatch):
    names = {320193: "aapl", 21344: "ko", 19617: "jpm"}
    asked = []

    def facts(cik):
        asked.append(cik)
        if cik not in names:
            raise urllib.error.HTTPError("", 404, "Not Found", {}, None)
        return json.load(gzip.open(FIX / f"sec_companyfacts_{names[cik]}.json.gz", "rt"))
    monkeypatch.setattr(sources, "sec_companyfacts", facts)
    folder, members = tmp_path / "small", {320193, 21344, 19617, 1074769}
    small.update_sec(folder, tmp_path, members, TODAY, log=lambda m: None)
    assert sorted(asked) == [19617, 21344, 320193, 1074769]
    stored = small.read_sec(folder, tmp_path)
    assert set(stored["cik"]) == set(names) and stored["end"].min() >= pd.Timestamp("2021-12-27")
    state = json.loads((folder / "sec_state.json").read_text())
    assert state == {"read_to": "2026-12-26", "no_facts": [1074769]}
    # The next day only Coca-Cola and a company outside the funds have filed.
    asked.clear()
    seen = []
    monkeypatch.setattr(sources, "sec_index_days", lambda a, b: seen.append((a, b)) or [dt.date(2026, 12, 28)])
    monkeypatch.setattr(sources, "sec_filers", lambda day: {21344, 2115436})
    small.update_sec(folder, tmp_path, members, dt.date(2026, 12, 28), log=lambda m: None)
    assert asked == [21344] and seen == [(dt.date(2026, 12, 23), dt.date(2026, 12, 28))]
    again = small.read_sec(folder, tmp_path)
    assert len(again) == len(stored) and set(again["cik"]) == set(names)
    assert json.loads((folder / "sec_state.json").read_text())["read_to"] == "2026-12-28"
    # By mid March a newer quarter is overdue for all three, so they are asked
    # for even though the index shows nothing: the SEC's facts can lag.
    asked.clear()
    monkeypatch.setattr(sources, "sec_filers", lambda day: set())
    small.update_sec(folder, tmp_path, members, dt.date(2027, 3, 15), log=lambda m: None)
    assert sorted(asked) == [19617, 21344, 320193]


# -- ESEF reports ----------------------------------------------------------------

# Rows of filings.xbrl.org's yearly indexes, December 22, 2026: EDP (Portugal),
# which filed some years more than once, and a Polish company whose last
# report there is for 2022.
EDP, POLISH, RUBIS = "529900CLC3WDMGI9VH80", "2594007UY43JEUOLID52", "969500MGFIKUGLTC9742"
INDEX = [
    [EDP, "2023-12-31", "PT", None, "2024-07-09 15:33:27", f"/{EDP}/2023-12-31/ESEF/PT/0/000226-2023-12-31.json", 0, ""],
    [EDP, "2023-12-31", "PT", "2024-03-11 07:47:00", "2026-10-22 11:46:37", f"/{EDP}/2023-12-31/ESEF/PT/1/000226-2023-12-31.json", 0, ""],
    [EDP, "2024-12-31", "PT", "2025-03-14 17:41:00", "2026-10-22 14:59:30", f"/{EDP}/2024-12-31/ESEF/PT/1/000226-2024-12-31.json", 0, ""],
    [EDP, "2025-12-31", "PT", "2026-03-05 18:35:00", "2026-10-22 15:03:58", None, 0, ""],
    [EDP, "2025-12-31", "PT", "2026-10-09 16:10:00", "2026-10-22 15:10:04", f"/{EDP}/2025-12-31/ESEF/PT/2/{EDP}-2025-12-31.json", 0, ""],
    [POLISH, "2021-12-31", "PL", None, "2022-04-21 00:00:00", f"/{POLISH}/2021-12-31/ESEF/PL/0/bft_2021-12-31_pl.json", 0, ""],
    [POLISH, "2022-12-31", "PL", None, "2023-05-02 12:28:05", f"/{POLISH}/2022-12-31/ESEF/PL/0/bft_2022-12-31_pl.json", 0, ""],
    [RUBIS, "2023-12-31", "FR", None, "2024-05-01 15:36:24", f"/{RUBIS}/2023-12-31/ESEF/FR/0/rubis-2023-12-31-fr.json", 0, ""],
    [RUBIS, "2024-12-31", "FR", "2025-04-28 15:04:10", "2025-04-29 15:25:42", f"/{RUBIS}/2024-12-31/ESEF/FR/0/rubis-2024-12-31-fr.json", 3, ""],
    [RUBIS, "2026-12-31", "FR", "2026-04-28 09:25:55", "2026-04-29 11:10:30", f"/{RUBIS}/2026-12-31/ESEF/FR/0/rubis-2025-12-31-1-fr.json", 0, ""],
]


def test_two_reports_give_four_years():
    # The 2025 report has 2025 and 2024, and the 2023 report 2023 and 2022, so
    # the three-year growth to 2025 needs no more. Of two 2023 filings the
    # one with a publication date is used.
    todo = small.reports_wanted(INDEX, {EDP, POLISH}, set(), set(), TODAY)
    assert [(p, lei, end, filed) for p, lei, end, _, filed in todo] == [
        (0, EDP, "2025-12-31", "2026-10-09"), (1, EDP, "2023-12-31", "2024-03-11"), (2, POLISH, "2022-12-31", "2023-05-02")]
    assert todo[1][3].endswith("/PT/1/000226-2023-12-31.json")
    # What is stored already, and companies outside the funds, are left alone.
    have = {(EDP, "2025-12-31"), (EDP, "2023-12-31")}
    assert small.reports_wanted(INDEX, {EDP}, have, have, TODAY) == []
    # When the next report comes, the stored 2023 one still has revenue three
    # years before it, so the 2024 report isn't needed.
    later = INDEX + [[EDP, "2026-12-31", "PT", "2027-03-05 18:00:00", None, "/new.json", 0, ""]]
    assert [t[2] for t in small.reports_wanted(later, {EDP}, have, have, dt.date(2027, 3, 8))] == ["2026-12-31"]
    # Without a 2023 report, the 2022 one gives the first year of growth.
    older = [r for r in INDEX if r[1] != "2023-12-31"] + [[EDP, "2022-12-31", "PT", None, "2023-09-05 13:37:18", "/2022.json", 0, ""]]
    assert [t[2] for t in small.reports_wanted(older, {EDP}, set(), set(), TODAY)] == ["2025-12-31", "2022-12-31"]


def test_the_list_of_reports_is_kept(tmp_path, monkeypatch):
    row = [EDP, "2024-12-31", "PT", "2025-03-14 17:41:00", "2026-10-22 14:59:30", f"/{EDP}/2024-12-31/ESEF/PT/1/000226-2024-12-31.json", 0,
           f"{EDP}-2024-12-31-ESEF-PT-1"]
    names = ("period_end", "country", "published", "date_added", "json_url", "error_count", "fxo_id")
    listed = json.dumps({"data": [{"attributes": dict(zip(names, row[1:]))}]}).encode()
    when, asked, replies = "Thu, 17 Dec 2026 19:37:01 GMT", [], []

    def get(url, headers, timeout, pause, answer):
        asked.append(headers.get("If-Modified-Since"))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        answer["Last-Modified"] = when
        return reply
    monkeypatch.setattr(sources, "get", get)
    replies += [listed, urllib.error.HTTPError("", 304, "Not Modified", {}, None), RuntimeError("did not answer after 3 tries")]
    assert [sources.filings_index(2024, tmp_path) for _ in range(3)] == [[row]] * 3
    assert asked == [None, when, when]
    # A year without filings yet is an empty list, but a site that is down is an error.
    replies += [urllib.error.HTTPError("", 404, "Not Found", {}, None), RuntimeError("did not answer after 3 tries")]
    assert sources.filings_index(2027, tmp_path) == []
    with pytest.raises(RuntimeError):
        sources.filings_index(2027, tmp_path)


def test_file_names_with_spaces_are_encoded(monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "get", lambda url, *args, **kwargs: asked.append(url) or b'{"facts": {}}')
    sources.xbrl_json("/5493008JPA4HYMH1HX51/2024-12-31/ESEF/LU/0/SES Annual report -2024-12-31-0-en.json")
    assert asked == ["https://filings.xbrl.org/5493008JPA4HYMH1HX51/2024-12-31/ESEF/LU/0/SES%20Annual%20report%20-2024-12-31-0-en.json"]


def test_a_change_of_year_end_is_followed():
    # Gimv moved its year end from March to December in 2025, with a report for the nine months between.
    gimv = "549300UFHGFY5IOON989"
    rows = [[gimv, end, "BE", None, added, f"/{end}.json", 0, ""] for end, added in (
        ("2022-03-31", "2022-05-31"), ("2024-03-31", "2024-05-28"), ("2025-03-31", "2025-08-22"), ("2025-12-31", "2026-03-30"),
        ("2026-12-31", "2027-03-29"))]
    march = {(gimv, "2024-03-31"), (gimv, "2025-03-31")}
    have = march | {(gimv, "2025-12-31")}
    assert small.reports_wanted(rows[:4], {gimv}, have, march, TODAY) == []
    assert [t[2] for t in small.reports_wanted(rows, {gimv}, have, march, dt.date(2027, 3, 30))] == ["2026-12-31"]


def test_a_report_listed_under_a_later_year_is_the_year_its_file_names():
    # Rubis filed its 2025 report in April 2026, and the index has it under December 2026.
    todo = small.reports_wanted(INDEX, {RUBIS}, set(), set(), TODAY)
    assert [(lei, end, filed) for _, lei, end, _, filed in todo] == [
        (RUBIS, "2025-12-31", "2026-04-28"), (RUBIS, "2023-12-31", "2024-05-01")]


def test_interim_reports_are_passed_over(tmp_path, monkeypatch):
    # DFDS files every quarter in XBRL. These are some of its period ends on
    # filings.xbrl.org's indexes of December 27, 2026.
    dfds = "549300JZVW1Y1UZ5UK38"
    ends = ["2022-12-31", "2023-12-31", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    rows = [[dfds, e, "DK", None, str(pd.Timestamp(e) + pd.Timedelta(days=60)), f"/{e}", 0, ""] for e in ends]
    monkeypatch.setattr(sources, "filings_index", lambda year, folder=None: [r for r in rows if r[1].startswith(str(year))])
    asked = []

    def report(path):
        # An annual report has two years. DFDS's quarterly reports have the
        # year to date, the last twelve months and the last full year.
        asked.append(path[1:])
        after = pd.Timestamp(path[1:]) + pd.Timedelta(days=1)
        year = after - pd.DateOffset(years=1)
        if after.month == 1:
            spans = [(year, after), (year - pd.DateOffset(years=1), year)]
        else:
            spans = [(after.replace(month=1), after), (year, after), (year.replace(month=1), after.replace(month=1))]
        same = {"concept": "ifrs-full:Revenue", "unit": "iso4217:DKK", "entity": "x"}
        return {"facts": {str(i): {"value": "100", "dimensions": {**same, "period": f"{a.isoformat()}/{b.isoformat()}"}}
                          for i, (a, b) in enumerate(spans)}}
    monkeypatch.setattr(sources, "xbrl_json", report)
    monkeypatch.setattr(small, "read_esef", lambda cache, data: panel.read_esef_lines(io.StringIO("".join(
        p.read_text() for p in sorted((tmp_path / "small" / "esef").glob("*.tsv"))) or "none\tx\t2026-01-01\tnone\tx\tx\t\t0\n")))
    small.update_esef(tmp_path, tmp_path, {dfds}, TODAY, log=lambda m: None)
    # Back from the latest to the 2025 annual report, then the one two years before it.
    assert asked == ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2023-12-31"]
    asked.clear()
    small.update_esef(tmp_path, tmp_path, {dfds}, TODAY, log=lambda m: None)
    assert asked == []
    # The next quarter is known to be an interim report from its month.
    rows.append([dfds, "2027-03-31", "DK", None, "2027-05-05", "/2027-03-31", 0, ""])
    small.update_esef(tmp_path, tmp_path, {dfds}, dt.date(2027, 5, 6), log=lambda m: None)
    assert asked == []


# -- prices ----------------------------------------------------------------------

def test_prices_are_read_once_a_month(tmp_path, monkeypatch):
    asked = []

    def yahoo(symbols, start, interval="1mo"):
        asked.append((interval, start, sorted(symbols)))
        index = pd.to_datetime(["2026-10-01", "2026-11-02", "2026-12-01"])
        frame = pd.DataFrame({s: [10.0, 11.0, 12.0] for s in symbols if s != "GONE"}, index=index)
        return {"close": frame, "adjclose": frame.reindex(columns=symbols)}
    monkeypatch.setattr(sources, "yahoo_prices", yahoo)
    lines = pd.DataFrame({"ticker": ["EAT", "GONE"], "exchange": ["NYSE", "NYSE"]})
    december = pd.Timestamp("2026-12-24")
    small.update_prices(tmp_path, lines, december, log=lambda m: None)
    # Five years of returns and six months to spare: December 2026 less 66 months.
    assert asked[0][:2] == ("1mo", "2021-06-01") and {"EAT", "GONE", "CSPX.L", "EURUSD=X"} <= set(asked[0][2])
    asked.clear()
    more = pd.concat([lines, pd.DataFrame({"ticker": ["CVI"], "exchange": ["NYSE"]})])
    small.update_prices(tmp_path, more, december, log=lambda m: None)
    assert asked[0][2] == ["CVI", "GONE"]             # a new member, and the one Yahoo had nothing for
    assert {"EAT", "CVI"} <= set(pd.read_csv(tmp_path / "yahoo_202612.csv.gz", index_col=0).columns)
    asked.clear()
    small.update_prices(tmp_path, more, pd.Timestamp("2027-01-04"), log=lambda m: None)
    assert "EAT" in asked[0][2] and [p.name for p in tmp_path.glob("yahoo_*")] == ["yahoo_202701.csv.gz"]


def test_a_new_month_waits_until_yahoo_has_sent_nearly_all_of_it(tmp_path, monkeypatch):
    busy, asked = True, []

    def yahoo(symbols, start, interval="1mo"):
        asked.append(sorted(symbols))
        got = [s for s in symbols if s.endswith("=X") or not busy]
        frame = pd.DataFrame({s: [10.0, 11.0] for s in got}, index=pd.to_datetime(["2026-12-01", "2027-01-04"]))
        return {"close": frame, "adjclose": frame.reindex(columns=symbols)}
    monkeypatch.setattr(sources, "yahoo_prices", yahoo)
    monkeypatch.setattr(small.time, "sleep", lambda seconds: None)
    (tmp_path / "yahoo_202612.csv.gz").write_bytes(b"last month's")
    lines, january = pd.DataFrame({"ticker": ["EAT", "CVI"], "exchange": ["NYSE", "NYSE"]}), pd.Timestamp("2027-01-04")
    with pytest.raises(RuntimeError, match="Yahoo sent no prices for 4 of"):
        small.update_prices(tmp_path, lines, january, log=lambda m: None)
    assert len(asked) == 3 and (tmp_path / "yahoo_202612.csv.gz").exists()
    # The next run asks only for what is missing, and then replaces the old month.
    busy = False
    asked.clear()
    small.update_prices(tmp_path, lines, january, log=lambda m: None)
    assert asked[0] == ["CSPX.L", "CVI", "EAT", "EXSA.DE"]
    assert [p.name for p in tmp_path.glob("*_2*.csv.gz")] == ["yahoo_202701.csv.gz"]


# -- growth ------------------------------------------------------------------------

def test_one_month_does_not_decide_a_beta():
    # DIA put 1,000 shares into one on February 5, 2025, and Yahoo's closes
    # don't follow (November 2024 = 100). CBIO's adjusted closes are negative
    # until August 2022 (September 2022 = 100).
    dia = pd.Series([100, 116.794, 127.481, 135_114.5, 163_358.8], pd.date_range("2024-11-01", periods=5, freq="MS"))
    cbio = pd.Series([-144.0, -165.8, 100, 123.636, 392.727], pd.date_range("2022-07-01", periods=5, freq="MS"))
    r = small.clean_returns(pd.DataFrame({"DIA.MC": dia, "CBIO": cbio}), pd.Timestamp("2026-12-24"))
    assert r["DIA.MC"].dropna().round(4).tolist() == [0.1679, 0.0915, 0.2090]
    assert r["CBIO"].dropna().round(4).tolist() == [0.2364, 2.1765]


def test_old_growth_does_not_count():
    # Fifth Third's revenue under the concept this project reads stops in
    # 2023 (SEC company facts): $600m in 2021, $589m in 2022, $577m in 2023.
    # At its September 2026 quarter that says nothing about recent growth.
    history = {pd.Timestamp("2021-12-31"): 600e6, pd.Timestamp("2022-12-31"): 589e6, pd.Timestamp("2023-12-31"): 577e6}
    end = pd.Timestamp("2026-09-30")
    assert revenue_cagr(history, end, 2) == pytest.approx((577 / 600) ** 0.5 - 1)
    assert np.isnan(revenue_cagr(history, end, 2, max_age=380))
    # A year that ended nine months before the quarter is recent.
    recent = {pd.Timestamp("2025-12-31"): 121.0, pd.Timestamp("2023-12-31"): 100.0}
    assert revenue_cagr(recent, end, 2, max_age=380) == pytest.approx(0.10)


# -- the screen --------------------------------------------------------------------

GRIFOLS, SEB, LIFETIME = "959800HSSNXWRKBK4N60", "969500WP61NBK098AC47", 874396
CIKS = {"EAT": 703351, "RUSHA": 1012019, "RUSHB": 1012019, "IBOC": 315709, "HP": 46765}
LEIS = {"GB00BYWVDP49": "2138006RXRQ8P8VKGV98", "GB0005630420": "213800DHCALLH8IRJV57",      # Sabre, Mears
        "GB0008711763": "213800TJGBW5VFHQEV54", "GB00BGLP8L22": "2138002W9Q21PF751R30",       # TT Electronics, IMI
        "ES0171996087": GRIFOLS}


def esef_facts():
    with open(FIX / "esef_small_facts.tsv") as f:
        return panel.read_esef_lines(f)


@pytest.fixture
def run(folder):
    """The small cap screen on December 24, 2026 for ten companies, from
    their real filings and the funds' prices."""
    members = small.read_members(folder, reference(GB00BYWVDP49="SBRE.L", GB0005630420="MER.L", GB0008711763="TTG.L"))
    table = company_table(members.lines, Links(ticker_cik=CIKS, foreign_cik={"GB00BZ3CNK81": 1655891}, isin_lei=LEIS))
    accounts = build_accounts(panel.read_sec(FIX / "sec_small_facts.tsv.gz"), esef_facts(), small_caps=True)
    fx = pd.read_csv(SAMPLE / "fx.csv", index_col=0, parse_dates=True)
    yields = pipeline.yields_from_frame(pd.read_csv(SAMPLE / "yields.csv"))
    market = Market(fx=fx, yields=yields, monthly={c for c in yields if c != "USD"},
                    erp=pd.read_csv(SAMPLE / "erp_by_month.csv", parse_dates=["month"]),
                    crp=pd.read_csv(SAMPLE / "country_risk.csv"), betas=pd.Series({k: 1.0 for k in table["key"]}))
    return screen(table, accounts, market, members.as_of), fx


def test_market_caps_in_three_currencies(run):
    out, fx = run
    out = out.set_index("tickers")
    # Brinker: 219.72 dollars x 41,542,701 shares (cover page of its 10-Q).
    assert out.loc["EAT", "market_cap"] == pytest.approx(219.72 * 41_542_701)
    # Sabre's report has no share count: 37.915m of profit / 15.37p a share = 246.7m shares, at £1.756.
    sabre = out.loc["SBRE"]
    assert sabre["market_cap"] == pytest.approx(37_915_000 / 0.1537 * 1.756, rel=1e-6) and sabre["financial"]
    # IMI's price is in euros in ESCE's file and its accounts are in pounds.
    imi = out.loc["IMI"]
    assert imi["market_cap"] == pytest.approx(37.41 * fx["GBP"].iloc[-1] * 309_900_000 / 1.243)
    # TORM reports to the SEC in dollars.
    assert out.loc["TRMD A", "market_cap"] == pytest.approx(35.29 * fx["USD"].iloc[-1] * 101_332_707)
    # Mears tags neither shares nor earnings per share.
    assert out.loc["MER", "excluded"] == "no share count in the filings"


def test_trailing_figures_and_growth_of_a_small_company(run):
    out, _ = run
    eat = out.set_index("tickers").loc["EAT"]
    # Brinker's net income: 113.3m in the September 2026 quarter + 487.0m in
    # fiscal 2026 - 99.5m in the September 2025 quarter = 500.8m.
    assert eat["cur_net_income"] == pytest.approx(500.8e6)
    # Revenue: 5,807.4m in fiscal 2026 and 4,133.2m in fiscal 2023.
    assert eat["revenue_cagr"] == pytest.approx((5_807.4 / 4_133.2) ** (1 / 3) - 1)


def test_total_equity_less_minority_interest(run):
    out, _ = run
    # Helmerich & Payne reports total equity of 2,182.489m at September 30,
    # 2026, of which 95.654m belongs to minority shareholders.
    assert out.set_index("tickers").loc["HP", "cur_equity"] == pytest.approx(2_086.835e6)
    assert "cur_equity_total" not in out
    # The large cap screen doesn't read that line.
    concept = "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"
    assert concept not in xbrl.wanted_concepts()["us-gaap"] and concept in xbrl.wanted_concepts(small_caps=True)["us-gaap"]


def test_interest_that_the_debt_does_not_explain(run):
    grifols = run[0].set_index("tickers").loc["GRF"]
    # The stored lines of Grifols' 2025 report have finance costs of 625m
    # euros and no borrowings, so its enterprise value is not known.
    assert grifols["cur_interest_expense"] == 625e6 and np.isnan(grifols["cur_debt"])
    assert grifols["debt_note"] == grifols["valuation_note"] == DEBT_NOTE and not grifols["pick"]
    assert np.isnan(grifols["enterprise_value"]) and np.isnan(grifols["ebit_yield"]) and grifols["earnings_yield"] > 0


def test_companies_are_ranked_within_their_own_index(run):
    out, _ = run
    ok = out[out["excluded"] == ""]
    # With fewer than five companies in a sector the region ranks together:
    # the highest earnings yield of each index gets 1, the lowest 0.
    for region in ("US", "UK", "Europe"):
        part = ok[ok["region"] == region]
        assert len(part) >= 2
        assert part.loc[part["earnings_yield"].idxmax(), "pct_earnings_yield"] == 1
        assert part.loc[part["earnings_yield"].idxmin(), "pct_earnings_yield"] == 0


# -- debt --------------------------------------------------------------------------

def test_borrowings_by_type():
    sec = panel.read_sec(FIX / "sec_small_facts.tsv.gz")
    lifetime = sec[sec["cik"] == LIFETIME].drop(columns="cik").reset_index(drop=True)
    # Lifetime Brands, September 30, 2026: a credit line of 89.858m + a loan of
    # 58.351m. The lines the large cap screen reads only say that none of it is due.
    s = CompanyFacts(lifetime, quarterly=True, small_caps=True).snapshot("2026-12-24")
    assert s.current["debt"] == s.current["debt_noncurrent"] == pytest.approx(148.209e6)
    assert s.sources["debt_types_noncurrent"] == "LongTermLineOfCredit + LongTermLoansPayable"
    assert CompanyFacts(lifetime, quarterly=True).snapshot("2026-12-24").current["debt"] == 0


def test_borrowings_under_names_of_the_company_s_own():
    esef = esef_facts()
    seb = esef[esef["lei"] == SEB].drop(columns=["lei", "report"]).reset_index(drop=True)
    # SEB, December 31, 2025: long-term borrowings and leases of 2,074.0m
    # euros + current ones of 1,386.8m, each under a name SEB made up.
    assert CompanyFacts(seb, quarterly=False, small_caps=True).snapshot("2026-12-24").current["debt"] == pytest.approx(3_460.8e6)
    assert np.isnan(CompanyFacts(seb, quarterly=False).snapshot("2026-12-24").current["debt"])
    own = xbrl.own_concepts(small_caps=True)
    assert own.match("CurrentBorrowingsAndCurrentLeaseLiabilities") and own.match("InterestBearingLongTermLiabilities")
    for other in ("NonCurrentLiabilitiesNonInterestBearing", "LongTermInterestBearingReceivables", "CurrentDebtWarehoused",
                  "NoncurrentLeaseLiabilitiesToCreditInstitutions", "NonCurrentDerivativeFinancialLiabilitiesInterestRateSwaps"):
        assert not own.match(other), other
    assert not xbrl.EXTENSION.match("CurrentBorrowingsAndCurrentLeaseLiabilities")      # the large caps' names are as before


def debt_of(current_name="LongTermDebtCurrent", **lines):
    """The debt from the given lines, in millions; the other lines are missing."""
    names = ("debt", "debt_total", "debt_noncurrent", "debt_current", "short_borrowings", "debt_types_noncurrent",
             "debt_types_current", "debt_types_total", "financial_noncurrent", "financial_current")
    v = {**dict.fromkeys(names, np.nan), **lines}
    small_cap_debt(v, {"debt_current": current_name})
    return v["debt"]


def test_no_part_of_the_debt_is_missed_or_counted_twice():
    # Six Flags gives its long-term debt (4,891.088) and its parts (3,450.153 + 1,440.935): the same number.
    assert debt_of(debt=4_891.088, debt_total=4_891.088, debt_noncurrent=4_891.088, debt_current=15.038,
                   debt_types_noncurrent=3_450.153 + 1_440.935) == pytest.approx(4_906.126)
    # What Integra tags as its long-term debt (697.5) is less than its secured borrowings, 1,696.950 + 48.438.
    assert debt_of(debt=697.5, debt_total=697.5, debt_types_noncurrent=1_696.95, debt_types_current=48.438) == pytest.approx(1_745.388)
    # Dana: long-term 839 + the current part 26 + short-term borrowings 710.
    assert debt_of(debt=865.0, debt_noncurrent=839.0, debt_current=26.0, short_borrowings=710.0) == pytest.approx(1_575.0)
    # Goodyear's current debt of 1,339 has the short-term borrowings of 349 in it.
    assert debt_of("DebtCurrent", debt=7_114.0, debt_total=6_765.0, debt_noncurrent=6_030.0, debt_current=1_339.0,
                   short_borrowings=349.0) == pytest.approx(7_369.0)
    # LGI Homes gives one total, its notes payable. Prosegur calls its debt financial liabilities.
    assert debt_of(debt_types_total=1_544.466) == 1_544.466
    assert debt_of(financial_noncurrent=1_429.023, financial_current=1_217.789) == pytest.approx(2_646.812)
    assert np.isnan(debt_of())


def test_when_debt_is_in_doubt():
    # Millions, in the currency of the accounts, for the screen of December 24, 2026.
    rows = pd.DataFrame([
        ("Grifols", 6_799.9, 625.0, np.nan, np.nan, np.nan),
        ("Helios Towers", 3_449.4, 163.7, 51.3, 39.9, 235.1),       # 163.7 / (45.6 + 235.1) = 58%
        ("OptimizeRx", 150.1, 3.7, 13.4, 28.8, np.nan),             # 3.7 / 21.1 = 18%: it repaid half its loan
        ("PageGroup", 720.9, 6.2, np.nan, np.nan, 132.3),           # 5% of its leases
        ("Viscofan", 2_439.9, 9.9, np.nan, np.nan, 12.2),           # 0.4% of the market cap
    ], columns=["name", "market_cap", "cur_interest_expense", "cur_debt", "pri_debt", "cur_lease_liabilities"])
    assert debt_in_doubt(rows).tolist() == [True, True, False, False, False]


def test_a_large_cap_report_without_debt_is_read_again(tmp_path, monkeypatch):
    # Grifols and IMI are in the STOXX 600, so the large cap screen has their
    # reports. Grifols' shows no borrowings among the lines that screen reads.
    stored = esef_facts()
    stored = stored[stored["lei"].isin([GRIFOLS, LEIS["GB00BGLP8L22"]])]
    assert small.without_debt(stored, small.annual_reports(stored)) == {(GRIFOLS, "2025-12-31")}
    text = (FIX / "esef_small_facts.tsv").read_text().splitlines()
    (tmp_path / "panel").mkdir()
    panel.write_esef(["\n".join(line for line in text if line[:20] in (GRIFOLS, LEIS["GB00BGLP8L22"]))],
                     tmp_path / "panel" / "esef_facts.tsv.gz", "")
    rows = [[lei, "2025-12-31", "", "2026-04-01", None, f"/{lei}", 0, ""] for lei in (GRIFOLS, LEIS["GB00BGLP8L22"])]
    monkeypatch.setattr(sources, "filings_index", lambda year, folder=None: rows if year == 2025 else [])
    asked = []
    costs = {"concept": "ifrs-full:FinanceCosts", "entity": "x", "period": "2025-01-01T00:00:00/2026-01-01T00:00:00", "unit": "iso4217:EUR"}
    monkeypatch.setattr(sources, "xbrl_json", lambda path: asked.append(path) or {"facts": {"1": {"value": "625000000", "dimensions": costs}}})
    for _ in range(2):
        small.update_esef(tmp_path, tmp_path, {GRIFOLS, LEIS["GB00BGLP8L22"]}, TODAY, log=lambda m: None)
    assert asked == [f"/{GRIFOLS}"]


# -- the report ----------------------------------------------------------------------

def test_the_report_names_the_small_cap_indexes(run, tmp_path):
    out, _ = run
    s = report.build(out, {"holdings": "2026-12-24", "yields": {}}, None, tmp_path / "out", {"investment_trusts": 61})
    page = (tmp_path / "out" / "report.html").read_text()
    assert list(s["regions"]) == ["US", "UK", "Europe"] and s["investment_trusts"] == 61 and "backtest" not in s
    assert list(s["coverage"]) == ["Russell 2000", "FTSE SmallCap", "MSCI Europe Small Cap"]
    assert s["coverage"]["Russell 2000"]["companies"] == 7      # Rush Enterprises' two classes are one company
    assert "without 61 investment trusts" in page and "There is no test of past picks for small caps" in page
    assert "STOXX" not in page


def test_names_as_people_write_them():
    def name(fund, text):
        return report.shown_name(SimpleNamespace(fund=fund, name=text))
    assert name("SPYF", "TT Electronics plc") == "TT Electronics"          # State Street's spelling stays
    assert name("SPYF", "Fuller Smith & Turner P.L.C. Class A") == "Fuller Smith & Turner"
    assert name("SPYF", "Future plc") == "Future plc" and name("IWM", "GOLD INC") == "Gold Inc"
    assert name("IWM", "SIX FLAGS ENTERTAINMENT CORP") == "Six Flags Entertainment"
    assert name("CSPX", "INTUIT INC") == "Intuit"                          # large caps as before
