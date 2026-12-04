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

let calls, githubAnswer;
globalThis.fetch = async (url, opts = {}) => {
  calls.push({ url: String(url), body: opts.body ? JSON.parse(opts.body) : null });
  if (String(url).includes("api.github.com")) {
    if (githubAnswer === "down") throw new Error("network");
    return new Response(null, { status: githubAnswer });
  }
  return new Response(JSON.stringify({ ok: true, result: {} }), { status: 200 });
};

beforeEach(() => { calls = []; githubAnswer = 204; });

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
const ASK = "⚠️ These failed to download after 3 tries (4 Dec, 6 posts):\n• post 612: 📄 AR.pdf: larger than 20 MB\nReply yes to build the summary without them.";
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
  assert.match(telegram[0].body.text, /Reply yes to a <i>failed to download<\/i> message/);
});
