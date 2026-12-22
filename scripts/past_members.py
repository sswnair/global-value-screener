"""Link past S&P 500 members (from iShares' month-end holdings) to SEC CIKs.

A past member's latest ticker is looked up in the SEC's ticker file. A
ticker can pass to another company after a merger (NU was Northeast
Utilities and is now Nu Holdings), so a match is kept only when

    - the ISIN is still in the fund today, or
    - the names agree (after dropping words like INC, CORP, CLASS A), or
    - the SEC lists the fund's name among the company's former names
      (checked with the SEC's submissions files, --former).

Writes data/reference/past_members_cik.csv: isin, ticker, name, cik, sec_name, how.

usage: python scripts/past_members.py data/cache/history.tsv.gz data/cache/sec_tickers.json \
           data/cache/holdings/CSPX_YYYYMMDD.json --former data/reference/sec_former_names.json
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys

import pandas as pd

sys.path.insert(0, "src")
from value_screener.screen import normalize_ticker  # noqa: E402

DROP = {"INC", "CORP", "CORPORATION", "CO", "COMPANY", "PLC", "LTD", "LIMITED", "HOLDINGS", "HOLDING", "GROUP",
        "CLASS", "CL", "A", "B", "C", "REIT", "THE", "NEW", "DE", "NV", "SA", "AG", "SE", "ORD", "ADR", "SHS", "LLC",
        "LP", "TRUST", "INCORPORATED", "COS", "COMPANIES", "AND", "OF"}


def clean(name: str) -> list[str]:
    words = re.sub(r"[^A-Z0-9 ]", " ", str(name).upper().replace("&", " AND ")).split()
    return [w for w in words if w not in DROP]


def similar(a: str, b: str) -> float:
    ca, cb = clean(a), clean(b)
    if not ca or not cb:
        return 0.0
    if set(ca) <= set(cb) or set(cb) <= set(ca):
        return 1.0
    return difflib.SequenceMatcher(None, " ".join(ca), " ".join(cb)).ratio()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("history")
    ap.add_argument("tickers")
    ap.add_argument("current")
    ap.add_argument("--former", help="JSON {cik: [former names]} from the SEC submissions files")
    ap.add_argument("--out", default="data/reference/past_members_cik.csv")
    args = ap.parse_args()
    h = pd.read_csv(args.history, sep="\t", dtype={"date": str, "ticker": str})
    h = h[h["fund"] == "CSPX"]
    doc = json.load(open(args.tickers))
    sec = pd.DataFrame(doc["data"], columns=doc["fields"])
    sec["key"] = sec["ticker"].map(normalize_ticker)
    sec["order"] = sec["exchange"].map({"NYSE": 0, "Nasdaq": 0, "CBOE": 0}).fillna(1)
    sec = sec.sort_values("order", kind="stable").drop_duplicates("key")
    from value_screener import universe
    cur = universe.parse_feed(open(args.current).read(), "CSPX").frame
    now = set(cur["isin"])
    former = {k: v for k, v in json.load(open(args.former)).items() if not k.startswith("_")} if args.former else {}
    last = h.sort_values("date").drop_duplicates("isin", keep="last")
    rows = []
    for r in last.itertuples(index=False):
        hit = sec[sec["key"] == normalize_ticker(r.ticker)]
        if hit.empty:
            rows.append({"isin": r.isin, "ticker": r.ticker, "name": r.name, "cik": "", "sec_name": "", "how": "no SEC ticker"})
            continue
        cik, sec_name = int(hit["cik"].iloc[0]), hit["name"].iloc[0]
        if r.isin in now:
            how = "in the fund today"
        elif similar(r.name, sec_name) >= 0.6:
            how = "names agree"
        elif any(similar(r.name, f) >= 0.6 for f in former.get(str(cik), [])):
            how = "SEC former name"
        else:
            how = "names differ"
        rows.append({"isin": r.isin, "ticker": r.ticker, "name": r.name, "cik": cik, "sec_name": sec_name, "how": how})
    out = pd.DataFrame(rows)
    keep = out[out["how"].isin(["in the fund today", "names agree", "SEC former name"])]
    keep.to_csv(args.out, index=False)
    print(out["how"].value_counts().to_string())
    out[out["how"] == "names differ"].to_csv(args.out.replace(".csv", "_rejected.csv"), index=False)


if __name__ == "__main__":
    main()
