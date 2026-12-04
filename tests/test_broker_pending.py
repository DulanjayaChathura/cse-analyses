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
