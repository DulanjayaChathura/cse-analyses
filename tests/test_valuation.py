"""Tests for scripts/valuation.py: the valuation formulas behind every fair value on the site.

Each expected value is worked out by hand in the test (small, round inputs, usually one growth
year), not copied from the code's output, so a test fails if a formula is changed by mistake.
Rates and growth are in %, money in Rs (DCF cash and net debt in Rs bn, shares in millions).

Run:  python -m unittest discover tests
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import valuation  # noqa: E402


class PriceToBook(unittest.TestCase):
    def test_formula(self):
        # book × (ROE − g) ÷ (r − g) = 100 × (15% − 5%) ÷ (12% − 5%)
        self.assertAlmostEqual(valuation.pb({"roe": 15, "longRun": 5}, 12, 100), 100 * 0.10 / 0.07)

    def test_cost_of_equity_must_be_above_growth(self):
        with self.assertRaises(ValueError):
            valuation.pb({"roe": 15, "longRun": 12}, 12, 100)


class PriceToEarnings(unittest.TestCase):
    def test_given_pe(self):
        # A P/E saved in the inputs is used as it is: EPS 10 × P/E 8
        self.assertEqual(valuation.pe({"eps": 10, "pe": 8}, 12), 80)

    def test_justified_pe(self):
        # payout = 1 − g ÷ ROE = 1 − 5% ÷ 20% = 0.75; P/E = 0.75 ÷ (15% − 5%) = 7.5; × EPS 10
        self.assertAlmostEqual(valuation.pe({"eps": 10, "roe": 20, "longRun": 5}, 15), 75)

    def test_cost_of_equity_must_be_above_growth(self):
        with self.assertRaises(ValueError):
            valuation.pe({"eps": 10, "roe": 20, "longRun": 15}, 15)


class DividendModel(unittest.TestCase):
    def test_old_style_last_dividend_grows(self):
        # One growth year: dividend 5 in year 1, then 5 × 1.04 a year after, at 12%.
        # 5 ÷ 1.12 + (5 × 1.04 ÷ 0.08) ÷ 1.12 = (5 + 65) ÷ 1.12 = 62.5
        c = {"dividend": 5, "growth": 10, "longRun": 4}
        self.assertAlmostEqual(valuation.ddm(c, 12, years=1), 62.5)

    def test_payout_follows_long_run_roe(self):
        # With EPS and ROE, the dividend after the growth years is what the business can pay:
        # EPS 10 × 1.04 = 10.4; payout 1 − 4% ÷ 20% = 0.8; terminal 10.4 × 0.8 ÷ 0.08 = 104.
        # Value = (5 + 104) ÷ 1.12
        c = {"dividend": 5, "growth": 10, "longRun": 4, "eps": 10, "roe": 20}
        self.assertAlmostEqual(valuation.ddm(c, 12, years=1), 109 / 1.12)

    def test_roe_must_be_above_growth(self):
        c = {"dividend": 5, "growth": 10, "longRun": 4, "eps": 10, "roe": 4}
        with self.assertRaises(ValueError):
            valuation.ddm(c, 12, years=1)


class DiscountedCashFlow(unittest.TestCase):
    CASE = {"start": 10, "nopat": 20, "growth": 10, "longRun": 4, "roc": 20}

    def test_formula(self):
        # Year 1: cash 11, operating profit 22; free cash = 11 − (10% ÷ 20%) × 22 = 0.
        # After: (11 × 1.04 − (4% ÷ 20%) × 22 × 1.04) ÷ (10% − 4%) = 6.864 ÷ 0.06 = 114.4,
        # ÷ 1.1 = 104 (Rs bn). Less net debt 5 = 99 bn, over 100 m shares = Rs 990 a share.
        self.assertAlmostEqual(valuation.dcf(self.CASE, None, 10, 100, 5, years=1), 990)

    def test_stable_roc_after_growth_years(self):
        # A stable ROC of 10% doubles the reinvestment after year 1:
        # (11.44 − (4% ÷ 10%) × 22.88) ÷ 0.06 = 2.288 ÷ 0.06, ÷ 1.1, less 5, × 1000 ÷ 100
        c = dict(self.CASE, stableRoc=10)
        expected = ((11.44 - 0.4 * 22.88) / 0.06 / 1.1 - 5) * 1000 / 100
        self.assertAlmostEqual(valuation.dcf(c, None, 10, 100, 5, years=1), expected)

    def test_wacc_must_be_above_growth(self):
        with self.assertRaises(ValueError):
            valuation.dcf(self.CASE, None, 4, 100, 5, years=1)

    def test_roc_must_be_positive(self):
        with self.assertRaises(ValueError):
            valuation.dcf(dict(self.CASE, roc=0), None, 10, 100, 5, years=1)


class ResidualIncome(unittest.TestCase):
    def test_formula(self):
        # ROE 15% on book 100 at a 10% cost of equity, all profit paid out (book stays 100):
        # year 1 excess return 5 ÷ 1.1; after that 5 a year forever ÷ 10% = 50, ÷ 1.1.
        # 100 + 5 ÷ 1.1 + 50 ÷ 1.1 = 150
        c = {"roe": 15, "longRun": 0}
        self.assertAlmostEqual(valuation.ri(c, 10, 100, 100, 15, years=1), 150)


def analysis():
    """A small analysis: a recalculated P/B method and a published NAV method (not recalculated)."""
    pb_case = lambda roe: {"roe": roe, "longRun": 0}
    return {
        "valuation": {"fairValue": 107.0, "scenarioWeights": {"bear": 30, "base": 50, "bull": 20},
                      "marginOfSafety": {"buy": 15, "strongBuy": 25}},
        "modelInputs": {
            "costOfEquity": {"bear": 12.5, "base": 10, "bull": 10},
            # P/B with no growth = book × ROE ÷ cost of equity: bear 80, base 120, bull 150
            "pb": {"book": 100, "bear": pb_case(10), "base": pb_case(12), "bull": pb_case(15)},
        },
        "models": [
            {"id": "pb", "name": "Price to book", "bear": 80, "base": 120, "bull": 150, "weighted": 114},
            {"id": "nav", "name": "Net assets", "bear": 100, "base": 100, "bull": 100, "weighted": 100},
        ],
    }


class Recalculate(unittest.TestCase):
    def test_fair_value_buy_and_strong_buy(self):
        r = valuation.recalc(analysis())
        pb_row, nav_row = r["models"]
        self.assertEqual((pb_row["bear"], pb_row["base"], pb_row["bull"]), (80, 120, 150))
        self.assertTrue(pb_row["adjustable"])
        # 30% × 80 + 50% × 120 + 20% × 150 = 114
        self.assertEqual(pb_row["weighted"], 114)
        self.assertFalse(nav_row["adjustable"])
        self.assertEqual(nav_row["weighted"], 100)
        # fair value = average of the methods = (114 + 100) ÷ 2; buy 15% and strong buy 25% below it
        self.assertEqual(r["fairValue"], 107)
        self.assertEqual(r["buyPrice"], 90.95)
        self.assertEqual(r["strongBuyPrice"], 80.25)

    def test_default_weights_and_margins(self):
        data = analysis()
        del data["valuation"]["scenarioWeights"], data["valuation"]["marginOfSafety"]
        r = valuation.recalc(data)
        self.assertEqual(r["fairValue"], 107)   # the defaults are the same 30/50/20 and 15%/25%
        self.assertEqual(r["buyPrice"], 90.95)

    def test_no_model_inputs(self):
        with self.assertRaises(SystemExit):
            valuation.recalc({"models": []})


class Mismatches(unittest.TestCase):
    def test_published_values_that_follow_from_the_inputs(self):
        self.assertEqual(valuation.mismatches(analysis()), [])

    def test_changed_method_value_and_fair_value_are_reported(self):
        data = copy.deepcopy(analysis())
        data["models"][0]["base"] = 130
        data["valuation"]["fairValue"] = 120
        probs = valuation.mismatches(data)
        self.assertTrue(any(p.startswith("pb base: published 130") for p in probs))
        self.assertTrue(any(p.startswith("fair value: published 120") for p in probs))

    def test_inputs_that_cant_be_calculated(self):
        data = analysis()
        data["modelInputs"]["costOfEquity"]["base"] = 0   # not above long-run growth (0%), so P/B can't be worked out
        probs = valuation.mismatches(data)
        self.assertEqual(len(probs), 1)
        self.assertIn("can't be recalculated", probs[0])

    def test_close_allows_3_percent_or_10_cents(self):
        self.assertTrue(valuation.close(100, 102.9))
        self.assertFalse(valuation.close(100, 104))
        self.assertTrue(valuation.close(1.0, 1.09))     # small values: Rs 0.10
        self.assertFalse(valuation.close(1.0, 1.2))
        self.assertTrue(valuation.close(None, None))


class MethodId(unittest.TestCase):
    def test_aliases_and_sum_of_the_parts(self):
        self.assertEqual(valuation.method_id("div", {}), "ddm")
        self.assertEqual(valuation.method_id("pe", {}), "pe")
        self.assertEqual(valuation.method_id("sotp", {"dcf": {"addOn": {"base": 5}}}), "dcf")
        self.assertEqual(valuation.method_id("sotp", {"dcf": {}}), "sotp")


if __name__ == "__main__":
    unittest.main()
