// Tests for assets/js/portfolio-edit.js: changing the portfolio from the Portfolio page.
// The plain functions are tested directly; fetch is replaced by a recorder, so nothing real
// is contacted. The form itself (DOM) is checked in the browser preview.
//
// Run:  node --test tests/

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash, pbkdf2Sync } from "node:crypto";
import "../assets/js/portfolio-edit.js";

const PE = globalThis.PortfolioEdit;

test("buy and sell become the Telegram command", () => {
  assert.deepEqual(PE.command({ kind: "buy", code: "cocr.n0000", shares: "200", price: "95.20" }), { command: "/buy COCR 200 95.2" });
  assert.deepEqual(PE.command({ kind: "sell", code: "DIAL", shares: "1,000", price: 46, date: "2026-11-27", fees: "52" }),
    { command: "/sell DIAL 1000 46 2026-11-27 fees 52" });
  assert.deepEqual(PE.command({ kind: "buy", code: "HNB.X0000", shares: 10, price: 250.125, fees: "0" }), { command: "/buy HNB.X0000 10 250.125 fees 0" });
  assert.deepEqual(PE.command({ kind: "buy", code: "COCR", shares: 5, price: 1, fees: "  " }), { command: "/buy COCR 5 1" });
});

test("bad trades are refused with a reason", () => {
  const err = (f) => PE.command(f).error;
  assert.match(err({ kind: "buy", code: "", shares: 1, price: 1 }), /company/);
  assert.match(err({ kind: "buy", code: "COCR; rm", shares: 1, price: 1 }), /company/);
  assert.match(err({ kind: "buy", code: "COCR", shares: "1.5", price: 1 }), /whole number/);
  assert.match(err({ kind: "buy", code: "COCR", shares: "0", price: 1 }), /whole number/);
  assert.match(err({ kind: "buy", code: "COCR", shares: 1, price: "abc" }), /price/);
  assert.match(err({ kind: "buy", code: "COCR", shares: 1, price: 1, date: "27/11" }), /date/);
  assert.match(err({ kind: "sell", code: "COCR", shares: 1, price: 1, fees: "-3" }), /Fees/);
  assert.match(err({ kind: "swap", code: "COCR" }), /buy, sell or dividend/);
});

test("dividends need the XD date; payment is optional and not before it", () => {
  assert.deepEqual(PE.command({ kind: "div", code: "COMB", dps: "6.50", xd: "2026-04-08" }), { command: "/div COMB 6.5 2026-04-08" });
  assert.deepEqual(PE.command({ kind: "div", code: "COMB", dps: 6.5, xd: "2026-04-08", pay: "2026-04-16" }), { command: "/div COMB 6.5 2026-04-08 2026-04-16" });
  assert.match(PE.command({ kind: "div", code: "COMB", dps: 0, xd: "2026-04-08" }).error, /per share/);
  assert.match(PE.command({ kind: "div", code: "COMB", dps: 1, xd: "" }).error, /XD/);
  assert.match(PE.command({ kind: "div", code: "COMB", dps: 1, xd: "2026-04-08", pay: "x" }).error, /payment date/);
  assert.match(PE.command({ kind: "div", code: "COMB", dps: 1, xd: "2026-04-08", pay: "2026-04-01" }).error, /before/);
});

test("delete becomes /undo, with the entry's number", () => {
  assert.deepEqual(PE.command({ kind: "undo" }), { command: "/undo" });
  assert.deepEqual(PE.command({ kind: "undo", id: "12" }), { command: "/undo 12" });
  assert.match(PE.command({ kind: "undo", id: "x" }).error, /number/);
});

test("the write token is PBKDF2 of the passphrase with its own salt; the worker keeps its SHA-256", async () => {
  const token = await PE.writeToken("correct horse");
  assert.equal(token, pbkdf2Sync("correct horse", "cse-analyses portfolio write", 310000, 32, "sha256").toString("hex"));
  assert.equal(await PE.fingerprint(token), createHash("sha256").update(token).digest("hex"));
});

test("save posts {token, command} to the worker and reports its answer", async () => {
  const seen = [];
  const answers = [
    () => new Response(JSON.stringify({ ok: true }), { status: 200 }),
    () => new Response(JSON.stringify({ error: "This passphrase can't save." }), { status: 403 }),
    () => new Response("oops", { status: 500 }),
    () => { throw new Error("offline"); },
  ];
  globalThis.fetch = async (url, opts) => { seen.push({ url, body: JSON.parse(opts.body) }); return answers.shift()(); };
  assert.deepEqual(await PE.save("https://w.example/", "t", "/undo"), { ok: true });
  assert.deepEqual(seen[0], { url: "https://w.example/portfolio", body: { token: "t", command: "/undo" } });
  assert.deepEqual(await PE.save("https://w.example", "t", "/undo"), { ok: false, error: "This passphrase can't save." });
  assert.deepEqual(await PE.save("https://w.example", "t", "/undo"), { ok: false, error: "The worker answered 500." });
  assert.match((await PE.save("https://w.example", "t", "/undo")).error, /couldn't be reached/);
});

test("waitForChange stops when the portfolio file changes, or gives up", async () => {
  const versions = [{ data: "old" }, null, { data: "new" }];
  const sleep = async () => {};
  assert.equal(await PE.waitForChange(async () => versions.shift(), "old", { sleep, tries: 5 }), true);
  assert.equal(await PE.waitForChange(async () => { throw new Error("404"); }, "old", { sleep, tries: 3 }), false);
});

test("shortCode and esc", () => {
  assert.equal(PE.shortCode(" dial.n0000 "), "DIAL");
  assert.equal(PE.shortCode("HNB.X0000"), "HNB.X0000");
  assert.equal(PE.esc(`<a href="x">'&`), "&lt;a href=&quot;x&quot;&gt;&#39;&amp;");
});

test("changing a trade becomes /edit with its number", () => {
  assert.deepEqual(PE.command({ kind: "buy", code: "DIAL", shares: 400, price: 39.5, date: "2026-05-05", fees: 200, edit: 2 }),
    { command: "/edit 2 buy DIAL 400 39.5 2026-05-05 fees 200" });
  assert.deepEqual(PE.command({ kind: "sell", code: "DIAL.N0000", shares: 100, price: 45, edit: "3" }), { command: "/edit 3 sell DIAL 100 45" });
  assert.match(PE.command({ kind: "buy", code: "DIAL", shares: 0, price: 1, edit: 2 }).error, /whole number/);
  assert.match(PE.command({ kind: "div", code: "DIAL", dps: 1, xd: "2026-01-01", edit: 2 }).error, /Only a buy or a sale/);
  assert.match(PE.command({ kind: "buy", code: "DIAL", shares: 1, price: 1, edit: "x" }).error, /no number/);
});

test("fresh: a unique address, so a reload never gets an old copy of the portfolio", () => {
  assert.equal(PE.fresh("data/portfolio.enc.json", 123), "data/portfolio.enc.json?t=123");
  assert.equal(PE.fresh("data/x.json?a=1", 5), "data/x.json?a=1&t=5");
  assert.match(PE.fresh("data/portfolio.enc.json"), /\?t=\d{13}$/);
});

test("remember: saves or forgets the passphrase, and survives storage being off", () => {
  const box = new Map();
  const store = { setItem: (k, v) => box.set(k, v), removeItem: (k) => box.delete(k) };
  assert.equal(PE.remember(() => store, true, "secret"), true);
  assert.equal(box.get("pfPass"), "secret");
  assert.equal(PE.remember(() => store, false, "secret"), true);
  assert.equal(box.has("pfPass"), false);
  assert.equal(PE.remember(() => { throw new Error("private mode"); }, true, "secret"), false);
  assert.equal(PE.remember(() => ({ setItem() { throw new Error("full"); } }), true, "secret"), false);
});

test("priceFor: the site's price, else the market close, else the price paid", () => {
  const market = { symbols: { "XYZ.N0000": { close: 12.4, previousClose: 12, priceDate: "2026-12-18" },
    "NOPREV.N0000": { close: 5, previousClose: null, priceDate: "2026-12-18" } } };
  const site = { value: 46, change: 2.5, changePct: 5.75, date: "2026-12-18" };
  assert.deepEqual(PE.priceFor("DIAL.N0000", site, market, 40), { ...site, kind: "site" });
  const m = PE.priceFor("XYZ.N0000", null, market, 10);
  assert.equal(m.kind, "market");
  assert.equal(m.value, 12.4);
  assert.equal(m.date, "2026-12-18");
  assert.ok(Math.abs(m.change - 0.4) < 1e-9 && Math.abs(m.changePct - 10 / 3) < 1e-9);
  assert.deepEqual(PE.priceFor("NOPREV.N0000", null, market, 1), { value: 5, change: null, changePct: null, date: "2026-12-18", kind: "market" });
  assert.deepEqual(PE.priceFor("NEW.N0000", null, market, 33.5), { value: 33.5, change: null, changePct: null, date: null, kind: "bought" });
  assert.equal(PE.priceFor("NEW.N0000", { value: null }, {}, 7).kind, "bought");   // a site price without a value
  assert.equal(PE.priceFor("NEW.N0000", null, null, 7).kind, "bought");            // no market file yet
});
