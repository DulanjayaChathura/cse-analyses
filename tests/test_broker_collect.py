"""Tests for scripts/broker_collect.py: every attachment is recorded, each file and link gets
3 tries, and the owner's replies to the site's messages aren't saved as broker posts.

Nothing real is contacted: Telegram's API and every download are replaced by stand-ins, the
pauses between tries are set to zero, and files go to a temporary folder.

Run:  python -m unittest discover tests
"""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import broker_collect as bc   # noqa: E402
import telegram               # noqa: E402

MB = 1024 * 1024


class FakeResponse(io.BytesIO):
    """What urllib.request.urlopen returns, for a download that works."""
    def __init__(self, data=b"%PDF-1.4 test", url="https://example.lk/a.pdf", ctype="application/pdf"):
        super().__init__(data)
        self._url, self.headers = url, {"Content-Type": ctype}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Telegram:
    """Stand-in for Telegram's bot API: getFile answers from `files`; getUpdates from `updates`."""
    def __init__(self, files=None, updates=None):
        self.files, self.updates, self.calls = files or {}, updates or [], []
        self.later = []        # answers to give first, one per getUpdates, before `updates`

    def __call__(self, method, params=None, retries=2):
        self.calls.append((method, dict(params or {})))
        if method == "getFile":
            f = self.files.get(params["file_id"])
            if isinstance(f, Exception):
                raise f
            return f
        if method == "getUpdates":
            return self.later.pop(0) if self.later else self.updates
        return {}


class Downloads:
    """Stand-in for urlopen: each url answers from a list of outcomes, one per try
    (an Exception is raised, anything else is returned as a working download)."""
    def __init__(self, plan=None, default=None):
        self.plan, self.default, self.seen = plan or {}, default, []

    def __call__(self, req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        self.seen.append(url)
        for key, outcomes in self.plan.items():
            if key in url and outcomes:
                out = outcomes.pop(0)
                if isinstance(out, Exception):
                    raise out
                return out
        if self.default is not None:
            return self.default()
        return FakeResponse()


def channel_post(mid, text="", **extra):
    return {"message_id": mid, "date": 1764850000, "chat": {"id": -100}, "text": text, **extra}


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.day_dir = Path(self.tmp.name) / "inbox" / "2026-12-04"
        self._saved = (bc.RETRY_WAITS, bc.INBOX, bc.LAST_ID, telegram.call, telegram.configured, dict(os.environ), list(sys.argv))
        bc.RETRY_WAITS = (0, 0)
        bc.INBOX = Path(self.tmp.name) / "inbox"
        bc.LAST_ID = bc.INBOX / "last_update_id.txt"
        os.environ.update({"TELEGRAM_BOT_TOKEN": "bot", "TELEGRAM_CHAT_ID": "-100"})
        self.tg = Telegram()
        telegram.call = self.tg
        telegram.configured = lambda: True
        self.sleeps = mock.patch.object(bc.time, "sleep")
        self.sleeps.start()

    def tearDown(self):
        self.sleeps.stop()
        (bc.RETRY_WAITS, bc.INBOX, bc.LAST_ID, telegram.call, telegram.configured, env, argv) = self._saved
        os.environ.clear()
        os.environ.update(env)
        sys.argv[:] = argv
        self.tmp.cleanup()

    def attach(self, post, downloads=None):
        with mock.patch.object(bc.urllib.request, "urlopen", downloads or Downloads()):
            return bc.attachments_of(post, self.day_dir)

    # ---- photos and documents ----
    def test_photo_saved_biggest_size(self):
        self.tg.files = {"big": {"file_path": "photos/x.jpg", "file_size": 2 * MB}}
        post = channel_post(612, photo=[{"file_id": "small", "width": 90, "height": 90},
                                        {"file_id": "big", "width": 1280, "height": 960, "file_size": 2 * MB}])
        files, atts = self.attach(post)
        self.assertEqual(files, ["files/612.jpg"])
        self.assertEqual(atts, [{"kind": "photo", "name": None, "fileId": "big", "size": 2 * MB,
                                 "status": "saved", "file": "files/612.jpg", "tries": 1}])
        self.assertTrue((self.day_dir / "files" / "612.jpg").exists())

    def test_document_saved_with_its_name(self):
        self.tg.files = {"doc": {"file_path": "documents/q3.pdf", "file_size": MB}}
        files, atts = self.attach(channel_post(613, document={"file_id": "doc", "file_name": "Q3.pdf", "file_size": MB}))
        self.assertEqual(files, ["files/613-Q3.pdf"])
        self.assertEqual(atts[0]["status"], "saved")
        self.assertEqual(atts[0]["name"], "Q3.pdf")

    def test_over_20mb_not_tried_and_failed(self):
        files, atts = self.attach(channel_post(614, document={"file_id": "ar", "file_name": "AR.pdf", "file_size": 31 * MB}))
        self.assertEqual(files, [])
        self.assertEqual(atts[0]["status"], "failed")
        self.assertIn("larger than 20 MB", atts[0]["reason"])
        self.assertEqual(atts[0]["tries"], 0)
        self.assertEqual(self.tg.calls, [])          # never asked Telegram for it

    def test_too_big_found_by_telegram_is_not_retried(self):
        self.tg.files = {"ar": {"file_path": "documents/ar.pdf", "file_size": 25 * MB}}
        files, atts = self.attach(channel_post(615, document={"file_id": "ar", "file_name": "AR.pdf"}))
        self.assertEqual(atts[0]["status"], "failed")
        self.assertEqual(atts[0]["tries"], 1)

    def test_fails_once_then_works_on_the_second_try(self):
        self.tg.files = {"p": {"file_path": "photos/p.jpg"}}
        dl = Downloads({"photos/p.jpg": [TimeoutError("timed out")]})
        files, atts = self.attach(channel_post(616, photo=[{"file_id": "p", "width": 1, "height": 1}]), dl)
        self.assertEqual(files, ["files/616.jpg"])
        self.assertEqual((atts[0]["status"], atts[0]["tries"]), ("saved", 2))
        bc.time.sleep.assert_called_once_with(0)

    def test_fails_three_times_then_recorded_failed(self):
        self.tg.files = {"p": {"file_path": "photos/p.jpg"}}
        dl = Downloads({"photos/p.jpg": [TimeoutError("timed out")] * 3})
        files, atts = self.attach(channel_post(617, photo=[{"file_id": "p", "width": 1, "height": 1}]), dl)
        self.assertEqual(files, [])
        self.assertEqual(atts[0]["status"], "failed")
        self.assertEqual(atts[0]["tries"], 3)
        self.assertEqual(atts[0]["reason"], "timed out")
        self.assertEqual(len(dl.seen), 3)

    def test_telegram_gives_no_address(self):
        self.tg.files = {"p": None}
        files, atts = self.attach(channel_post(618, photo=[{"file_id": "p", "width": 1, "height": 1}]))
        self.assertEqual(atts[0]["status"], "failed")
        self.assertIn("download address", atts[0]["reason"])
        self.assertEqual(atts[0]["tries"], 3)

    def test_telegram_errors(self):
        self.tg.files = {"p": RuntimeError("Bad Gateway")}
        files, atts = self.attach(channel_post(619, photo=[{"file_id": "p", "width": 1, "height": 1}]))
        self.assertEqual(atts[0]["status"], "failed")
        self.assertIn("Telegram didn't answer", atts[0]["reason"])

    # ---- things the summary can't read ----
    def test_video_voice_audio_not_downloaded(self):
        post = channel_post(620, video={"file_id": "v", "file_size": 5 * MB}, voice={"file_id": "vo"},
                            audio={"file_id": "au", "file_name": "call.mp3"}, video_note={"file_id": "vn"})
        files, atts = self.attach(post)
        self.assertEqual(files, [])
        self.assertEqual({a["kind"] for a in atts}, {"video", "voice", "audio", "video_note"})
        self.assertTrue(all(a["status"] == "not-saved" for a in atts))
        self.assertEqual(self.tg.calls, [])

    def test_gif_recorded_once_not_as_a_document(self):
        post = channel_post(621, animation={"file_id": "g"}, document={"file_id": "g", "file_name": "x.gif.mp4"})
        files, atts = self.attach(post)
        self.assertEqual([a["kind"] for a in atts], ["animation"])

    # ---- links ----
    def test_link_fails_twice_then_saved(self):
        entry = {"id": 630, "text": "Report https://broker.lk/daily.pdf"}
        dl = Downloads({"broker.lk": [TimeoutError("timed out"), TimeoutError("timed out")]},
                       default=lambda: FakeResponse(url="https://broker.lk/daily.pdf"))
        with mock.patch.object(bc.urllib.request, "urlopen", dl):
            bc.fetch_links(entry, None, self.day_dir)
        link = entry["links"][0]
        self.assertEqual((link["status"], link["tries"], link["type"]), ("saved", 3, "pdf"))

    def test_link_fails_three_times(self):
        entry = {"id": 631, "text": "See https://cbsl.gov.lk/press.pdf"}
        dl = Downloads({"cbsl.gov.lk": [TimeoutError("timed out")] * 3})
        with mock.patch.object(bc.urllib.request, "urlopen", dl):
            bc.fetch_links(entry, None, self.day_dir)
        self.assertEqual((entry["links"][0]["status"], entry["links"][0]["tries"]), ("failed", 3))

    def test_social_link_skipped_without_trying(self):
        entry = {"id": 632, "text": "Video https://youtu.be/abc"}
        dl = Downloads()
        with mock.patch.object(bc.urllib.request, "urlopen", dl):
            bc.fetch_links(entry, None, self.day_dir)
        self.assertEqual(entry["links"][0]["status"], "skipped")
        self.assertNotIn("tries", entry["links"][0])
        self.assertEqual(dl.seen, [])

    def test_link_over_20mb_not_retried(self):
        entry = {"id": 633, "text": "Big https://broker.lk/huge.pdf"}
        dl = Downloads(default=lambda: FakeResponse(data=b"%PDF" + b"0" * (bc.MAX_FILE + 1)))
        with mock.patch.object(bc.urllib.request, "urlopen", dl):
            bc.fetch_links(entry, None, self.day_dir)
        self.assertEqual((entry["links"][0]["status"], entry["links"][0]["tries"]), ("failed", 1))

    # ---- the whole run ----
    def run_main(self, updates, files=None, downloads=None, args=()):
        self.tg.updates, self.tg.files = updates, files or {}
        sys.argv = ["broker_collect.py", *args]
        with mock.patch.object(bc.urllib.request, "urlopen", downloads or Downloads()), \
             mock.patch.object(bc.cse, "today_colombo", return_value="2026-12-04"):
            self.assertEqual(bc.main(), 0)
        path = bc.INBOX / "2026-12-04" / "messages.json"
        return {m["id"]: m for m in json.loads(path.read_text())["messages"]} if path.exists() else {}

    def test_main_records_attachments_and_skips_replies_to_the_site(self):
        updates = [
            {"update_id": 1, "channel_post": channel_post(700, "", caption="Q3 results",
                                                          document={"file_id": "d", "file_name": "Q3.pdf", "file_size": MB})},
            {"update_id": 2, "channel_post": channel_post(701, "", caption="Annual report",
                                                          document={"file_id": "a", "file_name": "AR.pdf", "file_size": 30 * MB})},
            {"update_id": 3, "channel_post": channel_post(702, "yes", reply_to_message={
                "message_id": 690, "text": "⚠️ These failed to download after 3 tries…\nReply yes to build the summary without them."})},
            {"update_id": 4, "channel_post": channel_post(703, "/summary")},
            {"update_id": 5, "channel_post": channel_post(704, "Plain news, no files")},
        ]
        saved = self.run_main(updates, files={"d": {"file_path": "documents/q3.pdf"}})
        self.assertEqual(sorted(saved), [700, 701, 703, 704])          # the "yes" reply isn't a broker post
        self.assertEqual(saved[700]["attachments"][0]["status"], "saved")
        self.assertEqual(saved[701]["attachments"][0]["status"], "failed")
        self.assertEqual(saved[701]["files"], [])
        self.assertEqual(saved[703]["command"], {"day": None})
        self.assertNotIn("attachments", saved[704])
        self.assertEqual(bc.LAST_ID.read_text().strip(), "5")

    def test_main_command_with_an_attachment_is_not_a_command(self):
        updates = [{"update_id": 9, "channel_post": channel_post(710, "", caption="/summary",
                                                                 video={"file_id": "v"})}]
        saved = self.run_main(updates)
        self.assertNotIn("command", saved[710])

    # ---- --expect: the /summary that started the run, when Telegram is slow to hand it over ----
    NEWS = {"update_id": 20, "channel_post": channel_post(1041, "Market news")}
    ASKED = {"update_id": 21, "channel_post": channel_post(1042, "/summary")}

    def asks(self):
        return [params for method, params in self.tg.calls if method == "getUpdates"]

    def waited(self):
        return [c.args[0] for c in bc.time.sleep.call_args_list]

    def test_late_summary_command_is_asked_for_again(self):
        bc.INBOX.mkdir(parents=True)
        bc.LAST_ID.write_text("19\n")
        self.tg.later = [[], [self.NEWS]]                       # nothing, then only the news, then both
        saved = self.run_main([self.NEWS, self.ASKED], args=("--expect", "1042"))
        self.assertEqual(sorted(saved), [1041, 1042])
        self.assertEqual(saved[1042]["command"], {"day": None})
        self.assertEqual([p["offset"] for p in self.asks()], ["20"] * 3)   # same offset: nothing dropped unsaved
        self.assertEqual(self.waited(), [5, 10])
        self.assertEqual(bc.LAST_ID.read_text().strip(), "21")

    def test_command_there_the_first_time_does_not_wait(self):
        self.run_main([self.NEWS, self.ASKED], args=("--expect", "1042"))
        self.assertEqual((len(self.asks()), self.waited()), (1, []))

    def test_command_never_delivered_gives_up_after_a_minute_and_keeps_the_rest(self):
        saved = self.run_main([self.NEWS], args=("--expect", "1042"))
        self.assertEqual(list(saved), [1041])
        self.assertEqual(sum(self.waited()), 60)
        self.assertEqual(len(self.asks()), 5)

    def test_command_saved_by_an_earlier_run_does_not_wait(self):
        self.run_main([self.ASKED])                             # e.g. two /summary close together
        self.tg.calls.clear()
        self.run_main([], args=("--expect", "1042"))
        self.assertEqual((len(self.asks()), self.waited()), (1, []))

    def test_daily_run_never_waits(self):
        self.run_main([])
        self.assertEqual((len(self.asks()), self.waited()), (1, []))


if __name__ == "__main__":
    unittest.main()
