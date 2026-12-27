"""The universes: the stocks in index funds on the S&P 500, FTSE 100 and STOXX
600 (large caps) and on the Russell 2000, FTSE SmallCap and MSCI Europe Small
Cap (small caps).

iShares publishes each fund's holdings every business day, with the ISIN,
ticker, name, GICS sector, country, exchange, trading currency and closing
price of every line. The project reads the JSON feed behind the holdings
table on ishares.com (the same data as the "Download holdings" file).

Large cap funds
    CSPX  iShares Core S&P 500 UCITS ETF            (S&P 500)
    ISF   iShares Core FTSE 100 UCITS ETF           (FTSE 100)
    EXSA  iShares STOXX Europe 600 UCITS ETF (DE)   (STOXX Europe 600)

Small cap funds
    IWM   iShares Russell 2000 ETF                  (Russell 2000)
    SPYF  State Street SPDR FTSE UK All Share UCITS ETF, without the stocks in
          iShares' FTSE 100 and FTSE 250 funds      (FTSE SmallCap)
    ESCE  iShares MSCI Europe Small Cap UCITS ETF   (MSCI Europe Small Cap)

No fund follows the FTSE SmallCap on its own, but the FTSE All-Share is the
FTSE 100, the FTSE 250 and the FTSE SmallCap put together. State Street's
fund holds a sample of the index, so the smallest members can be missing.

The iShares funds are on its Swiss site, and IWM on its US site, so two
address patterns serve them, and each file names its holdings date. The feed's
price is in the fund's own currency (dollars for CSPX, pounds for ISF, euros
for EXSA): market value = units x price for every line. "marketCurrencyCode"
is the currency the stock trades in. Index levels are never used: S&P, FTSE
Russell and STOXX license them, while the funds' holdings are public.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import pandas as pd

# The large caps, the screen's first universe.
FUNDS = {
    "CSPX": {"product_id": 253743, "index": "S&P 500", "region": "US", "yahoo": "CSPX.L", "currency": "USD"},
    "ISF": {"product_id": 251795, "index": "FTSE 100", "region": "Europe", "yahoo": "ISF.L", "currency": "GBP"},
    "EXSA": {"product_id": 251931, "index": "STOXX 600", "region": "Europe", "yahoo": "EXSA.DE", "currency": "EUR"},
}

# The small caps. Each index is a region of its own, so its companies are
# ranked only against each other.
SMALL_FUNDS = {
    "IWM": {"product_id": 239710, "site": "us", "index": "Russell 2000", "region": "US", "currency": "USD"},
    "SPYF": {"index": "FTSE SmallCap", "region": "UK", "currency": "GBP"},
    "ESCE": {"product_id": 348766, "index": "MSCI Europe Small Cap", "region": "Europe", "currency": "EUR"},
}
FTSE_350 = {"ISF": 251795, "MIDD": 251796}   # iShares' FTSE 100 and FTSE 250 funds
UNIVERSES = {"large": FUNDS, "small": SMALL_FUNDS}
ALL_FUNDS = {**FUNDS, **SMALL_FUNDS}


def funds_of(lines: pd.DataFrame) -> dict:
    """The universe that a table of fund lines belongs to."""
    return SMALL_FUNDS if lines["fund"].isin(list(SMALL_FUNDS)).any() else FUNDS


# Feed field -> column name.
FIELDS = {
    "isin": "isin",
    "ticker": "ticker",
    "issueName": "name",
    "sectorName": "sector",
    "countryOfRisk": "country",
    "exchange": "exchange",
    "marketCurrencyCode": "currency",     # the listing's trading currency
    "unitPrice": "price",                 # in the fund's currency
    "holdingPercent": "weight",
    "unitsHeld": "units",
    "marketValue": "market_value",
    "assetClass": "asset_class",
}

# Yahoo Finance suffix for each exchange name iShares uses. US listings have none.
YAHOO_SUFFIX = {
    "New York Stock Exchange Inc.": "",
    "NASDAQ": "",
    "Cboe BZX": "",
    "NYSE": "",                           # the US site's names
    "Nyse Mkt Llc": "",
    "TXE": "",                            # Texas Stock Exchange
    "London Stock Exchange": ".L",
    "Nyse Euronext - Euronext Paris": ".PA",
    "Euronext Amsterdam": ".AS",
    "Nyse Euronext - Euronext Brussels": ".BR",
    "Nyse Euronext - Euronext Lisbon": ".LS",
    "Xetra": ".DE",
    "Deutsche Boerse Xetra": ".DE",
    "SIX Swiss Exchange": ".SW",
    "Borsa Italiana": ".MI",
    "Bolsa De Madrid": ".MC",
    "Nasdaq Omx Nordic": ".ST",
    "Omx Nordic Exchange Copenhagen A/S": ".CO",
    "Nasdaq Omx Helsinki Ltd.": ".HE",
    "Oslo Bors Asa": ".OL",
    "Warsaw Stock Exchange/Equities/Main Market": ".WA",
    "Athens Exchange S.A. Cash Market": ".AT",
    "Wiener Boerse Ag": ".VI",
    "Irish Stock Exchange - All Market": ".IR",
}

# Closed-end funds (London's investment trusts) trade against their own NAV,
# not on earnings, so a multiple-based screen does not apply to them. They
# are listed as left out. US names such as "Federal Realty Investment Trust"
# are operating companies, so the rule is used for European lines only.
FUND_NAME = re.compile(r"\b(?:INVESTMENT TRUST|TRUST FUND|FUND PLC|FUND LTD|HOLDINGS FUND)\b|\bWITAN\b")


@dataclass(frozen=True)
class Holdings:
    fund: str
    as_of: pd.Timestamp
    frame: pd.DataFrame


def feed_url(product_id: int, as_of: str | None = None, site: str = "ch") -> str:
    """The holdings feed for one fund; as_of (YYYYMMDD) asks for a past date.
    site is the iShares site the fund is on: "ch" or "us"."""
    if site == "us":
        url = ("https://www.ishares.com/varnish-api/blk-one01-product-data/product-data/api/v2/get-product-data"
               "?appSubType=ISHARES&appType=PRODUCT_PAGE&component=holdings.all&excludeContent=true&includeConfig=true"
               f"&locale=en_US&portfolioId={product_id}&targetSite=us-ishares&userType=individual")
        return url + (f"&asOfDate={as_of}" if as_of else "")
    url = ("https://www.ishares.com/varnish-api/uk-retail01-product-data/product-data/api/v2/get-product-data"
           "?appSubType=ISHARES&appType=PRODUCT_PAGE&component=holdings.all&excludeContent=true&includeConfig=true"
           f"&locale=en_CH&portfolioId={product_id}&targetSite=ch&userType=individual")
    return url + (f"&asOfDate={as_of}" if as_of else "")


def parse_feed(text: str, fund: str) -> Holdings:
    """One fund's holdings from the feed's JSON.

    The feed keeps each column as a list (dataPointsByNameMap.<field>.value),
    all the same length, plus the holdings date (asOfDate, as YYYYMMDD).

    Raises ValueError when the text is not a holdings feed or a column is
    missing or ragged.
    """
    try:
        doc = json.loads(text)
        points = doc["componentsByNameMap"]["holdings"]["containersByNameMap"]["all"]["dataPointsByNameMap"]
        as_of = pd.Timestamp(str(points["asOfDate"]["value"]))
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"not an iShares holdings feed: {exc}") from None
    columns = {}
    if "marketCurrencyCode" not in points and "currencyCode" in points:   # the US site's name for it
        points["marketCurrencyCode"] = points["currencyCode"]
    for field, name in FIELDS.items():
        if field not in points or points[field] is None or not isinstance(points[field].get("value"), list):
            raise ValueError(f"the {fund} feed has no {field} column")
        columns[name] = points[field]["value"]
    lengths = {len(v) for v in columns.values()}
    if len(lengths) != 1:
        raise ValueError(f"the {fund} feed's columns have different lengths: {sorted(lengths)}")
    frame = pd.DataFrame(columns)
    for col in ("price", "weight", "units", "market_value"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame.insert(0, "fund", fund)
    return Holdings(fund=fund, as_of=as_of, frame=frame)


# ---------------------------------------------------------------------------
# State Street's FTSE All-Share fund, for the FTSE SmallCap
# ---------------------------------------------------------------------------

# FTSE Russell sorts companies by the ICB industries. These are the GICS
# sector names iShares uses for the same industries.
ICB_SECTOR = {"Technology": "Information Technology", "Telecommunications": "Communication", "Basic Materials": "Materials"}
CLOSED_END = "Closed End Investments"   # the ICB sector of investment trusts


def parse_all_share(data: bytes) -> tuple[pd.Timestamp, pd.DataFrame]:
    """State Street's daily holdings workbook for its FTSE All-Share fund:
    the holdings date and one row per stock, in the feed's column names plus
    `closed_end`. The price is market value / units, in pounds.

    Raises ValueError when the workbook has another layout."""
    from .riskpremium import read_xlsx
    rows, _ = read_xlsx(data, "holdings")
    label = {str(r[0]).strip(): r[1] for r in rows[:8] if len(r) > 1 and r[0]}
    head = next((i for i, r in enumerate(rows[:20]) if r and str(r[0]).strip() == "ISIN"), None)
    if head is None or "Holdings As Of:" not in label:
        raise ValueError("not State Street's holdings workbook")
    as_of = pd.to_datetime(label["Holdings As Of:"], format="%d-%b-%Y")
    names = [str(c).strip() for c in rows[head]]
    need = ["ISIN", "Security Name", "Currency", "Number of Shares", "Percent of Fund", "Trade Country Name",
            "Sector Classification", "Industry Classification", "Base Market Value"]
    missing = [c for c in need if c not in names]
    if missing:
        raise ValueError(f"State Street's holdings workbook has no column {missing}")
    body = [(r + [None] * len(names))[:len(names)] for r in rows[head + 1:]
            if r and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", str(r[0] or ""))]
    raw = pd.DataFrame(body, columns=names)
    units = pd.to_numeric(raw["Number of Shares"], errors="coerce")
    value = pd.to_numeric(raw["Base Market Value"], errors="coerce")
    out = pd.DataFrame({
        "fund": "SPYF", "isin": raw["ISIN"], "ticker": None, "name": raw["Security Name"],
        "sector": raw["Industry Classification"].map(lambda x: ICB_SECTOR.get(x, x)),
        "country": raw["Trade Country Name"].map(lambda x: str(x).replace("C.I. ", "")),
        "exchange": "London Stock Exchange", "currency": "GBP", "price": value / units.where(units > 0),
        "weight": pd.to_numeric(raw["Percent of Fund"], errors="coerce"), "units": units, "market_value": value,
        "asset_class": "Equity", "closed_end": raw["Sector Classification"] == CLOSED_END,
    })
    return as_of, out


# What takeovers and spin-offs leave in IWM: contingent value rights, contra
# and escrow shares, warrants and unlisted stock. None of it is in the index.
UNLISTED = {"NO MARKET (E.G. UNLISTED)", "Non-Nms Quotation Service (Nnqs)"}
LEFTOVER_NAME = re.compile(r"\bCVR\b(?! ENERGY)|\bCONTRA\b|\bESCROW\b|\bWARRANTS?\b", re.I)


def drop_leftovers(frame: pd.DataFrame) -> pd.DataFrame:
    """IWM's lines without the ones that are not members of the Russell 2000."""
    name = frame["name"].astype(str)
    out = frame["exchange"].isin(UNLISTED) | frame["ticker"].isna() | name.str.contains(LEFTOVER_NAME)
    return frame[~out].reset_index(drop=True)


def ftse_small_cap(all_share: pd.DataFrame, ftse_350_isins: set[str]) -> pd.DataFrame:
    """The FTSE SmallCap companies in State Street's fund: its stocks that are
    not in iShares' FTSE 100 and FTSE 250 funds. Investment trusts are
    dropped here, because their value is that of the shares they hold."""
    keep = (~all_share["isin"].isin(ftse_350_isins) & ~all_share["closed_end"]
            & (all_share["weight"] > 0) & (all_share["price"] > 0))
    return all_share[keep].drop(columns="closed_end").reset_index(drop=True)


def yahoo_symbol(ticker: str, exchange: str) -> str | None:
    """The Yahoo Finance symbol for a listing, or None for an exchange not mapped.

    A space or slash in a share-class ticker becomes a dash (BRK B -> BRK-B,
    NOVO B -> NOVO-B.CO); a trailing dot is dropped (BT.A stays BT-A.L).
    """
    if exchange not in YAHOO_SUFFIX or not isinstance(ticker, str) or not ticker.strip():
        return None
    base = ticker.strip().rstrip(".")
    base = re.sub(r"[ ./]+", "-", base)
    return base + YAHOO_SUFFIX[exchange]


def yahoo_candidates(ticker: str, exchange: str) -> list[str]:
    """Yahoo symbols to try for a listing, best first. Nordic share classes
    are sometimes written without a space ("NOVOB"); Yahoo wants "NOVO-B.CO"."""
    first = yahoo_symbol(ticker, exchange)
    if first is None:
        return []
    out = [first]
    suffix = YAHOO_SUFFIX[exchange]
    t = str(ticker).strip()
    if suffix in (".ST", ".CO", ".HE", ".OL") and re.fullmatch(r"[A-Z]{3,}[AB]", t):
        out.append(t[:-1] + "-" + t[-1] + suffix)
    return out
