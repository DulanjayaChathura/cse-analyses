"""Tests for saving a research request when another run saves the queue at the same moment
(scripts/research_request.py merge-queue and unsaved). On 11 Dec 2026 /redo HHL full and
/redo RHL full were lost this way: their runs clashed with research runs marking HNB and WATA done,
gave up silently, and still said "started". Telegram is replaced by a recorder; files go to a
temporary folder.

Run:  python -m unittest discover -s tests
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import research_request as rr  # noqa: E402


def req(rid, ticker, status="pending", command=None):
    return {"id": rid, "ticker": ticker, "mode": "redo-full", "status": status,
            "command": f"/redo {ticker} full" if command is None else command}


# main, after research runs finished HNB and WATA; this run had queued RHL on the older copy
THEIRS = {"requests": [req("1-HNB", "HNB.N0000", "done"), req("2-WATA", "WATA.N0000", "done")]}
OURS = {"requests": [req("1-HNB", "HNB.N0000"), req("2-WATA", "WATA.N0000"), req("3-RHL", "RHL.N0000")]}


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saved = rr.REQUESTS, rr.say
        rr.REQUESTS = Path(self.tmp.name) / "requests.json"
        self.said = []
        rr.say = lambda text, reply_to=None: self.said.append((text, reply_to))
        self.addCleanup(self.restore)

    def restore(self):
        rr.REQUESTS, rr.say = self.saved

    def write(self, name, data):
        p = Path(self.tmp.name) / name
        p.write_text(json.dumps(data))
        return str(p)

    def test_merge_keeps_mains_copy_and_adds_ours(self):
        merged, added = rr.merge_queue(THEIRS, OURS)
        self.assertEqual([(r["id"], r["status"]) for r in merged["requests"]],
                         [("1-HNB", "done"), ("2-WATA", "done"), ("3-RHL", "pending")])
        self.assertEqual([r["id"] for r in added], ["3-RHL"])

    def test_merge_with_nothing_new(self):
        merged, added = rr.merge_queue(THEIRS, THEIRS)
        self.assertEqual((merged, added), (THEIRS, []))
        self.assertEqual(rr.merge_queue({"requests": []}, {})[0], {"requests": []})

    def test_merge_queue_command_writes_the_queue(self):
        sys.argv = ["research_request.py", "merge-queue", self.write("theirs.json", THEIRS), self.write("ours.json", OURS)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rr.main(), 0)
        self.assertIn("1 new request(s)", out.getvalue())
        self.assertEqual([r["id"] for r in json.loads(rr.REQUESTS.read_text())["requests"]], ["1-HNB", "2-WATA", "3-RHL"])

    def test_unsaved_tells_the_channel_what_to_send_again(self):
        lost = rr.unsaved(OURS, THEIRS, "714")
        self.assertEqual([r["id"] for r in lost], ["3-RHL"])
        [(text, reply_to)] = self.said
        self.assertEqual(reply_to, "714")
        self.assertIn("Couldn't save the request for RHL.N0000", text)
        self.assertIn("ignore the ⏳ above", text)
        self.assertIn("<code>/redo RHL.N0000 full</code>", text)

    def test_unsaved_says_nothing_when_all_were_saved(self):
        self.assertEqual(rr.unsaved(THEIRS, THEIRS), [])
        self.assertEqual(rr.unsaved({"requests": [req("9-X", "X.N0000", "done")]}, THEIRS), [])
        self.assertEqual(self.said, [])

    def test_unsaved_command_compares_with_the_saved_queue(self):
        rr.REQUESTS.write_text(json.dumps(THEIRS))
        sys.argv = ["research_request.py", "unsaved", self.write("ours.json", {"requests": [req("3-RHL", "RHL.N0000", command="")]}), ""]
        self.assertEqual(rr.main(), 0)
        [(text, reply_to)] = self.said
        self.assertIsNone(reply_to)
        self.assertTrue(text.endswith("Send it again."))


if __name__ == "__main__":
    unittest.main()


class OneTryTest(unittest.TestCase):
    """Each Claude research run gets one try (owner's request, 20 Dec 2026): seven first analyses
    stayed pending after their runs hit the usage limit, and every later run tried them again."""

    NOW = rr.datetime.datetime(2026, 12, 20, 12, 0, tzinfo=rr.datetime.timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.said, self.removed = [], []
        patches = [mock.patch.object(rr, "REQUESTS", Path(self.tmp.name) / "requests.json"),
                   mock.patch.object(rr, "say", lambda text, reply_to=None: self.said.append((text, reply_to))),
                   mock.patch.object(rr, "now", lambda: self.NOW),
                   mock.patch.object(rr, "remove_reports", lambda ticker=None: self.removed.append(ticker))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def queue(self, *reqs):
        rr.REQUESTS.write_text(json.dumps({"requests": list(reqs)}))

    def req(self, rid, hours_ago, status="pending", started=True, **kw):
        t = (self.NOW - rr.datetime.timedelta(hours=hours_ago)).isoformat()
        r = {"id": rid, "ticker": f"{rid}.N0000", "name": rid, "mode": "add", "status": status,
             "command": f"/add {rid}", "requestedAt": t, "messageId": "5", **kw}
        if started:
            r["startedAt"] = t
        return r

    def statuses(self):
        return {r["id"]: r["status"] for r in json.loads(rr.REQUESTS.read_text())["requests"]}

    def test_a_run_that_never_finished_is_failed_once_with_a_message(self):
        self.queue(self.req("CABO", 7), self.req("NHL", 2), self.req("DIAL", 30, status="done"),
                   self.req("OLD", 8, started=False))                       # queued before startedAt existed
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sorted(rr.mark_stale()), ["CABO", "OLD"])
        self.assertEqual(self.statuses(), {"CABO": "failed", "NHL": "pending", "DIAL": "done", "OLD": "failed"})
        text, reply_to = self.said[0]
        text = rr.html.unescape(text)                                          # as Telegram shows it
        self.assertIn("first analysis didn't finish", text)
        self.assertIn("usage limit", text)
        self.assertIn("Send /add CABO to try again", text)
        self.assertEqual(reply_to, "5")
        self.assertEqual(self.removed, ["CABO.N0000", "OLD.N0000"])          # their PDFs go too
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rr.mark_stale(), [])                             # nothing to do twice

    def test_list_shows_only_this_runs_requests(self):
        self.queue(self.req("CABO", 7), self.req("NHL", 2), self.req("KPHL", 0.1))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rr.list_pending(["KPHL"])
        self.assertIn("KPHL.N0000", out.getvalue())
        self.assertNotIn("NHL.N0000", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rr.list_pending()                                                 # no ids: the last 6 hours only
        self.assertIn("NHL.N0000", out.getvalue())
        self.assertNotIn("CABO.N0000", out.getvalue())

    def test_command_line(self):
        self.queue(self.req("CABO", 7), self.req("KPHL", 0.1))
        for argv, expect in ((["list", "--ids", "KPHL"], "KPHL.N0000"), (["stale"], "Marked 1 unfinished")):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["research_request.py", *argv]), contextlib.redirect_stdout(out):
                self.assertEqual(rr.main(), 0)
            self.assertIn(expect, out.getvalue())
        self.assertEqual(self.statuses()["CABO"], "failed")

    def test_check_fails_stale_requests_and_passes_only_its_own_ids(self):
        self.queue(self.req("CABO", 7))
        outputs = {}
        with mock.patch.object(rr, "resolve", lambda code: (code + ".N0000", code)), \
                mock.patch.object(rr, "handle_code", lambda verb, code, *a: (True, f"new-{code}") if code != "BAD" else (False, None)), \
                mock.patch.object(rr, "output", lambda **kw: outputs.update(kw)), contextlib.redirect_stdout(io.StringIO()):
            rr.check("/add NAMU BAD KPHL")
        self.assertEqual(outputs, {"start": "true", "request": "new-NAMU new-KPHL"})
        self.assertEqual(self.statuses()["CABO"], "failed")
        with mock.patch.object(rr, "handle_code", lambda *a: (False, None)), \
                mock.patch.object(rr, "output", lambda **kw: outputs.update(kw)), contextlib.redirect_stdout(io.StringIO()):
            rr.check("/add BAD")
        self.assertEqual(outputs["start"], "false")
