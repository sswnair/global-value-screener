"""SVG figures from a run's outputs, for the README (docs/) and the website.

usage: python scripts/make_figures.py --run output --out docs
"""

from __future__ import annotations

import argparse
import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from value_screener import report  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="output", help="folder with screen.csv and, if any, backtest_*.csv")
    ap.add_argument("--out", default="docs")
    args = ap.parse_args()
    run, out = pathlib.Path(args.run), pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    screen = pd.read_csv(run / "screen.csv")
    for col in ("pick", "quality_pass", "financial"):
        screen[col] = screen[col].astype(str).str.lower().eq("true")
    figures = (("US", "growth_us.svg", "S&P 500"), ("Europe", "growth_europe.svg", "FTSE 100 and STOXX 600"))
    if report.layout_of(screen) is report.SMALL_CAPS:
        figures = (("US", "growth_small_us.svg", "Russell 2000"), ("UK", "growth_small_uk.svg", "FTSE SmallCap"),
                   ("Europe", "growth_small_europe.svg", "MSCI Europe Small Cap"))
    for region, name, label in figures:
        cand = screen[(screen["region"] == region) & (screen["value_score"] >= 0.8) & screen["quality_pass"] & ~screen["financial"]]
        svg = report.growth_chart(cand, f"Cheap, sound {label} stocks: growth the price asks for", **report.layout_of(screen)["axis"])
        (out / name).write_text(svg, encoding="utf-8")
    if (run / "backtest_returns.csv").exists():
        port = pd.read_csv(run / "backtest_returns.csv", index_col=0, parse_dates=True)
        summ = pd.read_csv(run / "backtest_summary.csv", index_col=0)
        for name, svg in report.backtest_figures(port, summ).items():
            (out / f"{name}.svg").write_text(svg, encoding="utf-8")
    print(f"figures written to {out}")


if __name__ == "__main__":
    main()
