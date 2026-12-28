"""From reported facts to the figures a screen needs, as known on a given day.

A company's facts (see xbrl.py) are turned into a snapshot on a date t:
everything filed on or before t, the latest version of each number.

Conventions
    US companies file quarterly. Flow items (revenue, earnings, cash flow) are
    trailing twelve months (TTM) at the latest quarter end E:

        TTM(E) = YTD(E) + FY(previous year) - YTD(same quarter a year earlier)

    or the fiscal year itself when E is a year end. YTD is the longest
    period ending at E that is shorter than a year.
    European companies and foreign companies filing a 20-F report annually,
    so their flow items are the latest fiscal year and are up to about 14
    months old.
    Balance sheet items are the values at E. "Prior" figures are the same
    items a year earlier (at E - 1 year), as the Piotroski and Beneish scores
    compare one year with the one before.
    Period ends are matched within ten days to allow for 52/53-week years.

Derived items, each used only when the reported one is missing:
    revenue      = gross profit + cost of revenue
    gross profit = revenue - cost of revenue
    total assets = current + non-current assets
    equity       = total equity - minority interest
    SG&A         = selling + administrative expenses
    EBIT         = operating income, else pre-tax income + interest expense
    debt         = total borrowings, or the sum of the borrowing lines when
                   that is larger (see borrowings)
    FCF          = operating cash flow - capex (PP&E, plus intangibles when given)
    shares       = reported count, else the latest count in the 15 months
                   before E, else weighted average shares, else net income / EPS
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .xbrl import ITEMS, plain, unit_currency

TOL = 10                      # days
YEAR = 365                    # days
FIFTEEN_MONTHS = 455          # days
ANCHORS = ("net_income", "revenue", "cfo", "operating_income")
ALL_DUE = ("DebtCurrent", "CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings")     # everything due within a year
DEBT_LINES = ("debt_total", "debt_noncurrent", "debt_current", "short_borrowings", "debt_types_noncurrent",
              "debt_types_current", "debt_types_total", "financial_noncurrent", "financial_current")
EPOCH = np.datetime64("1970-01-01", "D")


@dataclass
class Snapshot:
    """A company's figures as known on `as_of`."""
    as_of: pd.Timestamp
    period_end: pd.Timestamp | None
    available: pd.Timestamp | None
    currency: str | None
    basis: str  # "TTM" or "FY"
    current: dict = field(default_factory=dict)
    prior: dict = field(default_factory=dict)
    revenue_history: dict = field(default_factory=dict)  # fiscal year end -> revenue
    sources: dict = field(default_factory=dict)  # item -> concept used, or "derived: ..."


def _days(series: pd.Series) -> np.ndarray:
    """Dates as whole days since 1970 (NaT becomes a very negative number)."""
    missing = pd.isna(series).values
    v = pd.to_datetime(series).values.astype("datetime64[D]")
    out = (v - EPOCH).astype("int64")
    out[missing] = -10**9
    return out


def _date(d: int) -> pd.Timestamp:
    return pd.Timestamp(EPOCH + np.timedelta64(int(d), "D"))


def day_number(when) -> int:
    return int((np.datetime64(pd.Timestamp(when).date()) - EPOCH).astype(int))


class ItemRows:
    """One line item's facts as arrays, sorted so that the first row of each
    period is the preferred concept's latest filing."""
    __slots__ = ("start", "end", "days", "value", "filed", "rank", "concept", "taxonomy", "currency", "combine")

    def __init__(self, rows: pd.DataFrame, combine: str = ""):
        rows = rows.sort_values(["start", "end", "rank", "filed"], ascending=[True, True, True, False], na_position="first")
        self.start = _days(rows["start"])
        self.end = _days(rows["end"])
        self.days = np.where(self.start > -10**8, self.end - self.start + 1, -1)
        self.value = rows["value"].to_numpy(dtype=float)
        self.filed = _days(rows["filed"])
        self.rank = rows["rank"].to_numpy(dtype=int)
        self.concept = rows["concept"].to_numpy(dtype=object)
        self.taxonomy = rows["taxonomy"].to_numpy(dtype=object)
        self.currency = rows["currency"].fillna("").to_numpy(dtype=object)
        self.combine = combine

    def known(self, t: int, currency: str | None = None) -> np.ndarray:
        """Index of the rows in use on day t: filed by t and for a period
        ending by t, one per period (the best concept, latest filing), or for
        an item that combines its concepts one per period and concept. With a
        currency, amounts in other currencies are left out (counts and other
        items without a currency are kept)."""
        use = (self.filed <= t) & (self.end <= t)
        if currency is not None:
            use &= (self.currency == currency) | (self.currency == "")
        ok = np.nonzero(use)[0]
        if not len(ok):
            return ok
        keys = (self.start[ok] + 10**9) * 10**6 + self.end[ok]
        if self.combine:
            keys = keys * 1000 + self.rank[ok]
        _, first = np.unique(keys, return_index=True)
        return ok[np.sort(first)]


class CompanyFacts:
    """A company's facts, split by line item once, so that snapshots on many
    dates are quick.

    A snapshot uses the currency of the latest report known on its date, so
    a company that changes the currency it reports in (Rentokil Initial went
    from pounds to dollars in 2025) is never mixed across the two."""

    def __init__(self, facts: pd.DataFrame, quarterly: bool):
        self.quarterly = quarterly
        self.items: dict[str, ItemRows] = {}
        self.filing_days = np.array([], dtype="int64")
        self.filing_currency: list[str] = []
        self.currency = None
        if facts.empty:
            return
        unit = facts["unit"].astype(str)
        cur = unit.map(unit_currency)
        per_share = (unit.str.contains("/") & unit.str.endswith("shares") & cur.notna()).values
        shares = (unit.str.endswith("shares") & ~unit.str.contains("/")).values
        money = (~unit.str.contains("/") & cur.notna()).values
        self.filing_days, self.filing_currency = filing_currencies(_days(facts["filed"])[money], cur[money].to_numpy(dtype=object))
        self.currency = self.filing_currency[-1] if self.filing_currency else None
        facts = facts.assign(currency=cur.where(money | per_share))
        is_instant = facts["start"].isna().values
        pairs = list(zip(facts["taxonomy"], facts["concept"]))
        for item in ITEMS:
            names = ([("dei", c) for c in item.dei] + [("us-gaap", c) for c in item.us_gaap] + [("ifrs-full", c) for c in item.ifrs]
                     + [("yahoo", c) for c in item.yahoo])
            if item.partial:
                split = partial_lines(facts, item)
                names += [("us-gaap", c) for c in item.partial if c not in split]
            rank = {pair: i for i, pair in enumerate(names)}
            mask = np.fromiter((p in rank for p in pairs), dtype=bool, count=len(pairs))
            if item.extension and not mask.any():
                # A company's own concept, matched by name, when no standard one reports the item.
                pattern = re.compile(item.extension)
                mask = np.fromiter((t == "ext" and bool(pattern.match(c)) for t, c in pairs), dtype=bool, count=len(pairs))
                for p, m in zip(pairs, mask):
                    if m:
                        rank[p] = rank.get(p, len(rank)) if item.combine else len(names)
            if item.local:
                pattern = re.compile(item.local)
                for i, (t, c) in enumerate(pairs):
                    if t == "ext" and pattern.match(plain(c)):
                        mask[i] = True
                        rank.setdefault((t, c), len(rank))
            if item.shares:
                mask &= shares
            elif item.per_share:
                mask &= per_share
            else:
                mask &= money
            mask &= is_instant if item.kind == "instant" else ~is_instant
            if not mask.any():
                continue
            rows = facts[mask].copy()
            rows["rank"] = [rank[p] for p in zip(rows["taxonomy"], rows["concept"])]
            if item.positive:
                rows["value"] = rows["value"].abs()
            self.items[item.name] = ItemRows(rows, item.combine)
        self.one_short_line = one_short_line(facts)

    # -- single numbers ------------------------------------------------------

    def _flow(self, r: ItemRows, idx: np.ndarray, end: int) -> tuple[float, str | None]:
        if not len(idx):
            return np.nan, None
        e, s, d, v = r.end[idx], r.start[idx], r.days[idx], r.value[idx]
        rank = r.rank[idx]
        annual = (d >= 350) & (d <= 380)
        hit = np.nonzero(annual & (np.abs(e - end) <= TOL))[0]
        if len(hit):
            j = hit[np.argmin(rank[hit])]
            return float(v[j]), str(r.concept[idx][j])
        if not self.quarterly:
            return np.nan, None
        part = np.nonzero((d >= 80) & (d < 350) & (np.abs(e - end) <= TOL))[0]
        if not len(part):
            return np.nan, None
        j = part[np.lexsort((rank[part], -d[part]))[0]]
        ys, ye, yd = s[j], e[j], d[j]
        prev_fy = np.nonzero(annual & (np.abs(e - (ys - 1)) <= TOL))[0]
        prev_ytd = np.nonzero((np.abs(s - (ys - YEAR)) <= TOL) & (np.abs(e - (ye - YEAR)) <= TOL) & (np.abs(d - yd) <= 15))[0]
        if not len(prev_fy) or not len(prev_ytd):
            return np.nan, None
        a = prev_fy[np.argmin(rank[prev_fy])]
        b = prev_ytd[np.argmin(rank[prev_ytd])]
        return float(v[j] + v[a] - v[b]), str(r.concept[idx][j])

    def _instant(self, r: ItemRows, idx: np.ndarray, end: int, lookback: int = 0) -> tuple[float, str | None]:
        if not len(idx):
            return np.nan, None
        e = r.end[idx]
        hit = np.nonzero(np.abs(e - end) <= TOL)[0]
        if not len(hit) and lookback:
            hit = np.nonzero((e <= end + TOL) & (e >= end - lookback))[0]
            if len(hit):
                hit = hit[e[hit] == e[hit].max()]
        if not len(hit):
            return np.nan, None
        j = hit[np.argmin(r.rank[idx][hit])]
        return float(r.value[idx][j]), str(r.concept[idx][j])

    def _combined(self, r: ItemRows, idx: np.ndarray, end: int) -> tuple[float, str | None]:
        """The sum or the largest of the item's lines at the balance sheet
        date. The same amount under two names is one line: Oracle files its
        long-term debt both as notes payable and as notes and loans."""
        near = idx[np.abs(r.end[idx] - end) <= TOL]
        if not len(near):
            return np.nan, None
        near = near[r.end[near] == r.end[near].max()]
        lines: dict[float, str] = {}
        for value, concept in zip(np.maximum(r.value[near], 0.0), r.concept[near]):
            lines.setdefault(float(value), str(concept))
        if r.combine == "max":
            return max(lines), lines[max(lines)]
        return sum(lines), " + ".join(c for v, c in lines.items() if v) or str(r.concept[near][0])

    def _shares(self, r: ItemRows, idx: np.ndarray, end: int, t: int) -> tuple[float, str | None]:
        """The cover-page count (dei) dated from E to t, else the balance
        sheet count at E or in the 15 months before it."""
        if not len(idx):
            return np.nan, None
        tax, e = r.taxonomy[idx], r.end[idx]
        cover = np.nonzero((tax == "dei") & (e >= end - TOL) & (e <= t))[0]
        if len(cover):
            j = cover[np.argmax(e[cover] * 10**6 + r.filed[idx][cover])]
            return float(r.value[idx][j]), "dei:" + str(r.concept[idx][j])
        return self._instant(r, idx[tax != "dei"], end, lookback=FIFTEEN_MONTHS)

    def _latest_year(self, r: ItemRows, idx: np.ndarray, end: int) -> tuple[float, str | None]:
        """The last full year that ended in the 15 months before `end`."""
        e, d = r.end[idx], r.days[idx]
        hit = np.nonzero((d >= 350) & (d <= 380) & (e <= end + TOL) & (e >= end - FIFTEEN_MONTHS))[0]
        if not len(hit):
            return np.nan, None
        j = hit[np.lexsort((r.rank[idx][hit], -e[hit]))[0]]
        return float(r.value[idx][j]), str(r.concept[idx][j])

    def _debt_day(self, known: dict, when: int) -> int:
        """The balance sheet to read the borrowings from: the one at `when`,
        or the last year end's for a company whose quarterly balance sheets
        never have them. Caterpillar's split every borrowing line between
        its two businesses, and only its annual report gives totals. One that
        had a line in the quarters before has paid off its debt."""
        lines = [self.items[n].end[known[n]] for n in DEBT_LINES if n in self.items]
        ends = np.unique(np.concatenate(lines)) if lines else np.array([], dtype=int)
        if not self.quarterly or np.any(np.abs(ends - when) <= TOL):
            return when
        before = ends[(ends < when) & (ends >= when - FIFTEEN_MONTHS)]
        if not len(before):
            return when
        last = int(before[-1])
        quarters_too = np.any((ends < last - TOL) & (ends > last - YEAR + 2 * TOL))
        return when if quarters_too else last

    # -- the snapshot ----------------------------------------------------------

    def currency_on(self, t: int) -> str | None:
        """The currency of the latest report filed by day t."""
        i = int(np.searchsorted(self.filing_days, t, side="right")) - 1
        return self.filing_currency[i] if i >= 0 else None

    def snapshot(self, as_of) -> Snapshot:
        as_of = pd.Timestamp(as_of)
        t = day_number(as_of)
        basis = "TTM" if self.quarterly else "FY"
        currency = self.currency_on(t)
        if not self.items or currency is None:
            return Snapshot(as_of, None, None, currency, basis)
        known = {name: r.known(t, currency) for name, r in self.items.items()}
        ends, firsts = [], []
        for name in ANCHORS:
            if name not in self.items:
                continue
            r, k = self.items[name], known[name]
            d = r.days[k]
            ok = ((d >= 350) & (d <= 380)) | (((d >= 80) & (d < 350)) if self.quarterly else np.zeros(len(d), bool))
            ends.append(r.end[k][ok])
            firsts.append(r.filed[k][ok])
        if not ends or not sum(len(e) for e in ends):
            return Snapshot(as_of, None, None, currency, basis)
        all_ends, all_filed = np.concatenate(ends), np.concatenate(firsts)
        end = int(all_ends.max())
        available = int(all_filed[np.abs(all_ends - end) <= TOL].min())
        snap = Snapshot(as_of, _date(end), _date(available), currency, basis)
        empty = np.array([], dtype=int)
        for label, when in (("current", end), ("prior", end - YEAR)):
            values, sources = {}, {}
            debt_day = self._debt_day(known, when)
            for item in ITEMS:
                r = self.items.get(item.name)
                k = known.get(item.name, empty)
                day = debt_day if item.name in DEBT_LINES else when
                if r is None:
                    v, src = np.nan, None
                elif item.name == "shares_outstanding":
                    v, src = self._shares(r, k, when, t if label == "current" else when + 120)
                elif item.combine:
                    v, src = self._combined(r, k, day)
                elif item.kind == "instant":
                    v, src = self._instant(r, k, day)
                else:
                    v, src = self._flow(r, k, when)
                    if src is None and item.name in ("interest_paid", "interest_net"):
                        v, src = self._latest_year(r, k, when)
                values[item.name] = v
                if src:
                    sources[item.name] = src
            derive(values, sources, self.one_short_line)
            setattr(snap, label, values)
            if label == "current":
                snap.sources = sources
        snap.revenue_history = self._revenue_history(known)
        return snap

    def _revenue_history(self, known: dict) -> dict:
        """Revenue by fiscal year end: reported, else gross profit + cost of
        revenue for years with both."""
        history = {}
        r = self.items.get("revenue")
        if r is not None:
            k = known["revenue"]
            ann = k[(r.days[k] >= 350) & (r.days[k] <= 380)]
            for j in ann[np.argsort(-r.rank[ann], kind="stable")]:
                history[_date(r.end[j])] = float(r.value[j])
        gp, cogs = self.items.get("gross_profit"), self.items.get("cost_of_revenue")
        if gp is not None and cogs is not None:
            ga = {int(gp.end[j]): gp.value[j] for j in known["gross_profit"] if 350 <= gp.days[j] <= 380}
            ca = {int(cogs.end[j]): cogs.value[j] for j in known["cost_of_revenue"] if 350 <= cogs.days[j] <= 380}
            for e in set(ga) & set(ca):
                history.setdefault(_date(e), float(ga[e] + ca[e]))
        return dict(sorted(history.items()))


def partial_lines(facts: pd.DataFrame, item, tolerance: float = 0.005) -> set[str]:
    """The item's partial concepts that this company uses for only one line
    of the item: those reported for some period next to another of the
    item's concepts with a different value (more than `tolerance` apart).

    Delta Air Lines reported 2025 capital spending of $4,499m as payments to
    acquire productive assets and $978m of it as other productive assets
    (ground property), so "other productive assets" is one line for Delta and
    is never used as its total."""
    concepts = set(item.us_gaap) | set(item.partial) | set(item.lines)
    rows = facts[(facts["taxonomy"] == "us-gaap") & facts["concept"].isin(concepts) & facts["start"].notna()]
    if rows.empty or not rows["concept"].isin(item.partial).any():
        return set()
    latest = (rows.sort_values("filed").drop_duplicates(["concept", "start", "end"], keep="last")
              .assign(value=lambda f: f["value"].abs()))
    split = set()
    for _, g in latest.groupby(["start", "end"]):
        if len(g) < 2:
            continue
        values = dict(zip(g["concept"], g["value"]))
        for c in item.partial:
            if c in values and any(abs(v - values[c]) > tolerance * max(abs(v), abs(values[c]), 1.0)
                                   for k, v in values.items() if k != c):
                split.add(c)
    return split


def one_short_line(facts: pd.DataFrame, tolerance: float = 0.02, share: float = 0.25) -> bool:
    """Whether the company's short-term borrowings line has the current part
    of its long-term debt in it. The two are then about the same number (at
    most `tolerance` apart) on at least a quarter of the balance sheets that
    show both, which two separate lines only are by chance.

    IBM's short-term debt of $7,013m on September 30, 2026 includes $7,009m of
    long-term debt due within a year. Home Depot's commercial paper of $5,609m
    comes on top of the $3,945m that is due."""
    rows = facts[(facts["taxonomy"] == "us-gaap") & facts["start"].isna() & (facts["value"] > 0)].sort_values("filed")
    def line(*concepts):
        return rows[rows["concept"].isin(concepts)].groupby("end")["value"].last()
    short, current = line("ShortTermBorrowings"), line("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")
    gap = (short / current - 1).dropna().abs()
    return bool(len(gap)) and float((gap <= tolerance).mean()) >= share


def filing_currencies(filed: np.ndarray, currency: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Each filing day (sorted) and the currency most of that day's amounts
    are in, ties going to the currency that comes first alphabetically."""
    if not len(filed):
        return np.array([], dtype="int64"), []
    frame = pd.DataFrame({"filed": filed, "currency": currency})
    counts = frame.groupby(["filed", "currency"]).size().reset_index(name="n")
    counts = counts.sort_values(["filed", "n", "currency"], ascending=[True, False, True])
    first = counts.drop_duplicates("filed")
    return first["filed"].to_numpy(dtype="int64"), [str(c) for c in first["currency"]]


def reporting_currency(facts: pd.DataFrame) -> str | None:
    """The currency of the company's latest report: the one most of the
    amounts filed on the latest filing day are in."""
    unit = facts["unit"].astype(str)
    cur = unit.map(unit_currency)
    money = (~unit.str.contains("/") & cur.notna()).values
    _, currencies = filing_currencies(_days(facts["filed"])[money], cur[money].to_numpy(dtype=object))
    return currencies[-1] if currencies else None


def snapshot(facts: pd.DataFrame, as_of, quarterly: bool) -> Snapshot:
    """A company's figures as known on `as_of` (see the module notes)."""
    return CompanyFacts(facts, quarterly).snapshot(as_of)


def _missing(v) -> bool:
    return v is None or not np.isfinite(v)


def derive(v: dict, sources: dict, one_short_line: bool = False) -> None:
    """Fill items that can be worked out from others (see the module notes)."""
    if _missing(v["revenue"]) and not _missing(v["gross_profit"]) and not _missing(v["cost_of_revenue"]):
        v["revenue"] = v["gross_profit"] + v["cost_of_revenue"]
        sources["revenue"] = "derived: gross profit + cost of revenue"
    if _missing(v["gross_profit"]) and not _missing(v["revenue"]) and not _missing(v["cost_of_revenue"]):
        v["gross_profit"] = v["revenue"] - v["cost_of_revenue"]
        sources["gross_profit"] = "derived: revenue - cost of revenue"
    if _missing(v["total_assets"]) and not _missing(v["current_assets"]) and not _missing(v["noncurrent_assets"]):
        v["total_assets"] = v["current_assets"] + v["noncurrent_assets"]
        sources["total_assets"] = "derived: current + non-current assets"
    if _missing(v["sga"]) and not (_missing(v["selling"]) and _missing(v["admin"])):
        v["sga"] = float(np.nansum([v["selling"], v["admin"]]))
        sources["sga"] = "derived: selling + administrative"
    total = v.pop("equity_total", np.nan)
    if not _missing(total) and _missing(v["equity"]):
        minority = v["minority_interest"]
        v["equity"] = total - (0.0 if _missing(minority) else minority)
        sources["equity"] = "derived: total equity - minority interest"
    if not _missing(v["operating_income"]):
        v["ebit"] = v["operating_income"]
        sources["ebit"] = sources.get("operating_income", "")
    elif not _missing(v["pretax_income"]) and not _missing(v["interest_expense"]):
        v["ebit"] = v["pretax_income"] + v["interest_expense"]
        sources["ebit"] = "derived: pre-tax income + interest expense"
    else:
        v["ebit"] = np.nan
    borrowings(v, sources, one_short_line)
    # Capital expenditure needs the property, plant and equipment line;
    # intangibles alone would overstate free cash flow.
    capex = v["capex"]
    if not _missing(capex) and not _missing(v["capex_intangibles"]):
        capex = capex + v["capex_intangibles"]
    v["capex_total"] = capex
    v["fcf"] = v["cfo"] - capex if not _missing(v["cfo"]) and not _missing(capex) else np.nan
    if _missing(v["shares_weighted"]) and not _missing(v["net_income"]) and not _missing(v["eps_basic"]) and v["eps_basic"] != 0:
        v["shares_weighted"] = v["net_income"] / v["eps_basic"]
        sources["shares_weighted"] = "derived: net income / basic EPS"
    if _missing(v["shares_outstanding"]) and not _missing(v["shares_weighted"]):
        v["shares_outstanding"] = v["shares_weighted"]
        sources["shares_outstanding"] = sources.get("shares_weighted", "weighted average shares")


def borrowings(v: dict, sources: dict, one_short_line: bool = False) -> None:
    """The company's debt. A filing can give it as a total, as a long-term
    and a short-term line, by type (a credit line, bank loans, bonds,
    convertible notes), or in several of these ways at once.

        long-term  = the larger of the reported line and the sum of the types
        short-term = the larger of the reported lines (the current part of
                     long-term debt + short-term borrowings) and the sum of
                     the types
        debt       = the larger of long-term + short-term and the reported total

    The short-term lines are not added when one has the other in it. US GAAP
    and IFRS both have a line for everything due within a year, and some US
    companies' short-term borrowings have the current part of long-term debt
    (`one_short_line`).

    A company with neither a total nor a long-term figure may give a total by
    type (notes payable, say); that counts when it is larger. One without any
    borrowing line takes its financial liabilities, which is what Italian and
    Spanish companies call their debt. One that shows only long-term debt takes
    the financial liabilities due within a year for the rest (Schneider
    Electric's are its short-term debt), and one that shows only short-term
    debt takes the non-current ones when they are larger than that.
    A company's own line that puts leases together with borrowings counts in
    full. Otherwise lease liabilities are left out on both sides of the
    Atlantic, because US GAAP keeps operating leases outside debt. The
    long-term figure replaces the reported one, which the Piotroski and
    Beneish scores read."""
    types = {k: v.pop(k) for k in ("debt_types_noncurrent", "debt_types_current", "debt_types_total",
                                   "financial_noncurrent", "financial_current")}

    def largest(*xs):
        return max((x for x in xs if not _missing(x)), default=np.nan)

    def total(*xs):
        return np.nan if all(_missing(x) for x in xs) else float(sum(x for x in xs if not _missing(x)))

    current, short = v["debt_current"], v["short_borrowings"]
    same = abs(short - current) <= 0.02 * max(short, current)               # one line with two names
    if sources.get("debt_current") in ALL_DUE:
        due, apart = current, 0.0 if same else short
    elif one_short_line or same:
        due, apart = largest(current, short), short - current
    else:
        due, apart = total(current, short), short
    reported, note = v["debt_total"], sources.get("debt_total", "")
    if note == "LongTermDebt" and apart > 0:                                # this concept leaves them out
        reported, note = reported + apart, "LongTermDebt + short-term borrowings"
    due = largest(due, types["debt_types_current"])
    long_term = largest(v["debt_noncurrent"], types["debt_types_noncurrent"])
    if _missing(reported):
        if _missing(long_term) and types["financial_noncurrent"] > due > 0:
            long_term = types["financial_noncurrent"]
        elif long_term > 0 and not due > 0 and types["financial_current"] > 0:
            due = types["financial_current"]
    parts = total(long_term, due)
    debt = largest(reported, parts)
    if _missing(reported) or parts > reported:
        note = "derived: long-term + short-term borrowings"
    if not long_term > 0 and not v["debt_total"] > 0 and types["debt_types_total"] > (0.0 if _missing(debt) else debt):
        debt = long_term = types["debt_types_total"]
        note = sources.get("debt_types_total", "")
    if _missing(debt):
        long_term = types["financial_noncurrent"]
        debt, note = total(long_term, types["financial_current"]), "derived: financial liabilities"
    v["debt"], v["debt_noncurrent"] = debt, long_term
    if not _missing(debt):
        sources["debt"] = note


def revenue_cagr(history: dict, end, years: int, max_age: int | None = None) -> float:
    """Compound annual growth of revenue over `years` fiscal years to `end`:

        CAGR = (R_end / R_(end - years)) ^ (1 / years) - 1

    NaN when either year is missing or a revenue is not positive. With
    `max_age`, also NaN when the last fiscal year with revenue is more than
    that many days before `end`: the company has since moved to a concept
    this project doesn't read, and older growth says little about today."""
    if not history or end is None:
        return np.nan
    ends = sorted(history)
    end = pd.Timestamp(end)
    last = [e for e in ends if abs((e - end).days) <= TOL] or [e for e in ends if e <= end]
    if not last:
        return np.nan
    e1 = last[-1]
    if max_age is not None and (end - e1).days > max_age:
        return np.nan
    target = e1 - pd.Timedelta(days=years * YEAR)
    first = [e for e in ends if abs((e - target).days) <= 20]
    if not first:
        return np.nan
    r0, r1 = history[first[0]], history[e1]
    if r0 <= 0 or r1 <= 0:
        return np.nan
    return (r1 / r0) ** (1.0 / years) - 1.0
