"""Work out which broker posts each /summary command covers.

The owner posts "/summary" (or "/summary12", "/summary-12") in the Telegram channel
when they want a summary. broker_collect.py saves those posts with a "command" mark.
Each command covers the posts between the previous summary command and itself:

  /summary      → summary filed under today: the date the command was sent, in the owner's
                  time zone (research/owner-settings.json "timeZone", e.g. Asia/Riyadh);
                  created, or added to when it already exists
  /summary12    → summary filed under the 12th of that month (or of the previous month, if
                  the 12th is still to come), also in the owner's time zone

"/summary12 redo" (or "/summary redo") replaces that day's summary instead of adding to it
("redo": true in the output). It covers the posts since the previous summary command; when
there are none (the usual case: the day was already summarised), it rewrites the day from the
posts its summary already covers (broker/<date>.json "messageIds"; "redoFrom": "summary").
When that day has no summary yet either, "noSummary": true and there's nothing to rewrite.

The same command twice with no posts between them (e.g. /summary, /summary; or
/summary4 redo sent twice) does the work once: the second is marked "duplicateOf" the first,
covers no posts, and the gate records it as handled with a short reply.

A command is done once it is recorded in inbox/summary_commands.json (written by
--done below; also accepted: its id in the "commands" list of a broker/<date>.json file).
--done also records which posts the command was given ("messageIds"), so a post the summary
left out can be found later: missed = the posts a day's commands were given − the posts in
that day's summary (broker/<date>.json), counting from the day's latest redo. Nothing is
marked "missed"; it's worked out each time. When the owner asks for a summary again (any
/summary command, even with nothing new), the missed posts are added to the work, each
under the day it was missed from ("missedEarlier": true), and the day's summary is updated.
If a post still can't be included after 3 tries, the summary run publishes without it and
runs --still-missing, which tells the owner which posts (with a link to each) and lets the
checklist accept the gap until the next /summary adds them.
The first command ever (no earlier command) covers every post after the newest post
already summarised.

  python scripts/broker_pending.py         prints the pending commands as JSON
  python scripts/broker_pending.py --text  prints a readable list
  python scripts/broker_pending.py --done <commandId> <date|none> [posts]
                                           records a command as handled (and the posts it was given)
  python scripts/broker_pending.py --still-missing <date> <postId> [postId ...]
                                           posts left out after 3 tries: tell the owner

Output: {"pending": [{"commandId", "command", "commandTime", "date", "dateNote",
         "messageIds", "posts", "afterCommandId"}]}, oldest command first.
"""
import datetime
import json
import re
import urllib.parse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import html
import os
import sys

from common import ROOT, read_json, write_json


def load_messages():
    messages = {}
    for path in sorted((ROOT / "inbox").glob("*/messages.json")):
        folder = path.parent.name
        for m in read_json(path, {}).get("messages", []):
            if m.get("deleted"):            # deleted in the channel (broker_gate.py checks commands)
                continue
            m = dict(m, folder=folder)
            messages[m["id"]] = m
    return [messages[k] for k in sorted(messages)]


DONE = ROOT / "inbox" / "summary_commands.json"


def is_saved(message_id, inbox=None):
    """Has the collector saved this channel message (deleted ones included)?"""
    return any(m.get("id") == message_id
               for path in (inbox or ROOT / "inbox").glob("*/messages.json")
               for m in read_json(path, {}).get("messages", []))


def mark_deleted(message_id):
    """Mark a saved message as deleted in the channel, so it's ignored from now on."""
    for path in sorted((ROOT / "inbox").glob("*/messages.json")):
        data = read_json(path, {})
        for m in data.get("messages", []):
            if m.get("id") == message_id:
                m["deleted"] = True
                write_json(path, data)
                return True
    return False


def load_done(skip=None):
    """(posts already summarised, commands already handled). `skip`: a date whose summary file
    to leave out, to see the work as it was before that file was written (the checklist)."""
    summarised, commands = set(), set()
    commands.update(int(k) for k in read_json(DONE, {}).get("done", {}))
    for path in (ROOT / "broker").glob("*.json"):
        if skip and path.stem == skip:
            continue
        b = read_json(path, {})
        summarised.update(b.get("messageIds") or [])
        commands.update(b.get("commands") or [])
    return summarised, commands


SAVED_OFFSET = "+05:30"          # times are saved in Sri Lanka time (broker_collect.py)


def owner_zone():
    """The owner's time zone (research/owner-settings.json), Asia/Riyadh if it's missing or unknown."""
    name = (read_json(ROOT / "research" / "owner-settings.json", {}) or {}).get("timeZone") or "Asia/Riyadh"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Asia/Riyadh")


def local_time(saved_time):
    """A saved time ("2026-12-05T03:52+05:30") in the owner's time zone."""
    t = saved_time if len(saved_time) > 16 else saved_time + SAVED_OFFSET
    return datetime.datetime.fromisoformat(t).astimezone(owner_zone())


def local_date(saved_time):
    """The calendar date in the owner's time zone of a saved time."""
    return local_time(saved_time).date()


def target_date(cmd):
    """The date a command's summary is filed under: the day it was sent where the owner is, or
    the day number it names (this month, or last month if that day hasn't come yet)."""
    when = local_date(cmd["time"])
    day = (cmd.get("command") or {}).get("day")
    if not day:
        return when.isoformat(), None
    y, m = when.year, when.month
    for _ in range(2):
        try:
            d = datetime.date(y, m, day)
        except ValueError:
            d = None
        if d and d <= when:
            note = None if (y, m) == (when.year, when.month) else f"The {day}th hadn't come yet this month, so the previous month was used."
            return d.isoformat(), note
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return None, f"Day {day} isn't a valid date for this month or the previous one."


def missed_of(post):
    """What the summary won't be able to read in a post. Each: {post, what, label, reason,
    failed}. `failed` True: a download that failed after its tries (the gate asks the owner
    before summarising without it); False: something never readable (a video, a social media
    link), only listed. Posts saved before attachments were recorded only have their links."""
    out = []
    for a in post.get("attachments") or []:
        if a.get("status") == "saved":
            continue
        out.append({"post": post["id"], "what": a.get("kind") or "file", "label": a.get("name") or a.get("kind") or "file",
                    "reason": a.get("reason") or "not saved", "failed": a.get("status") == "failed", "tries": a.get("tries")})
    for l in post.get("links") or []:
        if l.get("status") in ("failed", "skipped"):
            out.append({"post": post["id"], "what": "link", "label": link_label(l["url"]),
                        "reason": l.get("error") or l["status"], "failed": l["status"] == "failed", "tries": l.get("tries")})
    return out


def link_label(url):
    """'cbsl.gov.lk/…/press.pdf': the site and the last part of the address, short enough for Telegram."""
    parts = urllib.parse.urlsplit(url)
    host = re.sub(r"^www\.", "", parts.netloc.lower())
    tail = [x for x in parts.path.split("/") if x]
    return host + (f"/…/{tail[-1]}" if len(tail) > 1 else f"/{tail[0]}" if tail else "")


def given(date, extra=None):
    """{post id: command id} for the posts a day's finished commands were given, counting
    from the day's latest redo (a redo replaces the day). `extra`: more {command id: (post ids,
    redo)} not finished yet (the checklist uses the pending ones). Commands finished before
    their posts were recorded are left out."""
    log = read_json(DONE, {}).get("done", {})
    cmds = {int(k): (v.get("messageIds"), bool(v.get("redo"))) for k, v in log.items()
            if v.get("date") == date and v.get("messageIds") is not None}
    cmds.update(extra or {})
    order = sorted(cmds)
    redos = [c for c in order if cmds[c][1]]
    out = {}
    for c in order[order.index(redos[-1]):] if redos else order:
        for pid in cmds[c][0]:
            out[pid] = c
    return out


def missed_by_date():
    """{date: [post ids]}: posts a day's commands were given that aren't in its summary."""
    dates = {v.get("date") for v in (read_json(DONE, {}).get("done") or {}).values()
             if v.get("date") and v.get("messageIds") is not None}
    out = {}
    for date in sorted(dates):
        contains = set((read_json(ROOT / "broker" / f"{date}.json", {}) or {}).get("messageIds") or [])
        gone = sorted(p for p in given(date) if p not in contains)
        if gone:
            out[date] = gone
    return out


KINDS = {"photo": ("🖼", "Photo"), "document": ("📄", "Document"), "video": ("🎬", "Video"),
         "video_note": ("🎬", "Video"), "animation": ("🎞", "GIF"), "voice": ("🎙", "Voice note"),
         "audio": ("🎵", "Audio"), "link": ("🔗", "Link"), "text": ("💬", "Message")}


def describe(post):
    """'🖼 Photo, 4 Dec 14:12: "HNB Daily Market…" → open post' (HTML) so the owner can find it."""
    kinds = [a.get("kind") for a in post.get("attachments") or [] if a.get("kind")]
    if not kinds:
        kinds = ["document" if f.lower().endswith(".pdf") else "photo" for f in post.get("files") or []]
    if not kinds and post.get("links"):
        kinds = ["link"]
    icon, name = KINDS.get(kinds[0] if kinds else "text", ("📎", "File"))
    if len(kinds) > 1:
        name += f" + {len(kinds) - 1} more"
    t = local_time(post["time"])
    words = " ".join((post.get("text") or "").split())
    words = (words[:41].rsplit(" ", 1)[0] + "…") if len(words) > 40 else words
    line = f"{icon} {name}, {t.day} {t.strftime('%b %H:%M')}" + (f": “{html.escape(words)}”" if words else "")
    chat = str(os.environ.get("TELEGRAM_CHAT_ID", ""))
    if chat.startswith("-100"):
        line += f' → <a href="https://t.me/c/{chat[4:]}/{post["id"]}">open post</a>'
    return line


def still_missing(date, ids):
    """Posts the summary for `date` still leaves out after 3 tries: let the checklist accept the
    gap (until the next summary command, which tries them again) and tell the owner."""
    log = read_json(DONE, {"done": {}})
    latest = max([m["id"] for m in load_messages() if m.get("command")], default=0)
    for pid in ids:
        log.setdefault("reported", {})[str(pid)] = {"date": date, "command": latest}
    write_json(DONE, log)
    by_id = {m["id"]: m for m in load_messages()}
    d = datetime.date.fromisoformat(date)
    lines = [f"⚠️ The {d.day} {d.strftime('%b')} summary is published without "
             f"{len(ids)} post{'s' if len(ids) != 1 else ''} I couldn't fit in after 3 tries:"]
    lines += [describe(by_id[p]) if p in by_id else f"📎 Post {p}" for p in ids]
    lines.append("They'll be added with your next /summary.")
    msg = "\n".join(lines)
    print(msg)
    import telegram
    if telegram.configured():
        try:
            telegram.send(msg)
        except Exception as e:
            print(f"Telegram message failed: {e}")
    return 0


def excused():
    """Posts the owner was told about (--still-missing) since the latest summary command; a newer
    command tries them again, so the excuse ends there."""
    latest = max([m["id"] for m in load_messages() if m.get("command")], default=0)
    return {int(k) for k, v in (read_json(DONE, {}).get("reported") or {}).items() if v.get("command", 0) >= latest}


def pending(skip=None):
    messages = load_messages()
    summarised, done = load_done(skip)
    commands = [m for m in messages if m.get("command")]
    posts = [m for m in messages if not m.get("command")]
    missed = missed_by_date()
    out = []
    for i, cmd in enumerate(commands):
        if cmd["id"] in done:
            continue
        prev = commands[i - 1] if i > 0 else None
        if prev and not missed and (prev.get("command") or {}) == (cmd.get("command") or {}) and \
                not any(prev["id"] < p["id"] < cmd["id"] for p in posts):
            # The same command again with nothing posted in between: do the work once.
            date, note = target_date(cmd)
            out.append({"commandId": cmd["id"], "command": cmd["text"].strip(), "commandTime": cmd["time"],
                        "date": date, "dateNote": note, "afterCommandId": prev["id"],
                        "redo": bool((cmd.get("command") or {}).get("redo")), "redoFrom": None, "noSummary": False,
                        "duplicateOf": prev["id"], "messageIds": [], "posts": [], "missed": []})
            continue
        date, note = target_date(cmd)
        redo = bool((cmd.get("command") or {}).get("redo"))
        # A redo replaces its day, so the day's own posts count again (they matter when the
        # command between them was deleted); posts in other days' summaries never do.
        own = set((read_json(ROOT / "broker" / f"{date}.json", {}) or {}).get("messageIds") or []) \
            if redo and date and date != skip else set()
        if i > 0:
            start = commands[i - 1]["id"]
        else:
            start = max([x for x in summarised - own if x < cmd["id"]], default=0)
        window = [p for p in posts if start < p["id"] < cmd["id"] and (p["id"] not in summarised or p["id"] in own)]
        redo_from, no_summary = None, False
        if redo and not window and date:
            # Nothing new: rewrite the day from the posts its summary already covers.
            ids = set((read_json(ROOT / "broker" / f"{date}.json", {}) or {}).get("messageIds") or []) | set(given(date))
            window = [p for p in posts if p["id"] in ids]
            if window:
                redo_from = "summary"
            else:
                no_summary = True
        out.append({
            "commandId": cmd["id"],
            "command": cmd["text"].strip(),
            "commandTime": cmd["time"],
            "date": date,
            "dateNote": note,
            "afterCommandId": commands[i - 1]["id"] if i > 0 else None,
            "redo": redo,
            "redoFrom": redo_from,
            "noSummary": no_summary,
            "duplicateOf": None,
            "messageIds": [p["id"] for p in window],
            "posts": [post_entry(p) for p in window],
        })
        out[-1]["missed"] = [x for post in out[-1]["posts"] for x in post["missed"]]
    if out:
        # Posts an earlier summary left out: any new summary command adds them to their own day,
        # unless a redo of that day is pending (the redo starts the day again).
        redone = {r["date"] for r in out if r["redo"] and not r["duplicateOf"]}
        by_id = {p["id"]: p for p in posts}
        for date, ids in missed.items():
            if date in redone:
                continue
            window = [by_id[i] for i in ids if i in by_id]
            if not window:
                continue
            entry = {"commandId": None, "missedEarlier": True, "command": None, "commandTime": None,
                     "date": date, "dateNote": None, "afterCommandId": None, "redo": False, "redoFrom": None,
                     "noSummary": False, "duplicateOf": None, "messageIds": [p["id"] for p in window],
                     "posts": [post_entry(p) for p in window]}
            entry["missed"] = [x for post in entry["posts"] for x in post["missed"]]
            out.insert(0, entry)
    return out


def post_entry(p):
    return {"id": p["id"], "folder": p["folder"], "time": p["time"],
            "files": [f"inbox/{p['folder']}/{f}" for f in p.get("files") or []],
            "links": [dict(l, **{k: f"inbox/{p['folder']}/{l[k]}" for k in ("file", "textFile") if l.get(k)})
                      for l in p.get("links") or []],
            "missed": missed_of(p)}


def mark_done(command_id, date, posts, message_ids=None, redo=False):
    log = read_json(DONE, {"done": {}})
    entry = {
        "date": None if date in (None, "none") else date,
        "posts": posts,
        "handled": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
    }
    if message_ids is not None:
        entry["messageIds"] = sorted(message_ids)
        if redo:
            entry["redo"] = True
    log.setdefault("done", {})[str(command_id)] = entry
    log["done"] = dict(sorted(log["done"].items(), key=lambda kv: int(kv[0])))
    write_json(DONE, log)
    print(f"Recorded /summary command {command_id} as handled.")


def main():
    if "--done" in sys.argv:
        args = sys.argv[sys.argv.index("--done") + 1:]
        cid = int(args[0])
        date = args[1] if len(args) > 1 and args[1] != "none" else None
        # The summary run writes broker/<date>.json (listing this command) before --done, so look
        # the command up as it was before that file was written, or it seems handled already.
        mine = next((r for r in pending(skip=date) if r["commandId"] == cid and not r["duplicateOf"]), None)
        mark_done(cid, date, int(args[2]) if len(args) > 2 else None,
                  mine["messageIds"] if mine else None, bool(mine and mine["redo"]))
        return 0
    if "--still-missing" in sys.argv:
        args = sys.argv[sys.argv.index("--still-missing") + 1:]
        return still_missing(args[0], [int(a) for a in args[1:]])
    result = pending()
    if "--text" in sys.argv:
        if not result:
            print("No pending /summary commands.")
        for r in result:
            if r.get("missedEarlier"):
                print(f"LEFT OUT EARLIER → broker/{r['date']}.json: {len(r['messageIds'])} post(s) {r['messageIds']} "
                      "were given to that day's summary but aren't in it: add them (merge, don't replace).")
            elif r.get("duplicateOf"):
                print(f"{r['command']} (message {r['commandId']}) repeats message {r['duplicateOf']} with no posts "
                      "between them: nothing to do (the gate records it as handled).")
                continue
            else:
                print(("REDO (replace the day's summary with one made from these posts only; they're the posts it "
                   "already covers, rewritten) " if r.get("redoFrom") == "summary" else
                   "REDO (replace the day's summary with one made from these posts only) " if r["redo"] else "") +
                  f"{r['command']} (message {r['commandId']}, {r['commandTime']}) → broker/{r['date']}.json: "
                      f"{len(r['messageIds'])} post(s) {r['messageIds']}" + (f"  NOTE: {r['dateNote']}" if r["dateNote"] else ""))
            for post in r["posts"]:
                for f in post["files"]:
                    print(f"    post {post['id']} file: {f}")
                for l in post["links"]:
                    print(f"    post {post['id']} link: {l['url']} → " + (l.get("textFile") or l.get("file") or f"{l['status']}: {l.get('error', '')}")
                          + ("  (name it as the `source` of a coverage item)" if l.get("status") == "saved" else ""))
                for x in post["missed"]:
                    print(f"    post {post['id']} NOT READ: {x['what']} {x['label']} ({x['reason']}): "
                          "put it in coverage as left-out with this reason")
        if result:
            print("Every post above must be in the summary. If the checklist still reports posts missing after 3 "
                  "tries, publish anyway and run: python scripts/broker_pending.py --still-missing <date> <post ids>")
        return 0
    print(json.dumps({"pending": result}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
