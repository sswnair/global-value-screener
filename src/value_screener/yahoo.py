"""Yearly accounts from Yahoo Finance, for the European companies whose
filings the screen can't use.

Swiss companies don't have to file accounts that a program can read, and
German ones are not on filings.xbrl.org. For some others the last report
there is old, has no share count, or doesn't show all of the debt. Yahoo
Finance has the last four or five years of nearly all of them. A company is
only read from here when its filings leave it out or leave its debt in doubt,
and the report says which ones are.

Yahoo doesn't say when a report came out. A year counts as public four months
after it ends, the most a listed company may take in the EU and Switzerland,
or on the day the download first finds it if that is sooner.

Yahoo's terms don't allow its data to be passed on, so the repository has none
of these figures and `--sample` leaves the companies out.

The cache (data/cache/accounts) has one file for each company, SYMBOL.tsv:
the day it was read, then name, year end, currency, value, first day seen.
"""

from __future__ import annotations

import datetime as dt
import pathlib
from collections.abc import Iterable

import numpy as np
import pandas as pd

from . import sources
from .fundamentals import CompanyFacts
from .screen import NOT_COMPANIES, Market, screen
from .universe import yahoo_candidates
from .xbrl import FACT_COLUMNS, ITEMS

LINES = {name: item for item in ITEMS for name in item.yahoo}
NAMES = sorted(set(LINES) - {"DebtWithoutLeases"} | {"TotalDebt"})
PUBLIC_AFTER = 120       # days from the year end
KEEP = 30                # days before a company's accounts are read again
AGAIN = 40               # companies read again in one run, the oldest first, so that the first day's don't all come back at once
FAILURES = 5             # Yahoo turns requests away when busy: after this many in a row the rest wait for the next run


# ---------------------------------------------------------------------------
# Download and cache
# ---------------------------------------------------------------------------

def update(folder: pathlib.Path, symbols: Iterable[str], today: dt.date, log=print) -> None:
    """Read the accounts that are not in the cache yet, and some of those that
    are a month old."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = {symbol: folder / f"{symbol}.tsv" for symbol in symbols}
    read_on = {symbol: dt.date.fromisoformat(path.read_text().split("\n", 1)[0]) for symbol, path in paths.items() if path.exists()}
    old = sorted((s for s, day in read_on.items() if (today - day).days >= KEEP), key=read_on.get)
    todo = [s for s in paths if s not in read_on] + old[:AGAIN]
    pace, done, failed = sources.Pace(0.7), 0, 0
    for symbol in todo:
        pace.wait()
        try:
            rows = sources.yahoo_accounts(symbol, NAMES)
        except Exception as exc:
            log(f"Yahoo accounts, {symbol}: {type(exc).__name__} {exc}")
            failed += 1
            if failed == FAILURES:
                break
            continue
        failed, done = 0, done + 1
        path, day = paths[symbol], today.isoformat()
        seen = {line.split("\t")[1]: line.split("\t")[4] for line in path.read_text().splitlines()[1:]} if path.exists() else {}
        lines = ["\t".join([name, end, currency or "", repr(float(value)), seen.get(end, day)]) for name, end, currency, value in rows]
        path.write_text("\n".join([day, *lines]) + "\n")
    if todo:
        log(f"Yahoo accounts: {done} companies read" + (f", {len(todo) - done} left for the next run" if done < len(todo) else ""))


def read(folder: pathlib.Path) -> pd.DataFrame:
    """Every company in the cache: symbol, name, end, currency, value, seen."""
    rows = [[path.name.removesuffix(".tsv"), *line.split("\t")]
            for path in sorted(folder.glob("*.tsv")) for line in path.read_text().splitlines()[1:]]
    out = pd.DataFrame(rows, columns=["symbol", "name", "end", "currency", "value", "seen"])
    return out.assign(end=pd.to_datetime(out["end"]), seen=pd.to_datetime(out["seen"]), value=out["value"].astype(float))


def freshness(folder: pathlib.Path) -> dict[str, str]:
    """The latest day any accounts were read, for the report's table of dates."""
    days = [path.read_text().split("\n", 1)[0] for path in folder.glob("*.tsv")]
    return {"yahoo_accounts": max(days)} if days else {}


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def to_facts(rows: pd.DataFrame, certificates: bool = False) -> pd.DataFrame:
    """One company's figures in the shape xbrl.py reads filings into.

    Years without net income, equity and total assets are dropped: for some
    weeks after a report Yahoo can have its revenue and little else.

    Debt is Yahoo's total less leases. When nothing is left the line is
    dropped, because that can also mean Yahoo has missed the borrowings (it
    shows only leases for Orange); the check on interest then decides
    (screen.debt_in_doubt).

    A share count at the year end that is not within a factor of five of the
    year's average is in another class of share, so the average is used.
    Lindt's year-end count is in registered shares, each worth ten of the
    participation certificates the funds hold. With `certificates`, both
    counts are dropped, and net income / earnings per share takes their
    place. Norwegian savings banks list equity certificates that own only
    part of the bank, and this gives the number that would own all of it."""
    rows = rows.drop(columns="symbol", errors="ignore")
    years = rows.pivot_table(index="end", columns="name", values="value", aggfunc="last").reindex(columns=NAMES)
    whole = (years["NetIncome"].fillna(years["NetIncomeCommonStockholders"]).notna()
             & years["StockholdersEquity"].fillna(years["CommonStockEquity"]).notna() & years["TotalAssets"].notna())
    share = years["OrdinarySharesNumber"] / years["BasicAverageShares"]
    unused = (rows["name"] == "OrdinarySharesNumber") & rows["end"].map((share < 0.2) | (share > 5.0))
    if certificates:
        unused |= rows["name"].isin(["OrdinarySharesNumber", "BasicAverageShares"])
    debt = rows[rows["name"] == "TotalDebt"]
    debt = debt.assign(name="DebtWithoutLeases", value=debt["value"] - debt["end"].map(years["CapitalLeaseObligations"].fillna(0.0)))
    rows = pd.concat([rows[~unused], debt[debt["value"] > 0]])
    rows = rows[rows["name"].isin(list(LINES)) & rows["value"].notna() & rows["end"].map(whole)]
    item = rows["name"].map(LINES)
    unit = [("shares" if i.shares else f"{c}/shares" if i.per_share else c) for i, c in zip(item, rows["currency"])]
    flow = np.array([i.kind == "duration" for i in item], dtype=bool)
    start = (rows["end"] - pd.DateOffset(years=1) + pd.Timedelta(days=1)).where(flow)
    filed = pd.concat([rows["seen"], rows["end"] + pd.Timedelta(days=PUBLIC_AFTER)], axis=1).min(axis=1)
    return pd.DataFrame({"taxonomy": "yahoo", "concept": rows["name"], "unit": unit, "start": start, "end": rows["end"],
                         "value": rows["value"], "filed": filed, "form": "Yahoo", "accn": ""}, columns=FACT_COLUMNS).reset_index(drop=True)


# ---------------------------------------------------------------------------
# The screen with both sources
# ---------------------------------------------------------------------------

def left_out(result: pd.DataFrame) -> pd.DataFrame:
    """The European companies in a screen's result that it could not score
    from their filings, or whose debt the filings don't show in full."""
    wanted = ~result["excluded"].isin(["", *NOT_COMPANIES]) | (result["debt_note"] != "")
    scored = set(result.loc[~wanted, "key"])
    return result[(result["region"] != "US") & wanted & ~result["key"].isin(list(scored))]


def symbols(rows: pd.DataFrame, priced: Iterable[str]) -> list[str]:
    """The Yahoo symbol of each company: the listing with prices, else the
    first one it could be."""
    priced, out = set(priced), []
    for ticker, exchange in zip(rows["ticker"], rows["exchange"]):
        candidates = yahoo_candidates(ticker, exchange)
        out += [s for s in candidates if s in priced][:1] or candidates[:1]
    return out


def screen_with(table: pd.DataFrame, accounts: dict[str, CompanyFacts], market: Market, as_of,
                figures: pd.DataFrame | None) -> pd.DataFrame:
    """The screen, with Yahoo's figures for the companies in left_out() that
    do better on them. The others stay as their filings leave them."""
    first = screen(table, accounts, market, as_of)
    if figures is None or figures.empty:
        return first
    by_symbol, mine = dict(list(figures.groupby("symbol"))), {}
    for r in left_out(first).itertuples(index=False):
        symbol = next((s for s in yahoo_candidates(r.ticker, r.exchange) if s in by_symbol), None)
        if symbol:
            mine[r.key] = CompanyFacts(to_facts(by_symbol[symbol], "SPAREBANK" in str(r.name).upper()), quarterly=False)
    if not mine:
        return first

    def with_yahoo(keys):
        source = table["source"].where(~table["key"].isin(keys), "Yahoo")
        return screen(table.assign(source=source), {**accounts, **{k: mine[k] for k in keys}}, market, as_of)

    both = with_yahoo(list(mine))
    better = (both["source"] == "Yahoo") & (both["excluded"] == "") & ((first["excluded"] != "") | (both["debt_note"] == ""))
    return with_yahoo(sorted(set(both.loc[better, "key"])))
