"""Send messages with the Telegram Bot API.

Needs two GitHub Secrets, passed in as environment variables:
  TELEGRAM_BOT_TOKEN  the token from @BotFather
  TELEGRAM_CHAT_ID    the channel, e.g. @mychannel or -1001234567890
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("TELEGRAM_API", "https://api.telegram.org")  # overridable for tests


def configured():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN")) and bool(os.environ.get("TELEGRAM_CHAT_ID"))


def call(method, params=None, retries=2):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    body = urllib.parse.urlencode(params or {}).encode()
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(f"{API}/bot{token}/{method}", data=body, method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
            if d.get("ok"):
                return d.get("result")
            raise RuntimeError(d.get("description", "unknown Telegram error"))
        except urllib.error.HTTPError as e:
            try:
                last = RuntimeError(json.loads(e.read().decode("utf-8")).get("description", str(e)))
            except Exception:
                last = e
            if e.code in (400, 401, 403, 404):  # wrong token, chat or permissions: retrying won't help
                break
        except Exception as e:
            last = e
        time.sleep(2 * (attempt + 1))
    # Never include the token in error messages.
    raise RuntimeError(f"Telegram {method} failed: {str(last).replace(token, '***') if token else last}")


def message_exists(message_id):
    """Is this channel message still there? Telegram never tells a bot that a channel message
    was deleted, so ask: clearing the bot's (absent) reaction on a message changes nothing you
    can see, and fails with "not found" when the message is gone. True, False, or None when it
    can't tell (Telegram unreachable, no rights): callers then keep the message."""
    try:
        call("setMessageReaction", {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "message_id": message_id,
                                    "reaction": "[]"}, retries=1)
        return True
    except Exception as e:
        text = str(e).lower()
        if "message to react not found" in text or "message_id_invalid" in text:   # not "chat not found"
            return False
        print(f"Couldn't check message {message_id}: {e}")
        return None


def send(text):
    return call("sendMessage", {
        "chat_id": os.environ["TELEGRAM_CHAT_ID"],
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    })


def main(argv):
    """python scripts/telegram.py --exists <message id>: prints exists / deleted / unknown."""
    if len(argv) == 2 and argv[0] == "--exists" and argv[1].isdigit():
        state = message_exists(int(argv[1]))
        print({True: "exists", False: "deleted", None: "unknown"}[state])
        return 0
    print("Usage: python scripts/telegram.py --exists <message id>")
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
