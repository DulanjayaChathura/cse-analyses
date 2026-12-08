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

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._saved = (broker_pending.ROOT, broker_pending.DONE)
        broker_pending.ROOT = Path(self.tmp.name)
        broker_pending.DONE = broker_pending.ROOT / "inbox" / "summary_commands.json"

    def tearDown(self):
        broker_pending.ROOT, broker_pending.DONE = self._saved
        self.tmp.cleanup()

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
        saved = (broker_pending.ROOT,)  # noqa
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


class EveryPostTest(RedoTest):
    """Fix 5: every post a summary command was given ends up in its day's summary, or is
    offered again with the next command; downloaded links are named in coverage."""

    def done(self, cid, date, n):
        sys.argv = ["broker_pending.py", "--done", str(cid), date, str(n)]
        with contextlib.redirect_stdout(io.StringIO()):
            broker_pending.main()

    def summary_file(self, date, ids, commands=()):
        (self.root / "broker" / f"{date}.json").write_text(json.dumps(
            {"schemaVersion": 2, "date": date, "messageIds": ids, "commands": list(commands),
             "coverage": [{"post": i, "kind": "text", "title": "t", "items": [{"item": "x", "status": "included"}]}
                          for i in ids]}))

    def given_three_summarised_two(self):
        """Posts 1–3 given to /summary 4 on 5 Dec; the summary has only 1 and 2."""
        self.day("2026-12-05", [post(1), post(2), post(3), self.cmd(4, "2026-12-05T15:00+05:30")])
        self.done(4, "2026-12-05", 3)
        self.summary_file("2026-12-05", [1, 2], [4])

    def log(self):
        return json.loads(broker_pending.DONE.read_text())

    def test_done_records_the_posts_it_was_given(self):
        self.given_three_summarised_two()
        self.assertEqual(self.log()["done"]["4"]["messageIds"], [1, 2, 3])
        self.assertNotIn("redo", self.log()["done"]["4"])

    def test_done_after_the_summary_file_is_written(self):
        """The real order: the summary run writes broker/<date>.json (listing the command) first,
        then runs --done. The posts must still be recorded (7 Dec saved only the count)."""
        self.day("2026-12-05", [post(1), post(2), post(3), self.cmd(4, "2026-12-05T15:00+05:30")])
        self.summary_file("2026-12-05", [1, 2, 3], [4])
        self.done(4, "2026-12-05", 3)
        self.assertEqual(self.log()["done"]["4"]["messageIds"], [1, 2, 3])

    def test_done_records_a_redo(self):
        self.day("2026-12-05", [post(1), self.cmd(4, "2026-12-05T15:00+05:30", "/summary4 redo", day=4, redo=True)])
        self.done(4, "2026-12-04", 1)
        self.assertEqual(self.log()["done"]["4"], dict(self.log()["done"]["4"], messageIds=[1], redo=True))

    def test_done_for_an_unknown_command_records_no_posts(self):
        self.day("2026-12-05", [post(1)])
        self.done(99, "none", 0)
        self.assertNotIn("messageIds", self.log()["done"]["99"])

    def test_missed_is_given_minus_contained(self):
        self.given_three_summarised_two()
        self.assertEqual(broker_pending.missed_by_date(), {"2026-12-05": [3]})
        self.assertEqual(broker_pending.pending(), [])        # nothing asked for, nothing started

    def test_next_summary_with_nothing_new_picks_them_up(self):
        self.given_three_summarised_two()
        self.day("2026-12-05", [post(1), post(2), post(3), self.cmd(4, "2026-12-05T15:00+05:30"),
                                self.cmd(5, "2026-12-05T15:05+05:30")])
        earlier, again = broker_pending.pending()
        self.assertEqual((earlier["missedEarlier"], earlier["date"], earlier["messageIds"], earlier["commandId"]),
                         (True, "2026-12-05", [3], None))
        self.assertIsNone(again["duplicateOf"])               # not ignored: something is missed
        self.assertEqual(again["messageIds"], [])

    def test_missed_posts_go_to_their_own_day(self):
        self.given_three_summarised_two()
        self.day("2026-12-06", [post(10, text="new"), self.cmd(11, "2026-12-06T15:00+05:30")])
        earlier, today = broker_pending.pending()
        self.assertEqual((earlier["date"], earlier["messageIds"]), ("2026-12-05", [3]))
        self.assertEqual((today["date"], today["messageIds"]), ("2026-12-06", [10]))

    def test_once_added_they_are_no_longer_missed(self):
        self.given_three_summarised_two()
        self.summary_file("2026-12-05", [1, 2, 3], [4])
        self.assertEqual(broker_pending.missed_by_date(), {})

    def test_a_redo_of_the_day_takes_the_missed_posts_too(self):
        self.given_three_summarised_two()
        self.day("2026-12-06", [self.cmd(11, "2026-12-06T15:00+05:30", "/summary5 redo", day=5, redo=True)])
        [redo] = broker_pending.pending()                      # no separate "left out earlier" entry
        self.assertEqual((redo["redoFrom"], redo["messageIds"]), ("summary", [1, 2, 3]))

    def test_latest_redo_starts_the_day_again(self):
        self.given_three_summarised_two()
        self.day("2026-12-06", [post(7), self.cmd(8, "2026-12-06T15:00+05:30", "/summary5 redo", day=5, redo=True)])
        self.done(8, "2026-12-05", 1)
        self.summary_file("2026-12-05", [7], [8])
        self.assertEqual(broker_pending.given("2026-12-05"), {7: 8})
        self.assertEqual(broker_pending.missed_by_date(), {})

    def test_commands_done_before_this_change_are_ignored(self):
        self.day("2026-12-05", [post(1), self.cmd(4, "2026-12-05T15:00+05:30")])
        broker_pending.DONE.parent.mkdir(parents=True, exist_ok=True)
        broker_pending.DONE.write_text(json.dumps({"done": {"4": {"date": "2026-12-05", "posts": 1}}}))
        self.assertEqual(broker_pending.missed_by_date(), {})

    def test_text_output(self):
        self.given_three_summarised_two()
        saved = {"url": "https://broker.lk/daily.pdf", "status": "saved", "file": "files/links/1.pdf"}
        self.day("2026-12-05", [post(1), post(2), post(3), self.cmd(4, "2026-12-05T15:00+05:30"),
                                post(6, links=[saved]), self.cmd(7, "2026-12-05T15:05+05:30")])
        sys.argv = ["broker_pending.py", "--text"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            broker_pending.main()
        text = out.getvalue()
        self.assertIn("LEFT OUT EARLIER → broker/2026-12-05.json: 1 post(s) [3]", text)
        self.assertIn("name it as the `source` of a coverage item", text)
        self.assertIn("--still-missing <date> <post ids>", text)

    # ---- the checklist ----
    def test_checklist_fails_on_a_missing_post(self):
        self.given_three_summarised_two()
        day = json.loads((self.root / "broker" / "2026-12-05.json").read_text())
        [problem] = validate_broker.problems(day, {})
        self.assertIn("posts [3] were given", problem)
        self.assertIn("--still-missing 2026-12-05 3", problem)

    def test_checklist_counts_commands_still_being_worked_on(self):
        self.day("2026-12-05", [post(1), post(2), self.cmd(4, "2026-12-05T15:00+05:30")])
        self.summary_file("2026-12-05", [1], [4])
        [problem] = validate_broker.problems(json.loads((self.root / "broker" / "2026-12-05.json").read_text()), {})
        self.assertIn("posts [2]", problem)

    def test_reported_posts_pass_until_the_next_command(self):
        self.given_three_summarised_two()
        with contextlib.redirect_stdout(io.StringIO()):
            broker_pending.still_missing("2026-12-05", [3])
        day = json.loads((self.root / "broker" / "2026-12-05.json").read_text())
        self.assertEqual(validate_broker.problems(day, {}), [])
        self.day("2026-12-05", [post(1), post(2), post(3), self.cmd(4, "2026-12-05T15:00+05:30"),
                                self.cmd(5, "2026-12-05T16:00+05:30")])
        self.assertEqual(len(validate_broker.problems(day, {})), 1)   # the next command tries again

    def test_downloaded_link_must_be_a_source(self):
        link = {"url": "https://broker.lk/daily.pdf", "status": "saved", "file": "files/links/1.pdf"}
        posts = {5: dict(post(5, [], [link]), folder="2026-12-04")}
        day = {"schemaVersion": 2, "date": "2026-12-04", "messageIds": [5],
               "coverage": [{"post": 5, "kind": "pdf", "title": "t", "items": [{"item": "x", "status": "included"}]}]}
        [problem] = validate_broker.problems(day, posts)
        self.assertIn("isn't named as the `source`", problem)
        day["coverage"][0]["items"][0]["source"] = "https://broker.lk/daily.pdf"
        self.assertEqual(validate_broker.problems(day, posts), [])
        day["coverage"][0]["items"] = [{"item": "x", "status": "left-out", "reason": "only a reference",
                                        "source": "inbox/2026-12-04/files/links/1.pdf"}]
        self.assertEqual(validate_broker.problems(day, posts), [])

    def test_social_links_need_no_source(self):
        posts = {5: post(5, [], [SOCIAL_LINK])}
        day = {"schemaVersion": 2, "date": "2026-12-04", "messageIds": [5],
               "coverage": [{"post": 5, "kind": "text", "title": "t", "items": [
                   {"item": "youtube.com clip", "status": "left-out", "reason": "social media"}]}]}
        self.assertEqual(validate_broker.problems(day, posts), [])

    # ---- the message ----
    def test_message_lists_each_post_with_a_link(self):
        import os
        import telegram
        sent = []
        saved = (telegram.configured, telegram.send, os.environ.get("TELEGRAM_CHAT_ID"))
        telegram.configured, telegram.send = (lambda: True), sent.append
        os.environ["TELEGRAM_CHAT_ID"] = "-1001234"
        try:
            self.day("2026-12-05", [
                dict(post(1, [{"kind": "photo", "status": "saved"}], text="HNB Daily Market Update for the CSE today " * 3),
                     time="2026-12-05T14:12+05:30"),
                dict(post(2, text="<b>x</b>"), files=["files/a.pdf", "files/b.jpg"]),
                dict(post(3, links=[SAVED_LINK], text="")),
                self.cmd(4, "2026-12-05T15:00+05:30")])
            with contextlib.redirect_stdout(io.StringIO()):
                broker_pending.still_missing("2026-12-05", [1, 2, 3, 99])
        finally:
            telegram.configured, telegram.send = saved[0], saved[1]
            os.environ.pop("TELEGRAM_CHAT_ID") if saved[2] is None else os.environ.update(TELEGRAM_CHAT_ID=saved[2])
        [msg] = sent
        lines = msg.split("\n")
        self.assertEqual(lines[0], "⚠️ The 5 Dec summary is published without 4 posts I couldn't fit in after 3 tries:")
        self.assertTrue(lines[1].startswith("🖼 Photo, 5 Dec 11:42: “HNB Daily Market Update for the CSE…”"))
        self.assertTrue(lines[1].endswith('<a href="https://t.me/c/1234/1">open post</a>'))
        self.assertIn("📄 Document + 1 more", lines[2])
        self.assertIn("&lt;b&gt;", lines[2])
        self.assertTrue(lines[3].startswith("🔗 Link, 4 Dec"))
        self.assertEqual(lines[4], "📎 Post 99")
        self.assertEqual(lines[5], "They'll be added with your next /summary.")
        self.assertEqual(broker_pending.excused(), {1, 2, 3, 99})

    def test_message_without_telegram_is_printed(self):
        import telegram
        saved = telegram.configured
        telegram.configured = lambda: False
        try:
            self.day("2026-12-05", [post(1, text=""), self.cmd(4, "2026-12-05T15:00+05:30")])
            sys.argv = ["broker_pending.py", "--still-missing", "2026-12-05", "1"]
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(broker_pending.main(), 0)
        finally:
            telegram.configured = saved
        self.assertIn("without 1 post I", out.getvalue())
        self.assertIn("💬 Message, 4 Dec 07:30", out.getvalue())

    def test_telegram_failure_is_only_printed(self):
        import telegram
        saved = (telegram.configured, telegram.send)
        telegram.configured = lambda: True

        def boom(text):
            raise RuntimeError("down")
        telegram.send = boom
        try:
            self.day("2026-12-05", [post(1), self.cmd(4, "2026-12-05T15:00+05:30")])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                broker_pending.still_missing("2026-12-05", [1])
        finally:
            telegram.configured, telegram.send = saved
        self.assertIn("Telegram message failed: down", out.getvalue())



class DeletedCommandTest(RedoTest):
    """A summary command deleted in the channel (marked "deleted" by broker_gate.py) no longer
    splits the posts. The owner's three cases, with A = an earlier /summary, posts 2 and 3,
    B = the second /summary (already summarised them), post 5, then C."""

    done = EveryPostTest.done
    summary_file = EveryPostTest.summary_file

    def case(self, c_text="/summary", redo=False, delete_b=False):
        self.day("2026-12-05", [self.cmd(1, "2026-12-04T20:00+05:30"), post(2), post(3),
                                self.cmd(4, "2026-12-05T15:00+05:30"), post(5),
                                self.cmd(6, "2026-12-05T16:00+05:30", c_text, redo=redo)])
        self.done(1, "2026-12-04", 0)
        self.done(4, "2026-12-05", 2)
        self.summary_file("2026-12-05", [2, 3], [4])
        if delete_b:
            self.assertTrue(broker_pending.mark_deleted(4))
        [c] = [r for r in broker_pending.pending() if r["commandId"] == 6]
        return c

    def test_plain_summary_adds_post_5(self):
        c = self.case()
        self.assertEqual((c["messageIds"], c["redo"]), ([5], False))   # 2 and 3 are already in, 5 is added

    def test_redo_after_post_5_takes_only_post_5(self):
        c = self.case("/summary redo", redo=True)
        self.assertEqual(c["messageIds"], [5])

    def test_redo_after_deleting_b_takes_2_3_and_5(self):
        c = self.case("/summary redo", redo=True, delete_b=True)
        self.assertEqual((c["messageIds"], c["afterCommandId"]), ([2, 3, 5], 1))

    def test_plain_summary_after_deleting_b_still_adds_only_post_5(self):
        c = self.case(delete_b=True)
        self.assertEqual(c["messageIds"], [5])

    def test_redo_never_takes_another_days_posts(self):
        self.day("2026-12-05", [post(2), self.cmd(4, "2026-12-04T23:00+05:30"), post(5),
                                self.cmd(6, "2026-12-05T16:00+05:30", "/summary redo", redo=True)])
        self.done(4, "2026-12-04", 1)
        self.summary_file("2026-12-04", [2], [4])
        broker_pending.mark_deleted(4)
        [c] = broker_pending.pending()
        self.assertEqual(c["messageIds"], [5])                        # post 2 is the 4th's

    def test_deleted_messages_are_not_loaded(self):
        self.day("2026-12-05", [post(2), dict(post(3), deleted=True)])
        self.assertEqual([m["id"] for m in broker_pending.load_messages()], [2])

    def test_marking_an_unknown_message(self):
        self.day("2026-12-05", [post(2)])
        self.assertFalse(broker_pending.mark_deleted(99))
