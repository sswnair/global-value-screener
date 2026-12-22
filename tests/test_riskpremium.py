import io
import zipfile
from xml.sax.saxutils import escape

import numpy as np
import pandas as pd
import pytest

from value_screener import riskpremium as rp


def make_xlsx(sheet: str, rows: list[list], date1904: bool = True) -> bytes:
    """A minimal workbook: inline strings and numbers, one sheet."""
    def cell(ref, v):
        if v is None:
            return ""
        if isinstance(v, str):
            return f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
        return f'<c r="{ref}"><v>{v}</v></c>'
    body = []
    for i, r in enumerate(rows, start=1):
        cells = "".join(cell(f"{chr(65 + j)}{i}", v) for j, v in enumerate(r))
        body.append(f'<row r="{i}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        pr = '<workbookPr date1904="1"/>' if date1904 else ""
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rel}>{pr}<sheets><sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="worksheet"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(body)}</sheetData></worksheet>')
    return buf.getvalue()


def test_excel_dates_in_both_systems_and_as_text():
    # Damodaran's workbooks use the 1904 system: 44895 is December 1, 2026.
    assert rp.excel_date("44895", True) == pd.Timestamp("2026-12-01")
    # In the 1900 system the same serial is November 30, 2022.
    assert rp.excel_date("44895", False) == pd.Timestamp("2022-11-30")
    assert rp.excel_date("1-Sep-24", True) == pd.Timestamp("2024-09-01")
    with pytest.raises(ValueError):
        rp.excel_date("soon", True)


def test_erp_by_month_reads_the_premium_column():
    # The last three rows of ERPbymonth.xlsx as published on November 30, 2026.
    rows = [["Start of month", "S&P 500", "T.Bond Rate", "ERP (T12m)"],
            ["44834", 7652, 0.0529, 0.037],
            ["44865", 7580, 0.0494, 0.0379],
            ["44895", 7345, 0.0496, 0.0397]]
    erp = rp.parse_erp_by_month(make_xlsx("Historical ERP", rows))
    assert erp["month"].tolist() == [pd.Timestamp("2026-10-01"), pd.Timestamp("2026-11-01"), pd.Timestamp("2026-12-01")]
    assert rp.mature_erp(erp, "2026-12-18") == pytest.approx(0.0397)
    assert rp.mature_erp(erp, "2026-11-30") == pytest.approx(0.0379)
    assert np.isnan(rp.mature_erp(erp, "2026-09-30"))
    with pytest.raises(ValueError):
        rp.parse_erp_by_month(make_xlsx("Historical ERP", [["Start of month", "T.Bond Rate"], ["44895", 0.05]]))


def test_country_risk_table():
    # Rows from Damodaran's July 1, 2026 country risk workbook.
    rows = [["Date of update:", "44742"],
            ["Enter the current risk premium for a mature equity market", None, None, None, 0.042],
            ["Enter the current risk premium for the US =", None, None, None, 0.0442],
            ["Country", "Region", "Moody's rating", "Rating-based Default Spread", "Total Equity Risk Premium", "Country Risk Premium"],
            ["Germany", "Western Europe", "Aaa", 0, 0.042, 0],
            ["Italy", "Western Europe", "Baa2", 0.015159398837462803, 0.065565217673610926, 0.023565217673610920],
            ["United Kingdom", "Western Europe", "Aa3", 0.0047724, 0.049418679637988627, 0.0074186796379886212],
            ["United States", "North America", "Aa1", 0.002186353678194708, 0.044186353678194708, 0.002186353678194708]]
    table, meta = rp.parse_country_risk(make_xlsx("ERPs by country", rows), min_countries=3)
    assert meta == {"updated": "2026-07-01", "mature_erp": 0.042, "us_erp": 0.0442}
    assert rp.country_premium(table, "Italy") == pytest.approx(0.0235652177)
    assert rp.country_premium(table, "Germany") == 0.0
    assert np.isnan(rp.country_premium(table, "Guernsey"))
    # Total premium = mature premium + country premium.
    t = table.set_index("country")
    assert (t["total_erp"] - t["crp"]).tolist() == pytest.approx([0.042] * 4)


def test_latest_country_workbook_link():
    page = ('<a href="https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctrypremJuly26.xlsx">July 1, 2026 update</a>'
            '<a href="https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctrypremApr26.xlsx">April 1, 2026 update</a>'
            '<a href="https://pages.stern.nyu.edu/~adamodar/pc/datasets/ctryprem.xlsx">January 1, 2026 update</a>')
    url, when = rp.latest_country_workbook(page)
    assert url.endswith("ctrypremJuly26.xlsx") and when == "2026-07-01"
    with pytest.raises(ValueError):
        rp.latest_country_workbook("<p>nothing here</p>")


def test_yields_known_on_a_date():
    daily = pd.Series([0.0499, 0.0498], index=pd.to_datetime(["2026-12-17", "2026-12-18"]))
    assert rp.yield_on(daily, "2026-12-18", monthly=False) == pytest.approx(0.0498)
    assert rp.yield_on(daily, "2026-12-17", monthly=False) == pytest.approx(0.0499)
    # The German 10-year: October 2026 average 3.4159%, November 3.2955%.
    monthly = pd.Series([0.034159, 0.032955], index=pd.to_datetime(["2026-10-01", "2026-11-01"]))
    # November's average is used from 45 days after November 1, December 16.
    assert rp.yield_on(monthly, "2026-12-18", monthly=True) == pytest.approx(0.032955)
    assert rp.yield_on(monthly, "2026-12-15", monthly=True) == pytest.approx(0.034159)
    assert np.isnan(rp.yield_on(monthly, "2026-11-01", monthly=True))
