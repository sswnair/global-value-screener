"""Command line.

    value-screener download            fetch today's data into data/cache
    value-screener run                 screen, test past picks, write the report
    value-screener run --sample        the same from the December 18, 2026 sample, offline

Add --universe small to either command for the small cap screen (Russell
2000, FTSE SmallCap, MSCI Europe Small Cap), which has no test of past picks.

Outputs go to output/ (or --out): report.html, screen.csv, picks.csv,
coverage.csv, backtest_returns.csv, backtest_summary.csv, summary.json. The
small cap screen's go to output/small.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time

import pandas as pd

from . import backtest as bt
from . import pipeline, report, small
from .screen import build_accounts, company_table, screen


def _log(msg: str) -> None:
    print(msg, flush=True)


def cmd_download(args) -> int:
    if args.universe == "small":
        small.download(pathlib.Path(args.cache), pathlib.Path(args.data), log=_log)
        return 0
    pipeline.download(pathlib.Path(args.cache), pathlib.Path(args.data), history=not args.no_history, log=_log)
    return 0


def cmd_run(args) -> int:
    data = pathlib.Path(args.data)
    t0 = time.time()
    source = small if args.universe == "small" else pipeline
    inputs = source.load_sample(data) if args.sample else source.load_cache(pathlib.Path(args.cache), data)
    _log(f"Inputs read: holdings of {inputs.as_of:%Y-%m-%d}, {len(inputs.lines):,} fund lines")
    table = company_table(inputs.lines, inputs.links)
    accounts = build_accounts(inputs.sec, inputs.esef, small_caps=args.universe == "small")
    _log(f"Accounts for {len(accounts):,} companies ({time.time() - t0:.0f}s)")
    betas = pipeline.betas_for(table, inputs, inputs.as_of)
    result = screen(table, accounts, pipeline.market_for(inputs, betas), inputs.as_of)
    _log(f"Screen: {int((result['excluded'] == '').sum())} scored, {int(result['pick'].sum())} picks ({time.time() - t0:.0f}s)")
    test = None
    out = pathlib.Path(args.out or ("output/small" if args.universe == "small" else "output"))
    if inputs.history is not None and not args.no_backtest:
        close = None
        close_path = pathlib.Path(args.cache) / "yahoo_close.csv.gz"
        if close_path.exists():
            close = pd.read_csv(close_path, index_col=0, parse_dates=True)
        res = bt.run(inputs, accounts, "US", close=close, log=_log)
        out.mkdir(parents=True, exist_ok=True)
        res["returns"].to_csv(out / "backtest_returns.csv")
        res["summary"].to_csv(out / "backtest_summary.csv")
        test = backtest_section(res)
        _log(f"Backtest: {len(res['returns'])} months ({time.time() - t0:.0f}s)")
    report.build(result, inputs.freshness, test, out, inputs.notes)
    _log(f"Report written to {out / 'report.html'}")
    return 0


def backtest_section(res: dict) -> dict:
    """Charts, table and sentences for the report from bt.run()'s result."""
    port, summ = res["returns"], res["summary"]
    first, last = port.index.min(), port.index.max()
    label = f"S&P 500, {report.month_name(first)} to {report.month_name(last)}"
    figs = report.backtest_figures(port, summ)
    chart, quint = figs["backtest"], figs["quintiles"]
    p, sc, v, ix = (summ.loc[k] for k in ("picks", "scored", "value", "index"))
    ic, icf = res["ic"], res["ic_fscore"]
    ic_t = ic.mean() / ic.std(ddof=1) * len(ic) ** 0.5 if len(ic) > 2 else float("nan")
    text = [
        f"Run on each month end with only what was known then, the picks returned {p['annual_return'] * 100:.1f}% a year, "
        f"every scored company {sc['annual_return'] * 100:.1f}% (equal weighted) and the index fund "
        f"{ix['annual_return'] * 100:.1f}%. The picks were {(p['annual_return'] - sc['annual_return']) * 100:+.1f} points a year "
        f"from the average scored company, and {(p['annual_return'] - v['annual_return']) * 100:+.1f} points from cheap stocks "
        f"without the quality and growth checks.",
        f"The value score's rank correlation with the next month's return averaged {ic.mean():.3f} over {len(ic)} months "
        f"(t-stat {ic_t:.2f}); the Piotroski score's averaged {icf.mean():.3f}. "
        + ("Over these years cheapness on its own did not predict returns in the S&P 500." if abs(ic_t) < 2 else
           f"Over these years cheaper stocks did {'better' if ic.mean() > 0 else 'worse'} the next month, a pattern "
           f"stronger than chance would give.")
        + (" The index fund, weighted to the largest companies, did better than the average stock."
           if ix["annual_return"] > sc["annual_return"] else " The average stock did better than the index fund."),
    ]
    return {"label": label, "text": text, "chart": chart, "quintiles": quint, "table": summ,
            "headline": {"months": int(p["months"]), "start": f"{first:%Y-%m}", "end": f"{last:%Y-%m}",
                         "picks_annual": float(p["annual_return"]), "scored_annual": float(sc["annual_return"]),
                         "value_annual": float(v["annual_return"]), "index_annual": float(ix["annual_return"]),
                         "ic": float(ic.mean()), "ic_t": float(ic_t)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="value-screener", description="Value and earnings-quality screen of the S&P 500, FTSE 100 and STOXX Europe 600, "
                                             "and of the Russell 2000, FTSE SmallCap and MSCI Europe Small Cap.")
    sub = ap.add_subparsers(dest="command", required=True)
    d = sub.add_parser("download", help="fetch today's data into the cache")
    d.add_argument("--cache", default="data/cache")
    d.add_argument("--data", default="data")
    d.add_argument("--no-history", action="store_true", help="skip the month-end holdings history")
    d.add_argument("--universe", choices=("large", "small"), default="large")
    d.set_defaults(func=cmd_download)
    r = sub.add_parser("run", help="screen, test past picks and write the report")
    r.add_argument("--sample", action="store_true", help="use the committed December 18, 2026 sample (offline)")
    r.add_argument("--cache", default="data/cache")
    r.add_argument("--data", default="data")
    r.add_argument("--out", help="default: output, or output/small for the small caps")
    r.add_argument("--no-backtest", action="store_true")
    r.add_argument("--universe", choices=("large", "small"), default="large")
    r.set_defaults(func=cmd_run)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
