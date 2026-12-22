import gzip
import io
import json
import pathlib

import pandas as pd

from value_screener import panel, pipeline, xbrl
from value_screener.screen import Links

FIX = pathlib.Path(__file__).parent / "fixtures"


def test_sec_panel_round_trip(tmp_path):
    f = xbrl.parse_companyfacts(json.load(gzip.open(FIX / "sec_companyfacts_ko.json.gz", "rt")))
    f.insert(0, "cik", 21344)
    f = pipeline.first_filings(f)
    panel.write_sec(f, tmp_path / "p.tsv.gz")
    back = panel.read_sec(tmp_path / "p.tsv.gz")
    cols = ["cik", "taxonomy", "concept", "unit", "start", "end", "value", "filed", "form"]
    a = f[cols].sort_values(cols).reset_index(drop=True)
    b = back[cols].sort_values(cols).reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b, check_dtype=False)


def test_first_filings_keeps_the_day_a_number_became_public():
    f = pd.DataFrame({"cik": [1, 1], "taxonomy": "us-gaap", "concept": "Revenues", "unit": "USD",
                      "start": pd.to_datetime(["2025-01-01"] * 2), "end": pd.to_datetime(["2025-12-31"] * 2),
                      "value": [100.0, 100.0], "filed": pd.to_datetime(["2027-02-20", "2026-02-20"]),
                      "form": ["10-K", "10-K"], "accn": ["b", "a"]})
    out = pipeline.first_filings(f)
    assert len(out) == 1 and out["filed"].iloc[0] == pd.Timestamp("2026-02-20")


def test_esef_lines_round_trip():
    facts = pd.DataFrame({"taxonomy": ["ifrs-full", "ifrs-full", "ext"],
                          "concept": ["Revenue", "Assets", "CashOutflowForTotalCashCapitalExpenditure"],
                          "unit": ["iso4217:EUR"] * 3,
                          "start": [pd.Timestamp("2025-01-01"), pd.NaT, pd.Timestamp("2025-01-01")],
                          "end": pd.to_datetime(["2025-12-31", "2025-12-31", "2025-12-31"]),
                          "value": [32_667_300_000.0, 49_000_000_000.0, 1_200_000_000.0]})
    text = pipeline.esef_lines(facts, "724500Y6DUVHQD6OXN27", "2025-12-31", "2026-02-11")
    # xBRL-JSON writes period ends as the next midnight.
    assert "2025-01-01T00:00:00/2026-01-01T00:00:00" in text and "\t2026-01-01T00:00:00\t" in text
    back = panel.read_esef_lines(io.StringIO(text))
    assert back["end"].tolist() == [pd.Timestamp("2025-12-31")] * 3
    assert back["value"].tolist() == facts["value"].tolist()
    assert back.loc[1, "start"] is pd.NaT or pd.isna(back.loc[1, "start"])


def test_links_prefer_the_main_listing():
    tickers = json.loads((FIX / "sec_tickers_excerpt.json").read_text())
    foreign = pd.DataFrame({"isin": ["CH0012005267"], "cik": [1114448]})
    isin_lei = pd.DataFrame({"isin": ["GB00BP6MXD84"], "lei": ["21380068P1DRHMJ8KU70"]})
    links = Links.build(tickers, foreign, isin_lei)
    assert links.key("US0378331005", "AAPL", "CSPX") == ("cik:320193", "SEC")
    assert links.key("US0846707026", "BRK B", "CSPX") == ("cik:1067983", "SEC")
    assert links.key("CH0012005267", "NOVN", "EXSA") == ("cik:1114448", "SEC")
    assert links.key("GB00BP6MXD84", "SHEL", "ISF") == ("lei:21380068P1DRHMJ8KU70", "ESEF")
    assert links.key("DE0007236101", "SIE", "EXSA") == ("isin:DE0007236101", "")
    # Northeast Utilities (ticker NU until 2015) is Eversource Energy, CIK 72741;
    # today the ticker NU belongs to Nu Holdings. A checked ISIN link wins.
    links.isin_cik = {"US6643971061": 72741}
    assert links.key("US6643971061", "NU", "CSPX") == ("cik:72741", "SEC")


def test_new_index_members_get_their_lei_from_the_cache(tmp_path):
    # isin_lei_new.csv holds GLEIF's answers for stocks that joined the funds
    # after data/reference/isin_lei.csv was made. Here the reference table
    # lacks its last real row, which comes from the cache instead. An answer
    # for an ISIN the table already has (the first row, with no LEI) is
    # ignored.
    real = pathlib.Path(__file__).parents[1] / "data" / "reference"
    table = pd.read_csv(real / "isin_lei.csv", keep_default_na=False)
    data = tmp_path / "data"
    (data / "reference").mkdir(parents=True)
    (data / "reference" / "sec_foreign_filers.csv").write_text((real / "sec_foreign_filers.csv").read_text())
    table.iloc[:-1].to_csv(data / "reference" / "isin_lei.csv", index=False)
    cache = tmp_path / "cache"
    cache.mkdir()
    first, last = table.iloc[[0]].copy(), table.iloc[[-1]]
    first["lei"] = ""
    pd.concat([first, last]).to_csv(cache / "isin_lei_new.csv", index=False)
    _, merged = pipeline.read_reference(data, cache)
    assert merged.sort_values("isin").reset_index(drop=True).equals(table.sort_values("isin").reset_index(drop=True))
    _, alone = pipeline.read_reference(data, tmp_path / "missing")
    assert len(alone) == len(table) - 1
