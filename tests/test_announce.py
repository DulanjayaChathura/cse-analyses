"""Tests for the site build's Telegram notice when a broker summary can't be published
(scripts/announce.py). Telegram is replaced by a recorder; nothing real is contacted.

Run:  python -m unittest discover tests
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import announce          # noqa: E402
import telegram          # noqa: E402


class BlockedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "broker").mkdir()
        self.sent = []
        self._saved = (announce.ROOT, telegram.configured, telegram.send, announce.cse.today_colombo,
                       announce.validate_broker.problems)
        announce.ROOT = self.root
        telegram.configured = lambda: True
        telegram.send = self.sent.append
        announce.cse.today_colombo = lambda: "2026-12-05"

    def tearDown(self):
        (announce.ROOT, telegram.configured, telegram.send, announce.cse.today_colombo,
         announce.validate_broker.problems) = self._saved
        self.tmp.cleanup()

    def summary(self, date="2026-12-04", probs=("posts [3] were given to this day's summary but aren't in it",)):
        (self.root / "broker" / f"{date}.json").write_text(json.dumps({"date": date}))
        announce.validate_broker.problems = lambda day: list(probs)

    def test_tells_the_owner_once(self):
        self.summary()
        state = {}
        self.assertEqual(announce.announce_broker(state), (True, False))
        [msg] = self.sent
        self.assertIn("broker summary for 2026-12-04 isn't on the site", msg)
        self.assertIn("• posts [3] were given", msg)
        self.assertIn("Send /summary4 redo to rebuild it.", msg)
        self.assertEqual(announce.announce_broker(state), (False, False))   # same problems: no second message
        self.assertEqual(len(self.sent), 1)

    def test_lists_at_most_three(self):
        self.summary(probs=[f"problem {i}" for i in range(5)])
        announce.announce_broker({})
        self.assertIn("…and 2 more.", self.sent[0])
        self.assertNotIn("problem 3", self.sent[0])

    def test_old_summaries_stay_quiet(self):
        self.summary(date="2026-11-20")
        self.assertEqual(announce.announce_broker({}), (False, False))
        self.assertEqual(self.sent, [])

    def test_no_date_still_tells(self):
        (self.root / "broker" / "x.json").write_text(json.dumps({}))
        announce.validate_broker.problems = lambda day: ["not a broker summary (no date)"]
        self.assertEqual(announce.announce_broker({}), (True, False))
        self.assertNotIn("redo", self.sent[0])

    def test_telegram_failure_is_reported(self):
        self.summary()

        def boom(text):
            raise RuntimeError("down")
        telegram.send = boom
        self.assertEqual(announce.announce_broker({}), (False, True))

    def test_publishable_summary_is_announced_as_before(self):
        self.summary(probs=())
        announce.broker_message = lambda day: "summary"
        state = {}
        self.assertEqual(announce.announce_broker(state), (True, False))
        self.assertEqual(state["brokerAnnounced"], "2026-12-04")


if __name__ == "__main__":
    unittest.main()
