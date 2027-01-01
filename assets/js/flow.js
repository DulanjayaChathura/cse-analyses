/* "Where the money went": a company's latest annual income statement as a Sankey flow, laid out like
   inwestout.com's hotel charts (research/sri-lanka-hotels, section 8):
     left column   revenue and everything else that adds to profit (finance income, other gains, a loss
                   for the year, a tax credit), biggest first;
     middle        EBITDA, then the pre-tax pool (EBITDA plus the other inflows), floating between the columns;
     right column  operating costs, depreciation and amortisation, finance costs, tax, other items and
                   profit after tax, biggest first.
   Built from the research record's printed lines only (docs/research-format.md). EBITDA follows
   scripts/derived.py: operating profit + depreciation and amortisation (else + depreciation), or the
   printed "profit before depreciation" line. Anything worked out by subtraction is marked so.
   Drawn without any library, like charts.js. The arithmetic (pick, build, layout, notes) is plain
   functions, tested in tests/flow.test.mjs. */
(function (root) {
  "use strict";
  const TO_RS = { "Rs bn": 1e9, "Rs mn": 1e6, "Rs '000": 1e3, "Rs": 1 };

  // The printed lines a flow can use.
  const LINES = ["revenue", "operatingProfit", "profitBeforeDepreciation", "depreciationAmortisation", "depreciation",
    "financeIncome", "financeCosts", "profitBeforeTax", "incomeTax", "netProfit", "profitAfterTax"];
  const NEEDED = ["revenue", "profitBeforeTax", "incomeTax", "netProfit"];

  const val = (f) => (f && typeof f === "object" && Number.isFinite(f.value) ? f : null);

  /* The newest annual period with the needed lines: {period, unit, lines: {key: value in that unit},
     sources: {key: "report, page"}}, or null. Lines in another rupee unit are converted; a line in
     another currency is left out. */
  function pick(research) {
    const periods = ((research && research.periods) || []).filter((p) => p.type === "annual" && p.figures);
    const order = periods.map((p, i) => [p, i]).sort((a, b) => String(b[0].end || "").localeCompare(String(a[0].end || "")) || b[1] - a[1]);
    for (const [p] of order) {
      const f = p.figures;
      // The profit for the year is saved as netProfit or, in some records, profitAfterTax: the same printed line.
      const has = (k) => val(f[k]) || (k === "netProfit" && val(f.profitAfterTax));
      if (!NEEDED.every(has)) continue;
      const unit = f.revenue.unit in TO_RS ? (f.revenue.unit === "Rs '000" ? "Rs mn" : f.revenue.unit) : f.revenue.unit;
      const lines = {}, sources = {};
      for (const k of LINES) {
        const x = val(f[k]);
        if (!x) continue;
        if (x.unit === unit) lines[k] = x.value;
        else if (x.unit in TO_RS && unit in TO_RS) lines[k] = (x.value * TO_RS[x.unit]) / TO_RS[unit];
        else continue;
        sources[k] = x.source || "";
      }
      if (!("netProfit" in lines) && "profitAfterTax" in lines) { lines.netProfit = lines.profitAfterTax; sources.netProfit = sources.profitAfterTax; }
      delete lines.profitAfterTax; delete sources.profitAfterTax;
      if (!NEEDED.every((k) => k in lines)) continue;
      return { period: p.period, unit, lines, sources };
    }
    return null;
  }

  /* Nodes and links. Node kinds: start (revenue), in (other inflows: income, gains, a tax credit),
     loss (a loss for the year), mid (EBITDA or operating profit), pool, cost, end (profit after tax).
     When costs took more than all of the revenue (an operating loss), there's no middle step: revenue
     and the other inflows, the loss among them, meet in one "Total" bar that the costs are paid from.
     Returns null when the figures can't be drawn this way (no revenue, or lines that don't fit together). */
  function build(flow) {
    const L = flow.lines, S = flow.sources, rev = L.revenue;
    if (!(rev > 0)) return null;
    const noise = 0.0005 * rev;   // a difference under 0.05% of revenue is rounding, not a line of its own
    const nodes = [], links = [];
    const add = (id, name, value, kind, src, how) => { nodes.push({ id, name, value, kind, source: src || "", worked: !!how, how: how || "" }); };
    const link = (from, to, value) => { if (value > 0) links.push({ from, to, value }); };
    const da = "depreciationAmortisation" in L ? "depreciationAmortisation" : "depreciation" in L ? "depreciation" : null;

    // The middle step: EBITDA when it can be worked out, else operating profit, else none (a bank).
    let mid = null;
    if (!("operatingProfit" in L) && "profitBeforeDepreciation" in L)
      mid = { id: "ebitda", name: "EBITDA", value: L.profitBeforeDepreciation, src: S.profitBeforeDepreciation, how: "" };
    else if ("operatingProfit" in L && da)
      mid = { id: "ebitda", name: "EBITDA", value: L.operatingProfit + L[da], src: "", how: "operating profit + depreciation and amortisation" };
    else if ("operatingProfit" in L)
      mid = { id: "operatingProfit", name: "Operating profit", value: L.operatingProfit, src: S.operatingProfit, how: "" };
    // Without a middle step, revenue feeds the pool with profit before tax and finance costs, net of finance income.
    const first = mid ? mid.value : L.profitBeforeTax + (L.financeCosts || 0) - (L.financeIncome || 0);
    const short = !(first > 0);   // an operating loss: nothing of the revenue is left for a middle step
    if (short && !mid && !(L.profitBeforeTax < 0)) return null;   // a profit, yet nothing left: the lines don't fit together
    const target = mid && !short ? mid.id : "pool";

    add("revenue", "Revenue", rev, "start", S.revenue);
    if (short) link("revenue", "pool", rev);   // the costs, more than the revenue, come out of the total below
    else if (first > rev + noise) {   // more than revenue reaches the next step: other operating income makes up the rest
      add("otherIncome", "Other income (net)", first - rev, "in", "", "worked out by subtraction");
      link("otherIncome", target, first - rev);
      link("revenue", target, rev);
    } else {
      if (rev - first > noise) {
        add("costs", mid ? "Operating costs" : "Costs and other items", rev - first, "cost", "",
          `revenue − ${mid ? mid.name : "profit before tax and finance costs"}, worked out by subtraction`);
        link("revenue", "costs", rev - first);
      }
      link("revenue", target, Math.min(first, rev));
    }
    if (mid && !short) { add(mid.id, mid.name, mid.value, "mid", mid.src, mid.how); link(mid.id, "pool", mid.value); }

    // Into the pool besides the middle step; out of it, everything below EBITDA.
    if (L.financeIncome > 0) { add("financeIncome", "Finance income", L.financeIncome, "in", S.financeIncome); link("financeIncome", "pool", L.financeIncome); }
    if (L.netProfit < 0) { add("loss", "Loss for the year", -L.netProfit, "loss", S.netProfit); link("loss", "pool", -L.netProfit); }
    if (L.incomeTax < 0) { add("taxCredit", "Tax credit", -L.incomeTax, "in", S.incomeTax); link("taxCredit", "pool", -L.incomeTax); }
    const outs = [];
    if (short) outs.push(["costs", mid ? "Operating costs" : "Costs and other items", rev - first, "cost", "",
      `revenue + the ${mid ? `loss at ${mid.name === "EBITDA" ? "EBITDA" : "operating"} level` : "loss before tax and finance costs"}, worked out`]);
    if (mid && mid.id === "ebitda" && L[da] > 0) outs.push(["da", "Depreciation & amort.", L[da], "cost", S[da]]);
    if (L.financeCosts > 0) outs.push(["financeCosts", "Finance costs", L.financeCosts, "cost", S.financeCosts]);
    if (L.incomeTax > 0) outs.push(["incomeTax", "Tax", L.incomeTax, "cost", S.incomeTax]);
    if (L.netProfit > 0) outs.push(["netProfit", "Profit after tax", L.netProfit, "end", S.netProfit]);
    const inSum = links.filter((l) => l.to === "pool").reduce((s, l) => s + l.value, 0);
    const outSum = outs.reduce((s, o) => s + o[2], 0);
    // What's left over is the statement's other lines together (share of associates, fair value gains,
    // impairments): an outflow if the pool has more than it pays out, an inflow if less.
    const gap = inSum - outSum;
    if (gap > noise) outs.push(["otherOut", "Other items (net)", gap, "cost", "", "worked out by subtraction"]);
    else if (gap < -noise) { add("otherIn", "Other items (net)", -gap, "in", "", "worked out by subtraction"); link("otherIn", "pool", -gap); }
    add("pool", short ? "Total" : "Pre-tax pool", Math.max(inSum + Math.max(0, -gap), outSum), "pool", "",
      short ? "everything on the left together: the costs were more than the revenue"
        : "what's available before depreciation, interest and tax");
    for (const [id, name, v, kind, src, how] of outs) { add(id, name, v, kind, src, how); link("pool", id, v); }
    return { nodes, links, mid: mid && !short ? mid.id : null, short };
  }

  /* Positions. Side columns are stacked biggest first; the middle step and the pool float between them,
     each settling where its bands come from and go to. One unit of value = k pixels. */
  function layout(graph, W, H) {
    const byId = Object.fromEntries(graph.nodes.map((n) => [n.id, n]));
    // inwestout's chart: 14 px bars, 12 px gaps, 170 px for the labels on the right (more for a long label)
    const longest = Math.max(0, ...graph.nodes.filter((n) => n.kind === "cost" || n.kind === "end").map((n) => (n.label || n.name).length + 9));
    const narrow = W < 560, cw = narrow ? 5.6 : 6.8;   // a phone: smaller labels (10 px instead of 12)
    const nw = narrow ? 10 : 14, gap = narrow ? 8 : 12, top = 10, labelW = Math.min(Math.max(narrow ? 0 : 170, longest * cw + 10), W * (narrow ? 0.46 : 0.4));
    const left = graph.nodes.filter((n) => ["start", "in", "loss"].includes(n.kind)).sort((a, b) => b.value - a.value);
    const right = graph.nodes.filter((n) => n.kind === "cost" || n.kind === "end").sort((a, b) => b.value - a.value);
    const total = (ns) => ns.reduce((s, n) => s + n.value, 0);
    const k = Math.min((H - 2 * top - gap * (left.length - 1)) / total(left), (H - 2 * top - gap * (right.length - 1)) / total(right));
    const span = W - labelW - nw, xs = graph.mid ? { mid: span / 3, pool: (2 * span) / 3 } : { pool: span / 2 };
    const stack = (ns, x) => { let y = top; ns.forEach((n) => { n.x0 = x; n.y0 = y; n.y1 = y + Math.max(n.value * k, 1.5); y = n.y1 + gap; }); return y - gap; };
    const height = Math.max(stack(left, 0), stack(right, span)) + top;
    const movers = graph.nodes.filter((n) => n.kind === "mid" || n.kind === "pool");
    movers.forEach((n) => { n.x0 = xs[n.kind]; const h = Math.max(n.value * k, 1.5); n.y0 = (height - h) / 2; n.y1 = n.y0 + h; });
    graph.nodes.forEach((n) => { n.x1 = n.x0 + nw; });
    const mid = (n) => (n.y0 + n.y1) / 2;
    // Each bar hands out its bands in the order of where they go, and takes them in the order they come from.
    const slots = () => {
      const outY = {}, inY = {};
      graph.nodes.forEach((n) => { outY[n.id] = n.y0; inY[n.id] = n.y0; });
      [...graph.links].sort((a, b) => mid(byId[a.to]) - mid(byId[b.to])).forEach((l) => { l.sy0 = outY[l.from]; l.sy1 = l.sy0 + l.value * k; outY[l.from] = l.sy1; });
      [...graph.links].sort((a, b) => mid(byId[a.from]) - mid(byId[b.from])).forEach((l) => { l.ty0 = inY[l.to]; l.ty1 = l.ty0 + l.value * k; inY[l.to] = l.ty1; });
    };
    // As ECharts' Sankey (which inwestout uses): each middle bar moves towards the value-weighted centre
    // of the bars it's joined to, 32 rounds, so it floats mid-height with bands crossing the big cost band.
    for (let i = 0; i < 32; i++) {
      for (const n of movers) {
        let w = 0, s = 0;
        for (const l of graph.links) {
          if (l.to === n.id) { w += l.value; s += l.value * mid(byId[l.from]); }
          if (l.from === n.id) { w += l.value; s += l.value * mid(byId[l.to]); }
        }
        const h = n.y1 - n.y0, y = Math.min(Math.max(s / w - h / 2, top), height - top - h);
        n.y0 = y; n.y1 = y + h;
      }
    }
    slots();
    return { ...graph, byId, k, height, labelW, narrow };
  }

  // A filled band between two vertical segments, with smooth curves.
  function band(x0, a0, a1, x1, b0, b1) {
    const m = (x0 + x1) / 2;
    return `M${x0},${a0}C${m},${a0} ${m},${b0} ${x1},${b0}L${x1},${b1}C${m},${b1} ${m},${a1} ${x0},${a1}Z`;
  }

  // A small company (revenue under Rs 100 mn) is shown to two decimals, or its smaller lines would all read 0.
  const decimals = (flow) => (flow.lines.revenue * (TO_RS[flow.unit] || Infinity) < 1e8 ? 2 : undefined);

  const fmt = (v, unit, dp) => (dp !== undefined ? v.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp })
    : unit === "Rs mn" ? Math.round(v).toLocaleString("en-US")
    : unit === "Rs bn" ? v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })
      : v.toLocaleString("en-US", { maximumFractionDigits: 1 }));

  // An amount in the chart's unit, as the tooltips show it: "Rs 14,824 mn", "Rs 1.5 bn".
  const amount = (v, unit, dp) => (/^Rs (mn|bn)$/.test(unit) ? `Rs ${fmt(v, unit, dp)} ${unit.slice(3)}` : `${fmt(v, unit, dp)} ${unit}`);

  // An amount in words: "Rs 4.9 bn", "Rs 602 mn".
  function money(v, unit) {
    if (!(unit in TO_RS)) return `${fmt(v, unit)} ${unit}`;
    const rs = v * TO_RS[unit];
    return Math.abs(rs) >= 1e9 ? `Rs ${(rs / 1e9).toFixed(1)} bn` : Math.abs(rs) < 1e7 ? `Rs ${(rs / 1e6).toFixed(1)} mn` : `Rs ${Math.round(rs / 1e6).toLocaleString("en-US")} mn`;
  }

  /* Two or three short sentences under the chart, from the figures alone. */
  function notes(flow, graph) {
    const L = flow.lines, u = flow.unit, pct = (x) => `${Math.round(x * 100)}%`, out = [];
    const ebitda = graph.nodes.find((n) => n.id === "ebitda");
    if (graph.short) {
      const costs = graph.nodes.filter((n) => n.id === "costs" || n.id === "da").reduce((s, n) => s + n.value, 0);
      out.push(`Running the business cost ${money(costs, u)}, ${money(costs - L.revenue, u)} more than its revenue of ${money(L.revenue, u)}.`);
    }
    if (L.netProfit < 0) out.push(`The year ended in a loss of ${money(-L.netProfit, u)}, shown as an inflow: it's the gap the balance sheet had to fund.`);
    else if (graph.short) out.push(`The profit after tax of ${money(L.netProfit, u)} comes from ${L.incomeTax < 0 ? `a tax credit of ${money(-L.incomeTax, u)}` : "other items"}, not from the business itself.`);
    else out.push(`${ebitda ? `EBITDA is ${pct(ebitda.value / L.revenue)} of revenue, and ` : ""}${pct(L.netProfit / L.revenue)} of revenue is left as profit after tax.`);
    if (ebitda && L.financeCosts > 0) {
      const r = L.financeCosts / ebitda.value;
      out.push(`Finance costs of ${money(L.financeCosts, u)} ${r >= 1 ? `are ${r.toFixed(1)}× EBITDA` : `take ${pct(r)} of EBITDA`}.`);
    }
    if (L.incomeTax > 0 && L.profitBeforeTax > 0) out.push(`Tax takes ${pct(L.incomeTax / L.profitBeforeTax)} of profit before tax.`);
    const other = graph.nodes.find((n) => n.id === "otherIn");
    if (other && L.netProfit > 0 && !graph.short && other.value > 0.2 * Math.max(L.profitBeforeTax, 0)) out.push(`Other items add ${money(other.value, u)}: profit isn't all from the business itself.`);
    return out;
  }

  // inwestout's colours: revenue, extra inflows, a loss, profit at each step, costs
  /* What the pointer is on: a band or a bar, or a label, which stands for its bar (labels sit on top of
     the bands, and for a thin bar the label is all there is to point at). Null for empty space. */
  function hoverTarget(el, barFor) {
    const t = el && el.closest ? el.closest(".flow-band, .flow-node, .flow-label") : null;
    if (!t) return null;
    return t.classList.contains("flow-label") ? barFor(t.dataset.id) || null : t;
  }

  const COLOR = { start: "var(--flow-rev, #131722)", in: "#ffd699", loss: "#f23645", mid: "#089981", pool: "#089981", end: "#089981", cost: "var(--flow-cost, #b2b5be)" };

  function draw(el, research) {
    const flow = pick(research), graph = flow && build(flow);
    if (!graph) {
      el.innerHTML = `<p class="section-lead">This chart appears after the next update or redo, once the income statement lines are in the research record.</p>`;
      return false;
    }
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const W = Math.max(340, Math.round(el.clientWidth || 700)), H = Math.max(300, Math.min(440, W * 0.5));
    const g = layout(graph, W, H), u = flow.unit, dp = decimals(flow), col = (n) => COLOR[n.kind];
    const nv = (n) => `${n.name} ${fmt(n.value, u, dp)}`;
    const grads = g.links.map((l, i) => `<linearGradient id="fg${i}" gradientUnits="userSpaceOnUse" x1="${g.byId[l.from].x1}" x2="${g.byId[l.to].x0}">
      <stop offset="0" stop-color="${col(g.byId[l.from])}"/><stop offset="1" stop-color="${col(g.byId[l.to])}"/></linearGradient>`).join("");
    const bands = g.links.map((l, i) => {
      const a = g.byId[l.from], b = g.byId[l.to];
      return `<path class="flow-band" data-from="${a.id}" data-to="${b.id}" d="${band(a.x1, l.sy0, l.sy1, b.x0, l.ty0, l.ty1)}" fill="url(#fg${i})"
        data-tip="${esc(`${nv(a)} → ${nv(b)}: ${amount(l.value, u, dp)}`)}"><title>${esc(`${nv(a)} → ${nv(b)}`)}</title></path>`;
    }).join("");
    const bars = g.nodes.map((n) => `<rect class="flow-node" data-id="${n.id}" x="${n.x0}" y="${n.y0}" width="${n.x1 - n.x0}" height="${n.y1 - n.y0}" fill="${col(n)}"
      data-tip="${esc(nv(n))}" data-sub="${esc(n.worked ? n.how : n.source || "printed")}" data-color="${col(n)}"><title>${esc(nv(n))}</title></rect>`).join("");
    // Labels sit to the right of their bar; in a column, a label too close to the one above moves down.
    const ly = {};
    for (const x of new Set(g.nodes.map((n) => n.x0))) {
      let last = -Infinity;
      g.nodes.filter((n) => n.x0 === x).sort((a, b) => a.y0 - b.y0).forEach((n) => { ly[n.id] = Math.max((n.y0 + n.y1) / 2, last + (g.narrow ? 11 : 13)); last = ly[n.id]; });
    }
    // On a phone the pool's label goes to the left of its bar, clear of the right-hand labels.
    const left = (n) => g.narrow && n.kind === "pool";
    const labels = g.nodes.map((n) => `<text class="flow-label" data-id="${n.id}" x="${left(n) ? n.x0 - 4 : n.x1 + 6}" y="${ly[n.id]}" dy="0.35em"
      text-anchor="${left(n) ? "end" : "start"}" font-size="${g.narrow ? 10 : 12}" fill="var(--ink)"
      stroke="var(--surface)" stroke-width="3" paint-order="stroke" stroke-linejoin="round">${esc(nv(n))}${n.worked ? "*" : ""}</text>`).join("");
    const h = Math.max(g.height, ...Object.values(ly).map((y) => y + 10));
    el.innerHTML = `<div class="flow-wrap">
      <svg class="flow-svg flow-pre" viewBox="0 0 ${W} ${h}" width="100%" role="img" aria-label="Where the money went: ${esc(flow.period)} revenue ${fmt(flow.lines.revenue, u, dp)} to profit after tax ${fmt(flow.lines.netProfit, u, dp)}, ${esc(u)}">
      <defs>${grads}</defs>${bands}${bars}${labels}</svg><div class="flow-tip" hidden></div></div>
      <p class="flow-note">${notes(flow, graph).map(esc).join(" ")}</p>`;
    const wrap = el.querySelector(".flow-wrap"), tip = el.querySelector(".flow-tip"), svg = wrap.querySelector("svg");
    requestAnimationFrame(() => requestAnimationFrame(() => svg.classList.remove("flow-pre")));   // draws in from the left

    // Hover (or tap): the band or bar and everything joined to it stay strong, the rest fades.
    const focus = (t) => {
      const on = new Set();
      if (t.classList.contains("flow-band")) { on.add(t.dataset.from); on.add(t.dataset.to); }
      else on.add(t.dataset.id);
      wrap.classList.add("flow-hl");
      wrap.querySelectorAll(".flow-band").forEach((b) => b.classList.toggle("on", b === t || (!!t.dataset.id && (b.dataset.from === t.dataset.id || b.dataset.to === t.dataset.id))));
      if (t.dataset.id) wrap.querySelectorAll(".flow-band.on").forEach((b) => { on.add(b.dataset.from); on.add(b.dataset.to); });
      wrap.querySelectorAll(".flow-node, .flow-label").forEach((x) => x.classList.toggle("on", on.has(x.dataset.id)));
    };
    // Clearing waits 0.1 s (inwestout's hideDelay), so crossing the gap between two bands doesn't flicker.
    let timer = null;
    const clear = () => { clearTimeout(timer); timer = null; wrap.classList.remove("flow-hl"); tip.hidden = true; };
    const show = (e) => {
      const t = hoverTarget(e.target, (id) => wrap.querySelector(`.flow-node[data-id="${id}"]`));
      if (!t) { if (!timer) timer = setTimeout(clear, 100); return; }
      clearTimeout(timer); timer = null;
      focus(t);
      tip.innerHTML = `${esc(t.dataset.tip)}${t.dataset.sub ? `<small>${esc(t.dataset.sub)}</small>` : ""}`;
      tip.style.borderColor = t.dataset.color || "";
      tip.hidden = false;
      const r = wrap.getBoundingClientRect();
      tip.style.left = Math.max(4, Math.min(e.clientX - r.left + 12, r.width - tip.offsetWidth - 4)) + "px";
      tip.style.top = Math.max(0, e.clientY - r.top - tip.offsetHeight - 12) + "px";
    };
    wrap.addEventListener("mousemove", show);
    wrap.addEventListener("click", show);   // a tap on a phone does the same; a tap on empty space clears
    wrap.addEventListener("mouseleave", clear);
    return flow;
  }

  root.IncomeFlow = { pick, build, layout, band, fmt, decimals, amount, money, notes, hoverTarget, draw };
})(typeof window !== "undefined" ? window : globalThis);
