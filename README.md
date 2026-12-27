# Global value screener

[![tests](https://github.com/sswnair/global-value-screener/actions/workflows/tests.yml/badge.svg)](https://github.com/sswnair/global-value-screener/actions/workflows/tests.yml)

Finds undervalued stocks in the S&P 500, FTSE 100 and STOXX Europe 600 every weekday, from the companies' own filed accounts and the day's prices. A cheap stock only makes the list if its earnings look sound and its price asks for less growth than the company has delivered. Everything is real: iShares' daily fund holdings for the members and prices, SEC and ESEF filings for the accounts, Yahoo Finance for returns, and FRED and Aswath Damodaran's data for the cost of capital.

The same screen also runs on small companies, in the Russell 2000, the FTSE SmallCap and the MSCI Europe Small Cap: see [the small cap screen](#the-small-cap-screen).

## What it does

- Reads the daily holdings of three iShares funds (CSPX, ISF and EXSA) for each index's members, sectors, countries and closing prices, and combines a company's share classes.
- Reads each company's accounts from its filings as they stood on the day: SEC company facts (10-K, 10-Q and 20-F) for US companies and the European companies that file with the SEC, and ESEF and UKSEF annual reports from filings.xbrl.org for the rest of Europe. US figures are trailing twelve months.
- Ranks four value yields (earnings, EBIT to EV, book and free cash flow) against each company's sector peers in its region, and averages them into a value score from 0 to 1.
- Screens out weak or doubtful earnings with the Piotroski F-score, the Beneish M-score and Sloan's accruals.
- Works out the growth each price implies with a reverse DCF, at a cost of capital built from 10-year yields, Damodaran's implied equity risk premium and country premiums, and betas from five years of returns. It compares that growth with the revenue growth the company delivered. Banks and insurers get the same test on return on equity. A pick has to pass all three checks; cheap, sound stocks whose growth check can't be run are listed apart, with the reason.
- Tests the method on the past: the screen runs on every S&P 500 month end since December 2014 with only what was known that day, including companies that later left the index, and its picks are held for a month.
- Writes an HTML report, the CSV files behind it and a `summary.json` that says how current each source is.

## How to run it

```bash
git clone https://github.com/sswnair/global-value-screener.git
cd global-value-screener
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

export SEC_USER_AGENT="Your Name your.email@example.com"
value-screener download          # today's data into data/cache/
value-screener run               # screen, test past picks, write output/
value-screener run --sample      # offline, on the December 18, 2026 inputs in data/sample

value-screener download --universe small       # the small caps
value-screener run --universe small            # their report, in output/small/
value-screener run --universe small --sample   # offline, on the December 24, 2026 inputs in data/sample/small
```

The SEC asks every program that downloads from EDGAR to name itself with a contact email, so `download` stops without `SEC_USER_AGENT`. With a free FRED API key in `FRED_API_KEY` the yields come from FRED's API; without one, from FRED's graph download. The first `download` also fetches every iShares month end since 2014 for the test, so it takes longer than later ones; those files stay in the cache. Monthly prices start in November 2009, so that the first month end of the test has five years of returns for its betas.

`run` writes `output/report.html`, `screen.csv` (every company, every figure), `picks.csv`, `coverage.csv`, `backtest_returns.csv`, `backtest_summary.csv` and `summary.json`. `--no-backtest` skips the test. `python scripts/make_figures.py --run output --out docs` redraws the figures below, and `python scripts/make_sample.py` refreshes the offline sample from the cache.

The ESEF reports come from `data/panel/esef_facts.tsv.gz`, which holds each company's latest report on filings.xbrl.org when it was built and the annual reports for the two years before it. `download` adds reports for the last two years that the panel lacks, up to 20 a day, the newest first. It also looks up at GLEIF the LEI of any European stock that joins one of the funds, so that index changes are followed.

## What the sample shows

A run on iShares' holdings of December 18, 2026, accounts filed by then, returns to November 2026, the 10-year Treasury at 4.98% and Damodaran's implied equity risk premium of 3.97% for December.

**Coverage.** Of 1,110 companies, 808 could be scored: 93.5% of the S&P 500 by weight, 96.2% of the FTSE 100 and 63.2% of the STOXX 600.

| | S&P 500 | FTSE 100 | STOXX Europe 600 |
|---|---|---|---|
| Companies | 500 | 101 | 600 |
| Scored | 463 | 87 | 342 |
| Index weight scored | 93.5% | 96.2% | 63.2% |
| Picks | 33 | 6 | 20 |

Most of the STOXX 600 gap is companies with no report on filings.xbrl.org (129 companies, 22.5% of the index), nearly all German and Swiss, and companies whose latest report there is more than 18 months old (74, 9.5%), mostly in France, Poland and Italy. In the S&P 500 the largest gaps are seven companies whose share count the filings give only by share class, such as Berkshire Hathaway and Visa (3.0%), 20 whose latest figures in the SEC's company facts are more than eight months old (1.9%), and six whose filings don't give two of the four yields (1.3%). Those six are new registrants whose filings don't yet cover a full year, such as ExxonMobil Holdings and Honeywell Aerospace, Ferguson after it moved its year end to December, and Clorox, whose 2026 10-K is missing from the company facts. Citigroup, NextEra Energy and Southern Company filed 10-Qs through November 2026, but the SEC's company facts stop at their 10-K or first 10-Q of the year, and 17 other utilities and REITs show the same gap.

**The picks.** 54 companies pass every check: 33 in the S&P 500, 6 in the FTSE 100 and 20 in the STOXX 600 (five are in both European indexes). The largest are UnitedHealth, Accenture, Salesforce, BNP Paribas, Medtronic, Bristol Myers Squibb and CVS Health. In the US they come from health care (6), information technology (6), consumer companies (6), regional banks and insurers (6) and industrials (5). In Europe 9 are French and 7 British, among them BNP Paribas, Société Générale and Crédit Agricole. For the median US pick outside banks, the price implies free cash flow shrinking 4.7% a year for ten years, against revenue growth of 5.5% a year over the last three.

![Growth the price asks for, against growth delivered, for cheap and sound S&P 500 stocks](docs/growth_us.svg)

**What the filters do.** 53 S&P 500 companies have a value score of 0.8 or more. Twelve fail the quality checks: seven on their Piotroski score, two with too few signals to score, two on accruals and one on its Beneish score. Five more fail the growth check, because their prices ask for more growth than they have shown. Three can't be checked, because the SEC's company facts don't give their capital spending (Cigna, Delta Air Lines and APA), so they are not picks either. In Europe, 40 are cheap and 32 pass the quality checks; 5 fail the growth check and 6 can't be checked, all for want of a capital spending line in their reports.

**The cost of capital.** The median S&P 500 company outside banks has a beta of 0.92 (after Blume's adjustment), a cost of equity of 8.8% and a WACC of 8.3%. At that rate its price implies free cash flow growth of 5.3% a year, against 5.7% revenue growth delivered.

**Did the method work in the past?** Run on each month end from December 2014 to October 2026, with returns from January 2015 to November 2026. The picks held between 14 and 47 stocks, 32 in the median month.

| Portfolio, equal weighted | Return a year | Volatility | Largest fall |
|---|---|---|---|
| Picks | 10.6% | 19.7% | -34.1% |
| Value score 0.8 or more, no other checks | 10.8% | 19.9% | -34.8% |
| Every scored company | 11.5% | 16.0% | -26.3% |
| Index fund (CSPX, total return) | 12.7% | 14.4% | -22.5% |

![Growth of one dollar: picks, every scored company and the index fund](docs/backtest.svg)

The quality and growth checks did not add to plain cheapness: the picks returned 0.2 points a year less than all cheap stocks and 0.9 points less than the average S&P 500 stock, and the index fund, weighted to its largest companies, beat both. By value score fifth, from dearest to cheapest, returns were 11.8%, 12.8%, 12.0%, 10.1% and 10.3% a year. The value score's rank correlation with the next month's return averaged -0.004 over 135 months (t-stat -0.31): in the S&P 500 of these twelve years, cheapness alone did not predict returns.

![Return a year by value score fifth](docs/quintiles.svg)

## The small cap screen

`--universe small` runs the same checks and formulas on small companies. The members and prices come from the holdings of index funds:

- **Russell 2000:** iShares Russell 2000 ETF (IWM). Lines left over from takeovers, such as contingent value rights and warrants, are dropped.
- **MSCI Europe Small Cap:** iShares MSCI Europe Small Cap UCITS ETF (ESCE).
- **FTSE SmallCap:** no fund follows it on its own. The FTSE All-Share is the FTSE 100, the FTSE 250 and the FTSE SmallCap put together, so the screen takes State Street's FTSE All-Share fund (SPYF) and removes the stocks in iShares' FTSE 100 and FTSE 250 funds (ISF and MIDD).

Each index is ranked on its own, so a small company is compared only with small companies in the same market. [Section 9 of docs/formulas.md](docs/formulas.md#9-the-small-cap-screen) lists the few conventions that differ from the large caps'.

About 2,000 US companies are too many to download every day. The repository keeps five years of their figures in `data/panel`. `download --universe small` reads EDGAR's daily index to see who has filed an annual or quarterly report since, and fetches only those. European reports work the same way, from filings.xbrl.org's yearly indexes: the latest report of each company and the one two years before, which together give four years of revenue. Yahoo's monthly prices are read once a month, and in between only for new members.

**Results on December 24, 2026**, from accounts filed by then, returns to November 2026, the 10-year Treasury at 5.02% and Damodaran's implied equity risk premium of 3.97% for December:

| | Russell 2000 | FTSE SmallCap | MSCI Europe Small Cap |
|---|---|---|---|
| Companies | 1,951 | 82 | 811 |
| Scored | 1,763 | 64 | 489 |
| Index weight scored | 93.5% | 73.1% | 60.7% |
| Cheap for the sector | 132 | 3 | 52 |
| Sound accounts too | 93 | 2 | 45 |
| Pass every check | 68 | 1 | 24 |

The Russell 2000 picks are mostly in health care (19), financials (18) and consumer discretionary (11). The largest are PBF Energy ($7.2bn), Bread Financial, Par Pacific and SkyWest, and half are worth less than $1.0bn. In Europe 7 are British, 5 Norwegian and 4 French, led by Wallenius Wilhelmsen ($7.3bn), JD Sports Fashion and Sopra Steria. Future plc is the only one in the FTSE SmallCap. For the median Russell 2000 pick outside financials, the price implies free cash flow shrinking 12.9% a year for ten years, against revenue growth of 1.7% a year over the last three.

![Growth the price asks for, against growth delivered, for cheap and sound Russell 2000 stocks](docs/growth_small_us.svg)

**What is missing.** In Europe 192 companies have no report on filings.xbrl.org (21.9% of the index), most of them German or Swiss, and the latest report of 75 more is too old (10.4%). In the Russell 2000, 76 companies don't have figures for two of the four yields, mostly because they are newly listed (1.7%), 44 give no share count for the company as a whole (2.3%), the market cap of 38 doesn't fit their index weight (0.6%), and the accounts of 19 are too old (1.4%). State Street's fund doesn't hold every member: the FTSE SmallCap had 174 on November 30, 2026, and about 30 of the smallest are not in it. Of the others, 61 are investment trusts, which the screen leaves out.

**Debt.** Small companies tag their borrowings in many ways, and some of them this project can't read. 64 companies pay more interest than the debt in their filings explains. They are scored on their other yields, but they can't be picks.

**One-off gains.** The yields use the last twelve months as reported, so one large payment can make a small company look cheap. Nurix Therapeutics booked $653m of license revenue from Roche in one quarter, and Onity Group released $120m of a tax allowance. Neither would pass without it.

**No test of past picks.** Small companies are often bought or delisted, and free price data drops them. A test on the ones that are left would miss many of the stocks the screen would have held.

## How the code is organized

```
src/value_screener/
  universe.py     iShares holdings feeds: members, sectors, countries, prices
  xbrl.py         line items and the XBRL concepts behind them; SEC and xBRL-JSON parsers
  panel.py        the stored facts in a compact tab-separated form
  fundamentals.py a company's figures as known on a date: TTM, prior year, derived items
  valuation.py    yields, peer percentiles, value score, CAPM, WACC, reverse DCF, implied ROE
  quality.py      Piotroski, Beneish, accruals, cash conversion, the quality filter
  riskpremium.py  Damodaran's workbooks (read with the standard library), yields on a date
  returns.py      monthly returns, exchange rates, betas, the Yahoo listing check
  screen.py       links to filings, the company table, the screen and the picks
  backtest.py     the monthly test, portfolio returns and statistics
  sources.py      downloads, each checked before it is kept
  pipeline.py     the cache and the sample, read into one set of inputs
  small.py        the same for the small caps: their members, filings, prices and sample
  report.py       the HTML report with inline SVG charts, CSV files and summary.json
  cli.py          the command line
data/reference/   ISIN to LEI, European SEC filers, past S&P 500 members' CIKs
data/panel/       SEC and ESEF facts
data/sample/      the December 18, 2026 inputs for --sample (small/: December 24, 2026, for the small caps)
docs/formulas.md  every formula and convention, with worked examples
scripts/          figures, the offline sample, past members' CIKs, the ISIN to LEI table, the ESEF panel
```

The finance is in pure functions with no file or network access. `docs/formulas.md` gives each formula with a worked example.

## Sources

- iShares Core S&P 500 UCITS ETF (CSPX), iShares Core FTSE 100 UCITS ETF (ISF) and iShares STOXX Europe 600 UCITS ETF (DE) (EXSA): daily holdings, from the product pages at https://www.ishares.com/ch/individual/en/products/253743/, /251795/ and /251931/
- For the small caps: iShares Russell 2000 ETF (IWM, https://www.ishares.com/us/products/239710/ishares-russell-2000-etf), iShares MSCI Europe Small Cap UCITS ETF (ESCE) and iShares FTSE 250 UCITS ETF (MIDD), at /348766/ and /251796/ on the same Swiss site, and State Street SPDR FTSE UK All Share UCITS ETF (SPYF, https://www.ssga.com/uk/en_gb/institutional/etfs/state-street-spdr-ftse-uk-all-share-ucits-etf-acc-spyf-gy)
- SEC EDGAR: company facts API (https://data.sec.gov/api/xbrl/companyfacts/), submissions API, company tickers file (https://www.sec.gov/files/company_tickers_exchange.json), daily indexes (https://www.sec.gov/Archives/edgar/daily-index/)
- XBRL International, filings.xbrl.org: ESEF and UKSEF annual reports in xBRL-JSON (https://filings.xbrl.org)
- GLEIF LEI records by ISIN: https://api.gleif.org/api/v1/lei-records
- Yahoo Finance monthly prices and exchange rates, through yfinance
- FRED, Federal Reserve Bank of St. Louis: DGS10 and the OECD's 10-year government bond yields (IRLTLT01DEM156N, IRLTLT01GBM156N, IRLTLT01CHM156N, IRLTLT01SEM156N, IRLTLT01DKM156N, IRLTLT01NOM156N, IRLTLT01PLM156N)
- Damodaran, A., Implied Equity Risk Premium by month (https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx) and Country Default Spreads and Risk Premiums, July 1, 2026 update (https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html)
- Piotroski, J. (2000), "Value Investing: The Use of Historical Financial Statement Information to Separate Winners from Losers", Journal of Accounting Research 38.
- Beneish, M. (1999), "The Detection of Earnings Manipulation", Financial Analysts Journal 55(5).
- Sloan, R. (1996), "Do Stock Prices Fully Reflect Information in Accruals and Cash Flows about Future Earnings?", The Accounting Review 71(3).
- Blume, M. (1971), "On the Assessment of Risk", Journal of Finance 26(1).
- Newey, W. and West, K. (1987), "A Simple, Positive Semi-Definite, Heteroskedasticity and Autocorrelation Consistent Covariance Matrix", Econometrica 55(3).

The repository keeps no prices from Yahoo, only monthly returns worked out from them, and no index levels.

## What it leaves out

- Most German, Swiss and Finnish companies. They don't publish on filings.xbrl.org, and the EU's single access point (ESAP) starts publishing in July 2027. SAP, Deutsche Bank, Fresenius Medical Care, Novartis, UBS, Alcon, Logitech and Nokia are covered through their SEC filings, as are five other European companies.
- Europe in the test of past picks. filings.xbrl.org has ESEF reports only from 2021 and serves them slowly, so the stored history is too short.
- Companies that left the S&P 500 and whose SEC records could not be linked with confidence (mostly takeovers). They were 13.6% of the index's weight in December 2014, 5.4% in mid 2019 and 0.1% in November 2026. The test leaves them out of every portfolio, though the index fund held them.
- Trading costs, taxes and market impact: the portfolios are equal weighted and rebalanced monthly at month-end prices.
- Damodaran's country premiums at each past date: the test uses the July 2026 table for every month (his implied ERP, the yields and the betas are the ones known at each date).
- Share classes the filings report only one by one (Berkshire Hathaway, Visa and five others), and two Georgian banks whose reporting currency has no exchange rate on Yahoo.
- Free cash flow for companies whose filings tag capital spending with their own XBRL elements, or split it over several lines: 22 of the 392 S&P 500 companies scored outside banks, among them ConocoPhillips, Verizon and Delta Air Lines, and 39 of 279 in Europe. Their value score uses the other yields, and without a growth check they can't be picks.
- Judgment. A screen finds candidates; it doesn't read the annual reports.

## Tests

```bash
pytest
```

The tests run offline in a few seconds. Every formula has a test worked by hand: TTM from Coca-Cola's real 10-Q and 10-K figures, the point-in-time rule, revenue CAGR from Apple's filings, Rentokil's change of reporting currency, a capital spending line that is only part of Delta's total, a new registrant (ExxonMobil Holdings) with too few figures, market cap and EV, the yields, percentiles and value score, Blume's beta, CAPM, WACC, the two-stage DCF and its inverse, the implied ROE, the Piotroski and Beneish scores (with indices filled), the quality filter, exchange-rate conversion of returns, the listing check across a split, the month alignment of the test, the portfolio statistics and the Newey-West t-stat. Damodaran's workbooks are read in both Excel date systems, and the panels round-trip.

For the small caps they cover the FTSE SmallCap worked out from the fund files, which filings and reports a run asks for, interim reports, total equity less minority interest (Helmerich & Payne), borrowings by type (Lifetime Brands), interest that the debt doesn't explain (Grifols), and a share consolidation that Yahoo hasn't adjusted for (DIA).

---

Sanjay Nair, CFA · [sswnair.github.io](https://sswnair.github.io)
