"""Write data/sample from a full run's cache: the inputs of that day's screen,
so that `value-screener run --sample` works offline.

usage: python scripts/make_sample.py [--cache data/cache] [--data data] [--universe small]
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from value_screener import pipeline, small  # noqa: E402
from value_screener.screen import company_table  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--data", default="data")
    ap.add_argument("--universe", choices=("large", "small"), default="large")
    args = ap.parse_args()
    data = pathlib.Path(args.data)
    if args.universe == "small":
        inputs = small.load_cache(pathlib.Path(args.cache), data)
        small.save_sample(pathlib.Path(args.cache), data, inputs)
        print(f"sample of {inputs.as_of:%Y-%m-%d} written to {data / 'sample' / 'small'}")
        return
    inputs = pipeline.load_cache(pathlib.Path(args.cache), data)
    table = company_table(inputs.lines, inputs.links)
    pipeline.save_sample(inputs, data, table)
    print(f"sample of {inputs.as_of:%Y-%m-%d} written to {data / 'sample'}")


if __name__ == "__main__":
    main()
