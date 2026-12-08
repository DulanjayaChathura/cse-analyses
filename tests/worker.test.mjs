// Tests for listener/worker.js (the Cloudflare worker behind the Telegram commands).
//
// The real worker is loaded and fed made-up Telegram posts. fetch() is replaced by a
// recorder, so every call the worker tries to make (GitHub, Telegram, Claude) is captured
// instead of sent. Nothing real is contacted.
//
// Run:  node --test tests/

import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import worker from "../listener/worker.js";

const env = {
  WEBHOOK_SECRET: "s3cret", BOT_TOKEN: "bot", GITHUB_TOKEN: "gh", CHANNEL: "-100",
  REPO: "DulanjayaChathura/cse-analyses",
  ROUTINE_URL: "https://api.anthropic.com/v1/claude_code/routines/trig_x/fire", ROUTINE_TOKEN: "old",
};

let calls, githubAnswer, memberStatus;
globalThis.fetch = async (url, opts = {}) => {
  calls.push({ url: String(url), body: opts.body ? JSON.parse(opts.body) : null });
  if (String(url).includes("api.github.com")) {
    if (githubAnswer === "down") throw new Error("network");
    return new Response(null, { status: githubAnswer });
  }
  if (String(url).endsWith("/getChatMember")) {
    return new Response(JSON.stringify({ ok: true, result: { status: memberStatus } }), { status: 200 });
  }
  return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
};

beforeEach(() => { calls = []; githubAnswer = 204; memberStatus = "administrator"; });

const channelPost = (text, id = 600) => new Request("https://worker.example/telegram", {
  method: "POST",
  headers: { "X-Telegram-Bot-Api-Secret-Token": env.WEBHOOK_SECRET, "Content-Type": "application/json" },
  body: JSON.stringify({ update_id: 1, channel_post: { message_id: id, date: 1764850000, chat: { id: -100, type: "channel" }, text } }),
});

// Run the worker and wait for the work it hands to ctx.waitUntil.
async function send(request) {
  const pending = [];
  const res = await worker.fetch(request, env, { waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  return {
    res,
    github: calls.filter((c) => c.url.includes("api.github.com")),
    telegram: calls.filter((c) => c.url.includes("api.telegram.org")),
    claude: calls.filter((c) => c.url.includes("anthropic.com")),
  };
}

test("/summary starts only the collection (broker.yml), with the command's id, and never Claude", async () => {
  const { github, telegram, claude } = await send(channelPost("/summary", 600));
  assert.equal(github.length, 1);
  assert.ok(github[0].url.endsWith("/actions/workflows/broker.yml/dispatches"));
  assert.deepEqual(github[0].body, { ref: "main", inputs: { summary: "600", action: "summary" } });
  assert.equal(claude.length, 0, "the worker must not start Claude: broker.yml's gate does");
  assert.equal(telegram.length, 0, "no reply when the collection started: the gate replies");
});

test("/summary12 redo also starts only the collection", async () => {
  const { github, claude } = await send(channelPost("/summary12 redo", 601));
  assert.equal(github.length, 1);
  assert.equal(github[0].body.inputs.summary, "601");
  assert.equal(claude.length, 0);
});

test("GitHub refuses (500): the channel is told, Claude is not started", async () => {
  githubAnswer = 500;
  const { telegram, claude } = await send(channelPost("/summary", 602));
  assert.equal(claude.length, 0);
  assert.equal(telegram.length, 1);
  assert.match(telegram[0].body.text, /not started/);
  assert.match(telegram[0].body.text, /500/);
  assert.equal(telegram[0].body.reply_to_message_id, 602);
});

test("GitHub unreachable: the channel is told, Claude is not started", async () => {
  githubAnswer = "down";
  const { telegram, claude } = await send(channelPost("/summary", 603));
  assert.equal(claude.length, 0);
  assert.equal(telegram.length, 1);
  assert.match(telegram[0].body.text, /couldn't be reached/);
});

test("a request without the right secret is refused and nothing is called", async () => {
  const request = new Request("https://worker.example/telegram", {
    method: "POST", headers: { "X-Telegram-Bot-Api-Secret-Token": "wrong" }, body: "{}",
  });
  const { res } = await send(request);
  assert.equal(res.status, 403);
  assert.equal(calls.length, 0);
});

test("an ordinary broker post starts nothing", async () => {
  await send(channelPost("HNB Stockbrokers : News highlights", 604));
  assert.equal(calls.length, 0);
});

test("a post from another chat is ignored", async () => {
  const request = new Request("https://worker.example/telegram", {
    method: "POST",
    headers: { "X-Telegram-Bot-Api-Secret-Token": env.WEBHOOK_SECRET, "Content-Type": "application/json" },
    body: JSON.stringify({ update_id: 2, channel_post: { message_id: 9, date: 1764850000, chat: { id: -999, type: "channel" }, text: "/summary" } }),
  });
  await send(request);
  assert.equal(calls.length, 0);
});

// ---- the "yes" reply to the gate's "failed to download" question ----
const ASK = "⚠️ Couldn't download these (4 Dec, 6 posts):\n• 📄 AR.pdf: too big for Telegram bots (over 20 MB)\nReply yes to build the summary without them.";
const replyTo = (text, original, id = 650) => new Request("https://worker.example/telegram", {
  method: "POST",
  headers: { "X-Telegram-Bot-Api-Secret-Token": env.WEBHOOK_SECRET, "Content-Type": "application/json" },
  body: JSON.stringify({ update_id: 3, channel_post: { message_id: id, date: 1764850000, chat: { id: -100, type: "channel" }, text,
    reply_to_message: { message_id: 640, date: 1764849000, chat: { id: -100, type: "channel" }, text: original } } }),
});

for (const answer of ["yes", "Yes", "go", "ok", "Go ahead", "yes!"]) {
  test(`"${answer}" in reply to the question starts the summary anyway (action go), never Claude directly`, async () => {
    const { github, claude, telegram } = await send(replyTo(answer, ASK));
    assert.equal(github.length, 1);
    assert.ok(github[0].url.endsWith("/actions/workflows/broker.yml/dispatches"));
    assert.deepEqual(github[0].body, { ref: "main", inputs: { summary: "650", action: "go" } });
    assert.equal(claude.length, 0);
    assert.equal(telegram.length, 0);
  });
}

test("any other reply to the question starts nothing", async () => {
  await send(replyTo("why did it fail?", ASK));
  assert.equal(calls.length, 0);
});

test(`"yes" in reply to some other message starts nothing`, async () => {
  await send(replyTo("yes", "HNB Stockbrokers : Market update"));
  assert.equal(calls.length, 0);
});

test(`a plain "yes" that isn't a reply starts nothing`, async () => {
  await send(channelPost("yes", 651));
  assert.equal(calls.length, 0);
});

test("the yes reply when GitHub can't be reached: the channel is told to send yes again", async () => {
  githubAnswer = "down";
  const { telegram, claude } = await send(replyTo("yes", ASK));
  assert.equal(claude.length, 0);
  assert.equal(telegram.length, 1);
  assert.match(telegram[0].body.text, /Send yes again/);
});

test("the help list mentions the yes reply", async () => {
  const { telegram } = await send(channelPost("/command", 652));
  assert.match(telegram[0].body.text, /Build summary without them<\/i> \(or reply yes\)/);
});

// ---- the "Build summary without them" button ----
const QUESTION = "⚠️ Couldn't download these (4 Dec, 6 posts):\n• 📄 AR.pdf: too big for Telegram bots (over 20 MB)";
const tap = ({ data = "summary:go", text = QUESTION, chat = -100 } = {}) => new Request("https://worker.example/telegram", {
  method: "POST",
  headers: { "X-Telegram-Bot-Api-Secret-Token": env.WEBHOOK_SECRET, "Content-Type": "application/json" },
  body: JSON.stringify({ update_id: 7, callback_query: { id: "cb1", from: { id: 42 }, data,
    message: { message_id: 660, date: 1764850000, chat: { id: chat, type: "channel" }, text } } }),
});
const tg = (list, method) => list.filter((c) => c.url.endsWith("/" + method));

test("an admin's tap starts the summary (action go), confirms, and removes the button", async () => {
  const { github, telegram, claude } = await send(tap());
  assert.equal(claude.length, 0);
  assert.equal(github.length, 1);
  assert.deepEqual(github[0].body, { ref: "main", inputs: { summary: "660", action: "go" } });
  assert.deepEqual(tg(telegram, "getChatMember")[0].body, { chat_id: -100, user_id: 42 });
  assert.equal(tg(telegram, "answerCallbackQuery")[0].body.text, "Starting the summary…");
  const [edit] = tg(telegram, "editMessageText");
  assert.equal(edit.body.message_id, 660);
  assert.ok(edit.body.text.endsWith("✅ Starting the summary without them"));
  assert.equal(edit.body.reply_markup, undefined, "the button is gone");
});

test("the channel's creator can tap it too", async () => {
  memberStatus = "creator";
  const { github } = await send(tap());
  assert.equal(github.length, 1);
});

test("someone who isn't an admin is refused and nothing starts", async () => {
  memberStatus = "member";
  const { github, telegram } = await send(tap());
  assert.equal(github.length, 0);
  const [answer] = tg(telegram, "answerCallbackQuery");
  assert.match(answer.body.text, /Only the channel's admins/);
  assert.equal(answer.body.show_alert, true);
  assert.equal(tg(telegram, "editMessageText").length, 0);
});

test("GitHub unreachable: the button comes back with the reason, so it can be tapped again", async () => {
  githubAnswer = "down";
  const { telegram } = await send(tap());
  const edits = tg(telegram, "editMessageText");
  assert.equal(edits.length, 2);
  assert.match(edits[1].body.text, /Couldn't start it \(GitHub couldn't be reached\)\. Tap again/);
  assert.deepEqual(edits[1].body.reply_markup, { inline_keyboard: [[{ text: "Build summary without them", callback_data: "summary:go" }]] });
  assert.equal(tg(telegram, "sendMessage").length, 0, "no separate message: the question itself says so");
});

test("a tap with other data, or on another message, only closes the spinner", async () => {
  for (const req of [tap({ data: "something:else" }), tap({ text: "HNB Stockbrokers : Market update" })]) {
    calls = [];
    const { github, telegram } = await send(req);
    assert.equal(github.length, 0);
    assert.deepEqual(telegram.map((c) => c.url.split("/").pop()), ["answerCallbackQuery"]);
  }
});

test("a tap from another chat is ignored", async () => {
  await send(tap({ chat: -999 }));
  assert.equal(calls.length, 0);
});

test("the webhook setup asks Telegram for button taps as well as posts", async () => {
  const res = await worker.fetch(new Request(`https://worker.example/setup?key=${env.WEBHOOK_SECRET}`), env, { waitUntil: () => {} });
  assert.equal(res.status, 200);
  const [setWebhook] = calls.filter((c) => c.url.endsWith("/setWebhook"));
  assert.deepEqual(setWebhook.body.allowed_updates, ["channel_post", "callback_query"]);
});

test("the help list explains today, the day number, redo and repeats", async () => {
  const { telegram } = await send(channelPost("/command", 653));
  const text = telegram[0].body.text;
  assert.match(text, /today's summary \(created, or added to\)\. Today = the date where you are/);
  assert.match(text, /filed under the 12th of this month \(last month if the 12th hasn't come yet\)/);
  assert.match(text, /replaces the 12th's summary with the posts since your last summary command; if there are none, rewrites the 12th/);
  assert.match(text, /The same command twice with no posts in between: the second is ignored/);
  assert.match(text, /Deleted a summary command\? It's ignored from your next summary command on/);
});

// ---- the Portfolio page's form: POST /portfolio ----
const SITE = "https://dulanjayachathura.github.io";
const TOKEN = "a".repeat(64);
const sha = async (t) => [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t)))].map((b) => b.toString(16).padStart(2, "0")).join("");
const pfEnv = async () => ({ ...env, PORTFOLIO_LINK_KEY: btoa(String.fromCharCode(...new Uint8Array(32).fill(7))), PORTFOLIO_WRITE_HASH: await sha(TOKEN) });
const fromSite = (body, { origin = SITE, method = "POST" } = {}) => new Request("https://worker.example/portfolio", {
  method, headers: { Origin: origin, "Content-Type": "application/json" }, body: method === "POST" ? JSON.stringify(body) : undefined,
});
async function site(request, e) {
  const res = await worker.fetch(request, e || await pfEnv(), { waitUntil: () => {} });
  return { res, body: res.status === 204 ? null : await res.json(), github: calls.filter((c) => c.url.includes("api.github.com")) };
}

test("/portfolio: the owner's token starts portfolio-command.yml with the command sealed", async () => {
  const { res, body, github } = await site(fromSite({ token: TOKEN, command: "/buy COCR 200 95.2" }));
  assert.equal(res.status, 200);
  assert.deepEqual(body, { ok: true });
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), SITE);
  assert.equal(github.length, 1);
  assert.ok(github[0].url.endsWith("/actions/workflows/portfolio-command.yml/dispatches"));
  assert.match(github[0].body.inputs.text, /^enc:[A-Za-z0-9+/=]+:[A-Za-z0-9+/=]+$/);
  assert.ok(!github[0].body.inputs.text.includes("COCR"), "the command must never show in the public logs");
  assert.equal(github[0].body.inputs.message_id, "");
});

test("/portfolio: /edit from the page is accepted too", async () => {
  const { res, github } = await site(fromSite({ token: TOKEN, command: "/edit 2 buy DIAL 400 39.5 2026-05-05" }));
  assert.equal(res.status, 200);
  assert.equal(github.length, 1);
});

test("/portfolio: a wrong token, another site or a non-portfolio command is refused", async () => {
  assert.equal((await site(fromSite({ token: "b".repeat(64), command: "/undo" }))).res.status, 403);
  assert.equal((await site(fromSite({ token: "short", command: "/undo" }))).res.status, 403);
  assert.equal((await site(fromSite({ token: TOKEN, command: "/undo" }, { origin: "https://evil.example" }))).res.status, 403);
  const r = await site(fromSite({ token: TOKEN, command: "/summary" }));
  assert.equal(r.res.status, 400);
  assert.equal((await site(fromSite({ token: TOKEN, command: "/holdings" }))).res.status, 400);
  assert.equal((await site(fromSite({ token: TOKEN, command: "/buy X 1 1\n/undo" }))).res.status, 400);
  assert.equal(calls.filter((c) => c.url.includes("api.github.com")).length, 0);
});

test("/portfolio: not set up, wrong method, preflight and GitHub failing", async () => {
  assert.equal((await site(fromSite({ token: TOKEN, command: "/undo" }), env)).res.status, 503);
  assert.equal((await site(fromSite(null, { method: "GET" }))).res.status, 405);
  const pre = await worker.fetch(new Request("https://worker.example/portfolio", { method: "OPTIONS", headers: { Origin: SITE } }), env, { waitUntil: () => {} });
  assert.equal(pre.status, 204);
  assert.equal(pre.headers.get("Access-Control-Allow-Methods"), "POST, OPTIONS");
  githubAnswer = 500;
  const r = await site(fromSite({ token: TOKEN, command: "/undo 12" }));
  assert.equal(r.res.status, 502);
  assert.match(r.body.error, /Not saved: GitHub 500/);
  const bad = await worker.fetch(new Request("https://worker.example/portfolio", { method: "POST", headers: { Origin: SITE }, body: "{" }), await pfEnv(), { waitUntil: () => {} });
  assert.equal(bad.status, 403);
});
