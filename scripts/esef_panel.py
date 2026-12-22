"""Fold the ESEF reports that `value-screener download` added to the cache
into the stored panel, data/panel/esef_facts.tsv.gz.

usage: python scripts/esef_panel.py [--cache data/cache] [--data data]
"""

from __future__ import annotations

import argparse
import gzip
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from value_screener import panel  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--data", default="data")
    args = ap.parse_args()
    path = pathlib.Path(args.data) / "panel" / "esef_facts.tsv.gz"
    with gzip.open(path, "rt") as f:
        header = json.loads(f.readline())
        lines = [f.read()]
    new = sorted((pathlib.Path(args.cache) / "esef").glob("*.tsv"))
    lines += [p.read_text() for p in new]
    panel.write_esef(lines, path, header.get("source", "filings.xbrl.org"))
    print(f"{len(new)} reports added to {path}")


if __name__ == "__main__":
    main()
