"""The small cap screen's data: the Russell 2000, the FTSE SmallCap and the
MSCI Europe Small Cap.

The screen itself is the one the large caps go through (screen.py). This
module gets its inputs, which differ from the large caps' in three ways:

    members   three other funds (universe.SMALL_FUNDS), with State Street's
              FTSE All-Share workbook for the FTSE SmallCap
    accounts  about 2,000 US companies are too many to fetch every day, so
              each keeps its stored facts until EDGAR's daily index shows a
              new annual or quarterly report from it. European reports come
              from filings.xbrl.org, the latest and the one two years before,
              which together give four years of revenue
    prices    returns are only needed up to the last full month, so Yahoo is
              read once a month, and in between only for new members

There is no test of past picks. Small companies are often bought or delisted,
and free price data drops them, so a test would leave out many of the stocks
the screen would have held.

The cache (data/cache/small by default)
    holdings/          today's fund files
    members_new.csv    LEIs and Yahoo symbols found since
                       data/reference/small_caps.csv was made
    sec_facts.tsv.gz   company facts of the SEC filers, five years
    sec_state.json     the last EDGAR day read, and companies without facts
    esef/*.tsv         reports that data/panel does not have yet
    esef_index/        filings.xbrl.org's yearly indexes
    yahoo_YYYYMM.csv.gz  monthly closes, split- and dividend-adjusted
    part_YYYYMM.csv.gz   a new month's closes while Yahoo has sent only some
    fx_daily.csv       daily exchange rates
The SEC ticker file, the yields and Damodaran's workbooks are the large cap
screen's (data/cache). They are fetched again only when they are a day old.
"""

from __future__ import annotations

import datetime as dt
import gzip
import io
import json
import pathlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from . import panel, returns as rt, riskpremium, sources, universe, xbrl
from .pipeline import (FRED, Inputs, _write, esef_lines, first_filings, fred_frame, fx_series, lines_from_holdings, symbol_for,
                       yields_from_frame)
from .screen import STALE_DAYS, Links, normalize_ticker

YEARS = 5                # years of SEC facts kept: growth goes back three fiscal years
BEHIND_DAYS = 140        # a 10-Q is due 40 to 45 days after a quarter of 92
PRICE_MONTHS = 66        # five years of returns for the betas, and a few months to spare
YAHOO_GAP = 0.10         # the share of symbols Yahoo may have nothing for
MAX_RETURN = 3.0         # a month above +300% stays out of the betas (see clean_returns)
FRESH_HOURS = 20         # a shared file younger than this is not fetched again
ESEF_WORKERS = 6
ESEF_MINUTES = 20        # a run stops asking for reports after this; the next one goes on
FX = {**rt.FX_SYMBOLS, "CAD": "EURCAD=X"}
REFERENCE_COLUMNS = ["isin", "name", "lei", "legal_name", "yahoo"]


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------

def fetch_members(folder: pathlib.Path, log=print) -> None:
    """Today's fund files, each checked before it replaces the last one."""
    holdings = folder / "holdings"
    todo = {"IWM": (universe.SMALL_FUNDS["IWM"]["product_id"], "us"), "ESCE": (universe.SMALL_FUNDS["ESCE"]["product_id"], "ch"),
            **{name: (pid, "ch") for name, pid in universe.FTSE_350.items()}}
    for name, (pid, site) in todo.items():
        text = sources.ishares_holdings(pid, site=site)
        as_of = universe.parse_feed(text, name).as_of
        _write(holdings / f"{name}_{as_of:%Y%m%d}.json", text)
        log(f"iShares {name}: holdings of {as_of:%Y-%m-%d}")
    data = sources.all_share_holdings()
    as_of, _ = universe.parse_all_share(data)
    _write(holdings / f"SPYF_{as_of:%Y%m%d}.xlsx", data)
    log(f"State Street SPYF: holdings of {as_of:%Y-%m-%d}")
    for name in (*todo, "SPYF"):                       # keep a week of files
        for old in sorted(holdings.glob(f"{name}_*"))[:-5]:
            old.unlink()


def _latest(folder: pathlib.Path, name: str) -> pathlib.Path:
    files = sorted((folder / "holdings").glob(f"{name}_*"))
    if not files:
        raise FileNotFoundError(f"no {name} holdings in {folder / 'holdings'}: run the download first")
    return files[-1]


@dataclass(frozen=True)
class Members:
    as_of: pd.Timestamp         # the latest holdings date
    lines: pd.DataFrame         # the three funds' stock lines, in the pipeline's shape
    trusts: int                 # investment trusts left out of the FTSE SmallCap


def read_members(folder: pathlib.Path, reference: pd.DataFrame) -> Members:
    """The members in the latest fund files. FTSE SmallCap lines take their
    ticker from the reference table, because State Street's workbook has none."""
    funds = {name: universe.parse_feed(_latest(folder, name).read_text(), name) for name in ("IWM", "ESCE")}
    funds["IWM"] = replace(funds["IWM"], frame=universe.drop_leftovers(funds["IWM"].frame))
    isins = set()
    for name in universe.FTSE_350:      # iShares files investment trusts under "Other" and "Alternative", not "Equity"
        f = universe.parse_feed(_latest(folder, name).read_text(), name).frame
        isins |= set(f.loc[f["weight"] > 0, "isin"].dropna())
    as_of, all_share = universe.parse_all_share(_latest(folder, "SPYF").read_bytes())
    uk = universe.ftse_small_cap(all_share, isins)
    symbol = dict(zip(reference["isin"], reference["yahoo"]))
    uk["ticker"] = [str(symbol.get(i) or "").removesuffix(".L") for i in uk["isin"]]
    funds["SPYF"] = universe.Holdings("SPYF", as_of, uk)
    lines = lines_from_holdings({name: funds[name] for name in universe.SMALL_FUNDS})
    trusts = int((all_share["closed_end"] & ~all_share["isin"].isin(isins) & (all_share["weight"] > 0)).sum())
    return Members(max(h.as_of for h in funds.values()), lines, trusts)


def read_reference(data: pathlib.Path, folder: pathlib.Path | None = None) -> pd.DataFrame:
    """ISIN, LEI and Yahoo symbol of the European small caps: the stored table
    plus what download() has looked up since."""
    path = data / "reference" / "small_caps.csv"
    ref = pd.read_csv(path, keep_default_na=False) if path.exists() else pd.DataFrame(columns=REFERENCE_COLUMNS)
    extra = folder / "members_new.csv" if folder is not None else None
    if extra is not None and extra.exists():
        new = pd.read_csv(extra, keep_default_na=False)
        ref = pd.concat([ref[~ref["isin"].isin(new["isin"])], new], ignore_index=True)
    return ref


def update_reference(folder: pathlib.Path, data: pathlib.Path, log=print) -> None:
    """Look up the LEI of each European stock that is in no stored table, and
    the Yahoo symbol of each FTSE SmallCap stock."""
    known = read_reference(data, folder)
    lines = read_members(folder, known).lines
    europe = lines[lines["fund"] != "IWM"].drop_duplicates("isin")
    large = pd.read_csv(data / "reference" / "isin_lei.csv", keep_default_na=False)
    has_lei = set(known["isin"]) | set(large["isin"])
    has_symbol = set(known.loc[known["yahoo"] != "", "isin"])
    rows = {r.isin: r._asdict() for r in known.itertuples(index=False)}
    lei_of = dict(zip(large["isin"], zip(large["lei"], large["legal_name"])))
    todo = [(r.isin, r.name, r.fund) for r in europe.itertuples(index=False)
            if r.isin not in has_lei or (r.fund == "SPYF" and r.isin not in has_symbol)]
    if not todo:
        return

    def look(isin, name, fund):
        row = rows.get(isin) or {"isin": isin, "name": name, "lei": "", "legal_name": "", "yahoo": ""}
        if isin in lei_of:
            row["lei"], row["legal_name"] = lei_of[isin]
        elif not row["lei"]:
            for attempt in range(6):
                try:
                    hits = sources.gleif_lei(isin)
                    row["lei"], row["legal_name"] = hits[0][:2] if hits else ("", "")
                    break
                except Exception:       # GLEIF allows about one request a second
                    if attempt == 5:
                        raise
                    time.sleep(10)
        if fund == "SPYF" and not row["yahoo"]:
            try:
                row["yahoo"] = sources.yahoo_london(isin) or ""
            except Exception as exc:    # tried again tomorrow; the LEI is kept
                log(f"Yahoo search {isin}: {exc}")
        return row

    new, failed = {}, 0
    with ThreadPoolExecutor(4) as pool:
        jobs = {pool.submit(look, *t): t[0] for t in todo}
        for n, job in enumerate(as_completed(jobs), 1):
            try:
                new[jobs[job]] = job.result()
            except Exception as exc:    # tried again tomorrow
                failed += 1
                log(f"{jobs[job]}: {exc}")
            if n % 100 == 0:
                log(f"GLEIF: {n} of {len(todo)} stocks looked up")
    path = folder / "members_new.csv"
    have = pd.read_csv(path, keep_default_na=False) if path.exists() else pd.DataFrame(columns=REFERENCE_COLUMNS)
    out = pd.concat([have[~have["isin"].isin(list(new))], pd.DataFrame(new.values(), columns=REFERENCE_COLUMNS)], ignore_index=True)
    out.sort_values("isin").to_csv(path, index=False)
    log(f"GLEIF: {len(new)} stocks looked up, {sum(1 for r in new.values() if r['lei'])} with an LEI, {failed} to try again")


def read_links(cache: pathlib.Path, data: pathlib.Path, reference: pd.DataFrame) -> Links:
    tickers = json.loads((cache / "sec_tickers.json").read_text())
    ref = data / "reference"
    foreign = pd.concat([pd.read_csv(ref / "sec_foreign_filers.csv"), pd.read_csv(ref / "sec_foreign_filers_small.csv")])
    large = pd.read_csv(ref / "isin_lei.csv", keep_default_na=False)
    isin_lei = pd.concat([reference[["isin", "lei"]], large.loc[~large["isin"].isin(reference["isin"]), ["isin", "lei"]]])
    return Links.build(tickers, foreign, isin_lei.replace("", np.nan))


# ---------------------------------------------------------------------------
# SEC company facts
# ---------------------------------------------------------------------------

def _state(folder: pathlib.Path, data: pathlib.Path) -> dict:
    """The last EDGAR day read and the companies without facts, from the
    cache, else from the stored panel."""
    for path in (folder / "sec_state.json", data / "panel" / "sec_small_state.json"):
        if path.exists():
            return json.loads(path.read_text())
    return {"read_to": None, "no_facts": []}


def read_sec(folder: pathlib.Path | None, data: pathlib.Path) -> pd.DataFrame | None:
    """The stored company facts: the cache's once there is one, else the
    repository's panel."""
    for path in ([folder / "sec_facts.tsv.gz"] if folder else []) + [data / "panel" / "sec_small_facts.tsv.gz"]:
        if path.exists():
            return panel.read_sec(path)
    return None


def update_sec(folder: pathlib.Path, data: pathlib.Path, ciks: set[int], today: dt.date, log=print) -> None:
    """Fetch the facts of new members and of every member that has filed an
    annual or quarterly report since the last run. The last three days are
    read again, because the facts can take a while to follow a filing. For
    some companies they take months, so a member whose latest figures are
    more than BEHIND_DAYS old is asked for every time."""
    state, stored = _state(folder, data), read_sec(folder, data)
    have = set(stored["cik"].unique()) if stored is not None else set()
    changed, read_to = set(), state["read_to"]
    if read_to:
        try:
            days = sources.sec_index_days(dt.date.fromisoformat(read_to) - dt.timedelta(days=3), today)
            for day in days:
                changed |= sources.sec_filers(day)
            read_to = max([day.isoformat() for day in days] + [read_to])
        except Exception as exc:        # the stored facts stay in use; the same days are read tomorrow
            log(f"EDGAR's daily index: {exc}")
    else:
        read_to = (today - dt.timedelta(days=1)).isoformat()
    behind = set()
    if stored is not None:
        latest = stored[stored["taxonomy"] != "dei"].groupby("cik")["end"].max()
        behind = set(latest.index[latest < pd.Timestamp(today) - pd.Timedelta(days=BEHIND_DAYS)])
    todo = sorted((ciks - have - set(state["no_facts"])) | (ciks & (changed | behind)))
    log(f"SEC company facts: {len(todo)} of {len(ciks):,} companies to fetch")
    cutoff, pace, parts, none = pd.Timestamp(today) - pd.DateOffset(years=YEARS), sources.Pace(0.125), [], set()
    concepts = xbrl.wanted_concepts(small_caps=True)

    def fetch(cik):
        pace.wait()                     # the SEC allows up to ten requests a second
        facts = xbrl.parse_companyfacts(sources.sec_companyfacts(cik), concepts)
        facts = facts[facts["end"] >= cutoff]
        facts.insert(0, "cik", cik)
        return first_filings(facts)

    def keep():
        nonlocal stored, parts
        fresh = pd.concat(parts, ignore_index=True)
        old = stored[~stored["cik"].isin(fresh["cik"].unique())] if stored is not None else None
        stored = pd.concat([old, fresh], ignore_index=True) if old is not None and len(old) else fresh
        parts = []
        folder.mkdir(parents=True, exist_ok=True)
        panel.write_sec(stored, folder / "sec_facts.tsv.gz")

    with ThreadPoolExecutor(3) as pool:
        jobs = {pool.submit(fetch, cik): cik for cik in todo}
        for n, job in enumerate(as_completed(jobs), 1):
            try:
                facts = job.result()
                if len(facts):
                    parts.append(facts)
                else:
                    none.add(jobs[job])
            except Exception as exc:
                if "404" in str(exc):   # no XBRL facts under this number
                    none.add(jobs[job])
                else:
                    log(f"SEC CIK {jobs[job]}: {exc}")
            if n % 250 == 0:
                log(f"SEC company facts: {n} of {len(todo)}")
            if sum(len(p) for p in parts) > 400_000:
                keep()
    if parts:
        keep()
    found = {int(c) for c in stored["cik"].unique()} if stored is not None else set()
    _write(folder / "sec_state.json", json.dumps({"read_to": read_to, "no_facts": sorted((set(state["no_facts"]) | none) - found)}))
    log(f"SEC company facts: {len(ciks & found):,} companies stored")


# ---------------------------------------------------------------------------
# ESEF reports
# ---------------------------------------------------------------------------

def read_esef(cache: pathlib.Path | None, data: pathlib.Path) -> pd.DataFrame:
    """Every stored annual report: both screens' panels and what their
    downloads have added since."""
    frames = [panel.read_esef(path) for name in ("esef_facts", "esef_small_facts")
              if (path := data / "panel" / f"{name}.tsv.gz").exists()]
    if cache is not None:
        text = "".join(p.read_text() for d in (cache / "esef", cache / "small" / "esef") if d.exists() for p in sorted(d.glob("*.tsv")))
        if text:
            frames.append(panel.read_esef_lines(io.StringIO(text)))
    out = pd.concat(frames, ignore_index=True)
    return out.drop_duplicates(["lei", "report", "taxonomy", "concept", "unit", "start", "end", "value"]).reset_index(drop=True)


def annual_reports(facts: pd.DataFrame) -> set[tuple[str, str]]:
    """The (lei, report) pairs that are annual reports: the last period with
    any income or cash flow figure is a full year, and no other full year in
    the report ends less than eleven months before it.

    Danish companies file their quarterly and half-year reports in XBRL too.
    Those can have last year's full-year figures as a comparative, and some
    also have the last twelve months, as DFDS does."""
    flows = facts[facts["start"].notna()]
    days = (flows["end"] - flows["start"]).dt.days + 1
    last = flows.groupby(["lei", "report"])["end"].max().rename("last")
    years = flows.loc[days.between(350, 380), ["lei", "report", "end"]].drop_duplicates().merge(last.reset_index(), on=["lei", "report"])
    before = (years["last"] - years["end"]).dt.days
    key = pd.MultiIndex.from_frame(years[["lei", "report"]])
    return set(key[before <= 10]) - set(key[before.between(20, 335)])


def reports_wanted(index: list[list], leis: set[str], have: set[tuple[str, str]], annual: set[tuple[str, str]],
                   today: dt.date) -> list[tuple[int, str, str, str, str]]:
    """The reports to fetch, as (priority, lei, period end, url, filed), from
    rows of filings.xbrl.org's yearly indexes: for each company the latest
    annual report, and one with revenue three years before it. That is the
    report of two years before, which has the year before it as its
    comparative, else the report of three years before. A company whose
    latest report is too old for the screen needs only that one, to show why
    it is left out, and comes last.

    `have` are the reports already stored and `annual` those of them that are
    annual reports. A company that files interim reports as well (its period
    ends are less than ten months apart more than once: once can be a change
    of year end) is asked for its latest report only until an annual one is
    found, and from then on for the ones that end in the same month."""
    best: dict[tuple[str, str], tuple] = {}
    filings: dict[str, set[int]] = {}
    for lei, end, _, published, added, url, errors, _ in index:
        filed = (published or added or "")[:10]
        if lei not in leis or not url or not filed or not end:
            continue
        if end > filed:         # listed under a day after it was filed: the file name has the right one
            named = re.search(r"\d{4}-\d\d-\d\d", url.rsplit("/", 1)[-1])
            if not named or named[0] > filed:
                continue
            end = named[0]
        filings.setdefault(lei, set()).add(dt.date.fromisoformat(end[:10]).toordinal())
        if (lei, end) in have and (lei, end) not in annual:
            continue
        score = (0 if published else 1, errors or 0)
        if (lei, end) not in best or score < best[(lei, end)][0]:
            best[(lei, end)] = (score, url, filed)
    ends: dict[str, list[str]] = {}
    for lei, end in best:
        ends.setdefault(lei, []).append(end)
    year_end = {lei: end[5:7] for lei, end in sorted(annual)}
    out = []
    for lei, dates in ends.items():
        dates, days = sorted(dates), sorted(filings[lei])
        several = sum(b - a < 300 for a, b in zip(days, days[1:])) > 1
        if several and lei in year_end:
            dates, several = [d for d in dates if d[5:7] == year_end[lei]], False
            if not dates:
                continue
        last = dates[-1]
        age = (today - dt.date.fromisoformat(last[:10])).days
        picks = [(0 if age <= STALE_DAYS["FY"] else 2, last)]
        if age <= STALE_DAYS["FY"] and not several:
            back = [d for years in (2, 3) for d in dates
                    if abs((dt.date.fromisoformat(last[:10]) - dt.date.fromisoformat(d[:10])).days - 365 * years) <= 40]
            if back and not any((lei, d) in have for d in back):
                picks.append((1, back[0]))
        out += [(p, lei, end, *best[(lei, end)][1:]) for p, end in picks if (lei, end) not in have]
    return sorted(out)


def without_debt(stored: pd.DataFrame, annual: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Each company's latest annual report, when it shows no borrowings among
    the lines the large cap screen reads."""
    names = {c for i in xbrl.ITEMS if i.name in ("debt_total", "debt_noncurrent", "debt_current") for c in i.ifrs}
    lines = stored[stored["concept"].isin(names)]
    return set(dict(sorted(annual)).items()) - set(zip(lines["lei"], lines["report"]))


def update_esef(cache: pathlib.Path, data: pathlib.Path, leis: set[str], today: dt.date, log=print, minutes: float = ESEF_MINUTES) -> None:
    stop, done, failed = time.monotonic() + minutes * 60, 0, set()
    folder, panel_file = cache / "small" / "esef", data / "panel" / "esef_small_facts.tsv.gz"
    folder.mkdir(parents=True, exist_ok=True)
    stored = read_esef(cache, data)
    annual = annual_reports(stored)
    read_here = {tuple(p.stem.split("_", 1)) for p in folder.glob("*.tsv")}
    if panel_file.exists():
        mine = panel.read_esef(panel_file)
        read_here |= set(zip(mine["lei"], mine["report"]))
    # The large cap screen doesn't read borrowings by type, so a report of its that shows none is read again.
    have = (set(zip(stored["lei"], stored["report"])) - without_debt(stored, annual)) | read_here
    concepts, own = xbrl.wanted_concepts(small_caps=True), xbrl.own_concepts(small_caps=True)
    index = []
    for year in range(today.year, today.year - 5, -1):      # the newest first
        if time.monotonic() > stop:
            break
        try:
            index += sources.filings_index(year, cache / "small" / "esef_index")
        except Exception as exc:
            log(f"filings.xbrl.org index {year}: {exc}")

    def fetch(job):
        _, lei, end, url, filed = job
        if time.monotonic() > stop:
            return None
        facts = xbrl.parse_xbrl_json(sources.xbrl_json(url), filed, accn=end, concepts=concepts, own=own)
        yearly = bool(annual_reports(facts.assign(lei=lei, report=end)))
        # An interim report leaves an empty file, so that it isn't fetched again.
        (folder / f"{lei}_{end}.tsv").write_text(esef_lines(facts, lei, end, filed) if yearly else "")
        return yearly

    for _ in range(6):                  # an interim report sends the search back to the one before it
        todo = [t for t in reports_wanted(index, leis, have, annual, today) if t[1:3] not in failed]
        if not todo or time.monotonic() > stop:
            break
        log(f"ESEF: {len(todo)} reports to fetch, for {len({t[1] for t in todo})} companies")
        with ThreadPoolExecutor(ESEF_WORKERS) as pool:
            jobs = {pool.submit(fetch, t): t[1:3] for t in todo}
            for job in as_completed(jobs):
                key = jobs[job]
                try:
                    yearly = job.result()
                except Exception as exc:
                    failed.add(key)
                    log(f"ESEF {key[0]} {key[1]}: {exc}")
                    continue
                if yearly is None:      # out of time
                    continue
                have.add(key)
                if yearly:
                    annual.add(key)
                done += 1
                if done % 100 == 0:
                    log(f"ESEF: {done} reports fetched")
    left = len(reports_wanted(index, leis, have, annual, today))
    log(f"ESEF: {done} new reports" + (f", {left} left for the next run" if left else ""))


# ---------------------------------------------------------------------------
# Yahoo, and the files shared with the large caps
# ---------------------------------------------------------------------------

def update_prices(folder: pathlib.Path, lines: pd.DataFrame, as_of: pd.Timestamp, log=print) -> None:
    """Monthly closes for every member, once a month, and daily exchange rates.
    A new month's file only replaces the last one when it is nearly complete;
    until then the next run goes on where this one stopped. The few symbols
    Yahoo has nothing for are asked for again each time."""
    symbols = {s for t, e in zip(lines["ticker"], lines["exchange"]) for s in universe.yahoo_candidates(t, e)}
    symbols |= {sym for sym, _ in rt.MARKET.values()} | set(FX.values())
    start = (as_of.to_period("M") - PRICE_MONTHS).to_timestamp().strftime("%Y-%m-%d")
    path, part = folder / f"yahoo_{as_of:%Y%m}.csv.gz", folder / f"part_{as_of:%Y%m}.csv.gz"
    stored = path if path.exists() else part
    have = pd.read_csv(stored, index_col=0, parse_dates=True) if stored.exists() else pd.DataFrame()
    folder.mkdir(parents=True, exist_ok=True)
    todo = sorted(symbols - set(have.columns))
    for attempt in range(3):
        if attempt:                     # Yahoo turns requests away for a while when busy
            time.sleep(60)
        if todo:
            new = sources.yahoo_prices(todo, start)["adjclose"].dropna(axis=1, how="all")
            have = pd.concat([have, new], axis=1).sort_index() if len(have.columns) else new
            log(f"Yahoo: monthly prices for {new.shape[1]:,} of {len(todo):,} symbols")
            todo = sorted(symbols - set(have.columns))
        if len(todo) <= YAHOO_GAP * len(symbols):
            break
    else:
        if len(have.columns):
            have.to_csv(part, compression="gzip")
        raise RuntimeError(f"Yahoo sent no prices for {len(todo):,} of {len(symbols):,} symbols")
    have.to_csv(path, compression="gzip")
    for other in [*folder.glob("yahoo_*.csv.gz"), *folder.glob("part_*.csv.gz")]:
        if other != path:
            other.unlink()
    daily = sources.yahoo_prices(sorted(FX.values()), (dt.date.today() - dt.timedelta(days=120)).isoformat(), "1d")
    daily["close"].to_csv(folder / "fx_daily.csv")


def clean_returns(adjclose: pd.DataFrame, as_of) -> pd.DataFrame:
    """Monthly returns for the betas. Prices of zero or less, which Yahoo has
    for a few small stocks after large dividends, count as missing. So do
    months in which a stock more than quadrupled: that is a share
    consolidation Yahoo hasn't adjusted for, or a jump that has nothing to
    do with the market, and one of them would decide the whole beta."""
    rets = rt.monthly_returns(adjclose.where(adjclose > 0), as_of)
    return rets.where(rets <= MAX_RETURN)


def _fresh(path: pathlib.Path) -> bool:
    """Whether the large cap download, or an earlier run today, has just
    fetched a file that both screens read."""
    return path.exists() and time.time() - path.stat().st_mtime < FRESH_HOURS * 3600


def update_tickers(cache: pathlib.Path) -> None:
    if not _fresh(cache / "sec_tickers.json"):
        _write(cache / "sec_tickers.json", json.dumps(sources.sec_tickers()))


def update_yields(cache: pathlib.Path) -> None:
    for series, _ in FRED.values():
        if not _fresh(cache / "fred" / f"{series}.csv"):
            _write(cache / "fred" / f"{series}.csv", sources.fred_series(series).to_csv())


def update_damodaran(cache: pathlib.Path) -> None:
    if not _fresh(cache / "damodaran" / "ERPbymonth.xlsx"):
        _write(cache / "damodaran" / "ERPbymonth.xlsx", sources.damodaran_erp_by_month())
    if not _fresh(cache / "damodaran" / "country_risk.json"):
        wb, url, updated = sources.damodaran_country_risk()
        _write(cache / "damodaran" / "country_risk.xlsx", wb)
        _write(cache / "damodaran" / "country_risk.json", json.dumps({"url": url, "updated": updated}))


# ---------------------------------------------------------------------------
# The download and the two ways to read it back
# ---------------------------------------------------------------------------

def download(cache: pathlib.Path, data: pathlib.Path, log=print, esef_minutes: float = ESEF_MINUTES) -> None:
    """Fetch what a live run needs into cache/small. A source that is down
    keeps its last copy; the error says which one it was."""
    folder, today = cache / "small", dt.date.today()
    folder.mkdir(parents=True, exist_ok=True)
    errors, lock = [], threading.Lock()

    def say(message):
        with lock:                      # two threads report at once
            log(message)

    def step(name, work, *args):
        try:
            work(*args)
        except Exception as exc:
            errors.append(name)
            say(f"{name}: {type(exc).__name__} {exc}")

    step("Fund holdings", fetch_members, folder, say)
    step("SEC ticker file", update_tickers, cache)
    step("FRED yields", update_yields, cache)
    step("Damodaran's workbooks", update_damodaran, cache)

    def europe():
        step("LEIs", update_reference, folder, data, say)
        reference = read_reference(data, folder)
        lines = read_members(folder, reference).lines
        links = read_links(cache, data, reference)
        leis = {links.isin_lei[i] for i in lines.loc[lines["fund"] != "IWM", "isin"] if i in links.isin_lei and i not in links.foreign_cik}
        step("ESEF reports", update_esef, cache, data, leis, today, say, esef_minutes)

    chain = threading.Thread(target=step, args=("European accounts", europe))
    chain.start()                       # filings.xbrl.org is slow, so it runs next to the rest
    reference = read_reference(data, folder)
    lines = read_members(folder, reference).lines
    links = read_links(cache, data, reference)
    keys = [links.key(i, t, f)[0] for i, t, f in zip(lines["isin"], lines["ticker"], lines["fund"])]
    step("SEC company facts", update_sec, folder, data, {int(k[4:]) for k in keys if k.startswith("cik:")}, today, say)
    chain.join()
    members = read_members(folder, read_reference(data, folder))
    step("Yahoo prices", update_prices, folder, members.lines, members.as_of, say)
    if errors:
        raise RuntimeError(f"these did not finish: {', '.join(errors)}")


def members_only(lines: pd.DataFrame, links: Links, sec: pd.DataFrame, esef: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The facts of the companies in the funds: the ESEF panels also hold the
    large caps', and the SEC table keeps companies that have left."""
    keys = {links.key(i, t, f)[0] for i, t, f in zip(lines["isin"], lines["ticker"], lines["fund"])}
    ciks = [int(k[4:]) for k in keys if k.startswith("cik:")]
    leis = [k[4:] for k in keys if k.startswith("lei:")]
    return sec[sec["cik"].isin(ciks)].reset_index(drop=True), esef[esef["lei"].isin(leis)].reset_index(drop=True)


def load_cache(cache: pathlib.Path, data: pathlib.Path) -> Inputs:
    """What the last download left, with the stored tables and panels."""
    folder = cache / "small"
    reference = read_reference(data, folder)
    members = read_members(folder, reference)
    as_of, prices = members.as_of, sorted(folder.glob("yahoo_*.csv.gz"))
    if not prices:
        raise FileNotFoundError(f"no Yahoo prices in {folder}: run the download first")
    adjclose = pd.read_csv(prices[-1], index_col=0, parse_dates=True)
    month = pd.to_datetime(prices[-1].name[6:12], format="%Y%m")      # the file's own month was not over
    daily = pd.read_csv(folder / "fx_daily.csv", index_col=0, parse_dates=True)
    fx = rt.fx_table({c: fx_series(adjclose[c], daily[c]) for c in FX.values() if c in adjclose and c in daily}, FX)
    rets = clean_returns(adjclose, min(as_of, month))
    yields = {}
    for ccy, (series, _) in FRED.items():
        yields[ccy] = pd.read_csv(cache / "fred" / f"{series}.csv", index_col=0, parse_dates=True).iloc[:, 0].dropna()
    erp = riskpremium.parse_erp_by_month((cache / "damodaran" / "ERPbymonth.xlsx").read_bytes())
    crp, _ = riskpremium.parse_country_risk((cache / "damodaran" / "country_risk.xlsx").read_bytes())
    links = read_links(cache, data, reference)
    sec, esef = members_only(members.lines, links, read_sec(folder, data), read_esef(cache, data))
    freshness = {
        "holdings": as_of.strftime("%Y-%m-%d"),
        "sec": pd.to_datetime(sec["filed"]).max().strftime("%Y-%m-%d"),
        "esef": pd.to_datetime(esef["filed"]).max().strftime("%Y-%m-%d"),
        "prices": rets.index.max().strftime("%Y-%m-%d"),
        "fx": fx.index.max().strftime("%Y-%m-%d"),
        "yields": {c: s.index.max().strftime("%Y-%m-%d") for c, s in yields.items()},
        "erp": erp["month"].max().strftime("%Y-%m-%d"),
        "country_risk": json.loads((cache / "damodaran" / "country_risk.json").read_text())["updated"],
    }
    return Inputs(as_of=as_of, lines=members.lines, links=links, sec=sec, esef=esef, fx=fx, yields=yields,
                  monthly={c for c, (_, m) in FRED.items() if m}, erp=erp, crp=crp, returns=rets,
                  freshness=freshness, notes={"investment_trusts": members.trusts})


# ---------------------------------------------------------------------------
# The offline sample
# ---------------------------------------------------------------------------

def load_sample(data: pathlib.Path) -> Inputs:
    """The committed inputs of the run the README describes (see data/README.md)."""
    s, ref = data / "sample" / "small", data / "reference"
    meta = json.loads((s / "sources.json").read_text())
    lines = pd.read_csv(s / "holdings.csv", dtype={"date": str})
    ciks = pd.read_csv(s / "us_ciks.csv", keep_default_na=False)
    reference = read_reference(data)
    large = pd.read_csv(ref / "isin_lei.csv", keep_default_na=False)
    isin_lei = pd.concat([large, reference[["isin", "lei"]]]).drop_duplicates("isin", keep="last")
    foreign = pd.concat([pd.read_csv(ref / "sec_foreign_filers.csv"), pd.read_csv(ref / "sec_foreign_filers_small.csv")])
    links = Links(ticker_cik=dict(zip(ciks["ticker"].map(normalize_ticker), ciks["cik"].astype(int))),
                  foreign_cik=dict(zip(foreign["isin"], foreign["cik"].astype(int))),
                  isin_lei={i: l for i, l in zip(isin_lei["isin"], isin_lei["lei"]) if l})
    sec, esef = members_only(lines, links, read_sec(None, data), read_esef(None, data))
    return Inputs(as_of=pd.Timestamp(meta["as_of"]), lines=lines, links=links, sec=sec, esef=esef,
                  fx=pd.read_csv(s / "fx.csv", index_col=0, parse_dates=True),
                  yields=yields_from_frame(pd.read_csv(s / "yields.csv")),
                  monthly={c for c, (_, m) in FRED.items() if m},
                  erp=pd.read_csv(s / "erp_by_month.csv", parse_dates=["month"]), crp=pd.read_csv(s / "country_risk.csv"),
                  returns=pd.read_csv(s / "returns.csv.gz", index_col=0, parse_dates=True),
                  freshness=meta["freshness"], notes=meta["notes"])


def save_sample(cache: pathlib.Path, data: pathlib.Path, inputs: Inputs) -> None:
    """Keep a run's inputs in the repository: the sample, and the tables and
    panels the next download starts from (used to make data/sample/small)."""
    s = data / "sample" / "small"
    s.mkdir(parents=True, exist_ok=True)
    inputs.lines.to_csv(s / "holdings.csv", index=False)
    us = inputs.lines.loc[inputs.lines["fund"] == "IWM", ["isin", "ticker"]].copy()
    us["cik"] = us["ticker"].map(lambda t: inputs.links.ticker_cik.get(normalize_ticker(t)))
    us.dropna(subset=["cik"]).astype({"cik": int}).to_csv(s / "us_ciks.csv", index=False)
    fx = inputs.fx[inputs.fx.index <= inputs.as_of]
    fx[fx.index.isin(rt.month_end(fx.index)) | (fx.index >= inputs.as_of - pd.Timedelta(days=45))].to_csv(s / "fx.csv")
    recent = {c: y[(y.index > inputs.as_of - pd.DateOffset(years=1)) & (y.index <= inputs.as_of)] for c, y in inputs.yields.items()}
    fred_frame(recent).to_csv(s / "yields.csv", index=False)
    inputs.erp[inputs.erp["month"] > inputs.as_of - pd.DateOffset(years=1)].to_csv(s / "erp_by_month.csv", index=False)
    inputs.crp.to_csv(s / "country_risk.csv", index=False)
    available = set(inputs.returns.columns)
    used = {symbol_for(t, e, available) for t, e in zip(inputs.lines["ticker"], inputs.lines["exchange"])} - {None}
    used |= {sym for sym, _ in rt.MARKET.values()} & available
    inputs.returns[sorted(used)].round(6).to_csv(s / "returns.csv.gz", compression="gzip")
    _write(s / "sources.json", json.dumps({"as_of": inputs.as_of.strftime("%Y-%m-%d"), "freshness": inputs.freshness,
                                           "notes": inputs.notes}, indent=2))
    # what the next download starts from
    folder, ref = cache / "small", read_reference(data, cache / "small")
    ref[ref["isin"].isin(inputs.lines["isin"])].sort_values("isin").to_csv(data / "reference" / "small_caps.csv", index=False)
    panel.write_sec(inputs.sec, data / "panel" / "sec_small_facts.tsv.gz")
    _write(data / "panel" / "sec_small_state.json", (folder / "sec_state.json").read_text())
    stored = data / "panel" / "esef_small_facts.tsv.gz"
    lines = []
    if stored.exists():
        with gzip.open(stored, "rt") as f:
            f.readline()
            lines.append(f.read())
    lines += [p.read_text() for p in sorted((folder / "esef").glob("*.tsv"))]
    panel.write_esef(lines, stored, "filings.xbrl.org")
