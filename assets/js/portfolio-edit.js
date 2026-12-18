/* Changing the portfolio from the Portfolio page (only after it's unlocked).
   The form builds the same command you'd type in Telegram (/buy, /sell, /div, /undo) and sends it to
   the worker (listener/worker.js, POST /portfolio), which starts the same workflow; the channel gets the
   usual reply and the page reloads the portfolio when the new version is out.
   Who may save: the page makes a "write token" from the passphrase (PBKDF2, its own salt, so it's not
   the key that opens the portfolio) and the worker keeps only its SHA-256, PORTFOLIO_WRITE_HASH. The
   passphrase itself never leaves the browser. Plain functions first (tested in tests/portfolio-edit.test.mjs),
   then the form. */
(function (root) {
  const SALT = "cse-analyses portfolio write";
  const ROUNDS = 310000;
  const MAX = 1e9;
  const FEE = 0.0112;   // the CSE's costs, as scripts/portfolio_store.py FEE_RATE

  const hex = (u8) => [...u8].map((b) => b.toString(16).padStart(2, "0")).join("");

  async function writeToken(pass) {
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pass), "PBKDF2", false, ["deriveBits"]);
    const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: new TextEncoder().encode(SALT), iterations: ROUNDS }, base, 256);
    return hex(new Uint8Array(bits));
  }

  async function fingerprint(token) {
    return hex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token))));
  }

  // COCR.N0000 → COCR (a short code means the voting share); other share classes keep the full code
  const shortCode = (ticker) => String(ticker || "").trim().toUpperCase().replace(/\.N0000$/, "");
  const num = (x) => (typeof x === "number" ? x : Number(String(x ?? "").replace(/,/g, "").trim()));
  const ok = (x, whole) => Number.isFinite(x) && x > 0 && x < MAX && (!whole || Number.isInteger(x));
  const isDate = (d) => /^\d{4}-\d{2}-\d{2}$/.test(d || "") && !Number.isNaN(Date.parse(d));
  const plain = (x) => String(Math.round(x * 10000) / 10000);

  /* {kind: "buy"|"sell"|"div"|"undo", code, shares, price, date, fees, dps, xd, pay, id, edit}
     → {command} or {error}. With `edit` (a trade's number), a buy or sale replaces that trade: /edit 12 buy …. */
  function command(f) {
    const kind = String(f.kind || "");
    if (f.edit !== undefined && f.edit !== null && f.edit !== "") {
      if (!Number.isInteger(num(f.edit)) || num(f.edit) <= 0) return { error: "That entry has no number." };
      if (kind !== "buy" && kind !== "sell") return { error: "Only a buy or a sale can be changed." };
      const r = command({ ...f, edit: null });
      return r.error ? r : { command: r.command.replace(/^\//, `/edit ${num(f.edit)} `) };
    }
    if (kind === "undo") {
      if (f.id === undefined || f.id === null || f.id === "") return { command: "/undo" };
      return Number.isInteger(num(f.id)) && num(f.id) > 0 ? { command: `/undo ${num(f.id)}` } : { error: "That entry has no number." };
    }
    const code = shortCode(f.code);
    if (!/^[A-Z0-9&]{2,8}(\.[A-Z]\d{4})?$/.test(code)) return { error: "Choose a company." };
    if (kind === "buy" || kind === "sell") {
      const n = num(f.shares), p = num(f.price);
      if (!ok(n, true)) return { error: "Shares must be a whole number above zero." };
      if (!ok(p)) return { error: "The price must be above zero." };
      if (f.date && !isDate(f.date)) return { error: "That date isn't valid." };
      let c = `/${kind} ${code} ${n} ${plain(p)}`;
      if (f.date) c += ` ${f.date}`;
      if (f.fees !== undefined && f.fees !== null && String(f.fees).trim() !== "") {
        const fees = num(f.fees);
        if (!(Number.isFinite(fees) && fees >= 0 && fees < MAX)) return { error: "Fees must be a number (0 or more)." };
        c += ` fees ${plain(fees)}`;
      }
      return { command: c };
    }
    if (kind === "div") {
      const dps = num(f.dps);
      if (!ok(dps)) return { error: "The dividend per share must be above zero." };
      if (!isDate(f.xd)) return { error: "Give the XD date." };
      if (f.pay && !isDate(f.pay)) return { error: "That payment date isn't valid." };
      if (f.pay && f.pay < f.xd) return { error: "Payment can't be before the XD date." };
      return { command: `/div ${code} ${plain(dps)} ${f.xd}${f.pay ? ` ${f.pay}` : ""}` };
    }
    return { error: "Choose buy, sell or dividend." };
  }

  async function save(url, token, cmd) {
    let r;
    try {
      r = await fetch(`${url.replace(/\/$/, "")}/portfolio`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, command: cmd }),
      });
    } catch (e) {
      return { ok: false, error: "The worker couldn't be reached. Check your connection and try again." };
    }
    const body = await r.json().catch(() => ({}));
    return r.ok && body.ok ? { ok: true } : { ok: false, error: body.error || `The worker answered ${r.status}.` };
  }

  // Wait for a new portfolio file (the workflow commits it, then the site rebuilds): true when it changed.
  async function waitForChange(load, before, { every = 20000, tries = 18, sleep } = {}) {
    const pause = sleep || ((ms) => new Promise((res) => setTimeout(res, ms)));
    for (let i = 0; i < tries; i++) {
      await pause(every);
      const now = await load().catch(() => null);
      if (now && now.data && now.data !== before) return true;
    }
    return false;
  }

  /* ---- loading and remembering (used by assets/js/portfolio.js) ---- */
  // GitHub Pages lets browsers and its servers keep a file for up to 10 minutes; a unique address skips that
  const fresh = (url, now = Date.now()) => `${url}${url.includes("?") ? "&" : "?"}t=${now}`;

  // "Remember on this device": save or forget the passphrase. `store` returns localStorage (it can throw
  // in private modes); true when it was done.
  function remember(store, rem, pass) {
    try {
      const s = store();
      if (rem) s.setItem("pfPass", pass); else s.removeItem("pfPass");
      return true;
    } catch (e) { return false; }
  }

  /* A holding's price: the site's own price for a company it analyses; else the latest close of every listed
     share (data/market.json, saved by the daily price update); else, until the first close after buying,
     the average price paid ("price as bought", so it isn't taken for a market price). */
  function priceFor(code, site, market, avg) {
    if (site && Number.isFinite(site.value)) return { ...site, kind: "site" };
    const m = market && market.symbols && market.symbols[code];
    if (m && Number.isFinite(m.close)) {
      const prev = Number.isFinite(m.previousClose) && m.previousClose ? m.previousClose : null;
      return { value: m.close, change: prev ? m.close - prev : null, changePct: prev ? (m.close / prev - 1) * 100 : null,
        date: m.priceDate || null, kind: "market" };
    }
    return { value: avg, change: null, changePct: null, date: null, kind: "bought" };
  }

  /* ---- the form ---- */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // box: the element to fill; opts: {url, pass, companies: [{ticker, name}], today, onSaved(cmd), trade}
  // With opts.trade ({id, side, code, n, p, d, fees}) the form changes that trade (/edit).
  function form(box, opts) {
    const t = opts.trade || null;
    let kind = t ? t.side : "buy";
    const list = opts.companies.map((c) => `<option value="${esc(shortCode(c.ticker))}">${esc(c.name)}</option>`).join("");
    box.innerHTML = `<form class="pfe" autocomplete="off">
      <div class="pfe-kinds" role="tablist">
        <button type="button" data-k="buy">Buy</button><button type="button" data-k="sell">Sell</button>
      </div>
      <div class="pfe-grid">
        <label>Company<input name="code" list="pfe-codes" placeholder="COCR" required value="${t ? esc(shortCode(t.code)) : ""}"></label>
        <label class="t">Shares<input name="shares" inputmode="numeric" placeholder="200" value="${t ? esc(t.n) : ""}"></label>
        <label class="t">Price (Rs)<input name="price" inputmode="decimal" placeholder="95.20" value="${t ? esc(t.p) : ""}"></label>
        <label class="t">Date<input name="date" type="date" value="${esc(t ? t.d : opts.today)}"></label>
        <label class="t">Fees (Rs) <small>blank = 1.12%</small><input name="fees" inputmode="decimal" placeholder="auto" value="${t && t.fees !== undefined ? esc(t.fees) : ""}"></label>
      </div>
      <datalist id="pfe-codes">${list}</datalist>
      <p class="pfe-preview" aria-live="polite"></p>
      <div class="pfe-actions"><button type="submit" class="pf-go">${t ? "Save the change" : "Save"}</button><button type="button" class="pfe-cancel">Cancel</button></div>
    </form>`;
    const f = box.querySelector("form"), preview = f.querySelector(".pfe-preview");
    const values = () => Object.fromEntries([...new FormData(f)].map(([k, v]) => [k, String(v).trim()]));
    const show = () => {
      f.querySelectorAll(".pfe-kinds button").forEach((b) => b.classList.toggle("on", b.dataset.k === kind));
      const r = command({ kind, ...values(), edit: t ? t.id : null });
      preview.className = `pfe-preview${r.error ? " bad" : ""}`;
      const same = t && r.command === command({ kind: t.side, code: t.code, shares: t.n, price: t.p, date: t.d, fees: t.fees, edit: t.id }).command;
      preview.innerHTML = r.error ? esc(r.error) : same ? "Nothing changed yet." : `Will save: <code>${esc(r.command)}</code>`;
      f.querySelector(".pf-go").disabled = !!(r.error || same);
      return r;
    };
    f.querySelectorAll(".pfe-kinds button").forEach((b) => b.addEventListener("click", () => { kind = b.dataset.k; show(); }));
    // changing a trade whose fees were the automatic 1.12%: work them out again for the new amount
    const autoFees = t && Math.abs(num(t.fees) - Math.round(t.n * t.p * FEE * 100) / 100) < 0.02;
    f.addEventListener("input", (e) => {
      const fees = f.querySelector("[name=fees]");
      if (autoFees && ["shares", "price"].includes(e.target.name) && fees.value === String(t.fees)) fees.value = "";
      show();
    });
    f.querySelector(".pfe-cancel").addEventListener("click", () => { box.innerHTML = ""; });
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const r = show();
      if (r.error || f.querySelector(".pf-go").disabled) return;
      await send(box, opts, r.command);
    });
    show();
    f.querySelector("[name=code]").focus();
  }

  async function send(box, opts, cmd) {
    box.innerHTML = `<p class="pfe-status">Saving <code>${esc(cmd)}</code>…</p>`;
    const token = await writeToken(opts.pass);
    const r = await save(opts.url, token, cmd);
    if (!r.ok) {
      box.innerHTML = `<p class="pfe-status bad">⚠️ ${esc(r.error)}</p>`;
      return false;
    }
    box.innerHTML = `<p class="pfe-status good">✅ Sent <code>${esc(cmd)}</code>. Your Telegram channel gets the confirmation, and this page updates by itself in about 2 minutes.</p>`;
    if (opts.onSaved) opts.onSaved(cmd);
    return true;
  }

  // "Set up saving from this page": the fingerprint to store as the worker's PORTFOLIO_WRITE_HASH
  async function setup(box, pass) {
    const fp = await fingerprint(await writeToken(pass));
    box.innerHTML = `<div class="pfe-setup"><b>Set up saving from this page (once)</b>
      <p>Add this as the worker's secret <code>PORTFOLIO_WRITE_HASH</code> (Cloudflare → Workers → cse-summary → Settings → Variables and secrets), then deploy.
      It's a fingerprint of your passphrase: it can't unlock or change anything by itself.</p>
      <code class="pfe-fp">${fp}</code></div>`;
    return fp;
  }

  root.PortfolioEdit = { fresh, remember, priceFor, command, shortCode, writeToken, fingerprint, save, waitForChange, form, send, setup, esc };
})(typeof window !== "undefined" ? window : globalThis);
