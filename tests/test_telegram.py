"""Tests for telegram.message_exists: is a channel message still there? Telegram's answers are
faked; nothing real is contacted.

Run:  python -m unittest discover tests
"""
import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import telegram  # noqa: E402


def answer(error=None):
    """A stand-in for telegram.call: ok, or fail with Telegram's error text."""
    calls = []

    def call(method, params=None, retries=2):
        calls.append((method, params))
        if error:
            raise RuntimeError(f"Telegram {method} failed: {error}")
        return True
    return call, calls


class MessageExistsTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "-1001234"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def check(self, error=None):
        call, calls = answer(error)
        with mock.patch.object(telegram, "call", call), contextlib.redirect_stdout(io.StringIO()):
            return telegram.message_exists(648), calls

    def test_there(self):
        state, calls = self.check()
        self.assertIs(state, True)
        self.assertEqual(calls, [("setMessageReaction", {"chat_id": "-1001234", "message_id": 648, "reaction": "[]"})])

    def test_deleted(self):
        self.assertIs(self.check("Bad Request: message to react not found")[0], False)
        self.assertIs(self.check("Bad Request: MESSAGE_ID_INVALID")[0], False)

    def test_cant_tell(self):
        self.assertIsNone(self.check("Bad Request: not enough rights to react")[0])   # no "not found"
        self.assertIsNone(self.check("<urlopen error timed out>")[0])
        self.assertIsNone(self.check("Bad Request: chat not found")[0])           # wrong chat, not a deleted message

    def test_command_line(self):
        call, _ = answer("Bad Request: message to react not found")
        out = io.StringIO()
        with mock.patch.object(telegram, "call", call), contextlib.redirect_stdout(out):
            self.assertEqual(telegram.main(["--exists", "648"]), 0)
            self.assertEqual(telegram.main(["--exists", "x"]), 2)
        self.assertEqual(out.getvalue().splitlines(), ["deleted", "Usage: python scripts/telegram.py --exists <message id>"])


if __name__ == "__main__":
    unittest.main()
