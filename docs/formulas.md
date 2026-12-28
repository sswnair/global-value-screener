# Formulas and conventions

Every formula the screen uses, with a worked example. The examples are the ones in `tests/`.

## 1. Accounts on a date

A company's figures on a date t use only numbers filed on or before t, the latest version of each. The period end E is the latest fiscal year or quarter end with net income, revenue, operating cash flow or operating income on file.

**US companies** file quarterly, so flows (revenue, earnings, cash flow) are trailing twelve months:

    TTM(E) = YTD(E) + FY(previous year) - YTD(same point a year earlier)

Coca-Cola on December 18, 2026: nine months to October 2, 2026 of 39,232m, plus 2025's 47,941m, less nine months to September 26, 2025 of 36,119m, gives 51,054m. On February 1, 2026 its 2025 10-K (filed February 20) was not out, so the screen on that day uses the TTM to September 26, 2025.

**European companies** report once a year in ESEF, and foreign companies filing a 20-F with the SEC do too, so their flows are the latest fiscal year. Balance sheet items are the values at E. "Prior" items, for the Piotroski and Beneish scores, are the same items a year before E. Period ends match within ten days, for 52 and 53 week years.

**The reporting currency** on date t is the currency of the latest report filed by t (the one most of its amounts are in), and only amounts in that currency are used. A company that changes currency is never mixed across the two. Rentokil Initial reported in pounds until 2024 and in dollars from its 2025 report, filed April 7, 2026, which restated 2023 and 2024 in dollars. On December 18, 2026 its revenue is $6,908m and its growth is measured over the two dollar years, (6,908 / 6,385) ^ (1/2) - 1 = 4.01%. On December 1, 2025 it was £5,436m, with growth over three years in pounds, (5,436 / 2,957) ^ (1/3) - 1 = 22.50%.

Items worked out from others, used only when the reported one is missing:

| Item | Derived as |
|---|---|
| revenue | gross profit + cost of revenue |
| gross profit | revenue - cost of revenue |
| total assets | current + non-current assets |
| SG&A | selling + administrative expenses |
| equity | total equity - minority interest |
| EBIT | operating income, else pre-tax income + interest expense |
| debt | the borrowing lines, see section 2 |
| FCF | operating cash flow - capex on property, plant and equipment (plus intangibles when given) |
| shares | cover-page count, else the latest balance sheet count within 15 months, else net income / basic EPS |

Many US companies report total equity only, which includes minority interest. Helmerich & Payne on September 30, 2026: $2,182.489m - $95.654m = $2,086.835m.

Free cash flow needs the property, plant and equipment line. Capex on intangibles alone would overstate it, so then FCF is missing. Apple's fiscal 2026: 145,097m of operating cash flow less 9,041m of capex is 136,056m.

US companies tag capital spending in different ways. Payments to acquire property, plant and equipment, or productive assets, is the total. Four other concepts (capital improvements, other property, plant and equipment, other productive assets, and machinery and equipment) are the whole of it for some companies and one line of it for others. One of those is used only if the company never reports it, for any period, next to another capital spending concept with a different value. Delta Air Lines reported 2025 capital spending of $4,499m as productive assets and $978m of it as other productive assets, so the second is one line for Delta, and from its second quarter of 2026, when only that line is reported, Delta's capital spending is unknown. Eli Lilly reports only other property, plant and equipment ($7,841m in 2025), so that is its total. The check uses every filing of the company, so a concept later shown to be one line is never used, in the test of past picks either.

Delivered growth is the three-year revenue CAGR to the latest fiscal year (two years when only two earlier years are on file, which happens for European companies whose older reports are not on filings.xbrl.org):

    CAGR = (R_end / R_end-3) ^ (1/3) - 1

Apple: (478,834 / 383,285) ^ (1/3) - 1 = 7.70%. The latest of those years must have ended at most 380 days before the period end E. Some companies move to a revenue concept this project doesn't read, and growth that stops years ago says little about today.

**Yahoo Finance's accounts.** When a European company's filings leave it out, or leave its debt in doubt (section 2), a live run takes all of its figures from Yahoo Finance, never a mix of the two. They are the last four or five fiscal years, in Yahoo's standard lines. Yahoo doesn't say when a report came out. A year counts as filed 120 days after it ends, which is about the four months a listed company may take in the EU and Switzerland, or on the day the download first finds it if that is sooner. Nestlé's 2025 counts from April 30, 2026. A year without net income, equity and total assets is not used.

The share count is the one at the year end, without treasury shares. When it is not within a factor of five of the year's average it is in another class of share, and the average is used: Lindt's is in registered shares, each worth ten of the participation certificates the funds hold. Norwegian savings banks list equity certificates that own only part of the bank, so their count is net income / basic EPS, the number of certificates that would own all of it. For SpareBank 1 Nord-Norge in 2025 that is 3,421m kroner / 15.29 = 223.7m, against 100.4m certificates.

## 2. Price, market cap and enterprise value

    market cap = price x shares x FX(trading currency -> reporting currency)
    EV         = market cap + debt + minority interest - cash

Prices are the closing prices iShares reports with its holdings. Exchange rates are Yahoo's EURxxx=X closes, units per euro, so

    FX(A -> B) = (B per EUR) / (A per EUR)

On a day with 1.07 dollars and 0.80 pounds per euro, a pound buys 1.07 / 0.80 = 1.3375 dollars. 100 shares at 20 pounds, reported in dollars at 1.25 dollars a pound, are a market cap of 2,500 dollars; with 600 of debt, 50 of minority interest and 150 of cash, EV is 3,000.

**Debt.** A filing can give borrowings as one total, by due date, by type (a credit line, bank loans, bonds, convertible notes), or in several of these ways at once. Each type is a separate line, and so is a line under a name of the company's own, such as Telia's `LangfristigaLan`, Swedish for long-term loans.

    long-term  = the larger of the reported line and the sum of the types
    short-term = the larger of the reported lines (current part of long-term debt + short-term borrowings)
                 and the sum of the types
    debt       = the larger of long-term + short-term and the reported total

- Six Flags on September 27, 2026: notes of $3,450.2m + other long-term debt of $1,440.9m = $4,891.1m, which is also its long-term debt line. The larger of the two counts it once.
- Oracle on May 31, 2026 gives only types: long-term notes of $122,342m, which it tags under two names and which count once, and $7,199m due within a year. That makes $129,541m.
- IBM's short-term borrowings of $8,655m on March 31, 2026 have the $7,554m of long-term debt due within a year in them, so its debt is $57,706m + $8,655m = $66,361m. The two lines are taken to overlap when they are within 2% of each other on at least a quarter of a company's balance sheets.
- Caterpillar's quarterly balance sheets split every borrowing line between its two businesses, so its debt is the one in its last annual report: $30,696m + $5,514m = $36,210m.
- Some companies give one total by type (LGI Homes: notes payable of $1,544.5m), and Italian and Spanish ones often call their debt financial liabilities (Prosegur: €1,429.0m + €1,217.8m = €2,646.8m). A company that shows debt on one side of the balance sheet only takes the financial liabilities of the other side. Schneider Electric: €15,021m of long-term borrowings + €2,859m of other current financial liabilities = €17,880m.
- Lease liabilities stay out, because US GAAP keeps operating leases outside debt. A line of a company's own that puts leases together with borrowings counts in full. From Yahoo's total debt the leases are taken off.

**When debt is in doubt.** Some debt is still tagged in a way this project can't read. A company's enterprise value is not known if

    interest > 0.5% of its market cap, and
    interest > 25% of (its average borrowings over the year + its lease liabilities)

It then gets no EBIT yield and no growth check, so it can't be a pick. The second limit is 9% for a company that shows no borrowings, or only short-term ones, because the long-term ones are then probably missing. Interest is the expense, else the interest paid, else the net interest cost. Deere's balance sheet lines without a segment show only what is due within a year: $2,849m / (($15,102m + $13,796m) / 2 + $115m) = 20%. OptimizeRx passes, because it only repaid part of its loan: $3.7m / (($13.4m + $28.8m) / 2) = 18%.

**The share count check.** A market cap from the filings, per point of index weight, is compared with the median of the fund:

    check = (market cap in EUR / index weight) / median over the fund

The index weights are float-adjusted, so a company with a small free float has a high check. Outside 0.5 to 3.0 in the US and 0.35 to 8.0 in Europe, the share count is likely misread (a stale count after a split, one share class only, shares in thousands) and the company is left out with that reason.

## 3. Value yields and the value score

Multiples are written as yields, so that higher is cheaper and a loss gives a low value rather than a meaningless one:

| Yield | Formula |
|---|---|
| earnings yield | net income / market cap |
| EBIT yield | EBIT / EV |
| book yield | equity / market cap |
| FCF yield | FCF / market cap |

With net income 200, equity 1,000, EBIT 330 and FCF 150, a market cap of 2,500 and an EV of 3,000: 8%, 11%, 40% and 6%.

Banks, insurers and real estate companies use the earnings and book yields only: their debt is their raw material, so EV and free cash flow mean something else. A bank or insurer is a GICS Financials company whose balance sheet has no current assets line; payment companies and exchanges present one and are valued like other companies.

Each yield is ranked within the company's region (US or Europe) and GICS sector:

    percentile = (rank - 1) / (n - 1)     rank 1 = lowest yield

so 0 is the dearest and 1 the cheapest. A sector needs five values; smaller groups are ranked within the region. Five energy companies with yields of 1% to 5% get 0, 0.25, 0.5, 0.75 and 1.

The value score is the average of a company's percentiles over the yields that apply to it. Percentiles of 0.9, 0.7, 0.5 and 0.3 give 0.6. It needs two yields: a company with fewer is left out ("too few figures in the filings for a value score") before the ranking. That is usually a new registrant whose filings don't yet hold a full year. ExxonMobil Holdings Corporation, the parent company Exxon Mobil set up in 2026, had filed only 10-Qs by December 18, 2026, so only its book yield can be worked out.

## 4. Earnings quality

**Piotroski F-score** (Piotroski, 2000). Nine signals, one point each: ROA above zero; operating cash flow above zero; ROA up on the year; cash flow above net income; non-current debt to assets down; current ratio up; shares not up by more than 1%; gross margin up; asset turnover up. Total assets are year-end values for both years. Banks and insurers use the four that apply to them (ROA above zero, ROA up, liabilities to assets down, shares not up).

The worked example in the tests: ROA 12% up from 10.5%, cash flow 150 above net income 120, leverage 20% down from 23.2%, current ratio 1.6 up from 1.44, shares flat, gross margin flat at 40% and turnover down. Seven of nine.

**Beneish M-score** (Beneish, 1999), eight-variable model:

    M = -4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI
        - 0.172 SGAI + 4.679 TATA - 0.327 LVGI

| Index | Formula |
|---|---|
| DSRI | (receivables / sales) this year over last year |
| GMI | gross margin last year over this year |
| AQI | (1 - (current assets + PP&E) / total assets), this year over last |
| SGI | sales this year over last year |
| DEPI | depreciation rate (dep / (dep + PP&E)) last year over this year |
| SGAI | (SG&A / sales) this year over last year |
| LVGI | ((current liabilities + non-current debt) / total assets), this year over last |
| TATA | (net income - operating cash flow) / total assets |

Above -1.78 is Beneish's flag for a likely manipulator. When the inputs of GMI, AQI, DEPI, SGAI or LVGI are missing, that index is set to 1 ("no change"), at most three of them; DSRI, SGI and TATA, which carry the most weight, must be computed. In the worked example the indices are 1.1111, 1, 1.0179, 1.05, 1, 1, 0.9096 and -0.03, and

    M = -4.84 + 1.0222 + 0.528 + 0.4112 + 0.9366 + 0.115 - 0.172 - 0.1404 - 0.2974 = -2.4368

**Accruals** (Sloan, 1996): (net income - operating cash flow) / total assets. The highest tenth in each region is flagged. In the example, (120 - 150) / 1,000 = -3%.

**The quality filter.** A company passes with a Piotroski score of at least 5 of 9 (or the same share of the signals that could be scored, with at least 7 scored), no Beneish flag and accruals outside its region's worst tenth. Banks and insurers need 3 of their 4 signals.

## 5. What the price implies

**Cost of equity**, CAPM with Damodaran's country premium:

    ke = rf + beta x (ERP + CRP)

- rf: the 10-year government yield in the reporting currency (FRED: DGS10 for dollars; the OECD's monthly long-term rates for the others, Germany's for the euro). A monthly average is used from 45 days after the first of its month, when it is out.
- ERP: Damodaran's implied equity risk premium for the S&P 500, "ERP (T12m)", at the start of the month.
- CRP: Damodaran's country risk premium for the company's country, from his latest country risk workbook. Zero for Aaa countries.
- beta: the slope of 60 monthly total returns (at least 24) on the region's index fund (CSPX in dollars for the US, EXSA in euros for Europe), pulled toward one with Blume's adjustment, 0.67 x beta + 0.33. A raw beta of 1.3 becomes 1.201; with rf 4%, ERP 5% and no country premium, ke is 10.005%.

**Discount rate**, at market weights:

    WACC = E / (E + D) x ke + D / (E + D) x kd x (1 - t)

kd is interest expense / debt, kept between rf and rf + 6 points; t is the effective tax rate, kept between 0% and 40%. E 800, D 200, ke 10%, kd 5%, t 25% give 8.75%.

**Implied growth.** The cash flow is free cash flow to the firm, FCF + interest x (1 - t), since interest paid sits inside operating cash flow. The growth g for the next ten years at which a two-stage DCF equals EV:

    EV = sum_{t=1..10} FCFF (1 + g)^t / (1 + WACC)^t
         + FCFF (1 + g)^10 (1 + g_T) / (WACC - g_T) / (1 + WACC)^10

Long-run growth g_T is the risk-free rate, capped at 3%: a company can't outgrow the economy for ever, and the cap keeps 2026's high yields from inflating terminal values. Over two years for the test: FCFF 100, g 10%, WACC 8%, g_T 2% gives 101.852 + 103.738 + 1,763.546 = 1,969.136, and solving back from 1,969.136 returns g = 10%.

The check passes when g is below the three-year revenue CAGR: the price asks for less growth than the company has delivered. Without a beta, a positive free cash flow or a revenue history there is no check ("n/a"), and `valuation_note` says which was missing.

**Banks and insurers.** The justified price-to-book ratio P/B = (ROE - g_T) / (ke - g_T) gives the ROE the price implies:

    ROE implied = P/B x (ke - g_T) + g_T

P/B 1.5, ke 10% and g_T 3% imply 13.5%. The check passes when the latest ROE (net income / equity) is above it.

## 6. The picks

A company is a pick when it is scored, its value score is at least 0.8, it passes the quality filter and it passes the implied-growth (or implied-ROE) check. A cheap, sound company whose check can't be run is not a pick; the report lists those separately with the reason.

## 7. The test of past picks

On each month end with published holdings, the screen runs with only what was known that day: the fund's holdings and prices, accounts filed by then, the betas from the 60 months before, that month's ERP and the yields then published. The portfolios (picks, value score of at least 0.8, every scored company, and value score quintiles) are equal weighted, held for a month and rebalanced. A month with no published holdings keeps the last portfolio.

| Statistic | Formula |
|---|---|
| annual return | (prod(1 + r)) ^ (12 / n) - 1 |
| volatility | sd(r) x sqrt(12) |
| active return | mean(portfolio - index) x 12 |
| information ratio | mean(active) / sd(active) x sqrt(12) |
| t-stat | mean(active) / Newey-West standard error, 6 lags |
| max drawdown | largest fall from a running peak |
| IC | Spearman correlation of the score with next month's return |

Four months of 2%, -1%, 3% and 0% grow 1 to 1.040094, which is (1.040094) ^ 3 - 1 = 12.5% a year. Against an index of 1%, -2%, 1% and 1%, the active returns are 1%, 1%, 2% and -1%: 9% a year, ahead in three months of four.

## 8. Returns and exchange rates

Total returns come from Yahoo's monthly closes adjusted for splits and dividends:

    r(t) = AdjClose(t) / AdjClose(t - 1) - 1

The current month is left out until it is over. A return in currency C is restated in euros as

    r_EUR(t) = (1 + r_C(t)) x FX_C(t - 1) / FX_C(t) - 1

A pound stock up 2% in a month when the pound went from 0.85 to 0.80 per euro returned 1.02 x 0.85 / 0.80 - 1 = 8.375% in euros.

A Yahoo symbol is used for a past member only when its split-adjusted close moves with the price iShares reported: the ratio of the two may change in at most one month in ten (a split, or pence for pounds). A ticker can belong to another company after a merger.

## 9. The small cap screen

The formulas are the same for the Russell 2000, the FTSE SmallCap and the MSCI Europe Small Cap. A few conventions differ:

- **Regions.** Each index is a region of its own, so yields are ranked, and the worst tenth of accruals is found, within one index.
- **Prices.** IWM's prices are in dollars and ESCE's in euros. State Street's workbook gives each holding's size and its value in pounds, so a FTSE SmallCap price is value / shares: 120,641.75 / 27,141 = £4.445 for Mears on December 24, 2026.
- **The share count check** allows 0.4 to 6.0 in the US and 0.35 to 8.0 in the UK and Europe. More small companies have a founder or a parent with most of the shares, and index weights only count the shares that trade.
- **Beta** is measured against the same funds as the large caps': CSPX in dollars for the Russell 2000, and EXSA in euros for the other two. Months in which a stock more than quadrupled are left out, because one of them would decide the whole beta. A few are share consolidations that Yahoo hasn't adjusted for (DIA's shows as +105,888% in February 2025), and the rest are jumps on company news. Months with an adjusted price of zero or less are left out too.
- **History.** SEC facts go back five years, which covers three years of growth. For the rest of Europe the latest annual report gives two years of figures, and the one two years before it gives the two years before that. The check on capital spending concepts that are one line of the total uses those five years.
