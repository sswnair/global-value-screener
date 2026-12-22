# Data

Everything here is real and comes from the sources listed in the main README. Nothing is made up or illustrative.

## reference/

| File | What it holds | Source |
|---|---|---|
| `sec_foreign_filers.csv` | European companies in the funds that file 10-K or 20-F reports with the SEC, with their CIK | SEC company tickers file, December 22, 2026 |
| `isin_lei.csv` | ISIN to LEI for the European stocks; an empty LEI means GLEIF's ISIN map has none | GLEIF API, December 21, 2026 |
| `past_members_cik.csv` | S&P 500 members since 2014 linked to their SEC CIK, with how each link was checked (`scripts/past_members.py`) | iShares CSPX month-end holdings, the SEC ticker file and `sec_former_names.json` |
| `sec_former_names.json` | current and former names of the CIKs whose ticker now belongs to a company with a different name | SEC submissions files, December 22, 2026 |

## panel/

Company accounts in a compact tab-separated form (see `src/value_screener/panel.py`).

| File | What it holds |
|---|---|
| `sec_facts.tsv.gz` | SEC company facts of the S&P 500 and the European SEC filers, 10-K, 10-Q and 20-F, each number with the date it was first filed |
| `esef_facts.tsv.gz` | ESEF and UKSEF annual reports of the FTSE 100 and STOXX Europe 600 companies on filings.xbrl.org, since 2020 |

A live run downloads the SEC facts again each day and adds ESEF reports newer than the panel.

## sample/

The inputs of the December 18, 2026 run that the README describes, so that `value-screener run --sample` works offline:

| File | What it holds |
|---|---|
| `holdings.csv` | the stock lines of CSPX, ISF and EXSA on December 18, 2026, with iShares' closing prices |
| `us_ciks.csv` | S&P 500 tickers and their CIKs |
| `fx.csv` | Yahoo's EURxxx=X closes, units per euro: each month end since 2014 and each day of the six weeks before the run |
| `yields.csv` | 10-year government yields from FRED, as decimals |
| `erp_by_month.csv` | Damodaran's implied ERP at each month start |
| `country_risk.csv` | Damodaran's country risk table, July 1, 2026 update |
| `returns.csv.gz` | monthly total returns worked out from Yahoo's adjusted closes |
| `sources.json` | the run date and how current each source was |

Yahoo's stock prices are not kept, only the returns worked out from them.

## cache/

Not in the repository. `value-screener download` fills it (see `src/value_screener/pipeline.py`).
