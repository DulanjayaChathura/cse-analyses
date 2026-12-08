/*
 * /summary listener for the CSE share analyses site (Cloudflare Worker).
 *
 * A second Telegram bot ("helper bot") is an admin of the channel and sends every
 * new channel post here (a Telegram webhook). When the post is a summary command
 * ("/summary", "/summary12", "/summary-12", "/summary 12"), this worker starts the
 * "Collect broker messages" workflow on GitHub (broker.yml). That workflow is the gate:
 * once the posts are collected and pushed it starts the Claude summary task itself
 * (scripts/broker_gate.py) and replies in the channel, or says the collection failed or
 * there was nothing new. If a file or link failed to download it asks first; the owner's
 * "yes" reply to that question comes back here and starts it anyway. This worker replies
 * only if GitHub can't be reached.
 * For "/update CODE", "/add CODE" and "/redo CODE" it starts the "Research request"
 * workflow on GitHub (research-request.yml), which checks the command, downloads the
 * reports and starts the "Research on request" Claude task; that workflow replies in
 * the channel itself (within about a minute). This worker replies only if GitHub
 * can't be reached.
 * A plain reply (e.g. just "update all", or no text at all) to one of the "New report
 * on the CSE" announcements (report_watch.py) is read the same way: every ticker code
 * in parentheses in the announcement is pulled out and turned into one /update (or
 * /add, /redo, /redo … full if the reply says so) for all of them. A reply that says
 * anything else (a real note) is left alone — use an explicit /update CODE1 CODE2 ...
 * for that.
 * Every other post is ignored. The main bot keeps collecting posts as before.
 *
 * Stars: the site's ☆ buttons read and save the starred companies here
 * (GET /stars, POST /stars {"ticker": "DIAL.N0000", "starred": true}), kept in the
 * STARS KV namespace. There's no key: only pages on the site's own address are
 * answered (SITE_ORIGIN), so anyone who opens the site can star or unstar.
 *
 * Settings (Cloudflare → the worker → Settings → Variables and Secrets):
 *   BOT_TOKEN       secret  the helper bot's token from @BotFather
 *   CHANNEL         text    optional: the channel id (-100…) or @username, to accept
 *                           commands from that channel only (the helper bot should
 *                           only be in your channel anyway)
 *   WEBHOOK_SECRET  secret  any long random text you make up
 *   GITHUB_TOKEN    secret  GitHub fine-grained token: cse-analyses only, Actions read and write
 *   (ROUTINE_URL and ROUTINE_TOKEN are no longer used: the broker summary task is started
 *    by broker.yml with the GitHub secrets BROKER_ROUTINE_URL and BROKER_ROUTINE_TOKEN.
 *    They can be deleted here.)
 *   REPO            text    optional, default DulanjayaChathura/cse-analyses
 *   STARS           KV      binding to a KV namespace (e.g. "cse-stars") for the starred companies
 *   SITE_ORIGIN     text    optional, default https://dulanjayachathura.github.io
 *
 * After saving the settings, open https://<this worker's address>/setup?key=<WEBHOOK_SECRET>
 * once in a browser. It connects the helper bot to this worker.
 */
const COMMAND = /^\/summary(?:[-\s]?(\d{1,2}))?(?:@\w+)?(?:\s+(redo))?$/i;
const RESEARCH = /^\/(update|add|redo)(?:@\w+)?\s+\S/i;
const TICKER_IN_PARENS = /\(([A-Z][A-Z0-9&]{0,9}\.[A-Z]\d{4})\)/g;
const REPLY_ACK = /^(all|please|pls|ok(ay)?|yes|go(\s+ahead)?|do\s*it|k|full)?$/i;
const REPLY_PREFIX = "⏳"; // the collector skips posts starting with this
const ALERT = /^\/(alert|unalert|alerts)(?:@\w+)?(?:\s|$)/i;
const COMMANDS = /^\/commands?(?:@\w+)?\s*$/i;
const PORTFOLIO = /^\/(buy|sell|div|holdings|trades|undo|edit)(?:@\w+)?(?:\s|$)/i;

// The reply to /command: every command the channel understands. Keep it in step with
// listener/README.md when a command is added or changed.
const COMMAND_LIST = [
  "ℹ️ <b>Commands you can post here</b>",
  "",
  "<b>Broker summary</b> (uses Claude)",
  "/summary: the broker posts since your last summary command → today's summary (created, or added to). Today = the date where you are (your time zone)",
  "/summary12: the same posts, filed under the 12th of this month (last month if the 12th hasn't come yet)",
  "/summary12 redo: replaces the 12th's summary with the posts since your last summary command; if there are none, rewrites the 12th from the posts it already has",
  "Deleted a summary command? It's ignored from your next summary command on, so a redo after it covers the posts before it too",
  "The same command twice with no posts in between: the second is ignored (you get a short note)",
  "Tap <i>Build summary without them</i> (or reply yes) on a <i>Couldn't download</i> message to summarise without those files",
  "",
  "<b>Company research</b> (uses Claude; several codes at once is still one run)",
  "/update DIAL: update from a new report (reports downloaded from the CSE)",
  "/add COMB: first analysis of a new company (/add COMB 2: last 2 annual reports)",
  "/redo DIAL: redo the valuation from the saved figures, no reports",
  "/redo DIAL full: rebuild everything from the reports",
  "Add a note after the codes, e.g. /redo DIAL use 13% discount rate",
  "Reply \"ok\" (or \"redo full\") to a <i>New report on the CSE</i> message to update every company in it",
  "Reply \"full\" or \"ok\" to an <i>Older research template</i> message: rebuild from the reports, or go ahead as asked",
  "",
  "<b>Price alerts</b> (no Claude)",
  "/alert DIAL below 45: alert when the price falls to Rs 45 or lower",
  "/alert COMB above 220 take profit: alert when it rises to Rs 220 (text after the price is a note)",
  "/alert DIAL 45: below or above, worked out from today's price",
  "/unalert DIAL: remove Dialog's alerts (/unalert DIAL below: just that one)",
  "/alerts: list your alerts with today's prices",
  "Buy and strong-buy prices of watch-list companies alert automatically.",
  "",
  "<b>Portfolio</b> (no Claude; kept encrypted)",
  "/buy COCR 200 95.20: bought 200 at Rs 95.20 today (fees of 1.12% added)",
  "/buy COCR 200 95.20 11/27: on another day (also 27, yesterday or 2026-11-27)",
  "/sell DIAL 100 46: a sale (add fees 52 to give your contract note's fees)",
  "/holdings: what you hold, its value and return",
  "/trades: your trades and dividends, numbered; /undo removes the last (or /undo 12)",
  "/edit 12 buy COCR 200 95.20 11/27: change trade 12 (also on the Portfolio page: ✏️)",
  "Dividends are read from the CSE's announcements by themselves (/div COMB 6.50 2026-04-16 only for a missing one)",
  "",
  "/command: this list",
].join("\n");
const STAR_TICKER = /^[A-Z][A-Z0-9&]{0,9}\.[A-Z]\d{4}$/;
const MAX_STARS = 200;

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/setup") {
      if (url.searchParams.get("key") !== env.WEBHOOK_SECRET) return new Response("Wrong key.", { status: 403 });
      const res = await telegram(env, "setWebhook", {
        url: `${url.origin}/telegram`,
        secret_token: env.WEBHOOK_SECRET,
        allowed_updates: ["channel_post", "callback_query"],   // callback_query: button taps
        drop_pending_updates: true,
      });
      const info = await telegram(env, "getWebhookInfo", {});
      return json({ setWebhook: res, webhook: info });
    }

    if (url.pathname === "/stars") return stars(request, env);
    if (url.pathname === "/portfolio") return portfolioFromSite(request, env);

    if (request.method === "GET" && url.pathname === "/") {
      return new Response("CSE /summary listener is running.");
    }

    if (request.method !== "POST" || url.pathname !== "/telegram") return new Response("Not found", { status: 404 });
    if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) return new Response("Forbidden", { status: 403 });

    const update = await request.json().catch(() => ({}));
    if (update.callback_query) {
      const cq = update.callback_query;
      if (!sameChat((cq.message || {}).chat || {}, env.CHANNEL)) return new Response("ignored");
      ctx.waitUntil(buttonTap(env, cq));
      return new Response("ok");
    }
    const post = update.channel_post;
    if (!post || !sameChat(post.chat || {}, env.CHANNEL)) return new Response("ignored");
    const text = (post.text || "").trim();

    if (COMMANDS.test(text)) {
      ctx.waitUntil(telegram(env, "sendMessage", {
        chat_id: post.chat.id, text: COMMAND_LIST, parse_mode: "HTML",
        reply_to_message_id: post.message_id, disable_notification: true,
      }));
      return new Response("ok");
    }
    if (PORTFOLIO.test(text)) {
      ctx.waitUntil(portfolio(env, post, text));
      return new Response("ok");
    }
    if (ALERT.test(text)) {
      ctx.waitUntil(dispatch(env, post, "alert-command.yml", text, "alert"));
      return new Response("ok");
    }

    // "yes" (go, ok, start…) in reply to the gate's "failed to download" question: summarise
    // without what failed (broker_gate.py --action go).
    if (isSummaryYes(post)) {
      ctx.waitUntil(collect(env, post, "go"));
      return new Response("ok");
    }
    const replyText = replyCommand(post);
    if (replyText) {
      ctx.waitUntil(research(env, post, replyText));
      return new Response("ok");
    }
    if (RESEARCH.test(text)) {
      ctx.waitUntil(research(env, post, text));
      return new Response("ok");
    }
    const m = text.match(COMMAND);
    if (!m) return new Response("ignored");

    // Answer Telegram at once; do the work in the background.
    ctx.waitUntil(collect(env, post, "summary", m[1] ? Number(m[1]) : null, Boolean(m[2])));
    return new Response("ok");
  },
};

// broker_gate.py's question when a download failed starts with this (ASK_HEADING there).
// It carries a "Build summary without them" button (callback data BUTTON_GO); a "yes"
// reply to it works too, for when the question had to be posted without the button.
const SUMMARY_ASK = "⚠️ Couldn't download these";
const BUTTON_GO = "summary:go";
const YES = /^(yes|y|yeah|yep|go|go ahead|ok|okay|k|start|build( it)?|do it)[.!]?$/i;

function isSummaryYes(post) {
  const orig = post.reply_to_message;
  return Boolean(orig && (orig.text || "").startsWith(SUMMARY_ASK) && YES.test((post.text || "").trim()));
}

// A tap on the question's "Build summary without them" button. Only the channel's admins can
// start it. The button is replaced by "✅ Starting…" so it can't be tapped twice; if GitHub
// can't be reached it's put back with the reason, so it can be tapped again.
async function buttonTap(env, cq) {
  const msg = cq.message || {};
  if (cq.data !== BUTTON_GO || !(msg.text || "").startsWith(SUMMARY_ASK)) {
    await telegram(env, "answerCallbackQuery", { callback_query_id: cq.id });
    return;
  }
  const member = await telegram(env, "getChatMember", { chat_id: msg.chat.id, user_id: cq.from.id });
  const status = ((member && member.result) || {}).status;
  if (!["creator", "administrator"].includes(status)) {
    await telegram(env, "answerCallbackQuery", {
      callback_query_id: cq.id, text: "Only the channel's admins can start the summary.", show_alert: true,
    });
    return;
  }
  await telegram(env, "answerCallbackQuery", { callback_query_id: cq.id, text: "Starting the summary…" });
  await telegram(env, "editMessageText", {
    chat_id: msg.chat.id, message_id: msg.message_id, text: `${msg.text}\n\n✅ Starting the summary without them`,
  });
  const problem = await collect(env, msg, "go", null, false, true);
  if (problem) {
    await telegram(env, "editMessageText", {
      chat_id: msg.chat.id, message_id: msg.message_id,
      text: `${msg.text}\n\n⚠️ Couldn't start it (${problem}). Tap again in a few minutes.`,
      reply_markup: { inline_keyboard: [[{ text: "Build summary without them", callback_data: BUTTON_GO }]] },
    });
  }
}

// Start the "Collect broker messages" workflow (broker.yml). That workflow is the gate: once
// the posts are collected and pushed it starts the Claude summary task itself
// (scripts/broker_gate.py), or asks first when a download failed, and replies in the channel.
// action: "summary" after /summary, "go" after the owner's yes.
async function collect(env, post, action, day = null, redo = false, quiet = false) {
  const repo = env.REPO || "DulanjayaChathura/cse-analyses";
  let problem = null;
  try {
    const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/broker.yml/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "cse-summary-listener",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { summary: String(post.message_id), action } }),
    });
    if (!r.ok) problem = `GitHub answered ${r.status}`;
  } catch (e) {
    problem = "GitHub couldn't be reached";
  }
  if (!problem || quiet) return problem;
  const target = day ? `for the ${ordinal(day)}` : "";
  await telegram(env, "sendMessage", {
    chat_id: post.chat.id,
    text: `${REPLY_PREFIX} Summary ${redo ? "rewrite " : ""}${target} not started: the collection couldn't be started (${problem}). Send ${action === "go" ? "yes" : "the command"} again in a few minutes.`.replace("  ", " "),
    reply_to_message_id: post.message_id,
    disable_notification: true,
  });
}

async function research(env, post, text) {
  const repo = env.REPO || "DulanjayaChathura/cse-analyses";
  let problem = null;
  try {
    const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/research-request.yml/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "cse-summary-listener",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { text: text.slice(0, 500), message_id: String(post.message_id) } }),
    });
    if (!r.ok) problem = `GitHub ${r.status}`;
  } catch (e) {
    problem = "GitHub unreachable";
  }
  if (problem) {
    await telegram(env, "sendMessage", {
      chat_id: post.chat.id,
      text: `⚠️ Couldn't start the request (${problem}). Nothing was started; try again later.`,
      reply_to_message_id: post.message_id,
      disable_notification: true,
    });
  }
}

// Starts a GitHub workflow that takes the command text; tells the channel if it can't.
// Portfolio commands are sealed (AES-256-GCM with PORTFOLIO_LINK_KEY, the same random key as the
// GitHub secret) before they're passed to GitHub, because a workflow's inputs show in its public logs.
async function seal(env, text) {
  const raw = Uint8Array.from(atob(env.PORTFOLIO_LINK_KEY), (c) => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(text.slice(0, 400))));
  const b64 = (u) => btoa(String.fromCharCode(...u));
  return `enc:${b64(iv)}:${b64(ct)}`;
}

async function portfolio(env, post, text) {
  if (!env.PORTFOLIO_LINK_KEY) {
    await telegram(env, "sendMessage", {
      chat_id: post.chat.id, reply_to_message_id: post.message_id, disable_notification: true,
      text: "⚠️ The portfolio isn't set up yet: the worker needs the PORTFOLIO_LINK_KEY secret (see listener/README.md). Nothing was recorded.",
    });
    return;
  }
  await dispatch(env, post, "portfolio-command.yml", await seal(env, text), "portfolio");
}

// Starts a workflow with {text, message_id}; returns null, or what went wrong.
async function startWorkflow(env, workflow, text, messageId) {
  const repo = env.REPO || "DulanjayaChathura/cse-analyses";
  try {
    const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "cse-summary-listener",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { text: text.slice(0, 500), message_id: messageId } }),
    });
    return r.ok ? null : `GitHub ${r.status}`;
  } catch (e) {
    return "GitHub unreachable";
  }
}

// The Portfolio page's "Add" form and delete buttons (assets/js/portfolio-edit.js). Only the owner:
// the page sends a write token made from the passphrase (PBKDF2), and the worker keeps only its
// SHA-256 (PORTFOLIO_WRITE_HASH; the page shows it under "Set up saving from this page").
// The command then goes the same way as one typed in Telegram, sealed, and the channel gets the reply.
const SITE_COMMAND = /^\/(buy|sell|div|undo|edit)(?:\s[^\n]{0,120})?$/i;

async function portfolioFromSite(request, env) {
  const site = (env.SITE_ORIGIN || "https://dulanjayachathura.github.io").replace(/\/$/, "");
  const cors = {
    "Access-Control-Allow-Origin": site,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    "Cache-Control": "no-store",
    "Vary": "Origin",
  };
  const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  if ((request.headers.get("Origin") || "") !== site) return reply({ error: "Only the site can use this." }, 403);
  if (request.method !== "POST") return reply({ error: "POST only." }, 405);
  if (!env.PORTFOLIO_WRITE_HASH || !env.PORTFOLIO_LINK_KEY) {
    return reply({ error: "Saving from the page isn't set up on the worker yet (PORTFOLIO_WRITE_HASH)." }, 503);
  }
  const body = await request.json().catch(() => ({}));
  const token = String(body.token || ""), command = String(body.command || "").trim();
  if (!/^[0-9a-f]{64}$/.test(token) || (await sha256hex(token)) !== String(env.PORTFOLIO_WRITE_HASH).trim().toLowerCase()) {
    return reply({ error: "This passphrase can't save. Unlock with the right one." }, 403);
  }
  if (!SITE_COMMAND.test(command)) return reply({ error: "Only /buy, /sell, /edit, /div and /undo." }, 400);
  const problem = await startWorkflow(env, "portfolio-command.yml", await seal(env, command), "");
  return problem ? reply({ error: `Not saved: ${problem}. Try again in a minute.` }, 502) : reply({ ok: true });
}

async function sha256hex(text) {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  return [...d].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function dispatch(env, post, workflow, text, what) {
  const problem = await startWorkflow(env, workflow, text, String(post.message_id));
  if (problem) {
    await telegram(env, "sendMessage", {
      chat_id: post.chat.id,
      text: `⚠️ Couldn't start the ${what} command (${problem}). Nothing changed; try again later.`,
      reply_to_message_id: post.message_id,
      disable_notification: true,
    });
  }
}

// A plain reply ("update all", "", "redo full", ...) to a message listing ticker codes
// in parentheses — e.g. a "New report on the CSE" announcement — becomes one /update
// (or /add, /redo) for every code in it. Returns null if this isn't that: no codes in
// the original message, or the reply says something more than a short acknowledgement
// (a real note needs an explicit /update CODE1 CODE2 ... instead, so it isn't guessed at).
function replyCommand(post) {
  const orig = post.reply_to_message;
  if (!orig || !orig.text) return null;

  // A reply to an "Older research template" question (research_request.py): "full" rebuilds
  // those companies from the reports; "ok" runs the command as asked, skipping the check.
  const asked = orig.text.match(/^Asked: (\/(?:update|redo)\b.*)$/m);
  if (asked) {
    const reply = (post.text || "").trim().replace(/^(please|pls)\s+/i, "");
    const [, verb, rest] = asked[1].match(/^\/(\w+)\s+(.*)$/);
    const codes = rest.split(/\s+/).filter((x) => /^[A-Z][A-Z0-9&]{0,9}\.[A-Z]\d{4}$/.test(x));
    const note = rest.split(/\s+/).slice(codes.length).join(" ");
    if (/^(\/?redo\s+)?full$/i.test(reply)) return `/redo ${codes.join(" ")} full${note ? " " + note : ""}`;
    if (/^(ok(ay)?|yes|go(\s+ahead)?|do\s*it|k)$/i.test(reply)) return `${asked[1]} --as-is`;
    return null;
  }

  const codes = [...new Set([...orig.text.matchAll(TICKER_IN_PARENS)].map((m) => m[1]))];
  if (!codes.length) return null;

  let rest = (post.text || "").trim().replace(/^(please|pls)\s+/i, "");
  let verb = "update";
  const vm = rest.match(/^\/?(update|add|redo)\b\s*(.*)$/i);
  if (vm) {
    verb = vm[1].toLowerCase();
    rest = vm[2].trim();
  }
  if (!REPLY_ACK.test(rest)) return null;

  const full = verb === "redo" && /\bfull\b/i.test(post.text || "") ? " full" : "";
  return `/${verb} ${codes.join(" ")}${full}`;
}

function sameChat(chat, wanted) {
  wanted = String(wanted || "").trim();
  if (!wanted) return chat.type === "channel";
  return String(chat.id) === wanted || ("@" + (chat.username || "")).toLowerCase() === wanted.toLowerCase();
}

function ordinal(n) {
  const s = n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return n + s;
}

async function telegram(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json().catch(() => ({ ok: false, status: r.status }));
}

function json(obj) {
  return new Response(JSON.stringify(obj, null, 2), { headers: { "Content-Type": "application/json" } });
}

/* ---------- Stars (the site's ☆ buttons) ---------- */
async function stars(request, env) {
  const site = (env.SITE_ORIGIN || "https://dulanjayachathura.github.io").replace(/\/$/, "");
  const origin = request.headers.get("Origin") || "";
  const cors = {
    "Access-Control-Allow-Origin": site,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    "Cache-Control": "no-store",
    "Vary": "Origin",
  };
  const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  if (origin !== site) return reply({ error: "Only the site can use this." }, 403);
  if (!env.STARS) return reply({ error: "STARS isn't set up on the worker." }, 503);

  const load = async () => {
    const list = await env.STARS.get("stars", "json");
    return Array.isArray(list) ? list.filter((t) => STAR_TICKER.test(t)) : [];
  };
  if (request.method === "GET") return reply({ stars: await load() });
  if (request.method !== "POST") return reply({ error: "GET or POST only." }, 405);

  const body = await request.json().catch(() => ({}));
  const ticker = String(body.ticker || "").toUpperCase();
  if (!STAR_TICKER.test(ticker) || typeof body.starred !== "boolean") return reply({ error: "Send {ticker, starred}." }, 400);
  let list = await load();
  if (body.starred && !list.includes(ticker)) {
    if (list.length >= MAX_STARS) return reply({ error: `At most ${MAX_STARS} stars.` }, 400);
    list.push(ticker);
  } else if (!body.starred) {
    list = list.filter((t) => t !== ticker);
  }
  list.sort();
  await env.STARS.put("stars", JSON.stringify(list));
  return reply({ stars: list });
}
