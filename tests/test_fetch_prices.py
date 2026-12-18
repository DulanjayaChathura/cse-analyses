"""Tests for generated/market.json in scripts/fetch_prices.py: every listed share's price from the
CSE's trade summary, so the Portfolio page can value a holding the site has no analysis for.
The CSE is replaced by stand-ins; files go to a temporary folder.

Run:  python -m unittest discover -s tests
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import fetch_prices as fp  # noqa: E402

SUMMARY = {
    "DIAL.N0000": {"symbol": "DIAL.N0000", "name": "DIALOG AXIATA PLC", "price": 46.0, "previousClose": 43.5,
                   "quantity": 1000, "lastTradedTime": 1797062400000},
    "XYZ.N0000": {"symbol": "XYZ.N0000", "name": "X Y Z HOLDINGS PLC", "price": 12.4, "previousClose": None, "quantity": 0},
    "NOPRICE.N0000": {"symbol": "NOPRICE.N0000", "name": "NO PRICE PLC", "price": 0},
}


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.gen = Path(self.tmp.name)
        self.calls = []
        patches = [
            mock.patch.object(fp, "GENERATED", self.gen),
            mock.patch.object(fp, "tickers_and_symbols", lambda: {"DIAL": ["DIAL.N0000"]}),
            mock.patch.object(fp.cse, "last_session_date", lambda: "2026-12-18"),
            mock.patch.object(fp.cse, "now_utc", lambda: "2026-12-18T11:00:00+00:00"),
            mock.patch.object(fp.cse, "trade_summary", self.summary),
            mock.patch.object(fp, "note_problem", lambda msg: self.calls.append(("problem", msg))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.answer = SUMMARY

    def summary(self):
        self.calls.append("summary")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def run_main(self, *flags):
        with contextlib.redirect_stdout(io.StringIO()):
            return fp.main("--missing-only" in flags, "--if-stale" in flags)

    def market(self):
        return json.loads((self.gen / "market.json").read_text())

    def test_every_share_with_a_price_is_saved(self):
        self.run_main()
        m = self.market()
        self.assertEqual(sorted(m["symbols"]), ["DIAL.N0000", "XYZ.N0000"])      # no price, not saved
        self.assertEqual(m["symbols"]["XYZ.N0000"], {"name": "XYZ Holdings PLC", "close": 12.4,
                                                     "previousClose": None, "priceDate": "2026-12-18"})
        self.assertEqual(m["symbols"]["DIAL.N0000"]["close"], 46.0)
        self.assertEqual(m["updatedAt"], "2026-12-18T11:00:00+00:00")

    def test_a_cse_failure_keeps_the_old_file(self):
        (self.gen / "market.json").write_text(json.dumps({"updatedAt": "old", "symbols": {"A": {"close": 1}}}))
        self.answer = RuntimeError("down")
        with mock.patch.object(fp.cse, "company_info", lambda s: (None, None, 46.0, 43.5)):
            self.run_main()
        self.assertEqual(self.market()["symbols"], {"A": {"close": 1}})

    def test_an_empty_summary_writes_nothing(self):
        self.assertEqual(fp.save_market({}, "2026-12-18"), 0)
        self.assertFalse((self.gen / "market.json").exists())

    def test_fetched_even_when_the_followed_prices_are_fresh(self):
        """--if-stale with every followed price fresh still refreshes an old market file."""
        (self.gen / "prices.json").write_text(json.dumps({"symbols": {"DIAL.N0000": {"close": 46.0}}}))
        with mock.patch.object(fp, "is_stale", lambda store, wanted: wanted == ["x"]):
            self.run_main("--if-stale")
        self.assertIn("summary", self.calls)
        self.assertTrue((self.gen / "market.json").exists())

    def test_nothing_fetched_when_everything_is_fresh(self):
        (self.gen / "prices.json").write_text(json.dumps({"symbols": {"DIAL.N0000": {"close": 46.0}}}))
        with mock.patch.object(fp, "is_stale", lambda store, wanted: False):
            self.assertEqual(self.run_main("--if-stale"), 0)
        self.assertNotIn("summary", self.calls)

    def test_market_stale(self):
        with mock.patch.object(fp, "is_stale", lambda store, wanted: store["x"]["fetchedAt"] is None):
            self.assertTrue(fp.market_stale())
            (self.gen / "market.json").write_text(json.dumps({"updatedAt": "2026-12-18T11:00:00+00:00"}))
            self.assertFalse(fp.market_stale())


if __name__ == "__main__":
    unittest.main()
