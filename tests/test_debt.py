"""A company's debt, which filings give as a total, by due date, by type or in several of these ways at once.

Amounts are in millions unless a comment says otherwise, from the SEC's
company facts and the reports on filings.xbrl.org."""

import pathlib
import re

import numpy as np
import pandas as pd
import pytest

from value_screener import panel, xbrl
from value_screener.fundamentals import CompanyFacts, borrowings, one_short_line
from value_screener.screen import debt_in_doubt

FIX = pathlib.Path(__file__).parent / "fixtures"


def facts(*rows, taxonomy="us-gaap", unit="USD"):
    """A facts table from (concept, start or None, end, value in millions, day filed)."""
    table = pd.DataFrame(rows, columns=["concept", "start", "end", "value", "filed"])
    for column in ("start", "end", "filed"):
        table[column] = pd.to_datetime(table[column])
    own = table["concept"].str.startswith("own:")
    return table.assign(value=table["value"] * 1e6, unit=unit, form="", accn="", concept=table["concept"].str.removeprefix("own:"),
                        taxonomy=np.where(own, "ext", taxonomy))


def debt_on(day, *rows, quarterly=False, **shape):
    snap = CompanyFacts(facts(*rows, **shape), quarterly).snapshot(day)
    return snap.current["debt"] / 1e6, snap


def test_borrowings_by_type():
    sec = panel.read_sec(FIX / "sec_small_facts.tsv.gz")
    # Lifetime Brands, September 30, 2026: a credit line of 89.858m + a loan of
    # 58.351m. Its other borrowing lines only say that none of it is due.
    s = CompanyFacts(sec[sec["cik"] == 874396].drop(columns="cik").reset_index(drop=True), quarterly=True).snapshot("2026-12-24")
    assert s.current["debt"] == s.current["debt_noncurrent"] == pytest.approx(148.209e6)
    assert s.sources["debt_types_noncurrent"] == "LongTermLineOfCredit + LongTermLoansPayable"


def test_borrowings_under_names_of_the_company_s_own():
    with open(FIX / "esef_small_facts.tsv") as f:
        esef = panel.read_esef_lines(f)
    seb = esef[esef["lei"] == "969500WP61NBK098AC47"].drop(columns=["lei", "report"]).reset_index(drop=True)
    # SEB, December 31, 2025: long-term borrowings and leases of 2,074.0m
    # euros + current ones of 1,386.8m, each under a name SEB made up.
    assert CompanyFacts(seb, quarterly=False).snapshot("2026-12-24").current["debt"] == pytest.approx(3_460.8e6)
    own = xbrl.OWN_CONCEPTS
    assert own.match("CurrentBorrowingsAndCurrentLeaseLiabilities") and own.match("InterestBearingLongTermLiabilities")
    for other in ("NonCurrentLiabilitiesNonInterestBearing", "LongTermInterestBearingReceivables", "CurrentDebtWarehoused",
                  "NoncurrentLeaseLiabilitiesToCreditInstitutions", "NonCurrentDerivativeFinancialLiabilitiesInterestRateSwaps",
                  "OtherCurrentDebts"):         # Sopra Steria's other current liabilities: "dettes" in French
        assert not own.match(other), other


def yearly(*lines, currency="iso4217:EUR"):
    """The debt from the lines of an IFRS balance sheet of December 31, 2025."""
    end, filed = "2025-12-31", "2026-04-30"
    rows = [("Revenue", "2025-01-01", end, 1.0, filed)] + [(name, None, end, value, filed) for name, value in lines]
    return debt_on("2026-12-18", *rows, taxonomy="ifrs-full", unit=currency)[0]


def test_borrowings_named_in_the_company_s_own_language():
    # Telia's long-term and short-term loans, in Swedish.
    assert yearly(("own:LangfristigaLan", 82_127), ("own:KortfristigaLan", 5_331), currency="iso4217:SEK") == pytest.approx(87_458)
    # Acciona has standard names for its loans and Spanish ones for its bonds, and both count.
    assert yearly(("NoncurrentPortionOfNoncurrentLoansReceived", 5_614), ("CurrentLoansReceivedAndCurrentPortionOfNoncurrentLoansReceived", 973),
                  ("own:ParticipacionesPreferentesObligacionesYOtrosValoresNegociablesNoCorrientes1", 4_695),
                  ("own:ParticipacionesPreferentesObligacionesYOtrosValoresNegociablesCorrientes", 1_054)) == pytest.approx(12_336)
    long_term, short_term = (re.compile(xbrl._local_debt(short)) for short in (False, True))
    for name in ("L\u00e5ngfristigaR\u00e4nteb\u00e4randeSkulder", "EmpruntsEtAutresPassifsFinanciersALongTerme", "EmprestimosComRecurso"):
        assert long_term.match(xbrl.plain(name)) and not short_term.match(xbrl.plain(name)), name
    for name in ("OvrigaLanKortfristigSkuld", "DettesFinanci\u00e8resCourantes", "EmprestimosComRecursoCorrente"):
        assert short_term.match(xbrl.plain(name)) and not long_term.match(xbrl.plain(name)), name
    for name in ("SummaKortfristigaIckeRaentebaerandeSkulder", "LangfristigaRaentebaerandeFordringar", "CirDebitiFinanziariPerDirittiDuso",
                 "DepositosDeClientesBancariosNaoCorrentesEOutrosEmprestimos"):
        assert not long_term.match(name) and not short_term.match(name), name


def test_financial_liabilities_stand_in_for_a_missing_side():
    # Schneider Electric: long-term borrowings, and other current financial liabilities that are its short-term debt.
    assert yearly(("LongtermBorrowings", 15_021), ("OtherCurrentFinancialLiabilities", 2_859)) == pytest.approx(17_880)
    # Stora Enso: non-current financial liabilities, next to the part of its loans that is due.
    assert yearly(("CurrentPortionOfLongtermBorrowings", 253), ("NoncurrentFinancialLiabilities", 3_557)) == pytest.approx(3_810)
    # Sopra Steria shows both sides, so its other financial liabilities stay out.
    assert yearly(("LongtermBorrowings", 520.5), ("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", 238.1),
                  ("OtherNoncurrentFinancialLiabilities", 24.8), ("own:OtherCurrentDebts", 1_614.5)) == pytest.approx(758.6)


def test_the_same_amount_under_two_names_counts_once():
    # Oracle's 10-K to May 31, 2026 has its long-term debt twice. With the
    # 7,199 due within a year that makes 129,541, the total Oracle gives.
    end, filed = "2026-05-31", "2026-06-22"
    debt, _ = debt_on("2026-07-01", ("Revenues", "2025-06-01", end, 66_000, filed), ("LongTermNotesPayable", None, end, 122_342, filed),
                      ("LongTermNotesAndLoans", None, end, 122_342, filed), ("NotesPayableCurrent", None, end, 7_199, filed))
    assert debt == pytest.approx(129_541)


def test_short_term_borrowings_with_the_current_part_in_them():
    due, line = "LongTermDebtAndCapitalLeaseObligationsCurrent", "ShortTermBorrowings"
    ibm = [("2025-12-31", 6_424, 6_424), ("2026-03-31", 7_554, 8_655), ("2026-06-30", 5_772, 5_775), ("2026-09-30", 7_009, 7_013)]
    assert one_short_line(facts(*[row for end, a, b in ibm for row in ((due, None, end, a, end), (line, None, end, b, end))]))
    # March 31, 2026: long-term debt of 57,706 + 8,655, which has the 7,554 due in it.
    v = dict.fromkeys(LINES, np.nan) | {"debt_noncurrent": 57_706.0, "debt_current": 7_554.0, "short_borrowings": 8_655.0}
    borrowings(v, {"debt_current": due}, one_short_line=True)
    assert v["debt"] == pytest.approx(66_361)
    # McCormick's two lines are separate, though they were about the same on August 31, 2021.
    mccormick = [("2021-05-31", 267.8, 457.2), ("2021-08-31", 768.5, 767.4), ("2021-11-30", 770.3, 539.1), ("2022-02-28", 770.8, 636.7),
                 ("2022-05-31", 770.8, 667.0)]
    due = "LongTermDebtCurrent"
    assert not one_short_line(facts(*[row for end, a, b in mccormick for row in ((due, None, end, a, end), (line, None, end, b, end))]))


def test_debt_that_is_only_in_the_annual_report():
    # Caterpillar's quarterly balance sheets split every line between its two
    # businesses. Its 10-K for 2025 gives 30,696 of long-term debt and 5,514 of
    # short-term borrowings, so that is its debt on September 30, 2026 too.
    revenue = [("Revenues", "2025-01-01", "2025-12-31", 67_589, "2026-02-13"), ("Revenues", "2025-01-01", "2025-09-30", 48_456, "2025-11-03"),
               ("Revenues", "2026-01-01", "2026-09-30", 58_640, "2026-11-04")]
    debt, snap = debt_on("2026-12-18", *revenue, ("LongTermDebtNoncurrent", None, "2025-12-31", 30_696, "2026-02-13"),
                         ("ShortTermBorrowings", None, "2025-12-31", 5_514, "2026-02-13"), quarterly=True)
    assert snap.period_end == pd.Timestamp("2026-09-30") and debt == pytest.approx(36_210)
    # EMCOR drew 250 of its credit line in early 2025 and paid it back in the
    # second half of the year. The line was in its quarterly reports, and then it wasn't.
    revenue = [("Revenues", "2025-01-01", "2025-12-31", 16_986.4, "2026-02-26"), ("Revenues", "2025-01-01", "2025-06-30", 8_171.8, "2025-07-31"),
               ("Revenues", "2026-01-01", "2026-06-30", 9_783.1, "2026-07-30")]
    debt, snap = debt_on("2026-10-01", *revenue, ("LongTermLineOfCredit", None, "2025-03-31", 250, "2025-04-30"),
                         ("LongTermLineOfCredit", None, "2025-06-30", 250, "2025-07-31"), quarterly=True)
    assert snap.period_end == pd.Timestamp("2026-06-30") and np.isnan(debt)


LINES = ("debt_total", "debt_noncurrent", "debt_current", "short_borrowings", "debt_types_noncurrent", "debt_types_current",
         "debt_types_total", "financial_noncurrent", "financial_current")


def debt_of(total_name="", current_name="LongTermDebtCurrent", **lines):
    """The debt from the given lines; the other lines are missing."""
    v = dict.fromkeys(LINES, np.nan) | lines
    borrowings(v, {"debt_total": total_name, "debt_current": current_name})
    return v["debt"]


def test_no_part_of_the_debt_is_missed_or_counted_twice():
    # Six Flags gives its long-term debt (4,891.088) and its parts (3,450.153 + 1,440.935): the same number.
    assert debt_of(debt_total=4_891.088, debt_noncurrent=4_891.088, debt_current=15.038,
                   debt_types_noncurrent=3_450.153 + 1_440.935) == pytest.approx(4_906.126)
    # What Integra tags as its long-term debt (697.5) is less than its secured borrowings, 1,696.950 + 48.438.
    assert debt_of(debt_total=697.5, debt_types_noncurrent=1_696.95, debt_types_current=48.438) == pytest.approx(1_745.388)
    # Dana: long-term 839 + the current part 26 + short-term borrowings 710.
    assert debt_of(debt_noncurrent=839.0, debt_current=26.0, short_borrowings=710.0) == pytest.approx(1_575.0)
    # Goodyear's current debt of 1,339 has the short-term borrowings of 349 in it.
    assert debt_of("LongTermDebt", "DebtCurrent", debt_total=6_765.0, debt_noncurrent=6_030.0, debt_current=1_339.0,
                   short_borrowings=349.0) == pytest.approx(7_369.0)
    # LGI Homes gives one total, its notes payable. Prosegur calls its debt financial liabilities.
    assert debt_of(debt_types_total=1_544.466) == 1_544.466
    assert debt_of(financial_noncurrent=1_429.023, financial_current=1_217.789) == pytest.approx(2_646.812)
    assert np.isnan(debt_of())


def test_when_debt_is_in_doubt():
    # Millions, in the currency of the accounts, for the screens of December 18 and 24, 2026.
    none = np.nan
    rows = pd.DataFrame([
        ("Grifols", 6_799.9, 625.0, none, none, none, none),
        ("Helios Towers", 3_449.4, 163.7, 51.3, none, 39.9, 235.1),      # 163.7 / (45.6 + 235.1) = 58%
        ("Deere", 167_897.6, 2_849.0, 15_102.0, none, 13_796.0, 115.0),  # 20% of what is due within a year, all it shows
        ("OptimizeRx", 150.1, 3.7, 13.4, 11.5, 28.8, none),              # 3.7 / 21.1 = 18%: it repaid half its loan
        ("Puma Biotechnology", 391.4, 2.0, 0.0, none, 34.0, none),       # 12%: it repaid all of it
        ("PageGroup", 720.9, 6.2, none, none, none, 132.3),              # 5% of its leases
        ("Cogent", 216.6, 154.7, 697.6, none, 1_456.0, 622.1),           # 9.1% of what it shows, bonds due within a year and leases
        ("Viscofan", 2_439.9, 9.9, none, none, none, 12.2),              # 0.4% of the market cap
    ], columns=["name", "market_cap", "cur_interest_expense", "cur_debt", "cur_debt_noncurrent", "pri_debt", "cur_lease_liabilities"])
    assert debt_in_doubt(rows).tolist() == [True, True, True, False, False, False, True, False]
    # Textron gives no interest expense or interest paid, only a net cost of 135m in twelve months.
    textron = pd.DataFrame({"market_cap": [13_325.0], "cur_interest_net": [-135.0]})
    assert debt_in_doubt(textron).item() and not debt_in_doubt(textron.assign(cur_interest_net=135.0)).item()
