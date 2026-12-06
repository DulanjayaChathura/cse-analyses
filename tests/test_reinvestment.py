"""Tests for scripts/reinvestment.py: the cost of debt behind WACC.

The cost of debt is interest paid ÷ average borrowings and leases, unless the research record
saves a reasoned `Cost of debt` input (for a company whose cash flow statement pays most of its
interest inside another line, such as land-lease rentals under financing).

Run:  python -m unittest discover -s tests
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import derived  # noqa: E402
import reinvestment  # noqa: E402


def fig(v, unit="Rs bn", **kw):
    return dict({"value": v, "unit": unit, "source": "test"}, **kw)


def annual(name, end, **figs):
    return {"period": name, "periodEnd": end, "months": 12, "type": "annual", "audited": True,
            "figures": {k: (v if isinstance(v, dict) else fig(v)) for k, v in figs.items()}}


def record(inputs=()):
    fy25 = annual("FY 2025", "2025-03-31", borrowings=0.3, leaseLiabilities=0.62, cash=0.23, totalEquity=2.69,
                  profitBeforeTax=1.44, incomeTax=0.48, netProfit=0.96, revenue=6.7, operatingProfit=1.56,
                  depreciation=0.17, capexBooked=0.26)
    fy26 = annual("FY 2026", "2026-03-31", borrowings=0.0, leaseLiabilities=0.63, cash=0.11, totalEquity=2.97,
                  profitBeforeTax=0.98, incomeTax=0.32, netProfit=0.66, revenue=7.07, operatingProfit=1.08,
                  depreciation=0.2, capexBooked=0.29, operatingCashFlow=0.87,
                  interestPaid=fig(0.0175, section="operating"), sharesOutstanding=fig(54.0, unit=""))
    return {"schemaVersion": 1, "ticker": "TEST.N0000", "periods": [fy25, fy26],
            "valuationInputs": [{"name": "Beta", "value": "0.6", "reason": "test"}] + list(inputs)}


class CostOfDebt(unittest.TestCase):
    def run_capital(self, rec):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "research" / "TEST.N0000").mkdir(parents=True)
            (root / "research" / "TEST.N0000" / "record.json").write_text(json.dumps(rec), encoding="utf-8")
            real = reinvestment.ROOT / "research" / "market-inputs.json"
            (root / "research" / "market-inputs.json").write_text(real.read_text(encoding="utf-8"), encoding="utf-8")
            with mock.patch.object(reinvestment, "ROOT", root):
                o = reinvestment.analyse("TEST.N0000")
                return reinvestment.capital(o, price=60.0)

    def test_interest_paid_by_default(self):
        o = self.run_capital(record())
        rr = o["requiredReturn"]
        self.assertAlmostEqual(rr["costOfDebtPct"], round(0.0175 / ((0.63 + 0.92) / 2) * 100, 2))
        self.assertIn("interest paid", rr["costOfDebtBasis"])
        self.assertTrue(any("Cost of debt" in w for w in o["warnings"]))

    def test_saved_cost_of_debt_input_is_used(self):
        o = self.run_capital(record([{"name": "Cost of debt", "value": "12.94% (finance costs ÷ debt)",
                                      "reason": "lease interest paid inside lease rentals"}]))
        rr = o["requiredReturn"]
        self.assertEqual(rr["costOfDebtPct"], 12.94)
        self.assertIn("lease interest paid inside lease rentals", rr["costOfDebtBasis"])
        self.assertFalse(any("Cost of debt" in w for w in o["warnings"]))
        w = rr["debtWeightPct"] / 100
        ke = rr["costOfEquityPct"]["base"]
        self.assertAlmostEqual(rr["waccPct"]["base"], round((1 - w) * ke + w * 12.94 * (1 - rr["taxRatePct"] / 100), 1))


def loss_record():
    """A year with a tax charge on a loss: the effective rate (−10%) says nothing about the tax
    saved on interest, so the standard 30% must be used."""
    rec = record()
    figs = rec["periods"][1]["figures"]
    figs["profitBeforeTax"] = fig(-4.5)
    figs["incomeTax"] = fig(0.45)
    figs["netProfit"] = fig(-4.95)
    return rec


class UnusableTaxRate(unittest.TestCase):
    def test_usable_tax(self):
        self.assertEqual(reinvestment.usable_tax(25.0), 25.0)
        self.assertEqual(reinvestment.usable_tax(0.0), 0.0)
        self.assertIsNone(reinvestment.usable_tax(-10.0))
        self.assertIsNone(reinvestment.usable_tax(146.0))
        self.assertIsNone(reinvestment.usable_tax(None))

    def test_wacc_uses_standard_rate_when_effective_rate_is_negative(self):
        o = CostOfDebt.run_capital(None, loss_record())
        rr = o["requiredReturn"]
        self.assertEqual(rr["taxRatePct"], reinvestment.STATUTORY_TAX)
        self.assertIn("isn't usable", rr["taxBasis"])
        w = rr["debtWeightPct"] / 100
        ke, kd = rr["costOfEquityPct"]["base"], rr["costOfDebtPct"]
        self.assertAlmostEqual(rr["waccPct"]["base"], round((1 - w) * ke + w * kd * 0.7, 1))
        self.assertAlmostEqual(o["firmCash"]["interestAddBack"], round(0.0175 * 0.7, 3))

    def test_effective_rate_kept_when_usable(self):
        o = CostOfDebt.run_capital(None, record())
        self.assertEqual(o["requiredReturn"]["taxBasis"], "effective rate")
        self.assertAlmostEqual(o["requiredReturn"]["taxRatePct"], 0.32 / 0.98 * 100, places=1)

    def test_cash_before_interest_uses_standard_rate_on_a_loss(self):
        rec = derived.Record(loss_record())
        self.assertAlmostEqual(rec.name("annual.cashBeforeInterest"), 0.87 + 0.0175 * 0.7)
        ok = derived.Record(record())
        self.assertAlmostEqual(ok.name("annual.cashBeforeInterest"), 0.87 + 0.0175 * (1 - 0.32 / 0.98))


if __name__ == "__main__":
    unittest.main()
