# Research record format (`research/<CODE>/record.json`)

The research record keeps everything worth carrying forward between analyses, so an update only needs to read new reports.

| Field | What it holds |
|---|---|
| `schemaVersion` | Always `1`. |
| `ticker` | The main share code, e.g. `"DIAL.N0000"`. |
| `localFolder` | The company's folder name inside `cse-research` on the owner's laptop, e.g. `"sampath bank"`. |
| `updated` | Date of the last update, `YYYY-MM-DD`. |
| `reportsRead` | Every report already read: `{file, title, period, periodEnd, type ("annual" or "interim"), audited, readOn, note}`. `file` is the PDF's file name in the laptop folder, its repository path (`reports/<CODE>/…pdf`) when it was downloaded for a Telegram request, or `null` if unknown. |
| `periods` | Figures per period, oldest first: `{period, periodEnd, months, type, audited, figures}`. Each figure is `{value, unit, source, note}`; `source` names the report and page, e.g. `"Interim Q3 2026, p. 4"`. `value` is `null` if unknown. |
| `valuationInputs` | Assumptions used in the valuation: `{name, value, reason, since}`. Change one only with a stated reason, and update `since`. |
| `openQuestions` | Things to check in the next report. |
| `changeLog` | One entry per analysis, oldest first: `{date, basedOn, summary, fairValue, buyPrice, strongBuyPrice, priceAtTime, archive}`. |

## Report figures only

`periods` keeps only what the reports print, each with its report and page. Never store a figure you worked out (a total of two lines, a ratio, a twelve-month figure, net debt, a tax rate): store the printed lines it comes from, and `scripts/derived.py` works it out, from one definition each. The validator flags any figure whose source or note says "worked out".

- **Comparatives are their own period.** An interim report prints last year's same period beside this year's: store that column as its own period (e.g. `9M 2025`, from the Interim to 30 Sep 2026), with `"note": "Comparative column"`. That's how the code gets the twelve months to the latest quarter (latest annual + this year's year-to-date − last year's year-to-date).
- **Lines, not totals or ratios:** `purchasePPE` and `purchaseIntangibles` (not `capexPaid`; a plantation's field development on bearer plants goes in `purchaseBiological`), `incomeTax` and `profitBeforeTax` (not `taxRate`), `borrowings`, `leaseLiabilities` and `cash` (not `netDebt`), `leasePrincipal`, `netProfitOwners` (profit attributable to owners), `totalEquity` (owners') at every period end the report prints, including the comparative column's (the statement of changes in equity gives it).
- Ratios the company itself prints (its `roe`, `grossMarginPct`, `ebitda`) may be kept for reference, but the code uses its own definitions.
- `python scripts/derived.py <CODE>` lists every derived figure and what's missing.
- **Companies that report in US dollars** (e.g. Hayleys Fabric): store the rupee translation the report prints (income statement and balance sheet) in rupees. A line printed only in dollars (usually the cash flow statement) is stored as printed with `"unit": "USD mn"` and `"fx": "average"` (flows) or `"closing"` (balances), and the period stores the rates the report uses for its translation as `fxRateAverage` and `fxRateClosing` (Rs per USD). `scripts/derived.py` converts them; without the printed rate the figure counts as missing.

## Standard figure names

Use these names where they apply, so periods can be compared:

- `revenue`, `grossProfit`, `grossMarginPct`, `netProfit`, `eps`
- `dividendPerShare`, `navPerShare`, `roe`, `peYearEnd`
- `operatingCashFlow`, `capexPaid`, `freeCashFlow`
- `netDebt`, `netDebtToEbitda`, `debtToEquity`, `sharesOutstanding`
- `fxGainLoss`, `contractedCapex`

You can add others when a company needs them (e.g. `netInterestMargin` for a bank).

Units: `"Rs bn"`, `"Rs mn"`, `"Rs"` (per share), `"%"`, `"x"`, or `""`.

## Reinvestment figures (companies that aren't banks, finance companies or insurers)

Record these from every annual report, in Rs bn, so capex, growth and R&D can be checked (`scripts/reinvestment.py` reads them). If a report doesn't give one, set `value` to `null` with a note such as "not disclosed"; never estimate it.

- `capexPaid`: cash paid for property, plant and equipment and intangible assets (cash flow statement).
- `depreciation`: depreciation and amortisation for the year (cash flow statement or notes).
- `maintenanceCapex`: only when the company itself says how much of its capex keeps the business running (as opposed to expanding it). Leave it out otherwise; depreciation is then used in its place.
- `workingCapitalChange`: the increase in working capital (stock, receivables less payables) in the year, from the cash flow statement. Positive means cash was tied up; negative means cash was released.
- `acquisitions`: cash paid for subsidiaries, associates or other business stakes, net of cash acquired.
- `operatingProfit`: profit from operations, before finance costs and tax.
  Some income statements (Jetwing hotels) print no such line: they print "profit from operations before the following items" (before depreciation), then depreciation and amortisation. Store those two printed lines as `profitBeforeDepreciation` and `depreciationAmortisation` and leave `operatingProfit` out; `scripts/derived.py` takes one from the other.
- `taxRate`: the effective tax rate, in %.
- `totalEquity`: equity attributable to the owners of the company.
- `capexBooked`: additions to property, plant and equipment and intangible assets in the year (the asset notes). It can differ from `capexPaid` when capex is paid later.
- `impairment`, `licenceAmortisation`: the impairment charge and the amortisation of licences and spectrum inside depreciation and amortisation, when the notes split them out. They aren't the cost of keeping the business running, so they come off depreciation in the maintenance range.
- `growthCapexNamed`: capex the report ties to a named expansion (a new network, a plant, a branch programme), with the projects named in `note`. Only what the report itself names; never an estimate.
- `interestPaid`: interest paid in the year (cash flow statement), with an extra key `"section": "operating"` or `"financing"` for where the statement puts it. When it's in operating, the DCF adds it back after tax to get cash before interest.
- `borrowings`, `leaseLiabilities`: borrowings and lease liabilities at year end (current plus non-current). Used for the cost of debt.
- `rdExpensed`, `rdCapitalised`, `rdAsset`: research and development charged to profit in the year; development costs capitalised as an intangible in the year; and the capitalised development balance at year end (the LKAS 38 note). Look for them in every annual report; most Sri Lankan companies don't disclose R&D, which is fine: `null`, "not disclosed".

Saved assumptions (`valuationInputs`) that go with them:

- `Maintenance capex basis`: `"depreciation"` (the default stand-in) or `"company split"`, with the reason.
- `R&D life`: years over which R&D keeps paying off (default 3 for tech and telecom, 5 for manufacturing and others, 10 for pharma), only when R&D is material.
- `Beta`: the company's beta, with the 8-step working in `reason` (CLAUDE.md, "Required return and the DCF"). Refresh each January.
- `Cost of equity`, `WACC`: bear / base / bull, as the calculator prints them, with the date.
- `Growth check`: the growth each scenario assumes against the growth the company's reinvestment supports, and the reason for any scenario more than 2 percentage points above it, e.g. `"Assumed 3% / 6% / 8%; supported 5.4%. Bull 2.6 pts above: the new kiln is built and starts in 2027."`

## Health-check figures (companies that aren't banks, finance companies or insurers)

Record these printed lines from every annual report's statement of financial position (both the year and its comparative column), so `scripts/scores.py` can work out the Piotroski F-score, Altman Z″-score and Beneish M-score. Total assets for the year before the comparative comes from the ten-year summary. Like every figure, each one is the line as printed, with its report and page; `null` with a note if the report doesn't print it.

- `totalAssets`, `currentAssets`, `currentLiabilities`, `nonCurrentLiabilities`: the statement's subtotals.
- `otherNonCurrentAssets`: only when a year's total assets isn't printed (a ten-year summary often splits assets into PPE, "non-current assets other than PPE" and current assets). Store `ppe`, `otherNonCurrentAssets` and `currentAssets` as printed and leave `totalAssets` `null`; `scripts/scores.py` adds the three up. When the summary prints non-current assets as one line instead, store it as `nonCurrentAssets` beside `currentAssets`, and the two are added up. A printed total always wins.
- `longTermBorrowings`: the non-current borrowings line(s), including non-current lease or Ijara payables. Name the lines in `note`.
- `receivables`: trade and other receivables (current).
- `retainedEarnings`: retained earnings (accumulated profit) in equity.
- `ppe`: property, plant and equipment (net).
- `longTermInvestments`: non-current investments other than subsidiaries, joint ventures and associates (e.g. "other investments"), when printed.
- `statedCapital`: stated capital. It shows whether new shares were issued; share splits don't change it.
- `distributionCosts`, `administrativeCosts`: from the income statement ("selling and distribution" goes in `distributionCosts`).

The scores also use `revenue`, `grossProfit`, `operatingProfit`, `profitAfterTax`, `operatingCashFlow`, `depreciation` and `totalEquity`, which are recorded already. Cash flow is used as the company reports it: purchases the report puts under investing (machines, breeder birds, replanting) count like capex.
