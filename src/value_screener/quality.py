"""Earnings quality: the checks that keep a cheap stock from being a value trap.
Pure functions on a company's current and prior-year figures (fundamentals.py).

Piotroski F-score (Piotroski, 2000, "Value Investing: The Use of Historical
Financial Statement Information to Separate Winners from Losers", Journal of
Accounting Research 38). Nine yes/no signals, one point each:

    1  ROA > 0                       net income / total assets
    2  CFO > 0                       operating cash flow
    3  ROA up on the prior year
    4  CFO > net income              (earnings backed by cash)
    5  leverage down                 non-current debt / total assets
    6  current ratio up              current assets / current liabilities
    7  no new shares                 weighted shares not up by more than 1%
    8  gross margin up
    9  asset turnover up             revenue / total assets

Total assets are year-end values for both years (Piotroski uses the
beginning of each year; year-end keeps every input inside two filings).
Banks and insurers have no gross margin or current ratio; for them the four
signals that apply (1, 3, 5 and 7, with leverage as total liabilities /
total assets) are used.

Beneish M-score (Beneish, 1999, "The Detection of Earnings Manipulation",
Financial Analysts Journal 55(5)), eight-variable model:

    M = -4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI
        - 0.172 SGAI + 4.679 TATA - 0.327 LVGI

    DSRI  (receivables / sales) this year over last year
    GMI   gross margin last year over this year
    AQI   (1 - (current assets + PP&E) / total assets), this year over last
    SGI   sales this year over last year
    DEPI  depreciation rate (dep / (dep + PP&E)) last year over this year
    SGAI  (SG&A / sales) this year over last year
    LVGI  ((current liabilities + non-current debt) / total assets), this over last
    TATA  (net income - operating cash flow) / total assets

M above -1.78 flags a likely manipulator (Beneish's cut-off). Many companies
do not report a gross profit or a cost of sales line that fits, so an index
whose inputs are missing is set to 1, which means "no change": GMI, AQI,
DEPI, SGAI and LVGI may be filled this way, at most three of them. DSRI,
SGI and TATA, which carry the most weight, must be computed. The number of
filled indices is kept with the score (m_filled).

Accruals (Sloan, 1996, The Accounting Review 71(3)): (net income - operating
cash flow) / total assets. High accruals mean earnings that have not turned
into cash; the worst tenth of each region is flagged.
"""

from __future__ import annotations

import numpy as np

M_CUTOFF = -1.78


def _ok(*xs) -> bool:
    return all(x is not None and np.isfinite(x) for x in xs)


def _div(a, b):
    return a / b if _ok(a, b) and b != 0 else np.nan


def piotroski(cur: dict, pri: dict, financial: bool = False) -> dict:
    """The F-score signals (1 = pass, 0 = fail, NaN = can't tell), their sum
    and the number of signals that could be scored."""
    roa_t = _div(cur.get("net_income"), cur.get("total_assets"))
    roa_p = _div(pri.get("net_income"), pri.get("total_assets"))
    s = {}
    s["roa_positive"] = float(roa_t > 0) if _ok(roa_t) else np.nan
    s["roa_up"] = float(roa_t > roa_p) if _ok(roa_t, roa_p) else np.nan
    if financial:
        lev_t = _div(cur.get("total_liabilities"), cur.get("total_assets"))
        lev_p = _div(pri.get("total_liabilities"), pri.get("total_assets"))
        s["leverage_down"] = float(lev_t <= lev_p) if _ok(lev_t, lev_p) else np.nan
    else:
        cfo = cur.get("cfo")
        s["cfo_positive"] = float(cfo > 0) if _ok(cfo) else np.nan
        s["cfo_above_income"] = float(cfo > cur.get("net_income")) if _ok(cfo, cur.get("net_income")) else np.nan
        d_t, d_p = cur.get("debt_noncurrent"), pri.get("debt_noncurrent")
        if not _ok(d_t) and not _ok(d_p) and _ok(cur.get("total_assets"), pri.get("total_assets")):
            d_t = d_p = 0.0  # no non-current debt reported in either year
        lev_t, lev_p = _div(d_t, cur.get("total_assets")), _div(d_p, pri.get("total_assets"))
        s["leverage_down"] = float(lev_t <= lev_p) if _ok(lev_t, lev_p) else np.nan
        cr_t = _div(cur.get("current_assets"), cur.get("current_liabilities"))
        cr_p = _div(pri.get("current_assets"), pri.get("current_liabilities"))
        s["current_ratio_up"] = float(cr_t > cr_p) if _ok(cr_t, cr_p) else np.nan
        gm_t = _div(cur.get("gross_profit"), cur.get("revenue"))
        gm_p = _div(pri.get("gross_profit"), pri.get("revenue"))
        s["gross_margin_up"] = float(gm_t > gm_p) if _ok(gm_t, gm_p) else np.nan
        at_t = _div(cur.get("revenue"), cur.get("total_assets"))
        at_p = _div(pri.get("revenue"), pri.get("total_assets"))
        s["turnover_up"] = float(at_t > at_p) if _ok(at_t, at_p) else np.nan
    sh_t, sh_p = cur.get("shares_weighted"), pri.get("shares_weighted")
    s["no_new_shares"] = float(sh_t <= sh_p * 1.01) if _ok(sh_t, sh_p) and sh_p > 0 else np.nan
    scored = [v for v in s.values() if np.isfinite(v)]
    s["f_score"] = float(sum(scored)) if scored else np.nan
    s["f_signals"] = float(len(scored))
    return s


def beneish(cur: dict, pri: dict, max_filled: int = 3) -> dict:
    """The eight-variable M-score with its indices, the number of indices
    set to 1 for want of inputs, and the flag; NaN when DSRI, SGI or TATA
    can't be computed or more than `max_filled` indices are missing."""
    sales_t, sales_p = cur.get("revenue"), pri.get("revenue")
    out = {"m_score": np.nan, "m_filled": np.nan, "m_flag": np.nan}
    if not _ok(sales_t, sales_p) or sales_t <= 0 or sales_p <= 0:
        return out

    def soft(d):
        ca, ppe, ta = d.get("current_assets"), d.get("ppe"), d.get("total_assets")
        return 1 - (ca + ppe) / ta if _ok(ca, ppe, ta) and ta > 0 else np.nan

    def deprate(d):
        dep, ppe = d.get("depreciation"), d.get("ppe")
        return dep / (dep + ppe) if _ok(dep, ppe) and dep + ppe > 0 else np.nan

    def lev(d):
        cl, ltd, ta = d.get("current_liabilities"), d.get("debt_noncurrent"), d.get("total_assets")
        ltd = ltd if _ok(ltd) else 0.0
        return (cl + ltd) / ta if _ok(cl, ta) and ta > 0 else np.nan

    ni, cfo = cur.get("net_income"), cur.get("cfo")
    idx = {
        "dsri": _div(_div(cur.get("receivables"), sales_t), _div(pri.get("receivables"), sales_p)),
        "gmi": _div(_div(pri.get("gross_profit"), sales_p), _div(cur.get("gross_profit"), sales_t)),
        "aqi": _div(soft(cur), soft(pri)),
        "sgi": sales_t / sales_p,
        "depi": _div(deprate(pri), deprate(cur)),
        "sgai": _div(_div(cur.get("sga"), sales_t), _div(pri.get("sga"), sales_p)),
        "lvgi": _div(lev(cur), lev(pri)),
        "tata": _div(ni - cfo if _ok(ni, cfo) else np.nan, cur.get("total_assets")),
    }
    out.update(idx)
    if not _ok(idx["dsri"], idx["sgi"], idx["tata"]):
        return out
    filled = [k for k in ("gmi", "aqi", "depi", "sgai", "lvgi") if not _ok(idx[k])]
    if len(filled) > max_filled:
        return out
    v = {k: (1.0 if k in filled else x) for k, x in idx.items()}
    m = (-4.84 + 0.920 * v["dsri"] + 0.528 * v["gmi"] + 0.404 * v["aqi"] + 0.892 * v["sgi"] + 0.115 * v["depi"]
         - 0.172 * v["sgai"] + 4.679 * v["tata"] - 0.327 * v["lvgi"])
    out.update(m_score=m, m_filled=float(len(filled)), m_flag=float(m > M_CUTOFF))
    return out


def accruals(cur: dict) -> float:
    """Sloan's accrual ratio: (net income - operating cash flow) / total assets."""
    ni, cfo, ta = cur.get("net_income"), cur.get("cfo"), cur.get("total_assets")
    return (ni - cfo) / ta if _ok(ni, cfo, ta) and ta > 0 else np.nan


def cash_conversion(cur: dict) -> float:
    """Operating cash flow / net income, when net income is positive."""
    ni, cfo = cur.get("net_income"), cur.get("cfo")
    return cfo / ni if _ok(ni, cfo) and ni > 0 else np.nan


def passes(f_score: float, f_signals: float, m_flag: float, accrual_flag: bool, financial: bool) -> tuple[bool, str]:
    """The quality filter and, when it fails, why.

    Non-financials: an F-score of at least 5 out of 9 (or the same share of
    the signals that could be scored, with at least 7), no Beneish flag, and
    accruals outside the region's worst tenth. Financials: at least 3 of
    their 4 signals.
    """
    need = 3 if financial else 7
    if not np.isfinite(f_signals) or f_signals < need or not np.isfinite(f_score):
        return False, "too few Piotroski signals"
    share = f_score / f_signals
    if share < (3 / 4 if financial else 5 / 9) - 1e-9:
        return False, f"Piotroski {int(f_score)} of {int(f_signals)}"
    if not financial and m_flag == 1.0:
        return False, "Beneish flag"
    if not financial and accrual_flag:
        return False, "high accruals"
    return True, ""
