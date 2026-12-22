import pathlib

import pandas as pd
import pytest

from value_screener import pipeline, universe
from value_screener.screen import Links, company_table, normalize_ticker

FIX = pathlib.Path(__file__).parent / "fixtures"


def funds():
    return {f: universe.parse_feed((FIX / f"holdings_{f}_20261218.json").read_text(), f) for f in universe.FUNDS}


def test_parse_feed_reads_the_holdings_table():
    h = funds()["CSPX"]
    assert h.as_of == pd.Timestamp("2026-12-18")
    apple = h.frame.set_index("ticker").loc["AAPL"]
    assert apple["isin"] == "US0378331005" and apple["price"] == 337.76 and apple["weight"] == pytest.approx(7.79242)
    with pytest.raises(ValueError):
        universe.parse_feed('{"componentsByNameMap": {}}', "CSPX")


def test_yahoo_symbols():
    assert universe.yahoo_symbol("BRK B", "New York Stock Exchange Inc.") == "BRK-B"
    assert universe.yahoo_symbol("BT.A", "London Stock Exchange") == "BT-A.L"
    assert universe.yahoo_symbol("JD.", "London Stock Exchange") == "JD.L"
    assert universe.yahoo_symbol("NOVO B", "Omx Nordic Exchange Copenhagen A/S") == "NOVO-B.CO"
    assert universe.yahoo_symbol("X", "Nowhere") is None
    assert universe.yahoo_candidates("NOVOB", "Omx Nordic Exchange Copenhagen A/S") == ["NOVOB.CO", "NOVO-B.CO"]
    assert normalize_ticker("BRK.B") == normalize_ticker("BRK B") == "BRKB"


def test_company_table_combines_share_classes_and_funds():
    lines = pipeline.lines_from_holdings(funds())
    # The Hologic CVR line has a zero weight and is not a stock line.
    assert "HOLX" not in set(lines["ticker"])
    # Alphabet's CIK is 1652044 for both share classes; Shell plc is in both
    # European funds under one LEI.
    links = Links(ticker_cik={"GOOGL": 1652044, "GOOG": 1652044, "AAPL": 320193},
                  isin_lei={"GB00BP6MXD84": "21380068P1DRHMJ8KU70"})
    t = company_table(lines, links).set_index("tickers")
    alpha = t.loc["GOOGL / GOOG"]
    # Weights add up: 2.64049 + 2.12201 = 4.7625; the larger line gives the price.
    assert alpha["weight_cspx"] == pytest.approx(4.7625) and alpha["price"] == 282.49
    assert alpha["key"] == "cik:1652044" and alpha["lines"] == 2
    shell = t[t["key"] == "lei:21380068P1DRHMJ8KU70"].iloc[0]
    assert shell["in_isf"] and shell["in_exsa"] and shell["region"] == "Europe"
    # Pershing Square Holdings is a closed-end fund; Coca-Cola has no CIK in
    # these links, so it has no source.
    assert t.loc["PSH", "closed_end_fund"]
    assert t.loc["KO", "source"] == ""
