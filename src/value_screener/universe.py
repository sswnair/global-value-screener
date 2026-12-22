"""The universe: the stocks in iShares' S&P 500, FTSE 100 and STOXX 600 funds.

iShares publishes each fund's holdings every business day, with the ISIN,
ticker, name, GICS sector, country, exchange, trading currency and closing
price of every line. The project reads the JSON feed behind the holdings
table on ishares.com (the same data as the "Download holdings" file).

Funds
    CSPX  iShares Core S&P 500 UCITS ETF            (S&P 500)
    ISF   iShares Core FTSE 100 UCITS ETF           (FTSE 100)
    EXSA  iShares STOXX Europe 600 UCITS ETF (DE)   (STOXX Europe 600)

All three are on iShares' Swiss site, so one address pattern serves them, and
each file names its holdings date. The feed's price is in the fund's own
currency (dollars for CSPX, pounds for ISF, euros for EXSA): market value =
units x price for every line. "marketCurrencyCode" is the currency the stock
trades in. Index levels are never used: S&P, FTSE
Russell and STOXX license them, while the funds' holdings are public.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import pandas as pd

FUNDS = {
    "CSPX": {"product_id": 253743, "index": "S&P 500", "region": "US", "yahoo": "CSPX.L", "currency": "USD"},
    "ISF": {"product_id": 251795, "index": "FTSE 100", "region": "Europe", "yahoo": "ISF.L", "currency": "GBP"},
    "EXSA": {"product_id": 251931, "index": "STOXX 600", "region": "Europe", "yahoo": "EXSA.DE", "currency": "EUR"},
}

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


def feed_url(product_id: int, as_of: str | None = None) -> str:
    """The holdings feed for one fund; as_of (YYYYMMDD) asks for a past date."""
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
