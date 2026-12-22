"""Rebuild data/reference/isin_lei.csv: the LEI of every European stock in the
ISF and EXSA holdings, from GLEIF's ISIN-to-LEI map.

usage: python scripts/isin_lei.py [--cache data/cache] [--out data/reference/isin_lei.csv]
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from value_screener import sources, universe  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--out", default="data/reference/isin_lei.csv")
    args = ap.parse_args()
    rows = []
    for fund in ("ISF", "EXSA"):
        files = sorted((pathlib.Path(args.cache) / "holdings").glob(f"{fund}_*.json"))
        h = universe.parse_feed(files[-1].read_text(), fund).frame
        h = h[(h["asset_class"] == "Equity") & (h["weight"] > 0)]
        rows += list(zip(h["isin"], h["name"]))
    out = []
    for isin, name in dict(rows).items():
        hits = sources.gleif_lei(isin)
        lei, legal, country = hits[0] if hits else ("", "", "")
        out.append({"isin": isin, "lei": lei, "legal_name": legal, "lei_country": country, "ishares_name": name})
        time.sleep(0.2)
    pd.DataFrame(out).sort_values("isin").to_csv(args.out, index=False)
    print(f"{len(out)} ISINs, {sum(1 for r in out if r['lei'])} with an LEI, written to {args.out}")


if __name__ == "__main__":
    main()
