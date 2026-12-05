"""Tests for what broker_pending.py and validate_broker.py do with things a summary couldn't
read: failed downloads, videos, social media links.

Each test works in a temporary folder with made-up posts; the real inbox/ isn't touched.

Run:  python -m unittest discover tests
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import broker_pending    # noqa: E402
import validate_broker   # noqa: E402


def post(mid, attachments=None, links=None, text="news"):
    p = {"id": mid, "time": "2026-12-04T10:00", "text": text, "files": []}
    if attachments is not None:
        p["attachments"] = attachments
    if links is not None:
        p["links"] = links
    return p


FAILED_PDF = {"kind": "document", "name": "AR.pdf", "status": "failed", "reason": "larger than 20 MB"}
SAVED_PHOTO = {"kind": "photo", "status": "saved", "file": "files/1.jpg"}
VIDEO = {"kind": "video", "status": "not-saved", "reason": "videos aren't read by the summary"}
FAILED_LINK = {"url": "https://www.cbsl.gov.lk/sites/press/2026/a.pdf", "status": "failed", "error": "timed out"}
SOCIAL_LINK = {"url": "https://www.youtube.com/watch?v=1", "status": "skipped", "error": "social media link"}
SAVED_LINK = {"url": "https://broker.lk/daily.pdf", "status": "saved", "file": "files/links/1-1.pdf"}


class MissedTest(unittest.TestCase):
    def test_only_what_was_not_read(self):
        missed = broker_pending.missed_of(post(5, [SAVED_PHOTO, FAILED_PDF, VIDEO], [SAVED_LINK, FAILED_LINK, SOCIAL_LINK]))
        self.assertEqual([(m["what"], m["label"], m["failed"]) for m in missed], [
            ("document", "AR.pdf", True),
            ("video", "video", False),
            ("link", "cbsl.gov.lk/…/a.pdf", True),
            ("link", "youtube.com/watch", False),
        ])
        self.assertEqual(missed[0]["reason"], "larger than 20 MB")

    def test_nothing_missed(self):
        self.assertEqual(broker_pending.missed_of(post(6, [SAVED_PHOTO], [SAVED_LINK])), [])
        self.assertEqual(broker_pending.missed_of(post(7)), [])

    def test_link_label(self):
        self.assertEqual(broker_pending.link_label("https://www.example.lk/"), "example.lk")
        self.assertEqual(broker_pending.link_label("https://example.lk/a.pdf"), "example.lk/a.pdf")


class PendingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "inbox" / "2026-12-04").mkdir(parents=True)
        (self.root / "broker").mkdir()
        self._saved = (broker_pending.ROOT, broker_pending.DONE, list(sys.argv))
        broker_pending.ROOT = self.root
        broker_pending.DONE = self.root / "inbox" / "summary_commands.json"

    def tearDown(self):
        broker_pending.ROOT, broker_pending.DONE, argv = self._saved
        sys.argv[:] = argv
        self.tmp.cleanup()

    def write(self, messages):
        (self.root / "inbox" / "2026-12-04" / "messages.json").write_text(
            json.dumps({"date": "2026-12-04", "messages": messages}))

    def test_pending_lists_missed_per_post_and_per_command(self):
        cmd = {"id": 10, "time": "2026-12-04T11:00", "text": "/summary", "command": {"day": None}}
        self.write([post(5, [FAILED_PDF]), post(6, [SAVED_PHOTO], [SOCIAL_LINK]), cmd])
        [c] = broker_pending.pending()
        self.assertEqual([len(p["missed"]) for p in c["posts"]], [1, 1])
        self.assertEqual([m["label"] for m in c["missed"]], ["AR.pdf", "youtube.com/watch"])

    def test_text_output_tells_claude_what_was_not_read(self):
        cmd = {"id": 10, "time": "2026-12-04T11:00", "text": "/summary", "command": {"day": None}}
        self.write([post(5, [FAILED_PDF]), cmd])
        sys.argv = ["broker_pending.py", "--text"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            broker_pending.main()
        self.assertIn("post 5 NOT READ: document AR.pdf (larger than 20 MB)", out.getvalue())
        self.assertIn("left-out", out.getvalue())


class ChecklistTest(unittest.TestCase):
    """validate_broker.py: everything not read must be in coverage as left-out, by name."""

    def summary(self, items, ids=(5,)):
        return {"schemaVersion": 2, "date": "2026-12-04", "messageIds": list(ids),
                "coverage": [{"post": i, "kind": "text", "title": "t", "items": items} for i in ids]}

    def test_passes_when_each_unread_item_is_left_out_by_name(self):
        posts = {5: post(5, [SAVED_PHOTO, FAILED_PDF, VIDEO], [FAILED_LINK])}
        day = self.summary([
            {"item": "Market table", "status": "included"},
            {"item": "AR.pdf", "status": "left-out", "reason": "larger than 20 MB"},
            {"item": "Video", "status": "left-out", "reason": "videos aren't read"},
            {"item": "CBSL press release", "status": "left-out", "reason": "cbsl.gov.lk link timed out"},
        ])
        self.assertEqual(validate_broker.problems(day, posts), [])

    def test_fails_when_one_is_missing(self):
        posts = {5: post(5, [FAILED_PDF], [FAILED_LINK])}
        day = self.summary([{"item": "AR.pdf", "status": "left-out", "reason": "too big"},
                            {"item": "News", "status": "included"}])
        probs = validate_broker.problems(day, posts)
        self.assertEqual(len(probs), 1)
        self.assertIn("cbsl.gov.lk", probs[0])

    def test_included_does_not_count_as_accounted_for(self):
        posts = {5: post(5, [FAILED_PDF])}
        day = self.summary([{"item": "AR.pdf", "status": "included"}])
        self.assertEqual(len(validate_broker.problems(day, posts)), 1)

    def test_older_posts_without_attachments_are_not_checked(self):
        posts = {5: post(5, None, [FAILED_LINK])}          # collected before attachments were recorded
        day = self.summary([{"item": "News", "status": "included"}])
        self.assertEqual(validate_broker.problems(day, posts), [])

    def test_reads_the_inbox_when_no_posts_are_given(self):
        validate_broker._POSTS = None
        saved = (broker_pending.ROOT,)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "inbox" / "2026-12-04").mkdir(parents=True)
            (root / "inbox" / "2026-12-04" / "messages.json").write_text(
                json.dumps({"date": "2026-12-04", "messages": [post(5, [FAILED_PDF])]}))
            broker_pending.ROOT = root
            try:
                probs = validate_broker.problems(self.summary([{"item": "News", "status": "included"}]))
            finally:
                broker_pending.ROOT, = saved
                validate_broker._POSTS = None
        self.assertEqual(len(probs), 1)
        self.assertIn("AR.pdf", probs[0])


if __name__ == "__main__":
    unittest.main()


class RedoTest(unittest.TestCase):
    """/summaryN redo: rewrite day N, from new posts if any, otherwise from the posts its
    summary already covers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "broker").mkdir()
        self._saved = (broker_pending.ROOT, broker_pending.DONE, list(sys.argv))
        broker_pending.ROOT = self.root
        broker_pending.DONE = self.root / "inbox" / "summary_commands.json"

    def tearDown(self):
        broker_pending.ROOT, broker_pending.DONE, argv = self._saved
        sys.argv[:] = argv
        self.tmp.cleanup()

    def day(self, date, messages):
        folder = self.root / "inbox" / date
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "messages.json").write_text(json.dumps({"date": date, "messages": messages}))

    def cmd(self, mid, time, text="/summary", day=None, redo=False):
        c = {"id": mid, "time": time, "text": text, "command": {"day": day}}
        if redo:
            c["command"]["redo"] = True
        return c

    def the_4_dec_case(self):
        """What happened on 4–5 Dec: posts 553, 574–576 summarised by 577; two empty /summary
        (579, 583) handled; then '/summary4 redo' (592) the next night."""
        self.day("2026-12-04", [post(553), post(574), post(575), post(576),
                                self.cmd(577, "2026-12-04T17:28"), self.cmd(579, "2026-12-04T19:55"),
                                self.cmd(583, "2026-12-04T20:07")])
        self.day("2026-12-05", [self.cmd(592, "2026-12-05T03:52", "/summary4 redo", day=4, redo=True)])
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [553, 574, 575, 576], "commands": [577]}))
        (self.root / "inbox" / "summary_commands.json").write_text(json.dumps({"done": {
            "577": {"date": "2026-12-04", "posts": 4}, "579": {"date": None, "posts": 0},
            "583": {"date": None, "posts": 0}}}))

    def test_redo_with_nothing_new_rewrites_from_the_days_posts(self):
        self.the_4_dec_case()
        [c] = broker_pending.pending()
        self.assertEqual(c["commandId"], 592)
        self.assertEqual(c["date"], "2026-12-04")
        self.assertTrue(c["redo"])
        self.assertEqual(c["redoFrom"], "summary")
        self.assertFalse(c["noSummary"])
        self.assertEqual(c["messageIds"], [553, 574, 575, 576])

    def test_redo_text_says_it_rewrites_the_same_posts(self):
        self.the_4_dec_case()
        sys.argv = ["broker_pending.py", "--text"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            broker_pending.main()
        self.assertIn("they're the posts it already covers", out.getvalue())

    def test_redo_with_new_posts_uses_the_new_posts(self):
        self.day("2026-12-04", [post(553), self.cmd(577, "2026-12-04T17:28"), post(600),
                                self.cmd(601, "2026-12-04T21:00", "/summary4 redo", day=4, redo=True)])
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [553], "commands": [577]}))
        (self.root / "inbox" / "summary_commands.json").write_text(json.dumps({"done": {"577": {"date": "2026-12-04"}}}))
        [c] = broker_pending.pending()
        self.assertEqual(c["messageIds"], [600])
        self.assertIsNone(c["redoFrom"])

    def test_redo_of_a_day_with_no_summary(self):
        self.day("2026-12-05", [self.cmd(592, "2026-12-05T10:00", "/summary4 redo", day=4, redo=True)])
        [c] = broker_pending.pending()
        self.assertEqual(c["messageIds"], [])
        self.assertTrue(c["noSummary"])

    def test_plain_summary_with_nothing_new_is_unchanged(self):
        self.day("2026-12-04", [post(553), self.cmd(577, "2026-12-04T17:28"), self.cmd(579, "2026-12-04T19:55")])
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps(
            {"date": "2026-12-04", "messageIds": [553], "commands": [577]}))
        (self.root / "inbox" / "summary_commands.json").write_text(json.dumps({"done": {"577": {"date": "2026-12-04"}}}))
        [c] = broker_pending.pending()
        self.assertEqual(c["messageIds"], [])
        self.assertFalse(c["redo"])
        self.assertFalse(c["noSummary"])


class DatesAndRepeatsTest(RedoTest):
    """Dates follow the owner's time zone; the same command twice with nothing between counts once."""

    def target(self, saved_time, text="/summary", day=None):
        return broker_pending.target_date({"time": saved_time, "text": text, "command": {"day": day}})

    def zone(self, name):
        (self.root / "research").mkdir(exist_ok=True)
        (self.root / "research" / "owner-settings.json").write_text(json.dumps({"timeZone": name}))

    # ---- dates (saved times are Sri Lanka time, +05:30) ----
    def test_summary_is_today_in_riyadh(self):
        self.assertEqual(self.target("2026-12-05T15:30+05:30")[0], "2026-12-05")      # 13:00 Riyadh

    def test_late_night_stays_the_same_day(self):
        # 01:30 Riyadh on 5 Dec (04:00 in Sri Lanka): 5 Dec, not the day before.
        self.assertEqual(self.target("2026-12-05T04:00+05:30"), ("2026-12-05", None))

    def test_near_midnight_riyadh_date_wins(self):
        # 23:30 Riyadh on 4 Dec is already 02:00 on 5 Dec in Sri Lanka: 4 Dec.
        self.assertEqual(self.target("2026-12-05T02:00+05:30")[0], "2026-12-04")

    def test_another_time_zone(self):
        self.zone("Asia/Colombo")
        self.assertEqual(self.target("2026-12-05T02:00+05:30")[0], "2026-12-05")

    def test_unknown_time_zone_falls_back_to_riyadh(self):
        self.zone("Mars/Olympus")
        self.assertEqual(self.target("2026-12-05T02:00+05:30")[0], "2026-12-04")

    def test_time_without_offset_is_read_as_sri_lanka_time(self):
        self.assertEqual(self.target("2026-12-05T02:00")[0], "2026-12-04")

    def test_summary4_sent_on_the_5th(self):
        self.assertEqual(self.target("2026-12-05T15:30+05:30", "/summary4", day=4), ("2026-12-04", None))

    def test_summary4_before_the_4th_is_last_month(self):
        date, note = self.target("2026-12-02T15:30+05:30", "/summary4", day=4)
        self.assertEqual(date, "2026-11-04")
        self.assertIn("previous month", note)

    # ---- the owner's timeline ----
    def test_the_whole_timeline(self):
        """A, B → /summary4; C → /summary; D → /summary4 redo; E → /summary.
        The first two are done; the redo must take D only (replacing the 4th) and the last
        /summary E only (added to today)."""
        self.day("2026-12-05", [post(1), post(2), self.cmd(3, "2026-12-05T15:00+05:30", "/summary4", day=4),
                                post(4), self.cmd(5, "2026-12-05T15:10+05:30"),
                                post(6), self.cmd(7, "2026-12-05T15:20+05:30", "/summary4 redo", day=4, redo=True),
                                post(8), self.cmd(9, "2026-12-05T15:30+05:30")])
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps({"messageIds": [1, 2], "commands": [3]}))
        (self.root / "broker" / "2026-12-05.json").write_text(json.dumps({"messageIds": [4], "commands": [5]}))
        redo, today = broker_pending.pending()
        self.assertEqual((redo["date"], redo["redo"], redo["redoFrom"], redo["messageIds"]), ("2026-12-04", True, None, [6]))
        self.assertEqual((today["date"], today["redo"], today["messageIds"]), ("2026-12-05", False, [8]))

    # ---- the same command twice ----
    def commands_after(self, *items):
        self.day("2026-12-05", [post(1)] + list(items))
        return broker_pending.pending()

    def test_summary_twice_with_nothing_between_counts_once(self):
        first, second = self.commands_after(self.cmd(10, "2026-12-05T15:00+05:30"), self.cmd(11, "2026-12-05T15:05+05:30"))
        self.assertEqual(first["messageIds"], [1])
        self.assertIsNone(first["duplicateOf"])
        self.assertEqual((second["duplicateOf"], second["messageIds"]), (10, []))

    def test_summary_twice_with_a_post_between_both_count(self):
        first, second = self.commands_after(self.cmd(10, "2026-12-05T15:00+05:30"), post(11),
                                            self.cmd(12, "2026-12-05T15:05+05:30"))
        self.assertIsNone(second["duplicateOf"])
        self.assertEqual(second["messageIds"], [11])

    def test_redo_twice_is_one_rewrite(self):
        (self.root / "broker" / "2026-12-04.json").write_text(json.dumps({"messageIds": [1], "commands": [3]}))
        (self.root / "inbox" / "summary_commands.json").parent.mkdir(parents=True, exist_ok=True)
        self.day("2026-12-05", [post(1), self.cmd(3, "2026-12-05T15:00+05:30", "/summary4", day=4),
                                self.cmd(10, "2026-12-05T15:10+05:30", "/summary4 redo", day=4, redo=True),
                                self.cmd(11, "2026-12-05T15:11+05:30", "/summary4 redo", day=4, redo=True)])
        first, second = broker_pending.pending()
        self.assertEqual((first["redoFrom"], first["messageIds"]), ("summary", [1]))
        self.assertEqual((second["duplicateOf"], second["messageIds"]), (10, []))

    def test_summary4_then_redo_are_different_commands(self):
        first, second = self.commands_after(self.cmd(10, "2026-12-05T15:00+05:30", "/summary4", day=4),
                                            self.cmd(11, "2026-12-05T15:05+05:30", "/summary4 redo", day=4, redo=True))
        self.assertIsNone(second["duplicateOf"])

    def test_text_output_for_a_repeat(self):
        self.commands_after(self.cmd(10, "2026-12-05T15:00+05:30"), self.cmd(11, "2026-12-05T15:05+05:30"))
        sys.argv = ["broker_pending.py", "--text"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            broker_pending.main()
        self.assertIn("repeats message 10 with no posts between them", out.getvalue())
