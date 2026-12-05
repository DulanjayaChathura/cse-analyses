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
The first command ever (no earlier command) covers every post after the newest post
already summarised.

  python scripts/broker_pending.py         prints the pending commands as JSON
  python scripts/broker_pending.py --text  prints a readable list
  python scripts/broker_pending.py --done <commandId> <date|none> [posts]
                                           records a command as handled

Output: {"pending": [{"commandId", "command", "commandTime", "date", "dateNote",
         "messageIds", "posts", "afterCommandId"}]}, oldest command first.
"""
import datetime
import json
import re
import urllib.parse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import sys

from common import ROOT, read_json, write_json


def load_messages():
    messages = {}
    for path in sorted((ROOT / "inbox").glob("*/messages.json")):
        folder = path.parent.name
        for m in read_json(path, {}).get("messages", []):
            m = dict(m, folder=folder)
            messages[m["id"]] = m
    return [messages[k] for k in sorted(messages)]


DONE = ROOT / "inbox" / "summary_commands.json"


def load_done():
    summarised, commands = set(), set()
    commands.update(int(k) for k in read_json(DONE, {}).get("done", {}))
    for path in (ROOT / "broker").glob("*.json"):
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


def local_date(saved_time):
    """The calendar date in the owner's time zone of a saved time ("2026-12-05T03:52+05:30")."""
    t = saved_time if len(saved_time) > 16 else saved_time + SAVED_OFFSET
    return datetime.datetime.fromisoformat(t).astimezone(owner_zone()).date()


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


def pending():
    messages = load_messages()
    summarised, done = load_done()
    commands = [m for m in messages if m.get("command")]
    posts = [m for m in messages if not m.get("command")]
    out = []
    for i, cmd in enumerate(commands):
        if cmd["id"] in done:
            continue
        prev = commands[i - 1] if i > 0 else None
        if prev and (prev.get("command") or {}) == (cmd.get("command") or {}) and \
                not any(prev["id"] < p["id"] < cmd["id"] for p in posts):
            # The same command again with nothing posted in between: do the work once.
            date, note = target_date(cmd)
            out.append({"commandId": cmd["id"], "command": cmd["text"].strip(), "commandTime": cmd["time"],
                        "date": date, "dateNote": note, "afterCommandId": prev["id"],
                        "redo": bool((cmd.get("command") or {}).get("redo")), "redoFrom": None, "noSummary": False,
                        "duplicateOf": prev["id"], "messageIds": [], "posts": [], "missed": []})
            continue
        if i > 0:
            start = commands[i - 1]["id"]
        else:
            start = max([x for x in summarised if x < cmd["id"]], default=0)
        window = [p for p in posts if start < p["id"] < cmd["id"] and p["id"] not in summarised]
        date, note = target_date(cmd)
        redo = bool((cmd.get("command") or {}).get("redo"))
        redo_from, no_summary = None, False
        if redo and not window and date:
            # Nothing new: rewrite the day from the posts its summary already covers.
            ids = set((read_json(ROOT / "broker" / f"{date}.json", {}) or {}).get("messageIds") or [])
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
            "posts": [{"id": p["id"], "folder": p["folder"], "time": p["time"],
                       "files": [f"inbox/{p['folder']}/{f}" for f in p.get("files") or []],
                       "links": [dict(l, **{k: f"inbox/{p['folder']}/{l[k]}" for k in ("file", "textFile") if l.get(k)})
                                 for l in p.get("links") or []],
                       "missed": missed_of(p)} for p in window],
        })
        out[-1]["missed"] = [x for post in out[-1]["posts"] for x in post["missed"]]
    return out


def mark_done(command_id, date, posts):
    log = read_json(DONE, {"done": {}})
    log.setdefault("done", {})[str(command_id)] = {
        "date": None if date in (None, "none") else date,
        "posts": posts,
        "handled": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
    }
    log["done"] = dict(sorted(log["done"].items(), key=lambda kv: int(kv[0])))
    write_json(DONE, log)
    print(f"Recorded /summary command {command_id} as handled.")


def main():
    if "--done" in sys.argv:
        args = sys.argv[sys.argv.index("--done") + 1:]
        mark_done(int(args[0]), args[1] if len(args) > 1 else None, int(args[2]) if len(args) > 2 else None)
        return 0
    result = pending()
    if "--text" in sys.argv:
        if not result:
            print("No pending /summary commands.")
        for r in result:
            if r.get("duplicateOf"):
                print(f"{r['command']} (message {r['commandId']}) repeats message {r['duplicateOf']} with no posts "
                      "between them: nothing to do (the gate records it as handled).")
                continue
            print(("REDO (replace the day's summary with one made from these posts only; they're the posts it "
                   "already covers, rewritten) " if r.get("redoFrom") == "summary" else
                   "REDO (replace the day's summary with one made from these posts only) " if r["redo"] else "") +
                  f"{r['command']} (message {r['commandId']}, {r['commandTime']}) → broker/{r['date']}.json: "
                  f"{len(r['messageIds'])} post(s) {r['messageIds']}" + (f"  NOTE: {r['dateNote']}" if r["dateNote"] else ""))
            for post in r["posts"]:
                for f in post["files"]:
                    print(f"    post {post['id']} file: {f}")
                for l in post["links"]:
                    print(f"    post {post['id']} link: {l['url']} → " + (l.get("textFile") or l.get("file") or f"{l['status']}: {l.get('error', '')}"))
                for x in post["missed"]:
                    print(f"    post {post['id']} NOT READ: {x['what']} {x['label']} ({x['reason']}): "
                          "put it in coverage as left-out with this reason")
        return 0
    print(json.dumps({"pending": result}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
