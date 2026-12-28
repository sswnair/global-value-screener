"""Downloads. Each answer is checked before it is kept, and kept under data/cache.

Sources
    iShares          holdings feed behind ishares.com's holdings table (universe.py)
    State Street     daily holdings workbook of its FTSE All-Share fund (universe.py)
    SEC EDGAR        https://www.sec.gov/files/company_tickers_exchange.json
                     https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
                     https://www.sec.gov/Archives/edgar/daily-index/ (who filed what each day)
                     The SEC asks every program to name itself with a contact
                     email in the User-Agent header; set SEC_USER_AGENT, for
                     example "Jane Doe jane@example.com".
    filings.xbrl.org https://filings.xbrl.org/indexes/filings-YYYY.json (yearly
                     indexes by period end) and each report's xBRL-JSON. Its
                     API page asks programs to give a contact link in the
                     User-Agent header and to download an index again only
                     when it has changed.
    GLEIF            https://api.gleif.org/api/v1/lei-records?filter[isin]=...
    FRED             10-year government bond yields (API with FRED_API_KEY, else the graph download)
    Damodaran        implied ERP by month and the country risk workbook
    Yahoo Finance    monthly prices with dividends and exchange rates, through yfinance
"""

from __future__ import annotations

import datetime as dt
import gzip
import io
import json
import os
import pathlib
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

RETRY_STATUS = {429, 500, 502, 503, 504}
BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
# filings.xbrl.org and FRED turn away a script that says it is a browser.
AGENT = {"User-Agent": "global-value-screener (+https://github.com/sswnair/global-value-screener)"}


def _context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover - certifi is a dependency
        return ssl.create_default_context()


def get(url: str, headers: dict | None = None, tries: int = 3, timeout: float = 60.0, pause: float = 2.0,
        answer: dict | None = None) -> bytes:
    """GET a URL and return the body, trying again on a busy or failing server.
    The answer's headers are added to `answer` when it is given.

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
                if answer is not None:
                    answer.update(resp.headers.items())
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

def ishares_holdings(product_id: int, as_of: str | None = None, site: str = "ch") -> str:
    from .universe import feed_url, parse_feed
    text = get(feed_url(product_id, as_of, site)).decode("utf-8")
    parse_feed(text, str(product_id))  # checked before it is kept
    return text


# ---------------------------------------------------------------------------
# State Street
# ---------------------------------------------------------------------------

ALL_SHARE = ("https://www.ssga.com/uk/en_gb/institutional/library-content/products/fund-data/etfs/emea/"
             "holdings-daily-emea-en-spyf-gy.xlsx")


def all_share_holdings() -> bytes:
    """The daily holdings workbook of State Street's FTSE All-Share fund."""
    from .universe import parse_all_share
    data = get(ALL_SHARE)
    _, stocks = parse_all_share(data)  # checked before it is kept
    if len(stocks) < 300:
        raise ValueError(f"State Street's holdings workbook lists only {len(stocks)} stocks")
    return data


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


class Pace:
    """Spaces out requests from several threads: at least `gap` seconds
    between one start and the next."""

    def __init__(self, gap: float):
        self.gap, self.next, self.lock = gap, 0.0, threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next)
            self.next = start + self.gap
        time.sleep(max(0.0, start - now))


ACCOUNT_FORMS = {"10-K", "10-Q", "10-KT", "10-QT", "20-F", "40-F"}
EDGAR_DAILY = "https://www.sec.gov/Archives/edgar/daily-index"


def sec_index_days(start: dt.date, end: dt.date) -> list[dt.date]:
    """The days from start to end for which EDGAR has published an index of
    the day's filings (none for weekends and holidays)."""
    days = []
    span = {(start + dt.timedelta(days=n)) for n in range((end - start).days + 1)}
    for year, quarter in sorted({(d.year, (d.month - 1) // 3 + 1) for d in span}):
        try:
            doc = json.loads(get(f"{EDGAR_DAILY}/{year}/QTR{quarter}/index.json", sec_headers()))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:         # the first days of a quarter, before its first index
                continue
            raise
        for item in doc["directory"]["item"]:
            m = re.fullmatch(r"master\.(\d{8})\.idx", item["name"])
            if m:
                day = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
                if start <= day <= end:
                    days.append(day)
    return sorted(days)


def parse_master_index(text: str) -> set[int]:
    """The CIKs with an annual or quarterly report (or an amendment to one) in
    one of EDGAR's daily master indexes: lines of CIK|name|form|date|file."""
    out = set()
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) == 5 and parts[0].isdigit() and parts[2].removesuffix("/A") in ACCOUNT_FORMS:
            out.add(int(parts[0]))
    return out


def sec_filers(day: dt.date) -> set[int]:
    """The CIKs that filed an annual or quarterly report on a day."""
    url = f"{EDGAR_DAILY}/{day.year}/QTR{(day.month - 1) // 3 + 1}/master.{day:%Y%m%d}.idx"
    return parse_master_index(get(url, sec_headers()).decode("latin-1"))


# ---------------------------------------------------------------------------
# filings.xbrl.org and GLEIF
# ---------------------------------------------------------------------------

XBRL_ORG = "https://filings.xbrl.org"


def filings_index(year: int, folder: pathlib.Path | None = None) -> list[list]:
    """The year's filing index as rows of [lei, period_end, country, published,
    date_added, json_url, error_count, fxo_id]. With a folder, the rows are
    kept there: the file is only downloaded again when it has changed, and
    the kept rows are used when the site doesn't answer."""
    path = folder / f"filings-{year}.json" if folder is not None else None
    kept = json.loads(path.read_text()) if path is not None and path.exists() else None
    headers, answer = dict(AGENT), {}
    if kept and kept["last_modified"]:
        headers["If-Modified-Since"] = kept["last_modified"]
    try:
        doc = json.loads(get(f"{XBRL_ORG}/indexes/filings-{year}.json", headers, timeout=90, pause=10, answer=answer))
    except Exception as exc:
        if kept:                          # not changed (304), or no answer
            return kept["rows"]
        if getattr(exc, "code", None) == 404:   # no filing for that year yet
            return []
        raise
    rows = []
    for d in doc.get("data", []):
        a = d.get("attributes", {})
        fxo = a.get("fxo_id") or ""
        rows.append([fxo.split("-")[0], a.get("period_end"), a.get("country"), a.get("published"),
                     a.get("date_added"), a.get("json_url"), a.get("error_count"), fxo])
    if path is not None:
        folder.mkdir(parents=True, exist_ok=True)
        modified = {k.lower(): v for k, v in answer.items()}.get("last-modified")
        path.write_text(json.dumps({"last_modified": modified, "rows": rows}, separators=(",", ":")))
    return rows


def xbrl_json(path: str) -> dict:
    doc = json.loads(get(XBRL_ORG + urllib.parse.quote(path), AGENT, timeout=90, pause=10))    # some file names have spaces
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
        text = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}", AGENT).decode("utf-8")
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

def yahoo_london(isin: str) -> str | None:
    """The Yahoo symbol of the London listing with this ISIN, or None."""
    import yfinance as yf
    for quote in yf.Search(isin, max_results=8, news_count=0).quotes:
        symbol = str(quote.get("symbol", ""))
        if symbol.endswith(".L"):
            return symbol
    return None


YAHOO_ACCOUNTS = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
# Yahoo is moving to codes, and some names already come back empty (yfinance keeps the list).
YAHOO_CODES = {"EQ2CG_12M": "TotalRevenue", "EQBQ4_12M": "BasicEPS", "EQEZO_12M": "BasicAverageShares"}


def yahoo_accounts(symbol: str, names: list[str]) -> list[tuple[str, str, str | None, float]]:
    """(name, year end, currency, value) from Yahoo Finance's yearly accounts,
    asked for through yfinance's connection."""
    from yfinance.data import YfData
    types = ",".join([f"annual{name}" for name in names] + list(YAHOO_CODES))
    end = int(time.time()) + 86_400
    doc = YfData().get_raw_json(f"{YAHOO_ACCOUNTS}{symbol}?symbol={symbol}&type={types}&period1=1483142400&period2={end}")
    out = {}
    for item in (doc.get("timeseries") or {}).get("result") or []:
        for code, points in item.items():
            name = YAHOO_CODES.get(code) or code.removeprefix("annual")
            for p in points if code not in ("meta", "timestamp") else []:
                value = (p or {}).get("reportedValue") or (p or {}).get("restatedValue") or {}
                if "raw" in value and p.get("asOfDate") and (code not in YAHOO_CODES or (name, p["asOfDate"]) not in out):
                    out[name, p["asOfDate"]] = (p.get("currencyCode"), float(value["raw"]))
    return [(name, end, currency, value) for (name, end), (currency, value) in sorted(out.items())]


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
