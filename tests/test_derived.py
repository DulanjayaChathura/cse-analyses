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


if __name__ == "__main__":
    unittest.main()
