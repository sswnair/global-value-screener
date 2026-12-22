"""Downloads. Each answer is checked before it is kept, and kept under data/cache.

Sources
    iShares          holdings feed behind ishares.com's holdings table (universe.py)
    SEC EDGAR        https://www.sec.gov/files/company_tickers_exchange.json
                     https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
                     The SEC asks every program to name itself with a contact
                     email in the User-Agent header; set SEC_USER_AGENT, for
                     example "Jane Doe jane@example.com".
    filings.xbrl.org https://filings.xbrl.org/indexes/filings-YYYY.json (yearly
                     indexes by period end) and each report's xBRL-JSON
    GLEIF            https://api.gleif.org/api/v1/lei-records?filter[isin]=...
    FRED             10-year government bond yields (API with FRED_API_KEY, else the graph download)
    Damodaran        implied ERP by month and the country risk workbook
    Yahoo Finance    monthly prices with dividends and exchange rates, through yfinance
"""

from __future__ import annotations

import gzip
import io
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

RETRY_STATUS = {429, 500, 502, 503, 504}
BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover - certifi is a dependency
        return ssl.create_default_context()


def get(url: str, headers: dict | None = None, tries: int = 3, timeout: float = 60.0, pause: float = 2.0) -> bytes:
    """GET a URL and return the body, trying again on a busy or failing server.

    Raises urllib.error.HTTPError for a status that is not worth repeating
    (such as 404), and RuntimeError after the last try.
    """
    headers = {"User-Agent": BROWSER, "Accept-Encoding": "gzip", **(headers or {})}
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout, context=_context()) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUS:
                raise
            last = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = str(getattr(exc, "reason", exc))
        if attempt < tries - 1:
            time.sleep(pause * (attempt + 1))
    raise RuntimeError(f"{_safe(url)} did not answer after {tries} tries ({last})")


def _safe(url: str) -> str:
    """A URL with any API key taken out, for messages."""
    parts = urllib.parse.urlsplit(url)
    query = [(k, "..." if k.lower() in ("api_key", "apikey", "key") else v) for k, v in urllib.parse.parse_qsl(parts.query)]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def sec_headers() -> dict:
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in agent:
        raise RuntimeError("Set SEC_USER_AGENT to your name and email (for example \"Jane Doe jane@example.com\"): "
                           "the SEC asks every program that downloads from EDGAR to identify itself.")
    return {"User-Agent": agent}


# ---------------------------------------------------------------------------
# iShares
# ---------------------------------------------------------------------------

def ishares_holdings(product_id: int, as_of: str | None = None) -> str:
    from .universe import feed_url, parse_feed
    text = get(feed_url(product_id, as_of)).decode("utf-8")
    parse_feed(text, str(product_id))  # checked before it is kept
    return text


# ---------------------------------------------------------------------------
# SEC
# ---------------------------------------------------------------------------

def sec_tickers() -> dict:
    doc = json.loads(get("https://www.sec.gov/files/company_tickers_exchange.json", sec_headers()))
    if doc.get("fields", [])[:3] != ["cik", "name", "ticker"]:
        raise ValueError("the SEC ticker file has an unexpected layout")
    return doc


def sec_companyfacts(cik: int) -> dict:
    doc = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json", sec_headers()))
    if "facts" not in doc:
        raise ValueError(f"CIK {cik}: not a company facts file")
    time.sleep(0.12)  # the SEC allows up to ten requests a second
    return doc


# ---------------------------------------------------------------------------
# filings.xbrl.org and GLEIF
# ---------------------------------------------------------------------------

XBRL_ORG = "https://filings.xbrl.org"


def filings_index(year: int) -> list[list]:
    """The year's filing index as rows of [lei, period_end, country, published,
    date_added, json_url, error_count, fxo_id]."""
    doc = json.loads(get(f"{XBRL_ORG}/indexes/filings-{year}.json", timeout=180))
    rows = []
    for d in doc.get("data", []):
        a = d.get("attributes", {})
        fxo = a.get("fxo_id") or ""
        rows.append([fxo.split("-")[0], a.get("period_end"), a.get("country"), a.get("published"),
                     a.get("date_added"), a.get("json_url"), a.get("error_count"), fxo])
    return rows


def xbrl_json(path: str) -> dict:
    doc = json.loads(get(XBRL_ORG + path, timeout=180))
    if "facts" not in doc:
        raise ValueError(f"{path}: not an xBRL-JSON report")
    return doc


def gleif_lei(isin: str) -> list[tuple[str, str, str]]:
    """[(lei, legal name, country)] for an ISIN; empty when GLEIF has none."""
    doc = json.loads(get(f"https://api.gleif.org/api/v1/lei-records?filter[isin]={urllib.parse.quote(isin)}"))
    return [(d["id"], d["attributes"]["entity"]["legalName"]["name"], d["attributes"]["entity"]["legalAddress"]["country"])
            for d in doc.get("data", [])]


# ---------------------------------------------------------------------------
# FRED yields
# ---------------------------------------------------------------------------

def fred_series(series: str) -> pd.Series:
    """One FRED series as a float Series by date: the API when FRED_API_KEY is
    set, else the graph download."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        url = (f"https://api.stlouisfed.org/fred/series/observations?series_id={series}"
               f"&api_key={key}&file_type=json")
        doc = json.loads(get(url))
        obs = pd.DataFrame(doc["observations"])
        s = pd.Series(pd.to_numeric(obs["value"], errors="coerce").values, index=pd.to_datetime(obs["date"]))
    else:
        text = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}").decode("utf-8")
        frame = pd.read_csv(io.StringIO(text))
        if frame.shape[1] != 2 or frame.columns[1] != series:
            raise ValueError(f"FRED sent no {series} file")
        s = pd.Series(pd.to_numeric(frame.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(frame.iloc[:, 0]))
    return s.dropna().rename(series) / 100.0


# ---------------------------------------------------------------------------
# Damodaran
# ---------------------------------------------------------------------------

DAMODARAN = "https://pages.stern.nyu.edu/~adamodar"


def damodaran_erp_by_month() -> bytes:
    """ERPbymonth.xlsx: the implied ERP for the S&P 500 at each month start."""
    from .riskpremium import parse_erp_by_month
    data = get(f"{DAMODARAN}/pc/implprem/ERPbymonth.xlsx")
    parse_erp_by_month(data)  # checked before it is kept
    return data


def damodaran_country_risk() -> tuple[bytes, str, str]:
    """The newest country risk workbook: (bytes, url, update date)."""
    from .riskpremium import latest_country_workbook, parse_country_risk
    page = get(f"{DAMODARAN}/New_Home_Page/datacurrent.html").decode("utf-8", errors="replace")
    url, updated = latest_country_workbook(page)
    data = get(url)
    parse_country_risk(data)
    return data, url, updated


# ---------------------------------------------------------------------------
# Yahoo Finance
# ---------------------------------------------------------------------------

def yahoo_prices(symbols: list[str], start: str, interval: str = "1mo") -> dict[str, pd.DataFrame]:
    """Closes from Yahoo Finance through yfinance: {"close": split-adjusted,
    "adjclose": split- and dividend-adjusted}, one column per symbol, by the
    bar's date (the first trading day of the month for monthly bars).
    Symbols Yahoo does not know come back as empty columns."""
    import yfinance as yf  # imported here so the rest of the project runs without it
    close, adj = [], []
    for i in range(0, len(symbols), 100):
        batch = symbols[i:i + 100]
        for attempt in range(3):
            try:
                data = yf.download(batch, start=start, interval=interval, auto_adjust=False, actions=False,
                                   progress=False, group_by="column", threads=True)
                break
            except Exception:  # Yahoo turns requests away for a while when busy
                if attempt == 2:
                    raise
                time.sleep(60)
        if not isinstance(data.columns, pd.MultiIndex):
            data.columns = pd.MultiIndex.from_product([data.columns, batch[:1]])
        close.append(data["Close"])
        adj.append(data["Adj Close"] if "Adj Close" in data.columns.get_level_values(0) else data["Close"])
    out = {"close": pd.concat(close, axis=1), "adjclose": pd.concat(adj, axis=1)}
    for k in out:
        out[k].index = pd.to_datetime(out[k].index).tz_localize(None)
        out[k] = out[k].loc[:, ~out[k].columns.duplicated()]
    return out
