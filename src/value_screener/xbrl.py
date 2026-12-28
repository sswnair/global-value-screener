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
import unicodedata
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
    local     a regex on the names companies give a line in their own language,
              read next to the standard concepts
    yahoo     the names in Yahoo Finance's yearly accounts (yahoo.py)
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
    local: str = ""
    yahoo: tuple[str, ...] = ()


def _own_debt(side: str) -> str:
    """The names companies make up for a borrowing line on one side of the
    balance sheet, such as LongTermBorrowingsAndNonCurrentLeaseLiabilities."""
    return (r"^(?i:(?:[a-z]+_)?(?![\w-]*(?:noninterest|receivable|derivative|warehoused|loansto|leaseliabilitiesto|acquired|"
            r"deposits|debtor|prepaid|accruedexpenses|other(?:(?:non-?)?current)?debts|investment|consumerloans))"
            r"(?=[\w-]*(?:borrowing|interestbearing|debt|loan|bond|debenture|creditinstitution|financing))"
            rf"(?:total|other|mediumand)?(?:interestbearing)?(?:{side})[\w-]*)$")


LONG_TERM = "langfristig|longterme|noncourant|largoplazo|nocorriente|naocorrente|noncorrent"
SHORT_TERM = "kortfristig|courtterme|courant|cortoplazo|corriente|corrent"


def _local_debt(short: bool) -> str:
    """The same for names in Swedish, French, Spanish, Portuguese and Italian,
    without their accents: LangfristigaRantebarandeSkulder at Ratos,
    EmprestimosComRecursoCorrente at Mota-Engil. A name that doesn't say
    which side it is on is the long-term one."""
    long_term, short_term = rf"[\w-]*(?:{LONG_TERM})", rf"[\w-]*(?:{SHORT_TERM})"
    side = f"(?={short_term})(?!{long_term})" if short else f"(?:(?={long_term})|(?!{short_term}))"
    return (rf"^(?i:(?![\w-]*(?:summa|total|icke|ej|fordring|vardepapper|vaerdepapper|varav|deposito|dirittiduso|leasing|dicui|"
            rf"conversione))(?=[\w-]*(?:rantebar|raentebaer|fristigalan|lanlangfristig|lankortfristig|emprunts|dettesfinanci|obligacionesy|"
            rf"deudasconentidades|pasivosfinancieros|emprestimos|debiti(?:epassivita)?finanziari|obbligazionari)){side}[\w-]*)$")


def _own_financial(side: str) -> str:
    """The same for financial liabilities."""
    return rf"^(?i:(?![\w-]*(?:noninterest|lease))(?:{side})financialliabilities[\w-]*)$"


ITEMS = (
    Item("revenue", "duration",
         us_gaap=("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                  "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet",
                  "RevenuesNetOfInterestExpense"),
         ifrs=("Revenue", "RevenueFromContractsWithCustomers", "RevenueFromSaleOfGoods"),
         yahoo=("TotalRevenue", "OperatingRevenue")),
    Item("cost_of_revenue", "duration",
         us_gaap=("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"),
         ifrs=("CostOfSales",), positive=True, yahoo=("CostOfRevenue",)),
    Item("gross_profit", "duration", us_gaap=("GrossProfit",), ifrs=("GrossProfit",), yahoo=("GrossProfit",)),
    Item("sga", "duration",
         us_gaap=("SellingGeneralAndAdministrativeExpense",),
         ifrs=("SellingGeneralAndAdministrativeExpense",), positive=True, yahoo=("SellingGeneralAndAdministration",)),
    Item("selling", "duration", us_gaap=("SellingAndMarketingExpense",), ifrs=("DistributionCosts", "SellingExpense"), positive=True,
         yahoo=("SellingAndMarketingExpense",)),
    Item("admin", "duration", us_gaap=("GeneralAndAdministrativeExpense",), ifrs=("AdministrativeExpense",), positive=True,
         yahoo=("GeneralAndAdministrativeExpense",)),
    Item("operating_income", "duration",
         us_gaap=("OperatingIncomeLoss",), ifrs=("ProfitLossFromOperatingActivities",),
         yahoo=("TotalOperatingIncomeAsReported",)),
    Item("pretax_income", "duration",
         us_gaap=("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                  "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
         ifrs=("ProfitLossBeforeTax",), yahoo=("PretaxIncome",)),
    Item("income_tax", "duration",
         us_gaap=("IncomeTaxExpenseBenefit",), ifrs=("IncomeTaxExpenseContinuingOperations",), yahoo=("TaxProvision",)),
    Item("net_income", "duration",
         us_gaap=("NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"),
         ifrs=("ProfitLossAttributableToOwnersOfParent", "ProfitLoss"), yahoo=("NetIncome", "NetIncomeCommonStockholders")),
    Item("interest_expense", "duration",
         us_gaap=("InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"),
         ifrs=("InterestExpense", "FinanceCosts"), positive=True, yahoo=("InterestExpense",)),
    # The next two only say whether a company has debt (screen.debt_in_doubt). Some give them once a year.
    Item("interest_paid", "duration",
         us_gaap=("InterestPaidNet", "InterestPaid"),
         ifrs=("InterestPaidClassifiedAsOperatingActivities", "InterestPaidClassifiedAsFinancingActivities"), positive=True,
         yahoo=("InterestPaidSupplementalData", "InterestPaidCFO", "InterestPaidCFF")),
    Item("interest_net", "duration",    # income less expense, so a cost is negative
         us_gaap=("InterestIncomeExpenseNet", "InterestIncomeExpenseNonoperatingNet")),
    Item("depreciation", "duration",
         us_gaap=("DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
                  "DepreciationAmortizationAndAccretionNet", "Depreciation"),
         ifrs=("DepreciationAndAmortisationExpense", "AdjustmentsForDepreciationAndAmortisationExpense",
               "DepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss",
               "AdjustmentsForDepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss"),
         positive=True, yahoo=("DepreciationAmortizationDepletion", "DepreciationAndAmortization", "ReconciledDepreciation")),
    Item("eps_basic", "duration", us_gaap=("EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"),
         ifrs=("BasicEarningsLossPerShare", "BasicEarningsLossPerShareFromContinuingOperations"), per_share=True,
         yahoo=("BasicEPS",)),
    Item("shares_weighted", "duration",
         us_gaap=("WeightedAverageNumberOfSharesOutstandingBasic",), ifrs=("WeightedAverageShares",), shares=True,
         yahoo=("BasicAverageShares",)),
    Item("cfo", "duration",
         us_gaap=("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
         ifrs=("CashFlowsFromUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivitiesContinuingOperations"),
         yahoo=("OperatingCashFlow",)),
    Item("capex", "duration",
         us_gaap=("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
         ifrs=("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
               "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"),
         positive=True, extension=r"^(PurchaseOfPropertyPlantAndEquipment\w*|\w*CapitalExpenditure\w*)$",
         partial=("PaymentsForCapitalImprovements", "PaymentsToAcquireOtherPropertyPlantAndEquipment",
                  "PaymentsToAcquireOtherProductiveAssets", "PaymentsToAcquireMachineryAndEquipment"),
         lines=("PaymentsToAcquireOilAndGasPropertyAndEquipment", "PaymentsToAcquireOilAndGasProperty"),
         yahoo=("CapitalExpenditure", "PurchaseOfPPE")),
    Item("capex_intangibles", "duration",
         us_gaap=("PaymentsToAcquireIntangibleAssets",),
         ifrs=("PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",), positive=True),
    Item("dividends_paid", "duration",
         us_gaap=("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"),
         ifrs=("DividendsPaidClassifiedAsFinancingActivities", "DividendsPaid"), positive=True, yahoo=("CashDividendsPaid",)),
    Item("total_assets", "instant", us_gaap=("Assets",), ifrs=("Assets", "EquityAndLiabilities"), yahoo=("TotalAssets",)),
    Item("noncurrent_assets", "instant", us_gaap=("AssetsNoncurrent",), ifrs=("NoncurrentAssets",),
         yahoo=("TotalNonCurrentAssets",)),
    Item("current_assets", "instant", us_gaap=("AssetsCurrent",), ifrs=("CurrentAssets",), yahoo=("CurrentAssets",)),
    Item("current_liabilities", "instant", us_gaap=("LiabilitiesCurrent",), ifrs=("CurrentLiabilities",),
         yahoo=("CurrentLiabilities",)),
    Item("total_liabilities", "instant", us_gaap=("Liabilities",), ifrs=("Liabilities",),
         yahoo=("TotalLiabilitiesNetMinorityInterest",)),
    Item("receivables", "instant",
         us_gaap=("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"),
         ifrs=("TradeAndOtherCurrentReceivables", "CurrentTradeReceivables", "TradeAndOtherReceivables"),
         yahoo=("AccountsReceivable", "Receivables")),
    Item("ppe", "instant",
         us_gaap=("PropertyPlantAndEquipmentNet",
                  "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization"),
         ifrs=("PropertyPlantAndEquipment",), yahoo=("NetPPE",)),
    Item("cash", "instant",
         us_gaap=("CashAndCashEquivalentsAtCarryingValue",
                  "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"),
         ifrs=("CashAndCashEquivalents",), yahoo=("CashAndCashEquivalents",)),
    Item("debt_total", "instant",
         us_gaap=("DebtLongtermAndShorttermCombinedAmount", "LongTermDebt", "DebtInstrumentCarryingAmount",
                  "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"),
         ifrs=("Borrowings",), extension=r"^(?i:(?:total)?interestbearing(?:liabilities|debt))$", yahoo=("DebtWithoutLeases",)),
    Item("debt_noncurrent", "instant",
         us_gaap=("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"),
         ifrs=("LongtermBorrowings",), yahoo=("LongTermDebt",)),
    Item("debt_current", "instant",
         us_gaap=("DebtCurrent", "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
         ifrs=("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "CurrentPortionOfLongtermBorrowings"),
         yahoo=("CurrentDebt",)),
    Item("short_borrowings", "instant", us_gaap=("ShortTermBorrowings", "CommercialPaper"), ifrs=("ShorttermBorrowings",)),
    # Borrowings by type, which many companies give instead of the lines above, or next to them (fundamentals.borrowings).
    Item("debt_types_noncurrent", "instant",
         us_gaap=("LongTermLineOfCredit", "LongTermNotesPayable", "SeniorLongTermNotes", "ConvertibleDebtNoncurrent",
                  "ConvertibleLongTermNotesPayable", "SecuredLongTermDebt", "UnsecuredLongTermDebt", "LongTermLoansPayable",
                  "LongTermLoansFromBank", "NotesPayableToBankNoncurrent", "LongTermNotesAndLoans", "MediumtermNotesNoncurrent",
                  "OtherLongTermDebtNoncurrent"),
         ifrs=("NoncurrentPortionOfNoncurrentLoansReceived", "NoncurrentPortionOfNoncurrentBondsIssued",
               "NoncurrentPortionOfNoncurrentNotesAndDebenturesIssued", "NoncurrentPortionOfNoncurrentCommercialPapersIssued",
               "NoncurrentPortionOfNoncurrentSecuredBankLoansReceived",
               "NoncurrentPortionOfNoncurrentUnsecuredBankLoansReceived", "NoncurrentPortionOfOtherNoncurrentBorrowings",
               "NoncurrentDebtInstrumentsIssued", "NoncurrentFinancialLiabilitiesAtAmortisedCost"),
         extension=_own_debt("non-?current|long-?term"), local=_local_debt(short=False), combine="sum"),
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
               "OtherCurrentBorrowingsAndCurrentPortionOfOtherNoncurrentBorrowings",
               "CurrentDebtInstrumentsIssued", "CurrentFinancialLiabilitiesAtAmortisedCost"),
         extension=_own_debt("current|short-?term"), local=_local_debt(short=True), combine="sum"),
    Item("debt_types_total", "instant",
         us_gaap=("DebtAndCapitalLeaseObligations", "NotesAndLoansPayable", "NotesPayable", "SeniorNotes", "ConvertibleDebt",
                  "ConvertibleNotesPayable", "SecuredDebt", "UnsecuredDebt", "LoansPayable", "LineOfCredit",
                  "OtherLongTermDebt", "OtherNotesPayable", "OtherLoansPayable"),
         combine="max"),
    Item("financial_noncurrent", "instant",
         ifrs=("NoncurrentFinancialLiabilities", "OtherNoncurrentFinancialLiabilities"), extension=_own_financial("non-?current")),
    Item("financial_current", "instant",
         ifrs=("CurrentFinancialLiabilities", "OtherCurrentFinancialLiabilities"), extension=_own_financial("current")),
    Item("lease_liabilities", "instant",
         us_gaap=("FinanceLeaseLiability",),
         ifrs=("LeaseLiabilities",), yahoo=("CapitalLeaseObligations",)),
    Item("lease_noncurrent", "instant", us_gaap=("FinanceLeaseLiabilityNoncurrent",), ifrs=("NoncurrentLeaseLiabilities",),
         yahoo=("LongTermCapitalLeaseObligation",)),
    Item("lease_current", "instant", us_gaap=("FinanceLeaseLiabilityCurrent",), ifrs=("CurrentLeaseLiabilities",),
         yahoo=("CurrentCapitalLeaseObligation",)),
    Item("equity", "instant",
         us_gaap=("StockholdersEquity",),
         ifrs=("EquityAttributableToOwnersOfParent", "Equity"), yahoo=("StockholdersEquity", "CommonStockEquity")),
    Item("equity_total", "instant",     # with minority interest; some companies give only this
         us_gaap=("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",)),
    Item("minority_interest", "instant",
         us_gaap=("MinorityInterest",), ifrs=("NoncontrollingInterests",), yahoo=("MinorityInterest",)),
    Item("shares_outstanding", "instant",
         dei=("EntityCommonStockSharesOutstanding",),
         us_gaap=("CommonStockSharesOutstanding",),
         ifrs=("NumberOfSharesOutstanding",), shares=True, yahoo=("OrdinarySharesNumber",)),
)

FACT_COLUMNS = ["taxonomy", "concept", "unit", "start", "end", "value", "filed", "form", "accn"]


def wanted_concepts() -> dict[str, set[str]]:
    """Every concept any line item uses, by taxonomy."""
    out: dict[str, set[str]] = {"us-gaap": set(), "ifrs-full": set(), "dei": set()}
    for item in ITEMS:
        out["us-gaap"].update(item.us_gaap + item.partial + item.lines)
        out["ifrs-full"].update(item.ifrs)
        out["dei"].update(item.dei)
    return out


# The names of companies' own concepts that a line item reads.
OWN_CONCEPTS = re.compile("|".join(f"(?:{x})" for i in ITEMS for x in (i.extension, i.local) if x))


def plain(name: str) -> str:
    """A name without accents: DettesFinancièresCourantes becomes DettesFinancieresCourantes."""
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()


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


def parse_xbrl_json(doc: dict | str, filed: str, accn: str = "", concepts: dict[str, set[str]] | None = None) -> pd.DataFrame:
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
        if qname not in wanted and (prefix in standard or not OWN_CONCEPTS.match(plain(local))):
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
