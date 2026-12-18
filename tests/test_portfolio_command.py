"""Tests for /edit in scripts/portfolio_command.py: change a recorded trade, keeping its number.
Works on an in-memory portfolio with made-up trades (PORTFOLIO_OFFLINE: no CSE lookups);
nothing is read from or written to the real portfolio.

Run:  python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import portfolio_command as pc  # noqa: E402


def book():
    return {"version": 1, "updated": None, "dividends": {}, "manual": [
        {"id": 4, "code": "COMB.N0000", "dps": 6.5, "xd": "2026-04-08", "pay": "2026-04-16", "note": "Entered by hand"}],
        "trades": [
            {"id": 1, "d": "2026-03-10", "code": "COMB.N0000", "side": "buy", "n": 300, "p": 110.0, "fees": 369.6, "added": "a1"},
            {"id": 2, "d": "2026-05-04", "code": "DIAL.N0000", "side": "buy", "n": 500, "p": 38.0, "fees": 212.8, "added": "a2"},
            {"id": 3, "d": "2026-09-15", "code": "DIAL.N0000", "side": "sell", "n": 100, "p": 45.0, "fees": 50.4, "added": "a3"},
        ]}


class EditTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"PORTFOLIO_OFFLINE": "1"})
        env.start()
        self.addCleanup(env.stop)
        clock = mock.patch.object(pc, "today", lambda: pc.datetime.date(2026, 12, 8))
        clock.start()
        self.addCleanup(clock.stop)

    def test_changes_the_trade_and_keeps_its_number_and_place(self):
        data = book()
        reply, changed = pc.handle("/edit 2 buy DIAL 400 39.50 2026-05-05 fees 200", data)
        self.assertTrue(changed)
        self.assertEqual([t["id"] for t in data["trades"]], [1, 2, 3])
        t = data["trades"][1]
        self.assertEqual((t["d"], t["code"], t["side"], t["n"], t["p"], t["fees"], t["added"]),
                         ("2026-05-05", "DIAL.N0000", "buy", 400, 39.5, 200.0, "a2"))
        self.assertIn("edited", t)
        self.assertTrue(reply.startswith("✏️ #2 changed (was buy 500 DIAL.N0000 at Rs 38.00 on 2026-05-04). Now:"), reply)

    def test_fees_default_again_when_left_out(self):
        data = book()
        pc.handle("/edit #1 buy COMB 300 100", data)
        self.assertEqual(data["trades"][0]["fees"], round(300 * 100 * pc.ps.FEE_RATE, 2))
        self.assertEqual(data["trades"][0]["d"], "2026-12-08")

    def test_can_turn_a_buy_into_a_sale_when_shares_were_held(self):
        data = book()
        reply, changed = pc.handle("/edit 3 sell DIAL 200 45 2026-09-15", data)
        self.assertTrue(changed, reply)
        self.assertEqual(data["trades"][2]["n"], 200)

    def test_refused_when_a_later_sale_would_sell_shares_not_held(self):
        data = book()
        reply, changed = pc.handle("/edit 2 buy DIAL 50 38 2026-05-04", data)
        self.assertFalse(changed)
        self.assertIn("sale #3 selling shares you didn't hold", reply)
        self.assertEqual(data, book())

    def test_refused_when_the_sale_itself_is_too_big(self):
        data = book()
        reply, changed = pc.handle("/edit 3 sell DIAL 900 45 2026-09-15", data)
        self.assertFalse(changed)
        self.assertIn("you can't sell 900", reply)
        self.assertEqual(data, book())

    def test_unknown_number_and_dividend_number(self):
        data = book()
        self.assertIn("There's no trade #9", pc.handle("/edit 9 buy COMB 1 1", data)[0])
        self.assertIn("is a dividend entered by hand", pc.handle("/edit 4 buy COMB 1 1", data)[0])
        self.assertEqual(data, book())

    def test_bad_values_are_refused(self):
        data = book()
        self.assertIn("above zero", pc.handle("/edit 1 buy COMB 0 1", data)[0])
        self.assertIn("in the future", pc.handle("/edit 1 buy COMB 1 1 2027-01-01", data)[0])
        self.assertEqual(data, book())

    def test_bad_sale_check(self):
        self.assertIsNone(pc.bad_sale(book()["trades"]))
        trades = book()["trades"]
        trades[2]["n"] = 600
        self.assertEqual(pc.bad_sale(trades)["id"], 3)


if __name__ == "__main__":
    unittest.main()


class HeldReplyTest(unittest.TestCase):
    """The ✅ waits for the save (PORTFOLIO_REPLY_FILE): on 18 Dec 2026 two trades were confirmed
    but never saved. Telegram is replaced by a recorder; the portfolio is in memory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.keep = str(Path(self.tmp.name) / "reply.json")
        self.sent, self.saved = [], []
        import telegram
        patches = [
            mock.patch.dict(os.environ, {"PORTFOLIO_OFFLINE": "1", "TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "-100",
                                         "GITHUB_ACTIONS": "", "GITHUB_OUTPUT": ""}),
            mock.patch.object(telegram, "call", lambda method, params=None, retries=2: self.sent.append(params)),
            mock.patch.object(pc.ps, "load", book),
            mock.patch.object(pc.ps, "save", lambda data, *a: self.saved.append(data)),
            mock.patch.object(pc, "unseal", lambda text: text),
            mock.patch.object(pc, "today", lambda: pc.datetime.date(2026, 12, 8)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *argv, keep=True):
        env = {"PORTFOLIO_REPLY_FILE": self.keep} if keep else {}
        with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", ["portfolio_command.py", *argv]), \
                contextlib.redirect_stdout(io.StringIO()):
            return pc.main()

    def test_a_change_keeps_its_reply_until_saved(self):
        self.assertEqual(self.run_main("/buy COMB 10 100 2026-12-01", "77"), pc.HELD)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.sent, [])                                  # no ✅ yet
        kept = json.loads(Path(self.keep).read_text())
        self.assertEqual(kept["message_id"], "77")
        self.assertTrue(kept["reply"].startswith("✅"))
        self.assertEqual(self.run_main("--send-held", self.keep), 0)
        [msg] = self.sent
        self.assertEqual((msg["text"], msg["reply_to_message_id"]), (kept["reply"], "77"))

    def test_not_saved_says_so_instead_of_the_tick(self):
        self.run_main("/buy COMB 10 100 2026-12-01", "77")
        self.run_main("--not-saved", self.keep)
        [msg] = self.sent
        self.assertEqual((msg["text"], msg["reply_to_message_id"]), (pc.NOT_SAVED, "77"))

    def test_not_saved_without_a_kept_reply(self):
        self.run_main("--not-saved", str(Path(self.tmp.name) / "none.json"))
        [msg] = self.sent
        self.assertEqual(msg["text"], pc.NOT_SAVED)
        self.assertNotIn("reply_to_message_id", msg)
        self.assertEqual(self.run_main("--send-held", str(Path(self.tmp.name) / "none.json")), 0)
        self.assertEqual(len(self.sent), 1)                              # nothing to send

    def test_a_refused_command_replies_at_once(self):
        self.assertEqual(self.run_main("/edit 99 buy COMB 1 1", "78"), 0)
        self.assertEqual(self.saved, [])
        [msg] = self.sent
        self.assertIn("There's no trade #99", msg["text"])

    def test_without_the_file_it_replies_at_once_as_before(self):
        self.assertEqual(self.run_main("/buy COMB 10 100 2026-12-01", "77", keep=False), 0)
        self.assertEqual(len(self.saved), 1)
        self.assertTrue(self.sent[0]["text"].startswith("✅"))
