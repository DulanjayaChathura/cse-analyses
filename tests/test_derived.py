"""Tests for scripts/derived.py: operating profit when the statement prints profit before depreciation.

Some income statements (Jetwing hotels, e.g. The Lighthouse Hotel PLC) print no operating profit
line: they print "profit from operations before the following items" (before depreciation), then
depreciation and amortisation, finance cost and finance income. derived.py works operating profit
out from those two printed lines; a printed operating profit line always wins.

Run:  python -m unittest discover -s tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import derived  # noqa: E402


def fig(v, unit="Rs bn"):
    return {"value": v, "unit": unit, "source": "test"}


def period(name, end, months, kind, **figs):
    return {"period": name, "periodEnd": end, "months": months, "type": kind,
            "figures": {k: fig(v) for k, v in figs.items()}}


def record():
    return {"schemaVersion": 1, "ticker": "TEST.N0000", "periods": [
        period("FY 2026", "2026-03-31", 12, "annual", profitBeforeDepreciation=0.487, depreciationAmortisation=0.121),
        period("H1 FY2026", "2025-09-30", 6, "interim", profitBeforeDepreciation=0.115, depreciationAmortisation=0.058),
        period("H1 FY2027", "2026-09-30", 6, "interim", profitBeforeDepreciation=0.087, depreciationAmortisation=0.062),
    ]}


class OperatingProfitFromProfitBeforeDepreciation(unittest.TestCase):
    def test_worked_out_from_the_two_printed_lines(self):
        rec = derived.Record(record())
        self.assertAlmostEqual(rec.get(rec.annual(), "operatingProfit"), 0.366)

    def test_ebitda_is_the_printed_profit_before_depreciation(self):
        rec = derived.Record(record())
        self.assertAlmostEqual(rec.get(rec.annual(), "ebitda"), 0.487)

    def test_trailing_twelve_months(self):
        rec = derived.Record(record())
        self.assertAlmostEqual(rec.ttm("operatingProfit"), 0.366 + 0.025 - 0.057)

    def test_falls_back_to_depreciation(self):
        r = record()
        f = r["periods"][0]["figures"]
        f["depreciation"] = f.pop("depreciationAmortisation")
        rec = derived.Record(r)
        self.assertAlmostEqual(rec.get(rec.annual(), "operatingProfit"), 0.366)

    def test_printed_line_wins(self):
        r = record()
        r["periods"][0]["figures"]["operatingProfit"] = fig(0.4)
        rec = derived.Record(r)
        self.assertAlmostEqual(rec.get(rec.annual(), "operatingProfit"), 0.4)

    def test_missing_line_gives_none(self):
        r = record()
        del r["periods"][0]["figures"]["profitBeforeDepreciation"]
        rec = derived.Record(r)
        self.assertIsNone(rec.get(rec.annual(), "operatingProfit"))

    def test_augment_adds_it_for_reinvestment(self):
        out = derived.augment(record())
        fy = next(x for x in out["periods"] if x["period"] == "FY 2026")["figures"]
        self.assertAlmostEqual(fy["operatingProfit"]["value"], 0.366)
        self.assertTrue(fy["operatingProfit"]["source"].startswith("derived.py"))

    def test_augment_keeps_a_printed_line(self):
        r = record()
        r["periods"][0]["figures"]["operatingProfit"] = fig(0.4)
        out = derived.augment(r)
        fy = next(x for x in out["periods"] if x["period"] == "FY 2026")["figures"]
        self.assertEqual(fy["operatingProfit"]["source"], "test")


def usd(v, fx):
    return {"value": v, "unit": "USD mn", "fx": fx, "source": "test"}


def dollar_record():
    fy = period("FY 2026", "2026-03-31", 12, "annual", fxRateAverage=309.05, fxRateClosing=318.6, profitBeforeTax=1.0)
    fy["figures"]["fxRateAverage"]["unit"] = fy["figures"]["fxRateClosing"]["unit"] = "Rs"
    fy["figures"]["operatingCashFlow"] = usd(4.211462, "average")
    fy["figures"]["cash"] = usd(6.382702, "closing")
    fy["figures"]["interestPaid"] = dict(usd(2.794388, "average"), section="operating")
    return {"schemaVersion": 1, "ticker": "TEST.N0000", "periods": [fy]}


class DollarFigures(unittest.TestCase):
    """Companies reporting in US dollars: dollar-only lines are converted at the period's printed rates."""

    def test_flow_at_the_average_rate(self):
        rec = derived.Record(dollar_record())
        self.assertAlmostEqual(rec.get(rec.annual(), "operatingCashFlow"), 4.211462 * 309.05 / 1000)

    def test_balance_at_the_closing_rate(self):
        rec = derived.Record(dollar_record())
        self.assertAlmostEqual(rec.get(rec.annual(), "cash"), 6.382702 * 318.6 / 1000)

    def test_no_printed_rate_counts_as_missing(self):
        r = dollar_record()
        del r["periods"][0]["figures"]["fxRateClosing"]
        rec = derived.Record(r)
        self.assertIsNone(rec.get(rec.annual(), "cash"))

    def test_unknown_fx_kind_counts_as_missing(self):
        r = dollar_record()
        r["periods"][0]["figures"]["cash"]["fx"] = "spot"
        rec = derived.Record(r)
        self.assertIsNone(rec.get(rec.annual(), "cash"))

    def test_augment_gives_rupees_and_keeps_the_section(self):
        out = derived.augment(dollar_record())
        f = out["periods"][0]["figures"]["interestPaid"]
        self.assertEqual(f["unit"], "Rs bn")
        self.assertEqual(f["section"], "operating")
        self.assertAlmostEqual(f["value"], 2.794388 * 309.05 / 1000, places=5)
        self.assertIn("derived.py", f["source"])

    def test_rupee_figures_unchanged(self):
        rec = derived.Record(dollar_record())
        self.assertAlmostEqual(rec.get(rec.annual(), "profitBeforeTax"), 1.0)


if __name__ == "__main__":
    unittest.main()


class InterimOperatingProfit(unittest.TestCase):
    """Interims that print profit before tax before the share of joint ventures (struck after
    finance cost) and no operating profit line (Bairaha Farms): operating profit is the two added."""

    def rec(self):
        return {"schemaVersion": 1, "ticker": "TEST.N0000", "periods": [
            period("FY 2026", "2026-03-31", 12, "annual", operatingProfit=1.082),
            period("H1 FY2026", "2025-09-30", 6, "interim", profitBeforeTaxBeforeJV=0.4597, financeCosts=0.0856),
            period("H1 FY2027", "2026-09-30", 6, "interim", profitBeforeTaxBeforeJV=0.7405, financeCosts=0.1103)]}

    def test_worked_out_from_the_two_printed_lines(self):
        rec = derived.Record(self.rec())
        self.assertAlmostEqual(rec.get(rec.periods[2], "operatingProfit"), 0.8508)

    def test_trailing_twelve_months(self):
        rec = derived.Record(self.rec())
        self.assertAlmostEqual(rec.ttm("operatingProfit"), 1.082 + 0.8508 - 0.5453)

    def test_printed_line_wins(self):
        r = self.rec()
        r["periods"][2]["figures"]["operatingProfit"] = fig(0.9)
        rec = derived.Record(r)
        self.assertAlmostEqual(rec.get(rec.periods[2], "operatingProfit"), 0.9)

    def test_missing_finance_cost_gives_none(self):
        r = self.rec()
        del r["periods"][2]["figures"]["financeCosts"]
        rec = derived.Record(r)
        self.assertIsNone(rec.get(rec.periods[2], "operatingProfit"))

    def test_augment_names_the_method(self):
        out = derived.augment(self.rec())
        h1 = next(x for x in out["periods"] if x["period"] == "H1 FY2027")["figures"]
        self.assertAlmostEqual(h1["operatingProfit"]["value"], 0.8508)
        self.assertIn("finance cost", h1["operatingProfit"]["source"])


class BorrowingsFromPrintedLines(unittest.TestCase):
    def test_bank_loans_plus_overdrafts(self):
        rec = derived.Record({"periods": [period("FY 2026", "2026-03-31", 12, "annual", bankLoans=2.6, bankOverdrafts=0.19,
                                                 leaseLiabilities=0.017, cash=0.515)]})
        p = rec.annual()
        self.assertAlmostEqual(rec.get(p, "borrowings"), 2.79)
        self.assertAlmostEqual(rec.get(p, "netDebt"), 2.79 + 0.017 - 0.515)

    def test_non_current_plus_current_lines(self):
        rec = derived.Record({"periods": [period("H1", "2026-09-30", 6, "interim", longTermBorrowings=0.984,
                                                 currentBorrowings=1.877, leaseLiabilities=0, cash=0.601)]})
        p = rec.periods[0]
        self.assertAlmostEqual(rec.get(p, "borrowings"), 2.861)
        self.assertAlmostEqual(rec.get(p, "netDebt"), 2.26)

    def test_long_term_line_alone_is_not_enough(self):
        rec = derived.Record({"periods": [period("FY", "2026-03-31", 12, "annual", longTermBorrowings=0.9, cash=0.5,
                                                 leaseLiabilities=0)]})
        self.assertIsNone(rec.get(rec.annual(), "borrowings"))
        self.assertIsNone(rec.get(rec.annual(), "netDebt"))

    def test_printed_borrowings_win(self):
        rec = derived.Record({"periods": [period("FY", "2026-03-31", 12, "annual", borrowings=3.0, bankLoans=2.6,
                                                 bankOverdrafts=0.19)]})
        self.assertAlmostEqual(rec.get(rec.annual(), "borrowings"), 3.0)

    def test_augment_adds_borrowings_for_reinvestment(self):
        out = derived.augment({"periods": [period("FY", "2026-03-31", 12, "annual", bankLoans=2.6, bankOverdrafts=0.19)]})
        f = out["periods"][0]["figures"]
        self.assertAlmostEqual(f["borrowings"]["value"], 2.79)
        self.assertTrue(f["borrowings"]["source"].startswith("derived.py"))
