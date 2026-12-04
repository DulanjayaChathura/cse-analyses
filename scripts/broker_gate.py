"""The gate between collecting broker posts and starting the Claude summary.

broker.yml runs this after the posts are collected and pushed, so Claude only starts when
the collection worked and there is something to summarise. (Before, the listener started
the collection and Claude at the same time, and Claude waited for the collection; if the
collection failed, Claude summarised whatever was there.)

For each /summary command not yet handled (broker_pending.py):
  - no posts since the previous summary command: recorded as handled (broker_pending --done
    <id> none 0) and the channel is told there's nothing new; Claude isn't started;
  - posts: Claude's "broker summary" task is started once for all of them, and the channel
    gets a reply with what it covers and a "Watch the run" button.

A command Claude was started for is noted in inbox/summary_started.json, so the daily
collection and a /summary run never start Claude twice for the same command. A command
that was started but never finished (the Claude run failed) is started again only when the
owner sends /summary again (--retry-started), never by the daily run on its own.

  python scripts/broker_gate.py                   start Claude for commands never started
  python scripts/broker_gate.py --retry-started   also restart commands started before
                                                  (the run came from a /summary command)

Environment: BROKER_ROUTINE_URL, BROKER_ROUTINE_TOKEN (the Claude task's API trigger),
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID. Exit code 1 if Claude should have started but didn't.
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

import broker_pending
import telegram
from common import ROOT, read_json, write_json

STARTED = ROOT / "inbox" / "summary_started.json"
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


def main():
    retry = "--retry-started" in sys.argv[1:]
    started = read_json(STARTED, {})
    pending = broker_pending.pending()
    if not pending:
        print("No pending /summary commands.")
        return 0

    empty, todo = [], []
    for cmd in pending:
        cid = str(cmd["commandId"])
        if cid in started and not retry:
            print(f"/summary {cid}: Claude was already started at {started[cid]}; not starting it again.")
            continue
        (todo if cmd["messageIds"] else empty).append(cmd)

    for cmd in empty:
        broker_pending.mark_done(cmd["commandId"], "none", 0)
        say("ℹ️ Nothing new to summarise: no broker posts since the previous summary.", reply_to=cmd["commandId"])

    if not todo:
        return 0

    covers = "; ".join(f"{day_label(c['date'])}{' (rewrite)' if c.get('redo') else ''}: {what(c)}" for c in todo)
    ids = ", ".join(str(c["commandId"]) for c in todo)
    ok, session, status = start_claude(f"Summary commands {ids} are collected and ready ({covers}).")
    last = todo[-1]["commandId"]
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

    stamp = now()
    for c in todo:
        started[str(c["commandId"])] = stamp
    write_json(STARTED, started)
    msg = f"⏳ Summary started. {covers}. It will appear on the site and here in about 10–30 minutes."
    print(msg)
    say(msg, reply_to=last, button=("Watch the run", session) if session else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())


def untested_example(x):
    """Throwaway: exists only to prove the 80% rule fails on untested code."""
    if x > 10:
        return "big"
    if x > 5:
        return "medium"
    return "small"
