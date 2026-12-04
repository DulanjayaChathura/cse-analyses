"""Tests for scripts/broker_gate.py: the gate between collecting broker posts and starting
the Claude summary task.

Nothing real is contacted. Each test works in a temporary folder with made-up posts and
/summary commands; Telegram is replaced by a recorder, and the Claude task's start address
by a small local server whose answers each test chooses (200, 401, 429, 503...).

Run:  python -m unittest discover tests
"""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import broker_gate      # noqa: E402
import broker_pending   # noqa: E402
import telegram         # noqa: E402


class FakeClaude(http.server.BaseHTTPRequestHandler):
    """Stand-in for the Claude task's start (Fire) address. Answers with the next code in
    `answers` (200 when empty) and records each request."""
    answers, requests = [], []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
        FakeClaude.requests.append({"auth": self.headers["Authorization"],
                                    "beta": self.headers["anthropic-beta"], "body": body})
        code = FakeClaude.answers.pop(0) if FakeClaude.answers else 200
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if code == 200:
            self.wfile.write(json.dumps({"claude_code_session_url": "https://claude.ai/code/session_TEST"}).encode())

    def log_message(self, *args):
        pass


def post(mid, text="", files=None, links=None, time="2026-12-04T10:00"):
    m = {"id": mid, "time": time, "text": text}
    if files:
        m["files"] = files
    if links:
        m["links"] = links
    return m


def command(mid, text="/summary", time="2026-12-04T11:00", day=None, redo=False):
    return {"id": mid, "time": time, "text": text, "command": {"day": day, "redo": redo}}


class GateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), FakeClaude)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/fire"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "inbox").mkdir()
        (root / "broker").mkdir()
        self.root = root
        # Point both scripts at the temporary folder.
        self._saved = (broker_pending.ROOT, broker_pending.DONE, broker_gate.STARTED, broker_gate.WAITS,
                       telegram.call, telegram.configured, dict(os.environ), list(sys.argv))
        broker_pending.ROOT = root
        broker_pending.DONE = root / "inbox" / "summary_commands.json"
        broker_gate.STARTED = root / "inbox" / "summary_started.json"
        broker_gate.WAITS = (0, 0, 0, 0)          # no real pauses between retries
        # Telegram: record what would be sent.
        self.sent = []
        telegram.call = lambda method, params: self.sent.append(params) or {}
        telegram.configured = lambda: True
        os.environ.update({"TELEGRAM_CHAT_ID": "-100", "BROKER_ROUTINE_URL": self.url,
                           "BROKER_ROUTINE_TOKEN": "sk-test"})
        FakeClaude.answers, FakeClaude.requests = [], []

    def tearDown(self):
        (broker_pending.ROOT, broker_pending.DONE, broker_gate.STARTED, broker_gate.WAITS,
         telegram.call, telegram.configured, env, argv) = self._saved
        os.environ.clear()
        os.environ.update(env)
        sys.argv[:] = argv
        self.tmp.cleanup()

    # ---- helpers ----
    def inbox(self, messages, day="2026-12-04"):
        folder = self.root / "inbox" / day
        folder.mkdir(exist_ok=True)
        (folder / "messages.json").write_text(json.dumps({"date": day, "messages": messages}))

    def gate(self, *args):
        sys.argv = ["broker_gate.py", *args]
        return broker_gate.main()

    def started(self):
        p = broker_gate.STARTED
        return json.loads(p.read_text()) if p.exists() else {}

    def handled(self):
        p = broker_pending.DONE
        return list(json.loads(p.read_text())["done"]) if p.exists() else []

    def texts(self):
        return [m["text"] for m in self.sent]

    def three_posts_and_summary(self):
        self.inbox([
            post(100, "Market update", files=["files/100.jpg"]),
            post(101, "Research note", links=[{"url": "https://x.lk/a.pdf", "file": "files/links/a.pdf", "status": "saved"}]),
            post(102, "", files=["files/102.jpg", "files/103.jpg"]),
            command(110),
        ])

    # ---- the cases ----
    def test_posts_waiting_starts_claude_once_and_replies(self):
        self.three_posts_and_summary()
        self.assertEqual(self.gate("--retry-started"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        req = FakeClaude.requests[0]
        self.assertEqual(req["auth"], "Bearer sk-test")
        self.assertEqual(req["beta"], broker_gate.BETA)
        self.assertIn("110", req["body"]["text"])
        self.assertEqual(list(self.started()), ["110"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Summary started", self.sent[0]["text"])
        self.assertIn("3 posts · 3 images or files · 1 link", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["reply_to_message_id"], "110")
        self.assertIn("Watch the run", self.sent[0]["reply_markup"])

    def test_daily_run_does_not_start_claude_twice(self):
        self.three_posts_and_summary()
        self.gate("--retry-started")
        self.sent.clear()
        self.assertEqual(self.gate(), 0)            # the daily run: no --retry-started
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertEqual(self.sent, [])

    def test_summary_sent_again_restarts_an_unfinished_one(self):
        self.three_posts_and_summary()
        self.gate("--retry-started")
        self.assertEqual(self.gate("--retry-started"), 0)
        self.assertEqual(len(FakeClaude.requests), 2)

    def test_busy_then_started(self):
        self.three_posts_and_summary()
        FakeClaude.answers = [429, 503, 200]
        self.assertEqual(self.gate("--retry-started"), 0)
        self.assertEqual(len(FakeClaude.requests), 3)
        self.assertIn("Summary started", self.texts()[0])

    def test_wrong_token_no_pointless_retries(self):
        self.three_posts_and_summary()
        FakeClaude.answers = [401, 200]
        self.assertEqual(self.gate("--retry-started"), 1)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertIn("BROKER_ROUTINE_TOKEN", self.texts()[0])
        self.assertEqual(self.started(), {})         # not recorded, so it can be retried

    def test_nothing_new_records_handled_and_no_claude(self):
        self.inbox([post(100, "Market update"), command(110), command(111, time="2026-12-04T11:30")])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--retry-started"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.handled(), ["110", "111"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Nothing new", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["reply_to_message_id"], "111")

    def test_missing_secrets(self):
        self.three_posts_and_summary()
        del os.environ["BROKER_ROUTINE_URL"], os.environ["BROKER_ROUTINE_TOKEN"]
        self.assertEqual(self.gate("--retry-started"), 1)
        self.assertEqual(FakeClaude.requests, [])
        self.assertIn("add BROKER_ROUTINE_URL and BROKER_ROUTINE_TOKEN", self.texts()[0])

    def test_nothing_pending(self):
        self.inbox([post(100, "Market update"), command(110)])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate(), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.sent, [])

    def test_two_commands_one_empty_one_with_posts(self):
        # The case seen live on 4 Dec: an older /summary still unhandled (posts before it)
        # and a new /summary right after it with nothing new.
        self.inbox([post(574, "News highlights"), post(575, files=["files/575.jpg"]),
                    command(577, time="2026-12-04T17:28"), command(579, time="2026-12-04T19:55")])
        self.assertEqual(self.gate("--retry-started"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertEqual(self.handled(), ["579"])
        self.assertEqual(list(self.started()), ["577"])
        replies = {m["reply_to_message_id"]: m["text"] for m in self.sent}
        self.assertIn("Nothing new", replies["579"])
        self.assertIn("Summary started", replies["577"])


if __name__ == "__main__":
    unittest.main()
