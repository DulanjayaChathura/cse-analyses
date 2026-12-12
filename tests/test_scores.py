"""Tests for scripts/scores.py: the Piotroski, Altman Z'' and Beneish health checks.

Each test builds a small research record by hand. The main case uses Bairaha Farms' group
figures from its Annual Report 2025/26 (pp. 170-172, 174-175, 244), so the expected scores can
be checked by hand: Piotroski 8, Altman Z'' 4.22, Beneish -2.95.

Run:  python -m unittest discover -s tests
"""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import scores  # noqa: E402

FY26 = {"revenue": 15291.341, "grossProfit": 2883.493, "operatingProfit": 1082, "profitAfterTax": 1000.926,
        "operatingCashFlow": 1924.02, "depreciation": 373.207, "distributionCosts": 910.247, "administrativeCosts": 927.887,
        "totalAssets": 11751.514, "currentAssets": 4385.260, "currentLiabilities": 3157.972, "nonCurrentLiabilities": 1721.156,
        "longTermBorrowings": 904.050, "receivables": 1276.776, "retainedEarnings": 5155.175, "ppe": 4904.897,
        "longTermInvestments": 1.078, "statedCapital": 536.305, "totalEquity": 6905.052, "sharesOutstanding": 88.0}
FY25 = {"revenue": 13916.401, "grossProfit": 1732.829, "operatingProfit": 105, "profitAfterTax": 122.156,
        "operatingCashFlow": 1747.043, "depreciation": 334.693, "distributionCosts": 876.047, "administrativeCosts": 770.981,
        "totalAssets": 9830.158, "currentAssets": 3698.608, "currentLiabilities": 2815.153, "nonCurrentLiabilities": 1171.433,
        "longTermBorrowings": 544.174, "receivables": 1139.246, "retainedEarnings": 4212.592, "ppe": 3868.962,
        "longTermInvestments": 0.919, "statedCapital": 536.305, "totalEquity": 5846.582, "sharesOutstanding": 88.0}
FY24 = {"totalAssets": 9469}


def period(name, end, figs, unit="Rs mn"):
    return {"period": name, "periodEnd": end, "months": 12, "type": "annual", "audited": True,
            "figures": {k: {"value": v, "unit": "" if k == "sharesOutstanding" else unit, "source": "test"} for k, v in figs.items()}}


def record(fy26=FY26, fy25=FY25, fy24=FY24):
    return {"schemaVersion": 1, "ticker": "TEST.N0000",
            "periods": [period("FY2024", "2024-03-31", fy24), period("FY2025", "2025-03-31", fy25),
                        period("FY2026", "2026-03-31", fy26),
                        {"period": "H1 FY2027", "periodEnd": "2026-09-30", "months": 6, "type": "interim", "figures": {}}]}


def without(figs, *keys):
    return {k: v for k, v in figs.items() if k not in keys}


class BairahaScores(unittest.TestCase):
    def setUp(self):
        self.out = scores.compute(record(), "Food: integrated poultry")

    def test_periods_compared(self):
        self.assertEqual((self.out["period"], self.out["comparedWith"]), ("FY2026", "FY2025"))
        self.assertEqual(self.out["missing"], [])

    def test_piotroski(self):
        p = self.out["piotroski"]
        self.assertEqual(p["score"], 8)
        self.assertEqual(p["zone"], "green")
        failed = [s["id"] for s in p["signals"] if not s["pass"]]
        self.assertEqual(failed, ["dLEVER"])
        self.assertIn("Weaker: debt", p["say"])

    def test_altman(self):
        a = self.out["altman"]
        self.assertAlmostEqual(a["score"], 4.22, places=2)
        self.assertEqual(a["zone"], "green")
        self.assertAlmostEqual(sum(x["points"] for x in a["parts"]), a["score"], places=2)
        self.assertTrue(a["say"].startswith("Safe."))

    def test_beneish(self):
        b = self.out["beneish"]
        self.assertAlmostEqual(b["score"], -2.95, places=2)
        self.assertEqual(b["zone"], "green")
        self.assertEqual([x["id"] for x in b["parts"] if x["flag"]], ["DEPI"])
        self.assertIn("7 of 8", b["say"])

    def test_no_flags(self):
        self.assertEqual(self.out["flags"], [])
        self.assertIsNone(scores.card_summary(self.out))

    def test_units_dont_matter(self):
        rec = record()
        for p in rec["periods"]:
            for k, f in p["figures"].items():
                if f["unit"] == "Rs mn":
                    f["value"], f["unit"] = f["value"] / 1000, "Rs bn"
        out = scores.compute(rec)
        self.assertEqual(out["piotroski"]["score"], 8)
        self.assertAlmostEqual(out["altman"]["score"], 4.22, places=2)
        self.assertAlmostEqual(out["beneish"]["score"], -2.95, places=2)


class Skips(unittest.TestCase):
    def test_banks_skipped(self):
        for sector in ("Banks", "Finance and leasing", "Insurance", "Life Assurance"):
            self.assertIn("skipped", scores.compute(record(), sector))

    def test_needs_two_annual_periods(self):
        rec = record()
        rec["periods"] = [p for p in rec["periods"] if p["period"] in ("FY2026", "H1 FY2027")]
        self.assertIn("skipped", scores.compute(rec))
        self.assertIn("skipped", scores.compute({}))
        self.assertIn("skipped", scores.compute(None))


class MissingFigures(unittest.TestCase):
    def test_missing_figure_leaves_that_score_empty(self):
        out = scores.compute(record(fy26=without(FY26, "retainedEarnings")))
        self.assertIsNone(out["altman"])
        self.assertIsNotNone(out["piotroski"])
        self.assertIsNotNone(out["beneish"])
        self.assertIn("retainedEarnings (FY2026)", out["missing"])

    def test_earlier_year_assets_needed_for_piotroski(self):
        out = scores.compute(record(fy24={}))
        self.assertIsNone(out["piotroski"])
        self.assertIn("totalAssets (FY2024)", out["missing"])
        self.assertIsNotNone(out["altman"])

    def test_no_third_year_at_all(self):
        rec = record()
        rec["periods"] = rec["periods"][1:]
        out = scores.compute(rec)
        self.assertIsNone(out["piotroski"])
        self.assertIn("totalAssets (earlier year)", out["missing"])

    def test_net_profit_stands_in_for_profit_after_tax(self):
        fy26 = without(FY26, "profitAfterTax"); fy26["netProfit"] = FY26["profitAfterTax"]
        self.assertEqual(scores.compute(record(fy26=fy26))["piotroski"]["score"], 8)

    def test_shares_stand_in_for_stated_capital(self):
        out = scores.compute(record(fy26=without(FY26, "statedCapital"), fy25=without(FY25, "statedCapital")))
        self.assertEqual(out["piotroski"]["score"], 8)
        self.assertEqual(out["missing"], [])

    def test_new_shares_fail_dilution(self):
        fy26 = dict(FY26, statedCapital=800.0)
        sig = {s["id"]: s for s in scores.compute(record(fy26=fy26))["piotroski"]["signals"]}
        self.assertFalse(sig["EQ_OFFER"]["pass"])
        self.assertEqual(sig["EQ_OFFER"]["detail"], "New shares issued")

    def test_optional_lines_default_to_zero(self):
        out = scores.compute(record(fy26=without(FY26, "distributionCosts", "longTermInvestments"),
                                    fy25=without(FY25, "distributionCosts", "longTermInvestments")))
        self.assertIsNotNone(out["beneish"])

    def test_zero_division_is_treated_as_missing(self):
        out = scores.compute(record(fy25=dict(FY25, revenue=0)))
        self.assertIsNone(out["beneish"])


class WeakCompany(unittest.TestCase):
    """A made-up company that gets worse on everything: losses, falling cash, more debt,
    receivables piling up and profit not backed by cash."""
    def setUp(self):
        fy26 = dict(FY26, profitAfterTax=-300.0, operatingProfit=-200.0, operatingCashFlow=-900.0, grossProfit=1000.0,
                    revenue=13000.0, longTermBorrowings=3000.0, currentAssets=2500.0, currentLiabilities=4500.0,
                    nonCurrentLiabilities=4000.0, retainedEarnings=-500.0, totalEquity=1500.0, statedCapital=900.0,
                    receivables=4000.0, depreciation=150.0)
        self.out = scores.compute(record(fy26=fy26))

    def test_red_zones_and_flags(self):
        self.assertEqual(self.out["piotroski"]["zone"], "red")
        self.assertTrue(self.out["piotroski"]["say"].startswith("Weaker than last year"))
        self.assertEqual(self.out["altman"]["zone"], "red")
        self.assertIn("Distress", self.out["altman"]["say"])
        flags = ["Getting weaker", "Distress risk", "Check profits"]
        self.assertEqual(self.out["flags"], flags)
        self.assertEqual(scores.card_summary(self.out), {"flags": flags})

    def test_beneish_warning(self):
        fy26 = dict(FY26, receivables=4000.0, profitAfterTax=2500.0, operatingCashFlow=100.0)
        b = scores.compute(record(fy26=fy26))["beneish"]
        self.assertEqual(b["zone"], "red")
        self.assertTrue(b["say"].startswith("Warning"))
        self.assertIn("receivables vs sales", b["say"])


class Zones(unittest.TestCase):
    def test_cut_offs(self):
        names = ("red", "amber", "green")
        self.assertEqual(scores._zone(1.09, (1.1, 2.6), names), "red")
        self.assertEqual(scores._zone(1.1, (1.1, 2.6), names), "amber")
        self.assertEqual(scores._zone(2.6, (1.1, 2.6), names), "green")
        self.assertEqual(scores._zone(-1.78, (-2.22, -1.78), ("green", "amber", "red")), "red")
        self.assertEqual(scores._zone(-2.0, (-2.22, -1.78), ("green", "amber", "red")), "amber")

    def test_piotroski_middle_and_all_pass(self):
        fy26 = dict(FY26, longTermBorrowings=500.0)
        p = scores.compute(record(fy26=fy26))["piotroski"]
        self.assertEqual(p["score"], 9)
        self.assertEqual(p["say"], "Better than last year on all 9 signs.")
        fy26 = dict(FY26, grossProfit=1600.0, currentAssets=3700.0, statedCapital=600.0, revenue=13000.0)
        p = scores.compute(record(fy26=fy26))["piotroski"]
        self.assertEqual(p["zone"], "amber")

    def test_altman_grey_zone(self):
        fy26 = dict(FY26, retainedEarnings=0.0, operatingProfit=0.0, totalEquity=8000.0, currentAssets=3157.972)
        a = scores.compute(record(fy26=fy26))["altman"]
        self.assertEqual(a["zone"], "amber")
        self.assertTrue(a["say"].startswith("Grey zone"))

    def test_beneish_borderline(self):
        fy26 = dict(FY26, profitAfterTax=1924.02 + 0.13 * 11751.514)
        b = scores.compute(record(fy26=fy26))["beneish"]
        self.assertEqual(b["zone"], "amber")
        self.assertTrue(b["say"].startswith("Borderline"))


class FilesAndCommand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "research" / "TEST.N0000").mkdir(parents=True)
        (self.root / "research" / "TEST.N0000" / "record.json").write_text(json.dumps(record()), encoding="utf-8")
        (self.root / "data").mkdir()
        (self.root / "data" / "TEST.N0000.json").write_text(json.dumps({"company": {"sector": "Food"}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_for_ticker(self):
        self.assertEqual(scores.for_ticker("TEST.N0000", "", self.root)["piotroski"]["score"], 8)
        self.assertIsNone(scores.for_ticker("NONE.N0000", "", self.root))
        (self.root / "research" / "TEST.N0000" / "record.json").write_text("[]", encoding="utf-8")
        self.assertIsNone(scores.for_ticker("TEST.N0000", "", self.root))

    def test_command(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(scores.main(["scores.py", "TEST.N0000"], self.root), 0)
            self.assertEqual(scores.main(["scores.py", "NONE.N0000"], self.root), 1)
            self.assertEqual(scores.main(["scores.py"], self.root), 2)
        self.assertIn('"score": 8', buf.getvalue())

    def test_record_not_changed(self):
        rec = record()
        before = copy.deepcopy(rec)
        scores.compute(rec)
        self.assertEqual(rec, before)


if __name__ == "__main__":
    unittest.main()


class TotalAssetsFromParts(unittest.TestCase):
    """A year whose total assets isn't printed (only the ten-year summary's parts): the scores add
    up PPE + other non-current assets + current assets. Browns Investments' FY 2024 (Annual Report
    2025/26, p. 186, Rs '000): 188,636,512 + 233,969,647 + 74,726,265 = 497,332,424; the same lines
    for 2025 give the printed total 670,137,535."""
    PARTS = {"ppe": 188636512, "otherNonCurrentAssets": 233969647, "currentAssets": 74726265}

    def fy24(self, **figs):
        return {"totalAssets": None, **figs}

    def test_parts_give_the_total(self):
        f = scores.Figures(record(fy24=self.fy24(**self.PARTS)))
        self.assertAlmostEqual(f.v(f.t2, "totalAssets"), 497332424 / 1e3)        # Rs mn → Rs bn, as every figure
        self.assertIsNotNone(scores.compute(record(fy24=self.fy24(**{k: v / 1e5 for k, v in self.PARTS.items()})), "x")["piotroski"])

    def test_matches_a_printed_total(self):
        parts = {"ppe": 249015461, "otherNonCurrentAssets": 306729703, "currentAssets": 114392371}
        f = scores.Figures(record(fy24=self.fy24(**parts)))
        self.assertAlmostEqual(f.v(f.t2, "totalAssets"), 670137535 / 1e3)

    def test_a_printed_total_always_wins(self):
        f = scores.Figures(record(fy24={"totalAssets": 9469, **self.PARTS}))
        self.assertAlmostEqual(f.v(f.t2, "totalAssets"), 9.469)

    def test_a_missing_part_leaves_it_blank(self):
        for gone in self.PARTS:
            parts = {k: v for k, v in self.PARTS.items() if k != gone}
            out = scores.compute(record(fy24=self.fy24(**parts)), "x")
            self.assertIsNone(out["piotroski"], gone)
            self.assertIn("totalAssets (FY2024)", out["missing"])


class TotalAssetsFromNonCurrentAndCurrent(unittest.TestCase):
    """A ten-year summary that prints non-current assets as one line beside current assets (Vallibel
    Power Erathna's 2023/24, Annual Report 2025/26, p. 187, Rs '000: 1,908,790 + 1,004,034)."""

    def test_two_parts_give_the_total(self):
        f = scores.Figures(record(fy24={"totalAssets": None, "nonCurrentAssets": 1908790, "currentAssets": 1004034}))
        self.assertAlmostEqual(f.v(f.t2, "totalAssets"), 2912824 / 1e3)

    def test_a_missing_part_leaves_it_blank(self):
        f = scores.Figures(record(fy24={"totalAssets": None, "nonCurrentAssets": 1908790}))
        with self.assertRaises(scores.Need):
            f.v(f.t2, "totalAssets")

    def test_three_parts_still_win(self):
        f = scores.Figures(record(fy24={"totalAssets": None, "ppe": 1, "otherNonCurrentAssets": 2,
                                        "currentAssets": 3, "nonCurrentAssets": 100}))
        self.assertAlmostEqual(f.v(f.t2, "totalAssets"), 6 / 1e3)
