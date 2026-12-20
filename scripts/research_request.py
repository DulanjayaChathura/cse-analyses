"""Research requests from Telegram: /update, /add and /redo.

The owner posts a command in the Telegram channel; the /summary listener (listener/worker.js)
starts the "Research request" workflow, which runs `check` below. `check` works out what the
command needs, downloads the company's reports from the CSE into reports/<CODE>/, queues the
request in research/requests.json and tells the channel. The workflow then starts the
"Research on request" Claude task, which runs `list`, does the work and marks each request
`done` (see CLAUDE.md, "Research requests from Telegram").

Commands (code: DIAL, DIAL.N0000 or COMB.X0000; several codes can be given, space- or
comma-separated; anything after the last code is a note for Claude, shared by all of them):
  /update DIAL [COMB ...] [note]   update each from reports published after its current analysis
  /add COMB [n] [note]             new company: latest annual report (or the last n, at most 3)
                                    and the quarterly reports after it; an existing company → /update
                                    (the [n] shorthand only applies with a single code)
  /redo DIAL [COMB ...] [note]        redo the valuation from the saved research record; no reports
  /redo DIAL [COMB ...] full [note]   redo everything from the reports (as /add)

A company whose research is on an older template (no Management and plans or Shareholders
section, or the annual report's capex, depreciation or interest paid missing from the record)
isn't queued for /update or a plain /redo: the channel asks first. A reply "full" to that message
becomes /redo CODE full; "ok" becomes the original command with --as-is, which skips this check.

Each code is queued and its reports downloaded separately; one Claude run then works through
every queued request (see CLAUDE.md), so a multi-code command costs one run, not one per code.

  python scripts/research_request.py check "<command text>" [message id]
        prints start=true|false to $GITHUB_OUTPUT
  python scripts/research_request.py list            pending requests, readable
  python scripts/research_request.py done <id> "<one-line result>"
        (done and failed also remove that company's downloaded PDFs; see remove_reports)
  python scripts/research_request.py cleanup         remove every downloaded PDF no queued request needs
  python scripts/research_request.py failed <id> "<reason>"
  python scripts/research_request.py list [--ids <id> ...]
        the requests this Claude run was started for (or, without --ids, the pending ones started
        in the last STALE_HOURS): a run that failed is never picked up by a later one
  python scripts/research_request.py stale
        requests started more than STALE_HOURS ago and still pending: the Claude run didn't
        finish (usually the usage limit), so mark them failed and tell the channel; one try only
  python scripts/research_request.py merge-queue <theirs.json> <ours.json>
        the queue as saved on main (theirs: a research run may have finished requests since) plus
        this run's new requests (ours), written to research/requests.json; for a save that clashed
  python scripts/research_request.py unsaved <ours.json> [message id]
        saving failed: tell the channel which requests to send again (Claude isn't started)
"""
import datetime
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import cse
import telegram
from common import DATA, ROOT, read_json, write_json

REQUESTS = ROOT / "research" / "requests.json"
REPORTS = ROOT / "reports"
MAX_FILES = 4
MAX_BYTES = 95 * 1024 * 1024        # GitHub refuses files over 100 MB
STALE_HOURS = 6                      # a request still open after this is treated as abandoned
RETRY_AFTER_MINUTES = 3              # a repeated command retries starting Claude for a request still pending after this
MAX_CODES = 8                         # codes accepted from one command

COMMAND = re.compile(r"^/(update|add|redo)(?:@\w+)?\s+(.+)$", re.IGNORECASE | re.DOTALL)
CODE_TOKEN = re.compile(r"^[A-Z][A-Z0-9&]{0,9}(?:\.[A-Z]\d{4})?$")


def take_codes(rest):
    """Consume one or more CSE codes from the front of `rest` ('DIAL COMB.N0000, SAMP note…').
    An ordinary word (e.g. a note starting with "please check…") looks exactly like a short
    code, so only the very first token is taken on trust (handle_code then reports it as an
    unknown code if it turns out not to be one); every token after that is kept as a code only
    if it actually resolves to a real company, so the note can start with anything. Always
    stops at the reserved word 'full' or at MAX_CODES."""
    tokens = rest.split()
    codes, i = [], 0
    while i < len(tokens) and len(codes) < MAX_CODES:
        tok = tokens[i].rstrip(",").upper()
        if tok == "FULL" or not CODE_TOKEN.match(tok):
            break
        if codes and not resolve(tok)[0]:
            break
        codes.append(tok)
        i += 1
    return codes, " ".join(tokens[i:])


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def say(text, reply_to=None):
    """Post to the channel (starts with ⏳ or ⚠️ so the broker collector skips it)."""
    print(text)
    if not telegram.configured():
        return
    params = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": "true", "disable_notification": "true"}
    if reply_to:
        params["reply_to_message_id"] = str(reply_to)
        params["allow_sending_without_reply"] = "true"
    try:
        telegram.call("sendMessage", params)
    except Exception as e:
        print(f"::warning::Couldn't post to Telegram: {e}")


def output(**kw):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            for k, v in kw.items():
                f.write(f"{k}={v}\n")


def site_companies():
    """{symbol: main ticker} for every share class on the site."""
    out = {}
    for p in DATA.glob("*.json"):
        d = read_json(p, {})
        t = d.get("ticker") or p.stem
        for sc in d.get("shareClasses") or [{"symbol": t}]:
            if sc.get("symbol"):
                out[sc["symbol"].upper()] = t
        out[t.upper()] = t
    return out


def resolve(code):
    """Return (ticker, name, on_site) or (None, None, False) if the CSE doesn't know the code."""
    code = code.upper()
    on_site = site_companies()
    if code in on_site:
        t = on_site[code]
        return t, (read_json(DATA / f"{t}.json", {}).get("company") or {}).get("name") or t, True
    if "." not in code:
        for sym, t in on_site.items():
            if sym.split(".")[0] == code:
                return t, (read_json(DATA / f"{t}.json", {}).get("company") or {}).get("name") or t, True
        code += ".N0000"
    try:
        name, _, last, prev = cse.company_info(code)
    except Exception:
        name = None
    if not name:
        return None, None, False
    return code, cse.nice_name(name), False


def load_requests():
    return read_json(REQUESTS, {"requests": []})


def open_request(reqs, ticker):
    """An unfinished, recent request for the same company, if any."""
    for r in reqs["requests"]:
        if r["ticker"] != ticker or r["status"] not in ("pending", "in-progress"):
            continue
        try:
            age = now() - datetime.datetime.fromisoformat(r["requestedAt"])
        except ValueError:
            continue
        if age < datetime.timedelta(hours=STALE_HOURS):
            return r
    return None


def downloaded(ticker):
    return read_json(REPORTS / ticker / "index.json", {"reports": []})


def choose_reports(ticker, mode, annuals, analysis_date):
    """Pick the reports this request needs (at most MAX_FILES), oldest first."""
    reports = [r for r in cse.financial_reports(ticker) if r.get("url")]
    have = {r["id"] for r in downloaded(ticker)["reports"]}
    date = lambda r: r.get("date") or ""
    # An errata or corrigendum is filed as an "annual" report on the CSE but isn't the report itself.
    reports = [r for r in reports if not re.match(r"\s*(errata|corrigendum)\b", r.get("title") or "", re.I)]
    annual = sorted([r for r in reports if r["kind"] == "annual"], key=date)
    quarterly = sorted([r for r in reports if r["kind"] == "quarterly"], key=date)
    if mode == "update":
        new = [r for r in reports if date(r) > (analysis_date or "") and r["id"] not in have]
        new_annual = [r for r in new if r["kind"] == "annual"]
        if new_annual:
            last = max(new_annual, key=date)
            after = sorted([r for r in new if r["kind"] == "quarterly" and date(r) > date(last)], key=date)
            pick = [last] + after[-(MAX_FILES - 1):]
        else:
            pick = sorted([r for r in new if r["kind"] == "quarterly"], key=date)[-MAX_FILES:]
    else:  # add, redo-full: the annual report(s) always, then the newest quarterlies after them
        if not annual:
            pick = quarterly[-MAX_FILES:]
        else:
            keep = annual[-annuals:]
            after = [r for r in quarterly if date(r) > date(keep[-1])]
            pick = keep + (after[-(MAX_FILES - len(keep)):] if len(keep) < MAX_FILES else [])
    return sorted(pick, key=date), have


def slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:60] or "report"


def download(ticker, reports, have):
    """Download into reports/<ticker>/; returns (saved file paths, problems)."""
    folder = REPORTS / ticker
    folder.mkdir(parents=True, exist_ok=True)
    index = downloaded(ticker)
    saved, problems = [], []
    for r in reports:
        existing = next((x for x in index["reports"] if x["id"] == r["id"]), None)
        if existing and (ROOT / existing["file"]).exists():
            saved.append(existing["file"])
            continue
        try:
            data, ctype = cse.download(r["url"])
        except Exception as e:
            problems.append(f"{r['title']}: download failed ({e})")
            continue
        if len(data) > MAX_BYTES:
            problems.append(f"{r['title']}: too large to store ({len(data) // (1024 * 1024)} MB); read it from {r['url']}")
            continue
        if not data.startswith(b"%PDF"):
            problems.append(f"{r['title']}: not a PDF ({ctype or 'unknown type'})")
            continue
        name = f"{r.get('date') or 'undated'}_{r['kind']}_{slug(r['title'])}.pdf"
        (folder / name).write_bytes(data)
        rel = f"reports/{ticker}/{name}"
        index["reports"] = [x for x in index["reports"] if x["id"] != r["id"]] + [{
            "id": r["id"], "kind": r["kind"], "title": r["title"], "date": r.get("date"),
            "url": r["url"], "file": rel, "bytes": len(data), "downloaded": now().isoformat(),
        }]
        saved.append(rel)
    index["reports"].sort(key=lambda x: x.get("date") or "")
    write_json(folder / "index.json", index)
    return saved, problems


def old_template(ticker):
    """What's missing that only the reports can fill, or [] if the research is on the current template."""
    data = read_json(DATA / f"{ticker}.json", {})
    missing = [label for key, label in (("management", "Management and plans"), ("shareholders", "Shareholders"))
               if not data.get(key)]
    try:
        import validate
        rec = validate.record_warnings(data)
    except Exception:
        rec = []
    figs = [w for w in ("capex", "depreciation", "interestPaid") if any(f"{w} missing" in x for x in rec)]
    if figs:
        missing.append("annual report figures (" + ", ".join("interest paid" if f == "interestPaid" else f for f in figs) + ")")
    return missing


def hold_old(verb, codes, note, message_id):
    """Codes on an older template, held back with one question to the channel; returns the rest."""
    held, rest = [], []
    for code in codes:
        ticker, name, on_site = resolve(code)
        missing = old_template(ticker) if ticker and on_site else []
        (held if missing else rest).append((code, ticker, name, missing))
    if held:
        lines = [f"• {html.escape(name)} ({ticker}): no {html.escape(' or '.join(missing))}" for _, ticker, name, missing in held]
        asked = f"/{verb} " + " ".join(t for _, t, _, _ in held) + (f" {note}" if note else "")
        what = "update" if verb == "update" else "redo from the saved research"
        say("⚠️ Older research template, not started yet:\n" + "\n".join(lines) +
            f"\nReply <b>full</b> to rebuild {'it' if len(held) == 1 else 'them'} from the reports (/redo … full), "
            f"or <b>ok</b> to {what} as asked.\nAsked: {html.escape(asked)}", message_id)
    return [c for c, *_ in rest]


def handle_code(verb, code, annuals, redo_full, note, text, message_id):
    """Queue one code's request. Returns (started, request id or None); posts its own reply."""
    ticker, name, on_site = resolve(code)
    if not ticker:
        say(f"⚠️ {html.escape(code.upper())} isn't a CSE company code I can find. Nothing was started.", message_id)
        return False, None

    if verb == "add":
        mode = "update" if on_site else "add"
    elif verb == "redo":
        mode = "redo-full" if redo_full else "redo"
    else:
        mode = "update"
    label = f"{html.escape(name)} ({ticker})"

    if mode in ("update", "redo", "redo-full") and not on_site:
        say(f"⚠️ {label} isn't on the site yet. Use /add {ticker.split('.')[0]} to add it.", message_id)
        return False, None

    reqs = load_requests()
    dup = open_request(reqs, ticker)
    if dup and dup["status"] == "pending" and now() - started_at(dup) > datetime.timedelta(minutes=RETRY_AFTER_MINUTES):
        # Saved earlier, but Claude never finished it: the owner asked again, so it gets one more try.
        dup["startedAt"] = now().isoformat()
        write_json(REQUESTS, reqs)
        say(f"⏳ {label} was already queued but hasn't finished, so I'm starting it again.", message_id)
        return True, dup["id"]
    if dup:
        say(f"⏳ {label} is already queued ({dup['mode']}, requested {dup['requestedAt'][11:16]} UTC). Nothing new was started.", message_id)
        return False, None

    files, problems = [], []
    if mode != "redo":
        analysis_date = read_json(DATA / f"{ticker}.json", {}).get("analysisDate")
        try:
            pick, have = choose_reports(ticker, mode, annuals, analysis_date)
        except Exception as e:
            say(f"⚠️ Couldn't read the CSE report list for {label} ({html.escape(str(e))}). Try again later.", message_id)
            return False, None
        if not pick:
            if verb == "add" and on_site:
                msg = f"⏳ {label} is already on the site, so I treated this as /update: no new report since its analysis ({analysis_date}). Nothing was started."
            elif mode == "update":
                msg = f"⏳ No new report for {label} since its analysis ({analysis_date}). Nothing was started."
            else:
                msg = f"⚠️ The CSE lists no reports for {label}. Nothing was started."
            say(msg, message_id)
            return False, None
        files, problems = download(ticker, pick, have)
        if not files:
            say(f"⚠️ Couldn't download the reports for {label}: " + html.escape("; ".join(problems)), message_id)
            return False, None

    req = {
        "id": f"{now().strftime('%Y%m%d%H%M%S')}-{ticker.split('.')[0]}",
        "ticker": ticker, "name": name, "mode": mode, "command": text.strip(), "note": note,
        "files": files, "problems": problems, "messageId": message_id,
        "requestedAt": now().isoformat(), "startedAt": now().isoformat(), "status": "pending",
    }
    reqs["requests"].append(req)
    write_json(REQUESTS, reqs)

    what = {"update": "Update", "add": "First analysis", "redo": "Redo from saved research",
            "redo-full": "Full redo from the reports"}[mode]
    extra = "" if not files else f"\nReports: " + "; ".join(html.escape(f.rsplit('/', 1)[-1]) for f in files)
    if verb == "add" and on_site:
        what = "Already on the site, so: update"
    warn = "" if not problems else "\n⚠️ " + html.escape("; ".join(problems))
    say(f"⏳ {what} started for {label}. The result will appear on the site and here when done "
        f"(about {'15–40' if mode in ('add', 'redo-full') else '10–25'} minutes).{extra}{warn}", message_id)
    return True, req["id"]


def check(text, message_id=None):
    as_is = bool(re.search(r"(^|\s)--as-is(\s|$)", text))
    text = re.sub(r"\s*--as-is\b", "", text).strip()
    m = COMMAND.match(text.strip())
    if not m:
        say(f"⚠️ I didn't understand <code>{html.escape(text[:60])}</code>. Use /update CODE, /add CODE or /redo CODE.", message_id)
        output(start="false")
        return 0
    verb, rest = m.group(1).lower(), m.group(2).strip()
    codes, rest = take_codes(rest)
    if not codes:
        say(f"⚠️ I didn't understand <code>{html.escape(text[:60])}</code>. Use /update CODE, /add CODE or /redo CODE.", message_id)
        output(start="false")
        return 0

    annuals = 1
    if verb == "add" and len(codes) == 1:
        n = re.match(r"^(\d)\b\s*(.*)$", rest, re.DOTALL)
        if n:
            annuals, rest = max(1, min(3, int(n.group(1)))), n.group(2).strip()
    redo_full = False
    if verb == "redo":
        fm = re.match(r"^full\b\s*(.*)$", rest, re.IGNORECASE | re.DOTALL)
        if fm:
            redo_full, rest = True, fm.group(1).strip()
    note = rest.strip() or None

    if not as_is and (verb == "update" or (verb == "redo" and not redo_full)):
        codes = hold_old(verb, codes, note, message_id)

    mark_stale()   # earlier requests whose Claude run never finished: failed, not tried again
    ids = []
    for code in codes:
        started, req_id = handle_code(verb, code, annuals, redo_full, note, text, message_id)
        if started and req_id:
            ids.append(req_id)

    # The Claude run is told exactly these ids, and works on them only.
    output(start="true", request=" ".join(ids)) if ids else output(start="false")
    return 0


STALE_HOURS = 6   # a research run takes under an hour; one still pending after this didn't finish


def started_at(r):
    return datetime.datetime.fromisoformat(r.get("startedAt") or r["requestedAt"])


def mark_stale():
    """Pending requests whose Claude run started more than STALE_HOURS ago and never finished (it
    failed, usually on the usage limit): failed, and the owner is told how to retry. One try only."""
    reqs, gone = load_requests(), []
    for r in reqs["requests"]:
        if r["status"] in ("pending", "in-progress") and now() - started_at(r) > datetime.timedelta(hours=STALE_HOURS):
            gone.append(r)
    for r in gone:
        what = {"update": "update", "add": "first analysis", "redo": "redo", "redo-full": "full redo"}.get(r["mode"], r["mode"])
        finish(r["id"], "failed", f"The {what} didn't finish (the Claude run stopped, usually because the usage "
               f"limit was reached), so it won't be tried again. Send {r.get('command') or '/' + r['mode']} to try again.")
    return [r["id"] for r in gone]


def list_pending(ids=None):
    reqs = load_requests()
    pending = [r for r in reqs["requests"] if r["status"] in ("pending", "in-progress")
               and (r["id"] in ids if ids else now() - started_at(r) <= datetime.timedelta(hours=STALE_HOURS))]
    if not pending:
        print("No pending research requests.")
    for r in pending:
        print(f"{r['id']}: {r['mode']} {r['ticker']} ({r['name']}), requested {r['requestedAt']}, status {r['status']}")
        print(f"   command: {r['command']}")
        if r.get("note"):
            print(f"   owner's note: {r['note']}")
        for f in r.get("files") or []:
            print(f"   report: {f}")
        for p in r.get("problems") or []:
            print(f"   problem: {p}")
    return 0


def remove_reports(ticker=None):
    """Delete downloaded report PDFs once their research is done. The figures are in the research
    record with report and page; reports/<CODE>/index.json keeps each report's id, title, date and
    CSE link, so /update still knows what was read and download() fetches a file again if it's needed.
    PDFs a pending or in-progress request still lists are kept. Deletions are staged with git rm."""
    reqs = load_requests()
    keep = {f for r in reqs["requests"] if r["status"] in ("pending", "in-progress") for f in r.get("files") or []}
    folders = [REPORTS / ticker] if ticker else sorted(d for d in REPORTS.iterdir() if d.is_dir()) if REPORTS.exists() else []
    count = size = 0
    for folder in folders:
        if not folder.is_dir():
            continue
        gone = []
        for pdf in sorted(folder.glob("*.pdf")):
            rel = pdf.relative_to(ROOT).as_posix()
            if rel in keep:
                continue
            size += pdf.stat().st_size
            gone.append(rel)
        if not gone:
            continue
        tracked = subprocess.run(["git", "rm", "-q", "--ignore-unmatch", "--", *gone], cwd=ROOT, capture_output=True)
        for rel in gone:
            (ROOT / rel).unlink(missing_ok=True)
        count += len(gone)
        index = downloaded(folder.name)
        day = now().date().isoformat()
        for x in index["reports"]:
            if x.get("file") in gone:
                x["removed"] = day
        if index["reports"]:
            write_json(folder / "index.json", index)
        if tracked.returncode and tracked.stderr:
            print(f"git rm: {tracked.stderr.decode().strip()}")
    if count:
        print(f"Removed {count} report PDF(s), {size / 1048576:.0f} MB (links kept in index.json).")
    return count


def finish(rid, status, result):
    reqs = load_requests()
    for r in reqs["requests"]:
        if r["id"] == rid:
            r["status"], r["result"], r["finishedAt"] = status, result, now().isoformat()
            write_json(REQUESTS, reqs)
            print(f"{rid}: {status}")
            remove_reports(r["ticker"])
            if status == "failed":
                say(f"⚠️ {html.escape(r['name'])} ({r['ticker']}): the {r['mode']} couldn't be finished. {html.escape(result)}", r.get("messageId"))
            return 0
    print(f"No request {rid}.")
    return 1


def merge_queue(theirs, ours):
    """The queue on main plus this run's new requests. A request already on main keeps main's copy:
    a research run may have marked it done or failed meanwhile."""
    have = {r.get("id") for r in theirs.get("requests", [])}
    added = [r for r in ours.get("requests", []) if r.get("id") not in have]
    return dict(theirs, requests=list(theirs.get("requests", [])) + added), added


def unsaved(ours, theirs, message_id=None):
    """This run's requests that aren't on main: tell the owner to send them again."""
    have = {r.get("id") for r in theirs.get("requests", [])}
    lost = [r for r in ours.get("requests", []) if r.get("id") not in have and r.get("status") == "pending"]
    if not lost:
        return []
    names = ", ".join(html.escape(r.get("ticker") or r.get("id", "?")) for r in lost)
    cmd = (lost[0].get("command") or "").strip()
    say(f"⚠️ Couldn't save the request for {names} (another run was saving at the same moment), so it "
        f"hasn't started: ignore the ⏳ above. Send it again{f': <code>{html.escape(cmd)}</code>' if cmd else ''}.",
        message_id)
    return lost


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    if args[0] == "check":
        return check(args[1], args[2] if len(args) > 2 and args[2] else None)
    if args[0] == "stale":
        print(f"Marked {len(mark_stale())} unfinished request(s) as failed.")
        return 0
    if args[0] == "list" and "--ids" in args:
        return list_pending(args[args.index("--ids") + 1:])
    if args[0] == "list":
        return list_pending()
    if args[0] == "cleanup":
        remove_reports()
        return 0
    if args[0] == "merge-queue" and len(args) == 3:
        merged, added = merge_queue(read_json(Path(args[1]), {"requests": []}), read_json(Path(args[2]), {"requests": []}))
        write_json(REQUESTS, merged)
        print(f"Queue merged: {len(added)} new request(s) added to the saved queue.")
        return 0
    if args[0] == "unsaved" and len(args) >= 2:
        unsaved(read_json(Path(args[1]), {"requests": []}), load_requests(), args[2] if len(args) > 2 and args[2] else None)
        return 0
    if args[0] in ("done", "failed") and len(args) >= 3:
        return finish(args[1], args[0], args[2])
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
