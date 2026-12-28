"""The gate between collecting broker posts and starting the Claude summary.

broker.yml runs this after the posts are collected and pushed, so Claude only starts when
the collection worked. It only acts when the owner asked: the daily collection just collects.

  python scripts/broker_gate.py --action summary [--reply-to ID]   after a /summary command
  python scripts/broker_gate.py --action go      [--reply-to ID]   after the owner's "yes"
  python scripts/broker_gate.py --action auto                       5 minutes after asking, no answer
  python scripts/broker_gate.py                                    (daily run) does nothing

For each /summary command not yet handled (broker_pending.py):
  - no posts since the previous summary command: recorded as handled and the channel is
    told there's nothing new; Claude isn't started;
  - posts, all downloaded: Claude's "broker summary" task is started once for all of them,
    and the channel gets a reply with what it covers and a "Watch the run" button;
  - posts, but a photo, document or link failed to download after its 3 tries
    (broker_collect.py): with --action summary the channel is asked first. The question is
    posted by the listener's bot (LISTENER_BOT_TOKEN) with a "Build summary without them"
    button, so the tap reaches listener/worker.js at once; it comes back as --action go,
    which starts Claude anyway and says what was left out. Without LISTENER_BOT_TOKEN the
    main bot posts it and asks for a "yes" reply instead (the worker understands both).
    With no answer in 5 minutes, broker.yml runs --action auto: the same as go, and silent
    if the owner's answer already started it. Asking writes asked=1 to $GITHUB_OUTPUT.
  - the /summary itself was never delivered by Telegram (broker_collect.py --expect asked for
    a minute): the channel is told to send it again, so a command is never lost silently.
Things the summary can never read (videos, voice notes, social media links) don't hold it up:
they're listed in the "started" reply. A started command is noted in inbox/summary_started.json.

Environment: BROKER_ROUTINE_URL, BROKER_ROUTINE_TOKEN (the Claude task's API trigger),
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, LISTENER_BOT_TOKEN (optional, for the button).
Exit code 1 if Claude should have started but didn't.
"""
import datetime
import json
import re
import os
import sys
import time
import urllib.error
import urllib.request

import broker_pending
import telegram
from common import ROOT, read_json, write_json

STARTED = ROOT / "inbox" / "summary_started.json"
ASK_HEADING = "⚠️ Couldn't download these"            # listener/worker.js recognises the question by this
ASK_REPLY_LINE = "Reply yes to build the summary without them."   # only when there's no button
BUTTON = ("Build summary without them", "summary:go")    # text and callback data (worker.js)
ICONS = {"photo": "🖼", "document": "📄", "link": "🔗", "video": "🎬", "video_note": "🎬", "animation": "🎞",
         "voice": "🎙", "audio": "🎵"}
BETA = "experimental-cc-routine-2026-04-01"
WAITS = (0, 20, 60, 120)          # seconds between tries: the service sometimes answers 429/5xx briefly


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def say(text, reply_to=None, button=None):
    """Post in the channel (the main bot); never fails the run."""
    if not telegram.configured():
        print(f"(Telegram not set up) {text}")
        return
    params = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text, "disable_notification": "true",
              "allow_sending_without_reply": "true"}
    if reply_to:
        params["reply_to_message_id"] = str(reply_to)
    if button:
        params["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": button[0], "url": button[1]}]]})
    try:
        telegram.call("sendMessage", params)
    except Exception as e:
        print(f"Telegram reply failed: {e}")


def start_claude(text):
    """Fire the broker summary task. Returns (ok, session url or None, last status)."""
    url, token = os.environ.get("BROKER_ROUTINE_URL", ""), os.environ.get("BROKER_ROUTINE_TOKEN", "")
    if not (url and token):
        return False, None, "not set up"
    status = None
    for wait in WAITS:
        time.sleep(wait)
        req = urllib.request.Request(url, method="POST", data=json.dumps({"text": text}).encode(), headers={
            "Authorization": f"Bearer {token}", "anthropic-beta": BETA, "anthropic-version": "2023-06-01",
            "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = json.loads(r.read().decode("utf-8") or "{}")
            return True, body.get("claude_code_session_url"), 200
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception as e:
            status = f"unreachable ({e.__class__.__name__})"
        print(f"Start attempt answered {status}.")
        if not (status == 429 or isinstance(status, str) or (isinstance(status, int) and status >= 500)):
            break
    return False, None, status


def option(name):
    """The value after --name on the command line, or None."""
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


HTTP_WORDS = {401: "the site refused", 403: "the site refused", 404: "page not found", 410: "page not found",
              429: "the site said too many requests"}


def plain(reason):
    """A download error in plain words: 'HTTP Error 503: Service Unavailable' → 'the site was
    unavailable (503)'. Unknown errors are kept, shortened."""
    r = (reason or "").strip()
    low = r.lower()
    if low.startswith("larger than 20 mb"):
        return "too big for Telegram bots (over 20 MB)"
    m = re.search(r"http error (\d{3})", low)
    if m:
        code = int(m.group(1))
        words = HTTP_WORDS.get(code) or ("the site was unavailable" if code >= 500 else "the site answered with an error")
        return f"{words} ({code})"
    if "timed out" in low or "timeout" in low:
        return "timed out"
    if any(x in low for x in ("name or service not known", "getaddrinfo", "nodename", "name resolution")):
        return "the site's address couldn't be found"
    if any(x in low for x in ("connection refused", "connection reset", "remote end closed")):
        return "the site dropped the connection"
    if "certificate" in low or "ssl" in low:
        return "the site's security certificate wasn't accepted"
    return r if len(r) <= 80 else r[:77] + "…"


def item(x):
    reason = plain(x["reason"])
    tried = x.get("tries") or 0
    if tried > 1 and not reason.startswith("too big"):
        reason += f", tried {tried} times"
    return f"• {ICONS.get(x['what'], '📎')} {x['label']}: {reason}"


def ask(text, reply_to):
    """Post the question with the button, through the listener's bot so the tap reaches the
    worker. Falls back to the main bot and a 'yes' reply when that bot isn't set up."""
    token = os.environ.get("LISTENER_BOT_TOKEN", "")
    if token and os.environ.get("TELEGRAM_CHAT_ID"):
        params = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text, "disable_notification": True,
                  "allow_sending_without_reply": True,
                  "reply_markup": {"inline_keyboard": [[{"text": BUTTON[0], "callback_data": BUTTON[1]}]]}}
        if reply_to:
            params["reply_to_message_id"] = int(reply_to)
        req = urllib.request.Request(f"{telegram.API}/bot{token}/sendMessage", data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                if json.loads(r.read().decode() or "{}").get("ok"):
                    return "button"
        except Exception as e:   # noqa: BLE001: fall back to the main bot below
            print(f"The listener's bot couldn't post the question ({e}); asking for a yes reply instead.")
    say(f"{text}\n{ASK_REPLY_LINE}", reply_to=reply_to)
    return "reply"


def not_readable(items):
    """'1 video, 2 social media links' for things the summary can never read."""
    counts = {}
    for x in items:
        key = "social media link" if x["what"] == "link" else {"video_note": "video", "animation": "GIF",
                                                              "voice": "voice note"}.get(x["what"], x["what"])
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in counts.items())


def what(cmd):
    """'7 posts · 3 images or files · 1 link' for a pending command."""
    posts = cmd["posts"]
    files = sum(len(m.get("files") or []) for m in posts)
    links = sum(len(m.get("links") or []) for m in posts)
    parts = [f"{len(posts)} post{'s' if len(posts) != 1 else ''}"]
    if files:
        parts.append(f"{files} image{'s' if files != 1 else ''} or file{'s' if files != 1 else ''}")
    if links:
        parts.append(f"{links} link{'s' if links != 1 else ''}")
    return " · ".join(parts)


def day_label(date):
    try:
        d = datetime.date.fromisoformat(date)
        return f"{d.day} {d.strftime('%b')}"
    except (TypeError, ValueError):
        return str(date)


DELETED_LOOKBACK = 5     # deleted commands in a row worth checking before a new one


def drop_deleted():
    """A summary command deleted in the channel shouldn't split the posts any more, but Telegram
    never tells the bot about deletions. So before each new command, check the commands before it
    (newest first) and mark the deleted ones; stop at the first that still exists or can't be checked."""
    if not telegram.configured():
        return []
    messages = broker_pending.load_messages()
    commands = [m for m in messages if m.get("command")]
    _, done = broker_pending.load_done()
    gone = []
    for i, cmd in enumerate(commands):
        if cmd["id"] in done:
            continue
        for prev in reversed(commands[max(0, i - DELETED_LOOKBACK):i]):
            if prev["id"] in gone:
                continue
            if telegram.message_exists(prev["id"]) is not False:
                break
            broker_pending.mark_deleted(prev["id"])
            gone.append(prev["id"])
            print(f"Command {prev['id']} ({prev.get('text', '').strip()}) was deleted in the channel: ignored from now on.")
    return gone


def main():
    action = option("--action")
    reply_to = option("--reply-to")
    if action not in ("summary", "go", "auto"):
        print("No /summary or yes reply: the daily collection only collects, no summary is started.")
        return 0

    drop_deleted()
    pending = broker_pending.pending()
    if action == "auto":   # the owner's tap or "yes" may have started it already (Claude is still writing it)
        started = read_json(STARTED, {})
        pending = [c for c in pending if c["commandId"] and str(c["commandId"]) not in started]
    if not pending:
        print("No pending /summary commands.")
        if action == "go":
            say("ℹ️ Nothing is waiting to be summarised.", reply_to=reply_to)
        elif action == "summary" and reply_to and not broker_pending.is_saved(int(reply_to)):
            print(f"Message {reply_to} wasn't delivered by Telegram.")
            say("⚠️ Telegram hasn't delivered your /summary yet. Send it again in a few minutes.", reply_to=reply_to)
        return 0

    for cmd in [c for c in pending if c.get("duplicateOf")]:
        broker_pending.mark_done(cmd["commandId"], "none", 0)
        say(f"ℹ️ Same as your previous {cmd['command']} with no new posts in between, so I ignored it.",
            reply_to=cmd["commandId"])
    pending = [c for c in pending if not c.get("duplicateOf")]
    empty = [c for c in pending if not c["messageIds"]]
    todo = [c for c in pending if c["messageIds"]]
    earlier = [c for c in todo if c.get("missedEarlier")]     # posts an earlier summary left out
    for cmd in empty:
        broker_pending.mark_done(cmd["commandId"], "none", 0)
        if earlier:
            continue                                          # the started message below covers it
        if cmd.get("noSummary"):
            say(f"ℹ️ No summary for {day_label(cmd['date'])} to rewrite, and no new broker posts since the previous "
                "summary.", reply_to=cmd["commandId"])
        else:
            say("ℹ️ Nothing new to summarise: no broker posts since the previous summary.", reply_to=cmd["commandId"])
    if not todo:
        return 0

    seen, missed = set(), []
    for x in (x for c in todo for x in c["missed"]):          # once each, even under two commands
        if (x["post"], x["what"], x["label"]) not in seen:
            seen.add((x["post"], x["what"], x["label"]))
            missed.append(x)
    failed = [x for x in missed if x["failed"]]
    never = [x for x in missed if not x["failed"]]
    last = reply_to or [c for c in pending if c["commandId"]][-1]["commandId"]
    if failed and action == "summary":
        lines = [f"{ASK_HEADING} ({', '.join(day_label(c['date']) for c in todo)}, "
                 f"{sum(len(c['messageIds']) for c in todo)} posts):"] + [item(x) for x in failed]
        msg = "\n".join(lines)
        print(msg)
        print(f"Asked with a {ask(msg, last)}.")
        if os.environ.get("GITHUB_OUTPUT"):   # broker.yml waits 5 minutes, then runs --action auto
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write("asked=1\n")
        return 0

    covers = "; ".join(f"{day_label(c['date'])}"
                       f"{' (rewrite of its summary)' if c.get('redoFrom') == 'summary' else ' (rewrite)' if c.get('redo') else ''}"
                       f"{' (left out of its summary earlier, to be added)' if c.get('missedEarlier') else ''}"
                       f": {what(c)}" for c in todo)
    ids = ", ".join(str(c["commandId"]) for c in pending if c["commandId"])
    ok, session, status = start_claude(f"Summary commands {ids} are collected and ready ({covers}).")
    if not ok:
        if status == "not set up":
            msg = ("⚠️ The posts are collected, but Claude can't be started: add BROKER_ROUTINE_URL and "
                   "BROKER_ROUTINE_TOKEN to the repository's Actions secrets.")
        elif status in (401, 403):
            msg = (f"⚠️ The posts are collected, but Claude refused to start ({status}): the BROKER_ROUTINE_TOKEN secret "
                   "looks wrong or expired. Make a new token on the task's page on claude.ai, save it in the "
                   "repository's Actions secrets, then send /summary again.")
        else:
            msg = f"⚠️ The posts are collected, but Claude didn't start ({status}). Send /summary again in a few minutes to retry."
        print(msg)
        say(msg, reply_to=last)
        return 1

    started = read_json(STARTED, {})
    stamp = now()
    for c in todo:
        if c["commandId"]:
            started[str(c["commandId"])] = stamp
    write_json(STARTED, started)
    msg = ("⏳ No answer in 5 minutes, so the summary started without what failed. " if action == "auto"
           else "⏳ Summary started. ") + f"{covers}."
    if failed:
        msg += f" Left out: {len(failed)} that failed to download."
    if never:
        msg += f" Not readable: {not_readable(never)}."
    msg += " It will appear on the site and here in about 10–30 minutes."
    print(msg)
    say(msg, reply_to=last, button=("Watch the run", session) if session else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
