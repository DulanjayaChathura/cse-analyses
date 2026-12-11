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
