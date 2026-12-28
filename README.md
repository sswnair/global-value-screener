# Global value screener

[![tests](https://github.com/sswnair/global-value-screener/actions/workflows/tests.yml/badge.svg)](https://github.com/sswnair/global-value-screener/actions/workflows/tests.yml)

Finds undervalued stocks in the S&P 500, FTSE 100 and STOXX Europe 600 every weekday, from the companies' accounts and the day's prices. A cheap stock only makes the list if its earnings look sound and its price asks for less growth than the company has delivered. Everything is real: iShares' daily fund holdings for the members and prices, SEC and ESEF filings for the accounts, Yahoo Finance for returns and for the accounts of European companies whose filings a program can't read, and FRED and Aswath Damodaran's data for the cost of capital.

The same screen also runs on small companies, in the Russell 2000, the FTSE SmallCap and the MSCI Europe Small Cap: see [the small cap screen](#the-small-cap-screen).

## What it does

- Reads the daily holdings of three iShares funds (CSPX, ISF and EXSA) for each index's members, sectors, countries and closing prices, and combines a company's share classes.
- Reads each company's accounts from its filings as they stood on the day: SEC company facts (10-K, 10-Q and 20-F) for US companies and the European companies that file with the SEC, and ESEF and UKSEF annual reports from filings.xbrl.org for the rest of Europe. US figures are trailing twelve months. The filings of about 240 European companies can't be used, half of them German or Swiss. A live run takes their yearly accounts from Yahoo Finance and marks them in the report.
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

The ESEF reports come from `data/panel/esef_facts.tsv.gz`, which holds each company's latest report on filings.xbrl.org when it was built and the annual reports for the two years before it. `download` adds reports for the last two years that the panel lacks, up to 20 a day, the newest first. It also looks up at GLEIF the LEI of any European stock that joins one of the funds, so that index changes are followed. Last, it reads from Yahoo Finance the yearly accounts of the European companies whose filings can't be used. That takes about three minutes the first time. Each company is read again after a month, at most 40 a day.

## What the sample shows

A run on iShares' holdings of December 18, 2026, accounts filed by then, returns to November 2026, the 10-year Treasury at 4.98% and Damodaran's implied equity risk premium of 3.97% for December. The sample has filings only. Yahoo's terms don't allow its data to be passed on, so its accounts are not in the repository.

**Coverage.** Of 1,110 companies, 827 could be scored: 93.5% of the S&P 500 by weight, 96.4% of the FTSE 100 and 64.8% of the STOXX 600.

| | S&P 500 | FTSE 100 | STOXX Europe 600 |
|---|---|---|---|
| Companies | 500 | 101 | 600 |
| Scored | 464 | 88 | 360 |
| Index weight scored | 93.5% | 96.4% | 64.8% |
| Picks | 30 | 5 | 19 |

Most of the STOXX 600 gap is companies with no report on filings.xbrl.org (129 companies, 22.5% of the index), nearly all German and Swiss, and companies whose latest report there is more than 18 months old (76, 9.7%), mostly in France, Poland and Italy.

In the S&P 500 the largest gaps are seven companies whose share count the filings give only by share class, such as Berkshire Hathaway and Visa (3.0%), 20 whose latest figures in the SEC's company facts are more than eight months old (1.9%), and five whose filings don't give two of the four yields (1.3%). Those five are new registrants whose filings don't yet cover a full year, such as ExxonMobil Holdings and Honeywell Aerospace, Ferguson after it moved its year end to December, and Clorox, whose 2026 10-K is missing from the company facts. Citigroup, NextEra Energy and Southern Company filed 10-Qs through November 2026, but the SEC's company facts stop at their 10-K or first 10-Q of the year, and 17 other utilities and REITs show the same gap.

**With Yahoo's accounts**, a live run on the same day scores 1,061 companies: 593 of the 600 in the STOXX 600 (99.4% by weight), 93 of the 101 in the FTSE 100, and the same 464 in the S&P 500. 238 of them are on Yahoo's figures, among them 62 German, 57 Swiss, 25 Italian and 20 French companies. 72 stocks then pass every check, 21 of them on Yahoo's figures, led by Deutsche Telekom, DHL and Deutsche Bank.

Yahoo sorts every company's accounts into its own standard lines, so they were checked against the filings of the 784 European companies outside finance that both sources cover. Net income, equity and operating cash flow are within 1% of the filing for 97% or 98% of them, and EBIT and free cash flow for 85%.

**The picks.** From filings alone, 50 companies pass every check: 30 in the S&P 500, 5 in the FTSE 100 and 19 in the STOXX 600 (four are in both European indexes). The largest are Bank of America, Accenture, Sanofi, Salesforce, BNP Paribas, Medtronic and Bristol Myers Squibb. In the US they come from financials (7), information technology (6), health care (5), consumer companies (4) and industrials (4). In Europe 9 are French and 5 British, among them BNP Paribas, Société Générale and Crédit Agricole. For the median US pick outside banks, the price implies free cash flow shrinking 5.1% a year for ten years, against revenue growth of 5.7% a year over the last three.

![Growth the price asks for, against growth delivered, for cheap and sound S&P 500 stocks](docs/growth_us.svg)

**What the filters do.** 52 S&P 500 companies have a value score of 0.8 or more. Thirteen fail the quality checks: nine on their Piotroski score, two with too few signals to score, one on accruals and one on its Beneish score. Five more fail the growth check, because their prices ask for more growth than they have shown. Four can't be checked, so they are not picks either: the SEC's company facts don't give the capital spending of Cigna, Delta Air Lines and APA, and Textron pays more interest than the debt in its filings explains. In Europe, 40 are cheap and 34 pass the quality checks; 6 fail the growth check and 8 can't be checked, six of them for want of a capital spending line in their reports.

**Debt.** Companies tag their borrowings in many ways: as one total, by due date, by type, or in lines of their own. The screen reads all of these ([section 2 of docs/formulas.md](docs/formulas.md#2-price-market-cap-and-enterprise-value)). For 782 European companies outside finance its debt was compared with Yahoo's: it is within 1% of total assets for 84% of them and within 3% for 91%. When a company's interest says that some debt is still missing, its enterprise value is not known. That is so for seven US companies (Deere, T-Mobile, Paccar, Ford, Consolidated Edison, Textron and Baxter) and eight European ones, four of them British homebuilders, whose interest includes interest on land they have yet to pay for. They are scored on their other yields but can't be picks.

**The cost of capital.** The median S&P 500 company outside banks has a beta of 0.92 (after Blume's adjustment), a cost of equity of 8.8% and a WACC of 8.3%. At that rate its price implies free cash flow growth of 5.4% a year, against 5.7% revenue growth delivered.

**Did the method work in the past?** Run on each month end from December 2014 to October 2026, with returns from January 2015 to November 2026. The picks held between 13 and 45 stocks, 29 in the median month.

| Portfolio, equal weighted | Return a year | Volatility | Largest fall |
|---|---|---|---|
| Picks | 9.6% | 20.0% | -34.7% |
| Value score 0.8 or more, no other checks | 10.2% | 20.1% | -35.2% |
| Every scored company | 11.5% | 16.0% | -26.4% |
| Index fund (CSPX, total return) | 12.7% | 14.4% | -22.5% |

![Growth of one dollar: picks, every scored company and the index fund](docs/backtest.svg)

The quality and growth checks did not add to plain cheapness: the picks returned 0.6 points a year less than all cheap stocks and 1.9 points less than the average S&P 500 stock, and the index fund, weighted to its largest companies, beat both. By value score fifth, from dearest to cheapest, returns were 11.9%, 12.7%, 11.3%, 10.6% and 10.3% a year. The value score's rank correlation with the next month's return averaged -0.003 over 135 months (t-stat -0.26): in the S&P 500 of these twelve years, cheapness alone did not predict returns.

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
| Scored | 1,763 | 64 | 488 |
| Index weight scored | 93.5% | 73.1% | 60.7% |
| Cheap for the sector | 131 | 3 | 54 |
| Sound accounts too | 92 | 2 | 46 |
| Pass every check | 67 | 1 | 25 |

The Russell 2000 picks are mostly in health care (19), financials (18) and consumer discretionary (11). The largest are PBF Energy ($7.2bn), Bread Financial, Par Pacific and SkyWest, and half are worth less than $1.0bn. In Europe 7 are British, 5 French and 4 Norwegian, led by Wallenius Wilhelmsen ($7.3bn), Grifols and JD Sports Fashion. Future plc is the only one in the FTSE SmallCap. For the median Russell 2000 pick outside financials, the price implies free cash flow shrinking 12.6% a year for ten years, against revenue growth of 1.7% a year over the last three.

![Growth the price asks for, against growth delivered, for cheap and sound Russell 2000 stocks](docs/growth_small_us.svg)

**What is missing.** In Europe 193 companies have no report on filings.xbrl.org that can be used (21.9% of the index), most of them German or Swiss, and the latest report of 75 more is too old (10.3%). A live run reads these from Yahoo Finance too. On the same day it scores 793 of the 811 companies in the MSCI Europe Small Cap (97.5% by weight) and 79 of the 82 in the FTSE SmallCap (93.8%), and 44 and 2 of them pass every check. In the Russell 2000, 76 companies don't have figures for two of the four yields, mostly because they are newly listed (1.7%), 44 give no share count for the company as a whole (2.3%), the market cap of 38 doesn't fit their index weight (0.6%), and the accounts of 19 are too old (1.4%). State Street's fund doesn't hold every member: the FTSE SmallCap had 174 on November 30, 2026, and about 30 of the smallest are not in it. Of the others, 61 are investment trusts, which the screen leaves out.

**Debt.** 53 companies pay more interest than the debt in their filings explains. They are scored on their other yields, but they can't be picks.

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
  yahoo.py        yearly accounts from Yahoo Finance, for European companies whose filings can't be used
  report.py       the HTML report with inline SVG charts, CSV files and summary.json
  cli.py          the command line
data/reference/   ISIN to LEI, European SEC filers, past S&P 500 members' CIKs, reports with wrong figures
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
- Yahoo Finance (https://finance.yahoo.com) monthly prices, exchange rates and yearly accounts, through yfinance
- FRED, Federal Reserve Bank of St. Louis: DGS10 and the OECD's 10-year government bond yields (IRLTLT01DEM156N, IRLTLT01GBM156N, IRLTLT01CHM156N, IRLTLT01SEM156N, IRLTLT01DKM156N, IRLTLT01NOM156N, IRLTLT01PLM156N)
- Damodaran, A., Implied Equity Risk Premium by month (https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx) and Country Default Spreads and Risk Premiums, July 1, 2026 update (https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html)
- Piotroski, J. (2000), "Value Investing: The Use of Historical Financial Statement Information to Separate Winners from Losers", Journal of Accounting Research 38.
- Beneish, M. (1999), "The Detection of Earnings Manipulation", Financial Analysts Journal 55(5).
- Sloan, R. (1996), "Do Stock Prices Fully Reflect Information in Accruals and Cash Flows about Future Earnings?", The Accounting Review 71(3).
- Blume, M. (1971), "On the Assessment of Risk", Journal of Finance 26(1).
- Newey, W. and West, K. (1987), "A Simple, Positive Semi-Definite, Heteroskedasticity and Autocorrelation Consistent Covariance Matrix", Econometrica 55(3).

The repository keeps no prices or accounts from Yahoo, only monthly returns worked out from the prices, and no index levels.

## What it leaves out

- Most German and Swiss companies, in the offline sample. They don't publish on filings.xbrl.org, and the EU's single access point (ESAP) starts publishing in July 2027. SAP, Fresenius Medical Care, Novartis, UBS, Alcon, Logitech and Nokia are covered through their SEC filings, as are four other European companies. A live run reads the others from Yahoo Finance.
- The day Yahoo's accounts came out. Yahoo doesn't give it, so a year counts as public 120 days after it ends, or on the day the download first finds it.
- Europe in the test of past picks. filings.xbrl.org has ESEF reports only from 2021 and serves them slowly, so the stored history is too short.
- Companies that left the S&P 500 and whose SEC records could not be linked with confidence (mostly takeovers). They were 13.6% of the index's weight in December 2014, 5.4% in mid 2019 and 0.1% in November 2026. The test leaves them out of every portfolio, though the index fund held them.
- Trading costs, taxes and market impact: the portfolios are equal weighted and rebalanced monthly at month-end prices.
- Damodaran's country premiums at each past date: the test uses the July 2026 table for every month (his implied ERP, the yields and the betas are the ones known at each date).
- Share classes the filings report only one by one (Berkshire Hathaway, Visa and five others), and two Georgian banks whose reporting currency has no exchange rate on Yahoo.
- Free cash flow for companies whose filings tag capital spending with their own XBRL elements, or split it over several lines: 22 of the 392 S&P 500 companies scored outside banks, among them ConocoPhillips, Verizon and Delta Air Lines, and 40 of 295 in Europe. Their value score uses the other yields, and without a growth check they can't be picks.
- News since a company's last report. European accounts are yearly, so a profit warning doesn't show until the next ones. On Yahoo's accounts Vistry Group passes every check of the small cap screen on December 24, 2026, because its 2025 was profitable. On November 30 it had [warned](https://www.itv.com/news/2026-11-30/builder-vistry-taps-shareholders-for-500m-amid-warning-over-mounting-losses) that it would lose more than £345m before tax in 2026 and would ask shareholders for about £500m.
- Reports with figures on the wrong scale. Four are known, and `data/reference/esef_errors.csv` keeps them out: CVS Group tagged its revenue of £712.8m as £7,128m.
- Judgment. A screen finds candidates; it doesn't read the annual reports.

## Tests

```bash
pytest
```

The tests run offline in a few seconds. Every formula has a test worked by hand: TTM from Coca-Cola's real 10-Q and 10-K figures, the point-in-time rule, revenue CAGR from Apple's filings, Rentokil's change of reporting currency, a capital spending line that is only part of Delta's total, a new registrant (ExxonMobil Holdings) with too few figures, market cap and EV, the yields, percentiles and value score, debt read as a total, by due date, by type and from companies' own lines (Oracle, IBM, Caterpillar, SEB, Telia, Acciona), interest that the debt doesn't explain (Deere, Textron), Blume's beta, CAPM, WACC, the two-stage DCF and its inverse, the implied ROE, the Piotroski and Beneish scores (with indices filled), the quality filter, exchange-rate conversion of returns, the listing check across a split, the month alignment of the test, the portfolio statistics and the Newey-West t-stat. Damodaran's workbooks are read in both Excel date systems, and the panels round-trip.

For the small caps they cover the FTSE SmallCap worked out from the fund files, which filings and reports a run asks for, interim reports, total equity less minority interest (Helmerich & Payne), interest that the debt doesn't explain (Grifols), a report with figures ten times too large (CVS Group), and a share consolidation that Yahoo hasn't adjusted for (DIA).

For Yahoo's accounts they cover the day a year becomes public, debt without leases, share counts in another class of share (Lindt) and equity certificates (SpareBank 1 Nord-Norge), the monthly download, and which companies change to Yahoo's figures. They use companies' own published results, not Yahoo's data.

---

Sanjay Nair, CFA · [sswnair.github.io](https://sswnair.github.io)
