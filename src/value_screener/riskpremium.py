"""The cost of equity's market inputs: risk-free rates and equity risk premiums.

Cost of equity (CAPM with a country premium, as in Damodaran's valuation books):

    ke = rf(currency) + beta x (ERP_mature + CRP_country)

rf             10-year government bond yield in the company's reporting
               currency. US dollar: FRED's daily Treasury yield (DGS10). Other
               currencies: the OECD's monthly long-term rates on FRED (euro:
               Germany). A monthly average, dated the first of its month, is
               used from 45 days after that date, once the month is over and
               the figure is out.
ERP_mature     Aswath Damodaran's implied equity risk premium for the S&P 500
               at the start of each month, "ERP (T12m)" in ERPbymonth.xlsx.
               This is the premium he uses for a mature, Aaa-rated market.
CRP_country    Damodaran's country risk premium for the company's country
               (iShares' country of risk), from his country risk workbook
               (sheet "ERPs by country"), updated each January and July. It is
               zero for Aaa countries such as Germany and Switzerland.

Sources
    https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx
    https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html
        (links to the latest ctryprem workbook)
    https://fred.stlouisfed.org (DGS10, IRLTLT01xxM156N)

Damodaran's workbooks use Excel's 1904 date system, which this module reads
from the workbook itself. The workbooks are read with the standard library
(zipfile and xml), so no spreadsheet package is needed.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pandas as pd

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

# iShares' country names that Damodaran spells differently.
COUNTRY_ALIASES = {
    "Korea (South)": "Korea",
    "Czech Republic": "Czech Republic",
    "Bermuda": "Bermuda",
}

# A monthly average dated the first of month M is used from that date plus
# MONTHLY_LAG days.
MONTHLY_LAG = 45


# ---------------------------------------------------------------------------
# Reading xlsx with the standard library
# ---------------------------------------------------------------------------

def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(data: bytes, sheet: str) -> tuple[list[list], bool]:
    """A worksheet's cells as rows of strings (None for empty cells), and
    whether the workbook uses the 1904 date system."""
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
    book = ET.fromstring(z.read("xl/workbook.xml"))
    pr = book.find(NS + "workbookPr")
    date1904 = pr is not None and pr.get("date1904") in ("1", "true")
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    ids = [s.get(REL) for s in book.iter(NS + "sheet") if s.get("name") == sheet]
    if not ids:
        raise ValueError(f"the workbook has no sheet named {sheet!r}")
    path = target[ids[0]].lstrip("/")
    path = path if path.startswith("xl/") else "xl/" + path
    rows = []
    for row in ET.fromstring(z.read(path)).iter(NS + "row"):
        cells = {}
        for c in row.iter(NS + "c"):
            v = c.find(NS + "v")
            kind = c.get("t")
            if kind == "s" and v is not None:
                val = shared[int(v.text)]
            elif kind == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(NS + "t"))
            else:
                val = v.text if v is not None else None
            cells[_col(c.get("r"))] = val
        if cells:
            rows.append([cells.get(i) for i in range(max(cells) + 1)])
    return rows, date1904


def excel_date(value, date1904: bool) -> pd.Timestamp:
    """An Excel date cell: a serial number (days since 1899-12-30, or since
    1904-01-01 in the 1904 system) or text such as "1-Sep-24"."""
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        base = dt.date(1904, 1, 1) if date1904 else dt.date(1899, 12, 30)
        return pd.Timestamp(base + dt.timedelta(days=int(float(text))))
    for fmt in ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return pd.Timestamp(dt.datetime.strptime(text, fmt))
        except ValueError:
            continue
    raise ValueError(f"not a date: {value!r}")


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return np.nan


# ---------------------------------------------------------------------------
# Damodaran's workbooks
# ---------------------------------------------------------------------------

def parse_erp_by_month(data: bytes) -> pd.DataFrame:
    """Damodaran's monthly implied ERP history (ERPbymonth.xlsx, sheet
    "Historical ERP"): one row per month start with the T-bond rate and the
    implied premium "ERP (T12m)", as decimals."""
    rows, d1904 = read_xlsx(data, "Historical ERP")
    header = [str(h).strip() if h else "" for h in rows[0]]
    need = {"Start of month": "month", "T.Bond Rate": "tbond", "ERP (T12m)": "erp"}
    missing = [k for k in need if k not in header]
    if missing:
        raise ValueError(f"ERPbymonth.xlsx has no column {missing}")
    idx = {k: header.index(k) for k in need}
    out = []
    for r in rows[1:]:
        if len(r) <= max(idx.values()) or r[idx["Start of month"]] in (None, ""):
            continue
        out.append({"month": excel_date(r[idx["Start of month"]], d1904),
                    "tbond": _num(r[idx["T.Bond Rate"]]), "erp": _num(r[idx["ERP (T12m)"]])})
    frame = pd.DataFrame(out).dropna(subset=["erp"]).sort_values("month").reset_index(drop=True)
    if frame.empty or not frame["erp"].between(0.005, 0.15).all():
        raise ValueError("ERPbymonth.xlsx: premiums missing or outside 0.5% to 15%")
    return frame


def parse_country_risk(data: bytes, min_countries: int = 100) -> tuple[pd.DataFrame, dict]:
    """Damodaran's country risk workbook, sheet "ERPs by country": one row per
    country with its Moody's rating, rating-based default spread, total
    equity risk premium and country risk premium (decimals). The second value
    holds the workbook's mature-market and US premiums and its update date."""
    rows, d1904 = read_xlsx(data, "ERPs by country")
    meta = {}
    header_row = None
    for i, r in enumerate(rows):
        first = str(r[0] or "").strip()
        if first.startswith("Date of update") and len(r) > 1 and r[1]:
            meta["updated"] = excel_date(r[1], d1904).date().isoformat()
        elif first.startswith("Enter the current risk premium for a mature equity market"):
            meta["mature_erp"] = next((_num(x) for x in r[1:] if np.isfinite(_num(x))), np.nan)
        elif first.startswith("Enter the current risk premium for the US"):
            meta["us_erp"] = next((_num(x) for x in r[1:] if np.isfinite(_num(x))), np.nan)
        elif first == "Country" and header_row is None:
            header_row = i
    if header_row is None:
        raise ValueError("the country risk sheet has no Country header")
    header = [str(h).strip() if h else "" for h in rows[header_row]]
    col = {name: header.index(name) for name in ("Country", "Moody's rating", "Rating-based Default Spread",
                                                 "Total Equity Risk Premium", "Country Risk Premium")
           if name in header}
    if len(col) < 5:
        raise ValueError(f"the country risk sheet is missing columns: found {sorted(col)}")
    out = []
    for r in rows[header_row + 1:]:
        name = str(r[col["Country"]] or "").strip() if len(r) > col["Country"] else ""
        if not name or len(r) <= col["Country Risk Premium"]:
            continue
        total, crp = _num(r[col["Total Equity Risk Premium"]]), _num(r[col["Country Risk Premium"]])
        if not (np.isfinite(total) and np.isfinite(crp)):
            continue
        out.append({"country": name, "rating": r[col["Moody's rating"]],
                    "default_spread": _num(r[col["Rating-based Default Spread"]]),
                    "total_erp": total, "crp": crp})
    frame = pd.DataFrame(out).drop_duplicates("country").reset_index(drop=True)
    if len(frame) < min_countries or not frame["crp"].between(-0.001, 0.30).all():
        raise ValueError("the country risk sheet does not look like Damodaran's table")
    return frame, meta


_UPDATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)"
                     r"\s+(\d{1,2}),\s*(\d{4})\s+update", re.I)


def latest_country_workbook(html: str, base: str = "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/") -> tuple[str, str]:
    """The newest country risk workbook linked from Damodaran's
    "Data: Current" page: (url, update date). Links read like
    <a href=".../ctrypremJuly26.xlsx">July 1, 2026 update</a>."""
    best = None
    for href, text in re.findall(r'<a[^>]+href="([^"]*ctryprem[^"]*\.xlsx?)"[^>]*>(.*?)</a>', html, re.I | re.S):
        m = _UPDATE.search(re.sub(r"<[^>]+>|\s+", " ", text))
        if not m:
            continue
        when = dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date()
        url = href if href.startswith("http") else base + href.lstrip("./")
        if best is None or when > best[1]:
            best = (url, when)
    if best is None:
        raise ValueError("no country risk workbook found on the page")
    return best[0], best[1].isoformat()


# ---------------------------------------------------------------------------
# Values on a date
# ---------------------------------------------------------------------------

def mature_erp(erp_by_month: pd.DataFrame, when) -> float:
    """Damodaran's implied ERP at the latest month start on or before `when`."""
    known = erp_by_month[erp_by_month["month"] <= pd.Timestamp(when)]
    return float(known["erp"].iloc[-1]) if len(known) else np.nan


def country_premium(table: pd.DataFrame, country: str) -> float:
    """A country's risk premium (CRP) from the country table; NaN when the
    country is not in it."""
    name = COUNTRY_ALIASES.get(country, country)
    hit = table.loc[table["country"] == name, "crp"]
    return float(hit.iloc[0]) if len(hit) else np.nan


def yield_on(series: pd.Series, when, monthly: bool) -> float:
    """A yield as known on `when`: the latest daily value on or before it, or
    the latest monthly value dated at least MONTHLY_LAG days before it."""
    when = pd.Timestamp(when)
    cutoff = when - pd.Timedelta(days=MONTHLY_LAG) if monthly else when
    known = series[series.index <= cutoff].dropna()
    return float(known.iloc[-1]) if len(known) else np.nan
