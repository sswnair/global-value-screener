"""The stored panels of company facts, in a compact tab-separated form.

data/panel/sec_facts.tsv.gz    facts from the SEC's company facts API
data/panel/esef_facts.tsv.gz   facts from ESEF and UKSEF reports

Both files start with one JSON line, then one fact per line.

SEC file: {"concepts": [...], "units": [...], "forms": [...]}, then
    cik  concept#  unit#  start  end  value  filed  form#
where concept# indexes "u:Name" (US GAAP), "i:Name" (IFRS) or "d:Name" (dei).
A number filed again unchanged in a later report keeps only its first filing
date: the day it became public.

ESEF file: {"source": ...}, then
    lei  period_label  filed  taxonomy  concept  unit  period  value
with the period in xBRL-JSON form (see xbrl.parse_period). `filed` is the
earliest publication date known for the report (filings.xbrl.org's
"published", else the day it was added there).
"""

from __future__ import annotations

import gzip
import io
import json
import pathlib

import numpy as np
import pandas as pd

from .xbrl import parse_period

TAXONOMY = {"u": "us-gaap", "i": "ifrs-full", "d": "dei"}


def read_sec(path: pathlib.Path | str) -> pd.DataFrame:
    """The SEC panel as a facts table with a `cik` column."""
    with gzip.open(path, "rt") as f:
        header = json.loads(f.readline())
        frame = pd.read_csv(f, sep="\t", header=None, dtype={0: "int64", 1: "int64", 2: "int64", 3: str, 4: str, 5: "float64", 6: str, 7: "int64"},
                            names=["cik", "c", "u", "start", "end", "value", "filed", "f"], keep_default_na=False, na_values=[""])
    concepts = np.array(header["concepts"], dtype=object)
    tax_name = np.array([TAXONOMY[c.split(":", 1)[0]] for c in concepts], dtype=object)
    local = np.array([c.split(":", 1)[1] for c in concepts], dtype=object)
    out = pd.DataFrame({
        "cik": frame["cik"].values,
        "taxonomy": tax_name[frame["c"].values],
        "concept": local[frame["c"].values],
        "unit": np.array(header["units"], dtype=object)[frame["u"].values],
        "start": pd.to_datetime(frame["start"]),
        "end": pd.to_datetime(frame["end"]),
        "value": frame["value"].values,
        "filed": pd.to_datetime(frame["filed"]),
        "form": np.array(header["forms"], dtype=object)[frame["f"].values],
        "accn": "",
    })
    return out


def write_sec(facts: pd.DataFrame, path: pathlib.Path | str) -> None:
    """Write a facts table with a `cik` column in the compact SEC form."""
    code = {"us-gaap": "u", "ifrs-full": "i", "dei": "d"}
    keys = [f"{code[t]}:{c}" for t, c in zip(facts["taxonomy"], facts["concept"])]
    concepts = sorted(set(keys))
    units = sorted(set(facts["unit"]))
    forms = sorted(set(facts["form"]))
    ci = {c: i for i, c in enumerate(concepts)}
    ui = {u: i for i, u in enumerate(units)}
    fi = {f: i for i, f in enumerate(forms)}
    body = pd.DataFrame({
        "cik": facts["cik"].astype("int64"),
        "c": [ci[k] for k in keys],
        "u": [ui[u] for u in facts["unit"]],
        "start": facts["start"].dt.strftime("%Y-%m-%d").fillna(""),
        "end": facts["end"].dt.strftime("%Y-%m-%d"),
        "value": facts["value"],
        "filed": facts["filed"].dt.strftime("%Y-%m-%d"),
        "f": [fi[f] for f in facts["form"]],
    }).sort_values(["cik", "c", "end", "start", "filed"])
    buf = io.StringIO()
    body.to_csv(buf, sep="\t", header=False, index=False, float_format="%.10g")
    with gzip.open(path, "wt") as f:
        f.write(json.dumps({"concepts": concepts, "units": units, "forms": forms}) + "\n")
        f.write(buf.getvalue())


def read_esef(path: pathlib.Path | str) -> pd.DataFrame:
    """The ESEF panel as a facts table with `lei` and `report` columns. A
    report present twice (filed in two countries) is kept once."""
    with gzip.open(path, "rt") as f:
        f.readline()
        return read_esef_lines(f)


def read_esef_lines(handle) -> pd.DataFrame:
    """ESEF fact lines (the panel's format, without its header line)."""
    raw = pd.read_csv(handle, sep="\t", header=None, dtype=str, keep_default_na=False,
                      names=["lei", "report", "filed", "taxonomy", "concept", "unit", "period", "value"])
    raw = raw[(raw["taxonomy"] != "none") & (raw["period"] != "")]
    periods = {p: parse_period(p) for p in raw["period"].unique()}
    start = [periods[p][0] for p in raw["period"]]
    end = [periods[p][1] for p in raw["period"]]
    out = pd.DataFrame({
        "lei": raw["lei"].values,
        "report": raw["report"].values,
        "taxonomy": raw["taxonomy"].values,
        "concept": raw["concept"].values,
        "unit": raw["unit"].values,
        "start": pd.to_datetime(pd.Series(start, dtype="object")),
        "end": pd.to_datetime(pd.Series(end)),
        "value": pd.to_numeric(raw["value"], errors="coerce").values,
        "filed": pd.to_datetime(raw["filed"]).values,
        "form": "ESEF",
        "accn": raw["report"].values,
    })
    out = out.dropna(subset=["value"])
    return out.drop_duplicates(["lei", "report", "taxonomy", "concept", "unit", "start", "end", "value"]).reset_index(drop=True)


def write_esef(lines: list[str], path: pathlib.Path | str, source: str) -> None:
    """Write raw ESEF fact lines (see the module notes) with a header."""
    with gzip.open(path, "wt") as f:
        f.write(json.dumps({"source": source}) + "\n")
        for block in lines:
            if block:
                f.write(block.rstrip("\n") + "\n")
