"""Company accounts from XBRL: the SEC's company facts and ESEF/UKSEF reports.

Two sources, one shape. Both are read into a table of facts with one row per
reported number:

    taxonomy  concept  unit  start  end  value  filed  form  accn

`start` is empty for a balance sheet figure (an instant at `end`). `filed` is
the day the number became public: the SEC's filing date, or for an ESEF
report the day it was published (or added to filings.xbrl.org when the
publication date is missing). Only facts without dimensions are kept: the
totals on the face of the statements, not segment or class breakdowns.

Sources
    SEC, XBRL company facts API: https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
        (US GAAP for US companies; IFRS for foreign issuers filing a 20-F)
    XBRL International, filings.xbrl.org: xBRL-JSON of each ESEF/UKSEF report
        (IFRS, annual reports of EU, EEA and UK listed companies)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Item:
    """A line item and the XBRL concepts that report it, in order of preference.

    kind      "duration" (income and cash flow) or "instant" (balance sheet)
    positive  the item is a cost or an outflow that filers sometimes tag with
              a minus sign; its absolute value is used
    partial   US GAAP concepts that some companies use for the whole item and
              others for only one line of it. One is used, after the
              us_gaap concepts, only if it never shows a different value from
              another of the item's concepts (us_gaap, partial or lines) for
              the same period: a company that reports it next to a second
              line has split the item, and its total is then unknown.
    lines     US GAAP concepts for other lines of the item, read only to spot
              a split (see partial)
    combine   "sum": each concept is a separate line and the item is their sum;
              "max": the item is the largest of them
    small_caps  read for the small cap screen only
    """
    name: str
    kind: str
    us_gaap: tuple[str, ...] = ()
    ifrs: tuple[str, ...] = ()
    dei: tuple[str, ...] = ()
    positive: bool = False
    per_share: bool = False
    shares: bool = False
    extension: str = ""  # regex on a company-specific concept's name, tried last
    partial: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    combine: str = ""
    small_caps: bool = False


def _own_debt(side: str) -> str:
    """The names companies make up for a borrowing line on one side of the
    balance sheet, such as LongTermBorrowingsAndNonCurrentLeaseLiabilities."""
    return (r"^(?i:(?!\w*(?:noninterest|receivable|derivative|warehoused|loansto|leaseliabilitiesto|acquired|deposits|debtor|"
            r"prepaid|accruedexpenses))(?=\w*(?:borrowing|interestbearing|debt|loan|bond|debenture|creditinstitution|financing))"
            rf"(?:total|other)?(?:interestbearing)?(?:{side})\w*)$")


ITEMS = (
    Item("revenue", "duration",
         us_gaap=("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                  "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet",
                  "RevenuesNetOfInterestExpense"),
         ifrs=("Revenue", "RevenueFromContractsWithCustomers", "RevenueFromSaleOfGoods")),
    Item("cost_of_revenue", "duration",
         us_gaap=("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"),
         ifrs=("CostOfSales",), positive=True),
    Item("gross_profit", "duration", us_gaap=("GrossProfit",), ifrs=("GrossProfit",)),
    Item("sga", "duration",
         us_gaap=("SellingGeneralAndAdministrativeExpense",),
         ifrs=("SellingGeneralAndAdministrativeExpense",), positive=True),
    Item("selling", "duration", us_gaap=("SellingAndMarketingExpense",), ifrs=("DistributionCosts", "SellingExpense"), positive=True),
    Item("admin", "duration", us_gaap=("GeneralAndAdministrativeExpense",), ifrs=("AdministrativeExpense",), positive=True),
    Item("operating_income", "duration",
         us_gaap=("OperatingIncomeLoss",), ifrs=("ProfitLossFromOperatingActivities",)),
    Item("pretax_income", "duration",
         us_gaap=("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                  "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
         ifrs=("ProfitLossBeforeTax",)),
    Item("income_tax", "duration",
         us_gaap=("IncomeTaxExpenseBenefit",), ifrs=("IncomeTaxExpenseContinuingOperations",)),
    Item("net_income", "duration",
         us_gaap=("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"),
         ifrs=("ProfitLossAttributableToOwnersOfParent", "ProfitLoss")),
    Item("interest_expense", "duration",
         us_gaap=("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"),
         ifrs=("InterestExpense", "FinanceCosts"), positive=True),
    Item("depreciation", "duration",
         us_gaap=("DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                  "DepreciationAmortizationAndAccretionNet", "Depreciation"),
         ifrs=("DepreciationAndAmortisationExpense", "AdjustmentsForDepreciationAndAmortisationExpense",
               "DepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss",
               "AdjustmentsForDepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss"),
         positive=True),
    Item("eps_basic", "duration", us_gaap=("EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"),
         ifrs=("BasicEarningsLossPerShare", "BasicEarningsLossPerShareFromContinuingOperations"), per_share=True),
    Item("shares_weighted", "duration",
         us_gaap=("WeightedAverageNumberOfSharesOutstandingBasic",), ifrs=("WeightedAverageShares",), shares=True),
    Item("cfo", "duration",
         us_gaap=("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
         ifrs=("CashFlowsFromUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivitiesContinuingOperations")),
    Item("capex", "duration",
         us_gaap=("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
         ifrs=("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
               "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"),
         positive=True, extension=r"^(PurchaseOfPropertyPlantAndEquipment\w*|\w*CapitalExpenditure\w*)$",
         partial=("PaymentsForCapitalImprovements", "PaymentsToAcquireOtherPropertyPlantAndEquipment",
                  "PaymentsToAcquireOtherProductiveAssets", "PaymentsToAcquireMachineryAndEquipment"),
         lines=("PaymentsToAcquireOilAndGasPropertyAndEquipment", "PaymentsToAcquireOilAndGasProperty")),
    Item("capex_intangibles", "duration",
         us_gaap=("PaymentsToAcquireIntangibleAssets",),
         ifrs=("PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",), positive=True),
    Item("dividends_paid", "duration",
         us_gaap=("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"),
         ifrs=("DividendsPaidClassifiedAsFinancingActivities", "DividendsPaid"), positive=True),
    Item("total_assets", "instant", us_gaap=("Assets",), ifrs=("Assets", "EquityAndLiabilities")),
    Item("noncurrent_assets", "instant", us_gaap=("AssetsNoncurrent",), ifrs=("NoncurrentAssets",)),
    Item("current_assets", "instant", us_gaap=("AssetsCurrent",), ifrs=("CurrentAssets",)),
    Item("current_liabilities", "instant", us_gaap=("LiabilitiesCurrent",), ifrs=("CurrentLiabilities",)),
    Item("total_liabilities", "instant", us_gaap=("Liabilities",), ifrs=("Liabilities",)),
    Item("receivables", "instant",
         us_gaap=("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"),
         ifrs=("TradeAndOtherCurrentReceivables", "CurrentTradeReceivables", "TradeAndOtherReceivables")),
    Item("ppe", "instant",
         us_gaap=("PropertyPlantAndEquipmentNet",
                  "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization"),
         ifrs=("PropertyPlantAndEquipment",)),
    Item("cash", "instant",
         us_gaap=("CashAndCashEquivalentsAtCarryingValue",
                  "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"),
         ifrs=("CashAndCashEquivalents",)),
    Item("debt_total", "instant",
         us_gaap=("DebtLongtermAndShorttermCombinedAmount", "LongTermDebt", "DebtInstrumentCarryingAmount"),
         ifrs=("Borrowings",)),
    Item("debt_noncurrent", "instant",
         us_gaap=("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"),
         ifrs=("NoncurrentPortionOfNoncurrentBorrowings", "LongtermBorrowings", "NoncurrentBorrowings")),
    Item("debt_current", "instant",
         us_gaap=("DebtCurrent", "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
         ifrs=("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "CurrentPortionOfNoncurrentBorrowings",
               "ShorttermBorrowings", "CurrentBorrowings")),
    Item("short_borrowings", "instant", us_gaap=("ShortTermBorrowings", "CommercialPaper"), ifrs=()),
    # Borrowings by type, which many small companies give instead of the lines above (fundamentals.small_cap_debt).
    Item("debt_types_noncurrent", "instant",
         us_gaap=("LongTermLineOfCredit", "LongTermNotesPayable", "SeniorLongTermNotes", "ConvertibleDebtNoncurrent",
                  "ConvertibleLongTermNotesPayable", "SecuredLongTermDebt", "UnsecuredLongTermDebt", "LongTermLoansPayable",
                  "LongTermLoansFromBank", "NotesPayableToBankNoncurrent", "LongTermNotesAndLoans", "MediumtermNotesNoncurrent",
                  "OtherLongTermDebtNoncurrent"),
         ifrs=("NoncurrentPortionOfNoncurrentLoansReceived", "NoncurrentPortionOfNoncurrentBondsIssued",
               "NoncurrentPortionOfNoncurrentNotesAndDebenturesIssued", "NoncurrentPortionOfNoncurrentCommercialPapersIssued",
               "NoncurrentPortionOfNoncurrentSecuredBankLoansReceived",
               "NoncurrentPortionOfNoncurrentUnsecuredBankLoansReceived", "NoncurrentPortionOfOtherNoncurrentBorrowings"),
         extension=_own_debt("noncurrent|longterm"), combine="sum", small_caps=True),
    Item("debt_types_current", "instant",
         us_gaap=("LinesOfCreditCurrent", "NotesPayableCurrent", "SeniorNotesCurrent", "ConvertibleDebtCurrent",
                  "ConvertibleNotesPayableCurrent", "SecuredDebtCurrent", "UnsecuredDebtCurrent", "LoansPayableCurrent",
                  "LoansPayableToBankCurrent", "NotesPayableToBankCurrent", "ShortTermBankLoansAndNotesPayable",
                  "WarehouseAgreementBorrowings", "BridgeLoan", "OtherNotesPayableCurrent", "OtherLoansPayableCurrent",
                  "OtherShortTermBorrowings", "OtherLongTermDebtCurrent"),
         ifrs=("CurrentLoansReceivedAndCurrentPortionOfNoncurrentLoansReceived",
               "CurrentBondsIssuedAndCurrentPortionOfNoncurrentBondsIssued",
               "CurrentNotesAndDebenturesIssuedAndCurrentPortionOfNoncurrentNotesAndDebenturesIssued",
               "CurrentCommercialPapersIssuedAndCurrentPortionOfNoncurrentCommercialPapersIssued",
               "CurrentSecuredBankLoansReceivedAndCurrentPortionOfNoncurrentSecuredBankLoansReceived",
               "CurrentUnsecuredBankLoansReceivedAndCurrentPortionOfNoncurrentUnsecuredBankLoansReceived",
               "OtherCurrentBorrowingsAndCurrentPortionOfOtherNoncurrentBorrowings"),
         extension=_own_debt("current|shortterm"), combine="sum", small_caps=True),
    Item("debt_types_total", "instant",
         us_gaap=("DebtAndCapitalLeaseObligations", "NotesAndLoansPayable", "NotesPayable", "SeniorNotes", "ConvertibleDebt",
                  "ConvertibleNotesPayable", "SecuredDebt", "UnsecuredDebt", "LoansPayable", "LineOfCredit",
                  "OtherLongTermDebt", "OtherNotesPayable", "OtherLoansPayable"),
         combine="max", small_caps=True),
    Item("financial_noncurrent", "instant",
         ifrs=("NoncurrentFinancialLiabilities", "OtherNoncurrentFinancialLiabilities"), small_caps=True),
    Item("financial_current", "instant",
         ifrs=("CurrentFinancialLiabilities", "OtherCurrentFinancialLiabilities"), small_caps=True),
    Item("lease_liabilities", "instant",
         us_gaap=("FinanceLeaseLiability",),
         ifrs=("LeaseLiabilities",)),
    Item("lease_noncurrent", "instant", us_gaap=("FinanceLeaseLiabilityNoncurrent",), ifrs=("NoncurrentLeaseLiabilities",)),
    Item("lease_current", "instant", us_gaap=("FinanceLeaseLiabilityCurrent",), ifrs=("CurrentLeaseLiabilities",)),
    Item("equity", "instant",
         us_gaap=("StockholdersEquity",),
         ifrs=("EquityAttributableToOwnersOfParent", "Equity")),
    Item("equity_total", "instant",     # with minority interest; many small companies give only this
         us_gaap=("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",), small_caps=True),
    Item("minority_interest", "instant",
         us_gaap=("MinorityInterest",), ifrs=("NoncontrollingInterests",)),
    Item("shares_outstanding", "instant",
         dei=("EntityCommonStockSharesOutstanding",),
         us_gaap=("CommonStockSharesOutstanding",),
         ifrs=("NumberOfSharesOutstanding",), shares=True),
)

FACT_COLUMNS = ["taxonomy", "concept", "unit", "start", "end", "value", "filed", "form", "accn"]


def wanted_concepts(small_caps: bool = False) -> dict[str, set[str]]:
    """Every concept any line item uses, by taxonomy."""
    out: dict[str, set[str]] = {"us-gaap": set(), "ifrs-full": set(), "dei": set()}
    for item in ITEMS:
        if item.small_caps and not small_caps:
            continue
        out["us-gaap"].update(item.us_gaap + item.partial + item.lines)
        out["ifrs-full"].update(item.ifrs)
        out["dei"].update(item.dei)
    return out


def own_concepts(small_caps: bool = False) -> re.Pattern:
    """The names of companies' own concepts that a line item reads."""
    return re.compile("|".join(f"(?:{i.extension})" for i in ITEMS if i.extension and (small_caps or not i.small_caps)))


EXTENSION = own_concepts()


# ---------------------------------------------------------------------------
# SEC company facts
# ---------------------------------------------------------------------------

def parse_companyfacts(doc: dict | str, concepts: dict[str, set[str]] | None = None) -> pd.DataFrame:
    """The facts of one company from the SEC's company facts JSON.

    The JSON is {"cik", "entityName", "facts": {taxonomy: {concept: {"units":
    {unit: [{"start", "end", "val", "filed", "form", "accn", ...}]}}}}}.
    Only 10-K, 10-Q, 20-F, 40-F and their amendments are kept; registration
    statements and 8-Ks repeat numbers from those.
    """
    if isinstance(doc, str):
        doc = json.loads(doc)
    concepts = concepts or wanted_concepts()
    rows = []
    for taxonomy, names in concepts.items():
        block = doc.get("facts", {}).get(taxonomy, {})
        for concept in names:
            if concept not in block:
                continue
            for unit, facts in block[concept].get("units", {}).items():
                for f in facts:
                    form = f.get("form", "")
                    if form.rstrip("/A") not in ("10-K", "10-Q", "20-F", "40-F", "10-KT", "10-QT"):
                        continue
                    rows.append((taxonomy, concept, unit, f.get("start"), f["end"], f["val"], f["filed"], form, f.get("accn")))
    out = pd.DataFrame(rows, columns=FACT_COLUMNS)
    return _typed(out)


# ---------------------------------------------------------------------------
# xBRL-JSON (ESEF, UKSEF)
# ---------------------------------------------------------------------------

PLAIN_DIMENSIONS = {"concept", "entity", "period", "unit", "language"}


def parse_period(text: str) -> tuple[pd.Timestamp | None, pd.Timestamp]:
    """An xBRL-JSON period as (start, end), with end the last day covered.

    xBRL-JSON writes instants and period ends as the start of the next day:
    "2026-01-01T00:00:00" is the balance sheet at December 31, 2025, and
    "2025-01-01T00:00:00/2026-01-01T00:00:00" is the year 2025.
    """
    if "/" in text:
        a, b = text.split("/")
        return pd.Timestamp(a[:10]), pd.Timestamp(b[:10]) - pd.Timedelta(days=1)
    return None, pd.Timestamp(text[:10]) - pd.Timedelta(days=1)


def parse_xbrl_json(doc: dict | str, filed: str, accn: str = "", concepts: dict[str, set[str]] | None = None,
                    own: re.Pattern = EXTENSION) -> pd.DataFrame:
    """The facts of one ESEF or UKSEF report from its xBRL-JSON.

    Facts with any dimension beyond concept, entity, period, unit and
    language are segment or component breakdowns and are left out. Numbers
    come as text and are read as floats.
    """
    if isinstance(doc, str):
        doc = json.loads(doc)
    concepts = concepts or wanted_concepts()
    wanted = {f"{t}:{c}" for t, names in concepts.items() for c in names}
    standard = {"ifrs-full", "us-gaap", "dei", "esef_cor", "xbrl", "srt"}
    rows = []
    for fact in doc.get("facts", {}).values():
        dims = fact.get("dimensions", {})
        qname = dims.get("concept", "")
        if set(dims) - PLAIN_DIMENSIONS or ":" not in qname:
            continue
        prefix, local = qname.split(":", 1)
        if qname not in wanted and (prefix in standard or not own.match(local)):
            continue
        try:
            value = float(fact["value"])
        except (TypeError, ValueError, KeyError):
            continue
        start, end = parse_period(dims["period"])
        taxonomy, concept = (prefix, local) if prefix in standard else ("ext", local)
        unit = dims.get("unit", "")
        rows.append((taxonomy, concept, unit, start, end, value, filed, "ESEF", accn))
    out = pd.DataFrame(rows, columns=FACT_COLUMNS)
    out = _typed(out)
    # The same number tagged twice (in the statement and in a note) appears
    # as two facts with one value; keep one.
    return out.drop_duplicates(["concept", "unit", "start", "end", "value"]).reset_index(drop=True)


def _typed(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    for col in ("start", "end", "filed"):
        frame[col] = pd.to_datetime(frame[col])
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce").astype(float)
    return frame


def unit_currency(unit: str) -> str | None:
    """The ISO currency of a monetary unit ("USD", "iso4217:EUR",
    "iso4217:EUR/xbrli:shares"), or None for shares and pure numbers."""
    if not isinstance(unit, str) or not unit:
        return None
    base = unit.split("/")[0].split(":")[-1]
    return base if len(base) == 3 and base.isupper() and base != "PURE" else None
