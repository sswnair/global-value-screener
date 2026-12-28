# Data

Everything here is real and comes from the sources listed in the main README. Nothing is made up or illustrative.

## reference/

| File | What it holds | Source |
|---|---|---|
| `sec_foreign_filers.csv` | European companies in the funds that file 10-K or 20-F reports with the SEC, with their CIK | SEC company tickers file, December 22 and 28, 2026 |
| `isin_lei.csv` | ISIN to LEI for the European stocks. GLEIF's ISIN map has no Finnish stocks and misses a few others, so 22 LEIs were looked up by company name, then checked against the code's own check digits and filings.xbrl.org's index. An empty LEI is a company read from its SEC filings | GLEIF API, December 21, 2026; Bloomberg's LEI pages, December 28, 2026, for the 22 |
| `past_members_cik.csv` | S&P 500 members since 2014 linked to their SEC CIK, with how each link was checked (`scripts/past_members.py`) | iShares CSPX month-end holdings, the SEC ticker file and `sec_former_names.json` |
| `sec_former_names.json` | current and former names of the CIKs whose ticker now belongs to a company with a different name | SEC submissions files, December 22, 2026 |
| `esef_errors.csv` | annual reports on filings.xbrl.org whose figures are tagged on the wrong scale, with what is wrong. The screen doesn't use them | the reports, against the companies' own results, December 28, 2026 |
| `small_caps.csv` | ISIN and LEI of the UK and European small caps, with the Yahoo symbol of each FTSE SmallCap stock. GLEIF's ISIN map has no Finnish stocks and misses a few others, so 41 LEIs were looked up by company name, then checked against the code's own check digits and filings.xbrl.org's index | GLEIF API and Yahoo Finance's search, December 27, 2026; Bloomberg's LEI pages, financialreports.eu and company announcements for the 41 |
| `sec_foreign_filers_small.csv` | MSCI Europe Small Cap companies, outside the STOXX 600, that file 10-K or 20-F reports with the SEC | SEC company tickers file, December 22, 2026 |

## panel/

Company accounts in a compact tab-separated form (see `src/value_screener/panel.py`).

| File | What it holds |
|---|---|
| `sec_facts.tsv.gz` | SEC company facts of the S&P 500 and the European SEC filers, 10-K, 10-Q and 20-F, filed by December 21, 2026, each number with the date it was first filed |
| `esef_facts.tsv.gz` | ESEF and UKSEF annual reports of the FTSE 100 and STOXX Europe 600 companies on filings.xbrl.org, since 2020 |
| `sec_small_facts.tsv.gz` | five years of SEC company facts of the Russell 2000 companies and the European small caps that file with the SEC, with borrowings by type, interest paid and net interest from September 2025 on |
| `sec_small_state.json` | the last day of EDGAR filings those facts cover, and the companies the SEC has no facts for |
| `esef_small_facts.tsv.gz` | ESEF and UKSEF reports of the UK and European small caps: the latest and the one two years before, where `esef_facts.tsv.gz` doesn't have them |

A live run of the large cap screen downloads the SEC facts again each day and adds ESEF reports newer than the panel. The small cap screen starts from its panels and only downloads what companies have filed since.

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

`small/` holds the same files for the small cap screen's run of December 24, 2026: the lines of IWM and ESCE, and State Street's lines for the FTSE SmallCap.

Yahoo's stock prices are not kept, only the returns worked out from them. Its accounts are not kept either, because Yahoo's terms don't allow them to be passed on, so the samples have filings only.

## cache/

Not in the repository. `value-screener download` fills it (see `src/value_screener/pipeline.py`).
