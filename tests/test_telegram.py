"""Tests for telegram.message_exists: is a channel message still there? The bot copies it into the
owner's check channel and deletes the copy. Telegram's answers are faked; nothing real is contacted.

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


def answer(error=None, delete_error=None):
    """A stand-in for telegram.call: copyMessage gives the copy's id or fails with Telegram's
    error text; deleteMessage works or fails with delete_error."""
    calls = []

    def call(method, params=None, retries=2):
        calls.append((method, params))
        if method == "copyMessage" and error:
            raise RuntimeError(f"Telegram {method} failed: {error}")
        if method == "deleteMessage" and delete_error:
            raise RuntimeError(f"Telegram {method} failed: {delete_error}")
        return {"message_id": 9001} if method == "copyMessage" else True
    return call, calls


class MessageExistsTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "-1001234", "TELEGRAM_CHECK_CHAT_ID": "-1005678"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def check(self, error=None, delete_error=None):
        call, calls = answer(error, delete_error)
        with mock.patch.object(telegram, "call", call), contextlib.redirect_stdout(io.StringIO()):
            return telegram.message_exists(648), calls

    def test_there_copied_silently_then_the_copy_deleted(self):
        state, calls = self.check()
        self.assertIs(state, True)
        self.assertEqual(calls, [
            ("copyMessage", {"chat_id": "-1005678", "from_chat_id": "-1001234", "message_id": 648, "disable_notification": "true"}),
            ("deleteMessage", {"chat_id": "-1005678", "message_id": 9001})])

    def test_deleted(self):
        state, calls = self.check("Bad Request: message to copy not found")
        self.assertIs(state, False)
        self.assertEqual([m for m, _ in calls], ["copyMessage"])          # nothing to delete
        self.assertIs(self.check("Bad Request: MESSAGE_ID_INVALID")[0], False)

    def test_cant_tell(self):
        self.assertIsNone(self.check("Forbidden: bot is not a member of the channel chat")[0])   # check channel not set up right
        self.assertIsNone(self.check("<urlopen error timed out>")[0])
        self.assertIsNone(self.check("Bad Request: chat not found")[0])           # wrong chat, not a deleted message
        self.assertIsNone(self.check("Bad Request: message can't be copied")[0])  # protected content

    def test_copy_left_behind_still_counts_as_there(self):
        self.assertIs(self.check(delete_error="Bad Request: message can't be deleted")[0], True)

    def test_no_check_channel_means_cant_tell(self):
        call, calls = answer()
        with mock.patch.dict(os.environ, {"TELEGRAM_CHECK_CHAT_ID": ""}), mock.patch.object(telegram, "call", call), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIsNone(telegram.message_exists(648))
        self.assertEqual(calls, [])
        self.assertIn("TELEGRAM_CHECK_CHAT_ID isn't set up", out.getvalue())

    def test_command_line(self):
        call, _ = answer("Bad Request: message to copy not found")
        out = io.StringIO()
        with mock.patch.object(telegram, "call", call), contextlib.redirect_stdout(out):
            self.assertEqual(telegram.main(["--exists", "648"]), 0)
            self.assertEqual(telegram.main(["--exists", "x"]), 2)
        self.assertEqual(out.getvalue().splitlines(), ["deleted", "Usage: python scripts/telegram.py --exists <message id>"])


if __name__ == "__main__":
    unittest.main()
