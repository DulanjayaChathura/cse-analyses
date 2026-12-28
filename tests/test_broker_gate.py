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
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import broker_gate      # noqa: E402
import broker_pending   # noqa: E402
import telegram         # noqa: E402


class FakeClaude(http.server.BaseHTTPRequestHandler):
    """Stand-in for the Claude task's start (Fire) address. Answers with the next code in
    `answers` (200 when empty) and records each request. Requests to /bot<token>/... play the
    listener's Telegram bot: recorded in `bot`, answered ok unless `bot_down`."""
    answers, requests, bot, bot_down = [], [], [], False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if self.path.startswith("/bot"):
            FakeClaude.bot.append({"path": self.path, "body": body})
            self.send_response(500 if FakeClaude.bot_down else 200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": not FakeClaude.bot_down}).encode())
            return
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
                       telegram.call, telegram.configured, telegram.API, dict(os.environ), list(sys.argv))
        telegram.API = self.url.rsplit("/fire", 1)[0]     # the listener's bot talks to the stand-in
        broker_pending.ROOT = root
        broker_pending.DONE = root / "inbox" / "summary_commands.json"
        broker_gate.STARTED = root / "inbox" / "summary_started.json"
        broker_gate.WAITS = (0, 0, 0, 0)          # no real pauses between retries
        # Telegram: record what would be sent.
        self.sent = []
        telegram.call = lambda method, params: self.sent.append(params) or {}
        telegram.configured = lambda: True
        exists = mock.patch.object(telegram, "message_exists", lambda mid: True)   # nothing deleted unless a test says so
        exists.start()
        self.addCleanup(exists.stop)
        os.environ.update({"TELEGRAM_CHAT_ID": "-100", "BROKER_ROUTINE_URL": self.url,
                           "BROKER_ROUTINE_TOKEN": "sk-test"})
        FakeClaude.answers, FakeClaude.requests, FakeClaude.bot, FakeClaude.bot_down = [], [], [], False
        os.environ.pop("LISTENER_BOT_TOKEN", None)

    def tearDown(self):
        (broker_pending.ROOT, broker_pending.DONE, broker_gate.STARTED, broker_gate.WAITS,
         telegram.call, telegram.configured, telegram.API, env, argv) = self._saved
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

    def with_failed_download(self, also_video=False):
        atts = [{"kind": "document", "name": "AR.pdf", "status": "failed", "reason": "larger than 20 MB", "tries": 0}]
        if also_video:
            atts.append({"kind": "video", "status": "not-saved", "reason": "videos aren't read by the summary"})
        p1 = post(100, "Annual report", files=[])
        p1["attachments"] = atts
        self.inbox([p1, post(101, "Market update", files=["files/101.jpg"]), command(110)])

    # ---- the daily run ----
    def test_daily_run_never_starts_a_summary(self):
        self.three_posts_and_summary()
        self.assertEqual(self.gate(), 0)                 # no --action: the daily collection
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.handled(), [])

    # ---- Telegram never delivered the /summary ----
    def test_undelivered_summary_tells_the_channel(self):
        self.inbox([post(100, "Market update")])
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "110"), 0)
        self.assertEqual(self.texts(), ["⚠️ Telegram hasn't delivered your /summary yet. Send it again in a few minutes."])
        self.assertEqual(self.sent[0]["reply_to_message_id"], "110")
        self.assertEqual(FakeClaude.requests, [])

    def test_summary_already_handled_by_another_run_stays_silent(self):
        self.inbox([post(100, "Market update"), command(110)])
        broker_pending.DONE.write_text(json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "110"), 0)
        self.assertEqual(self.sent, [])

    # ---- /summary, everything downloaded ----
    def test_posts_waiting_starts_claude_once_and_replies(self):
        self.three_posts_and_summary()
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "110"), 0)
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

    def test_summary_sent_again_restarts_an_unfinished_one(self):
        self.three_posts_and_summary()
        self.gate("--action", "summary")
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 2)

    def test_never_readable_items_are_listed_but_do_not_hold_it_up(self):
        p1 = post(100, "Watch this", links=[{"url": "https://www.youtube.com/watch?v=1", "status": "skipped",
                                             "error": "social media link"}])
        p1["attachments"] = [{"kind": "video", "status": "not-saved", "reason": "videos aren't read by the summary"}]
        self.inbox([p1, command(110)])
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertIn("Not readable: 1 video, 1 social media link.", self.texts()[0])

    # ---- /summary, a download failed: ask first ----
    def test_failed_download_asks_with_a_button(self):
        self.with_failed_download(also_video=True)
        os.environ["LISTENER_BOT_TOKEN"] = "listener"
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "110"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.started(), {})
        self.assertEqual(self.sent, [])                              # not the main bot
        [msg] = FakeClaude.bot
        self.assertEqual(msg["path"], "/botlistener/sendMessage")
        text = msg["body"]["text"]
        self.assertEqual(text, "⚠️ Couldn't download these (4 Dec, 2 posts):\n"
                               "• 📄 AR.pdf: too big for Telegram bots (over 20 MB)")
        self.assertNotIn("post 100", text)
        self.assertNotIn("Not readable", text)
        self.assertEqual(msg["body"]["reply_markup"], {"inline_keyboard": [[
            {"text": "Build summary without them", "callback_data": "summary:go"}]]})
        self.assertEqual(msg["body"]["reply_to_message_id"], 110)

    def test_without_the_listener_bot_asks_for_a_yes_reply(self):
        self.with_failed_download()
        self.gate("--action", "summary", "--reply-to", "110")
        self.assertEqual(FakeClaude.bot, [])
        text = self.texts()[0]
        self.assertTrue(text.startswith(broker_gate.ASK_HEADING))
        self.assertTrue(text.endswith(broker_gate.ASK_REPLY_LINE))
        self.assertEqual(self.sent[0]["reply_to_message_id"], "110")

    def test_listener_bot_down_falls_back_to_a_yes_reply(self):
        self.with_failed_download()
        os.environ["LISTENER_BOT_TOKEN"] = "listener"
        FakeClaude.bot_down = True
        self.gate("--action", "summary")
        self.assertEqual(len(FakeClaude.bot), 1)
        self.assertTrue(self.texts()[0].endswith(broker_gate.ASK_REPLY_LINE))

    def test_failed_link_also_asks_with_plain_reason_and_tries(self):
        self.inbox([post(100, "Press release", links=[{"url": "https://www.cbsl.gov.lk/sites/press/2026/a.pdf",
                                                       "status": "failed", "error": "HTTP Error 503: Service Unavailable",
                                                       "tries": 3}]), command(110)])
        self.gate("--action", "summary")
        self.assertEqual(FakeClaude.requests, [])
        self.assertIn("• 🔗 cbsl.gov.lk/…/a.pdf: the site was unavailable (503), tried 3 times", self.texts()[0])

    def test_plain_words(self):
        cases = {
            "larger than 20 MB (Telegram doesn't give bots files that big)": "too big for Telegram bots (over 20 MB)",
            "HTTP Error 503: Service Unavailable": "the site was unavailable (503)",
            "HTTP Error 404: Not Found": "page not found (404)",
            "HTTP Error 403: Forbidden": "the site refused (403)",
            "HTTP Error 429: Too Many Requests": "the site said too many requests (429)",
            "HTTP Error 400: Bad Request": "the site answered with an error (400)",
            "The read operation timed out": "timed out",
            "<urlopen error [Errno -2] Name or service not known>": "the site's address couldn't be found",
            "<urlopen error [Errno 111] Connection refused>": "the site dropped the connection",
            "<urlopen error [SSL: CERTIFICATE_VERIFY_FAILED]>": "the site's security certificate wasn't accepted",
            "Telegram didn't give a download address": "Telegram didn't give a download address",
            "x" * 100: "x" * 77 + "…",
        }
        for raw, words in cases.items():
            self.assertEqual(broker_gate.plain(raw), words, raw)

    def test_item_mentions_tries_only_when_retried(self):
        x = {"what": "photo", "label": "photo", "reason": "The read operation timed out"}
        self.assertEqual(broker_gate.item(dict(x, tries=3)), "• 🖼 photo: timed out, tried 3 times")
        self.assertEqual(broker_gate.item(dict(x, tries=1)), "• 🖼 photo: timed out")
        self.assertEqual(broker_gate.item(dict(x, tries=None)), "• 🖼 photo: timed out")

    def test_yes_starts_without_what_failed(self):
        self.with_failed_download(also_video=True)
        self.gate("--action", "summary")
        self.sent.clear()
        self.assertEqual(self.gate("--action", "go", "--reply-to", "120"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        text = self.texts()[0]
        self.assertIn("Summary started", text)
        self.assertIn("Left out: 1 that failed to download.", text)
        self.assertIn("Not readable: 1 video.", text)
        self.assertEqual(self.sent[0]["reply_to_message_id"], "120")

    def test_yes_with_nothing_waiting(self):
        self.inbox([post(100, "Market update"), command(110)])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--action", "go", "--reply-to", "120"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertIn("Nothing is waiting", self.texts()[0])

    # ---- no answer in 5 minutes: broker.yml runs --action auto ----
    def test_asking_tells_the_workflow_to_wait(self):
        self.with_failed_download()
        out = self.root / "github_output"
        os.environ["GITHUB_OUTPUT"] = str(out)
        self.gate("--action", "summary", "--reply-to", "110")
        self.assertEqual(out.read_text(), "asked=1\n")             # broker.yml's wait job needs it
        out.unlink()
        self.three_posts_and_summary()                              # nothing failed: nothing to wait for
        self.gate("--action", "summary")
        self.assertFalse(out.exists())

    def test_no_answer_in_5_minutes_starts_without_what_failed(self):
        self.with_failed_download(also_video=True)
        self.gate("--action", "summary")
        self.sent.clear()
        self.assertEqual(self.gate("--action", "auto"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        [text] = self.texts()
        self.assertTrue(text.startswith("⏳ No answer in 5 minutes, so the summary started without what failed. 4 Dec"))
        self.assertIn("Left out: 1 that failed to download.", text)
        self.assertEqual(list(self.started()), ["110"])

    def test_answered_in_time_the_auto_run_stays_silent(self):
        self.with_failed_download()
        self.gate("--action", "summary")
        self.gate("--action", "go", "--reply-to", "120")            # the owner tapped the button
        self.sent.clear()
        self.assertEqual(self.gate("--action", "auto"), 0)          # 5 minutes later: already started
        self.assertEqual(len(FakeClaude.requests), 1)               # not a second time
        self.assertEqual(self.sent, [])                             # and nothing said

    def test_auto_with_nothing_waiting_is_silent(self):
        self.inbox([post(100, "Market update"), command(110)])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--action", "auto"), 0)
        self.assertEqual((FakeClaude.requests, self.sent), ([], []))

    # ---- starting Claude ----
    def test_busy_then_started(self):
        self.three_posts_and_summary()
        FakeClaude.answers = [429, 503, 200]
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 3)
        self.assertIn("Summary started", self.texts()[0])

    def test_down_every_time(self):
        self.three_posts_and_summary()
        FakeClaude.answers = [503, 503, 503, 503]
        self.assertEqual(self.gate("--action", "summary"), 1)
        self.assertEqual(len(FakeClaude.requests), 4)
        self.assertIn("didn't start (503)", self.texts()[0])

    def test_wrong_token_no_pointless_retries(self):
        self.three_posts_and_summary()
        FakeClaude.answers = [401, 200]
        self.assertEqual(self.gate("--action", "summary"), 1)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertIn("BROKER_ROUTINE_TOKEN", self.texts()[0])
        self.assertEqual(self.started(), {})         # not recorded, so it can be retried

    def test_missing_secrets(self):
        self.three_posts_and_summary()
        del os.environ["BROKER_ROUTINE_URL"], os.environ["BROKER_ROUTINE_TOKEN"]
        self.assertEqual(self.gate("--action", "summary"), 1)
        self.assertEqual(FakeClaude.requests, [])
        self.assertIn("add BROKER_ROUTINE_URL and BROKER_ROUTINE_TOKEN", self.texts()[0])

    # ---- nothing to do ----
    def test_nothing_new_records_handled_and_no_claude(self):
        # Two different commands (so not a repeat): the second has no posts → "Nothing new".
        self.inbox([post(100, "Market update"), command(110, text="/summary4", day=4),
                    command(111, time="2026-12-04T11:30")])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.handled(), ["110", "111"])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Nothing new", self.sent[0]["text"])
        self.assertEqual(self.sent[0]["reply_to_message_id"], "111")

    def test_nothing_pending(self):
        self.inbox([post(100, "Market update"), command(110)])
        (self.root / "inbox" / "summary_commands.json").write_text(
            json.dumps({"done": {"110": {"date": "2026-12-04", "posts": 1}}}))
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.sent, [])

    def test_two_commands_one_empty_one_with_posts(self):
        # The case seen live on 4 Dec: an older /summary still unhandled (posts before it)
        # and a new /summary right after it with nothing new (now: a repeat, ignored).
        self.inbox([post(574, "News highlights"), post(575, files=["files/575.jpg"]),
                    command(577, time="2026-12-04T17:28"), command(579, time="2026-12-04T19:55")])
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertEqual(self.handled(), ["579"])
        self.assertEqual(list(self.started()), ["577"])
        replies = {m["reply_to_message_id"]: m["text"] for m in self.sent}
        # 579 repeats /summary with nothing posted after 577: ignored, with a short note.
        self.assertEqual(replies["579"], "ℹ️ Same as your previous /summary with no new posts in between, so I ignored it.")
        self.assertIn("Summary started", replies["577"])

    def test_telegram_failure_never_breaks_the_gate(self):
        self.three_posts_and_summary()
        def broken(method, params):
            raise RuntimeError("Telegram down")
        telegram.call = broken
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)

    # ---- /summaryN redo ----
    def test_redo_of_a_summarised_day_starts_a_rewrite_of_its_posts(self):
        self.inbox([post(553, "Market update", files=["files/553.jpg"]), post(574, "News"),
                    command(577, time="2026-12-04T17:28"), command(579, time="2026-12-04T19:55")])
        self.inbox([command(592, text="/summary4 redo", time="2026-12-05T03:52", day=4, redo=True)], day="2026-12-05")
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [553, 574], "commands": [577]}))
        (self.root / "inbox" / "summary_commands.json").write_text(json.dumps({"done": {
            "577": {"date": "2026-12-04", "posts": 2}, "579": {"date": None, "posts": 0}}}))
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "592"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertEqual(self.handled(), ["577", "579"])          # not recorded as "nothing new"
        text = self.texts()[0]
        self.assertIn("4 Dec (rewrite of its summary): 2 posts", text)
        self.assertNotIn("Nothing new", text)

    def test_redo_of_a_day_with_no_summary_says_so(self):
        self.inbox([command(592, text="/summary4 redo", time="2026-12-05T10:00", day=4, redo=True)], day="2026-12-05")
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "592"), 0)
        self.assertEqual(FakeClaude.requests, [])
        self.assertEqual(self.handled(), ["592"])
        self.assertEqual(self.texts(), ["ℹ️ No summary for 4 Dec to rewrite, and no new broker posts since the previous summary."])

    # ---- the same command twice; missed items counted once ----
    def test_repeated_command_is_ignored_with_a_short_note(self):
        self.inbox([post(100, "Market update"), command(110), command(111, time="2026-12-04T11:05")])
        self.assertEqual(self.gate("--action", "summary", "--reply-to", "111"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)                      # once, for 110
        self.assertIn("111", self.handled())
        to_111 = [m["text"] for m in self.sent if m["reply_to_message_id"] == "111"]
        self.assertIn("ℹ️ Same as your previous /summary with no new posts in between, so I ignored it.", to_111)
        self.assertEqual(sum("Summary started" in t for t in self.texts()), 1)

    def test_a_failed_link_under_two_commands_is_counted_once(self):
        # /summary4 redo, then /summary (nothing new), then /summary4 redo again: both redos
        # rewrite the 4th from post 553, whose link failed.
        p553 = post(553, "News", links=[{"url": "https://tinyurl.com/x1", "status": "failed", "error": "HTTP Error 520: <none>", "tries": 3}])
        self.inbox([p553, command(577, time="2026-12-04T17:28")])
        self.inbox([command(590, text="/summary4 redo", time="2026-12-05T03:40", day=4, redo=True),
                    command(591, time="2026-12-05T03:45"),
                    command(592, text="/summary4 redo", time="2026-12-05T03:50", day=4, redo=True)], day="2026-12-05")
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps({"messageIds": [553], "commands": [577]}))
        (self.root / "inbox" / "summary_commands.json").write_text(json.dumps({"done": {"577": {"date": "2026-12-04"}}}))
        self.gate("--action", "go", "--reply-to", "600")
        started = [t for t in self.texts() if "Summary started" in t][0]
        self.assertIn("Left out: 1 that failed to download.", started)

    # ---- posts an earlier summary left out ----
    def test_left_out_post_starts_claude_with_the_next_summary(self):
        """Posts an earlier summary was given but left out start a run with the next /summary,
        even when nothing new was posted."""
        self.inbox([post(100, "a"), post(101, "b"), post(102, "c"), command(110), command(111, time="2026-12-04T12:00")])
        broker_pending.DONE.write_text(json.dumps({"done": {"110": {
            "date": "2026-12-04", "posts": 3, "messageIds": [100, 101, 102]}}}))
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [100, 101], "commands": [110]}))
        self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertEqual(len(FakeClaude.requests), 1)
        self.assertIn("Summary commands 111", json.dumps(FakeClaude.requests[0]["body"]))
        [msg] = self.texts()
        self.assertIn("4 Dec (left out of its summary earlier, to be added): 1 post", msg)
        self.assertNotIn("Nothing new", msg)
        self.assertIn("111", self.handled())
        self.assertEqual(list(self.started()), [])          # the empty command was handled already
        self.assertEqual(self.sent[0]["reply_to_message_id"], "111")

    # ---- summary commands deleted in the channel ----
    def deleted_case(self, gone=(), unknown=()):
        """Command 110 (summarised posts 100, 101) and 111 (empty) are handled; post 115 then
        '/summary redo' 120. `gone`: commands deleted in the channel."""
        self.inbox([post(100, "a"), post(101, "b"), command(110), command(111, time="2026-12-04T11:30"),
                    post(115, "c"), command(120, "/summary redo", time="2026-12-04T12:00", redo=True)])
        broker_pending.DONE.write_text(json.dumps({"done": {
            "110": {"date": "2026-12-04", "posts": 2, "messageIds": [100, 101]},
            "111": {"date": None, "posts": 0}}}))
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [100, 101], "commands": [110]}))
        self.checked = []

        def exists(mid):
            self.checked.append(mid)
            return None if mid in unknown else mid not in gone
        return mock.patch.object(telegram, "message_exists", exists)

    def test_deleted_commands_stop_splitting_the_posts(self):
        with self.deleted_case(gone=(110, 111)):
            self.assertEqual(broker_gate.drop_deleted(), [111, 110])
        self.assertEqual(self.checked, [111, 110])
        saved = json.loads((self.root / "inbox" / "2026-12-04" / "messages.json").read_text())["messages"]
        self.assertEqual([m["id"] for m in saved if m.get("deleted")], [110, 111])
        [redo] = broker_pending.pending()
        self.assertEqual(redo["messageIds"], [100, 101, 115])          # the day is rebuilt from all three

    def test_stops_at_the_first_command_still_there(self):
        with self.deleted_case(gone=(110,)):
            self.assertEqual(broker_gate.drop_deleted(), [])
        self.assertEqual(self.checked, [111])
        self.assertEqual(broker_pending.pending()[0]["messageIds"], [115])

    def test_cant_check_means_keep(self):
        with self.deleted_case(gone=(110,), unknown=(111,)):
            self.assertEqual(broker_gate.drop_deleted(), [])

    def test_no_telegram_no_check(self):
        with self.deleted_case(gone=(110, 111)):
            telegram.configured = lambda: False
            self.assertEqual(broker_gate.drop_deleted(), [])
        self.assertEqual(self.checked, [])

    def test_the_gate_checks_before_starting(self):
        with self.deleted_case(gone=(110, 111)):
            self.assertEqual(self.gate("--action", "summary"), 0)
        self.assertIn("4 Dec (rewrite): 3 posts", self.texts()[0])


if __name__ == "__main__":
    unittest.main()
