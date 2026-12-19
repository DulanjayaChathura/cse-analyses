/* "Where the money went": a company's latest annual income statement as a Sankey flow, from revenue
   through each profit step to net profit, with every cost leaving to a column on the right.
   Built from the research record's printed lines only (docs/research-format.md); a band between two
   printed lines is worked out by subtraction and marked so. Drawn without any library, like charts.js.
   The arithmetic (pick, build, layout) is plain functions, tested in tests/flow.test.mjs. */
(function (root) {
  "use strict";
  const TO_RS = { "Rs bn": 1e9, "Rs mn": 1e6, "Rs '000": 1e3, "Rs": 1 };

  // The printed lines a flow can use, in statement order.
  const LINES = ["revenue", "costOfSales", "grossProfit", "otherIncome", "distributionCosts", "administrativeCosts",
    "operatingProfit", "financeIncome", "financeCosts", "profitBeforeTax", "incomeTax", "netProfit"];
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
      if (!NEEDED.every((k) => val(f[k]))) continue;
      const unit = f.revenue.unit in TO_RS ? (f.revenue.unit === "Rs '000" ? "Rs mn" : f.revenue.unit) : f.revenue.unit;
      const lines = {}, sources = {};
      for (const k of LINES) {
        const x = val(f[k]);
        if (!x) continue;
        if (x.unit === unit || !(x.unit in TO_RS) || !(unit in TO_RS)) {
          if (x.unit !== unit) continue;
          lines[k] = x.value;
        } else lines[k] = (x.value * TO_RS[x.unit]) / TO_RS[unit];
        sources[k] = x.source || "";
      }
      if (!NEEDED.every((k) => k in lines)) continue;
      return { period: p.period, unit, lines, sources };
    }
    return null;
  }

  /* Nodes and links. Profit steps form the middle (revenue → gross profit → operating profit → profit
     before tax → net profit, skipping any step not printed). Each step's printed costs leave to the right,
     printed income joins from below, and what's left over between two printed steps becomes one
     "worked out" band: a cost if positive, an income if negative. */
  function build(flow) {
    const L = flow.lines, nodes = [], links = [];
    const add = (id, name, value, kind, src, worked) => { nodes.push({ id, name, value, kind, source: src || "", worked: !!worked }); return id; };
    const link = (from, to, value, worked) => { if (value > 0) links.push({ from, to, value, worked: !!worked }); };
    const steps = [
      ["revenue", "Revenue"], ["grossProfit", "Gross profit"], ["operatingProfit", "Operating profit"],
      ["profitBeforeTax", "Profit before tax"], ["netProfit", "Net profit"],
    ].filter(([k]) => k in L && (k === "revenue" || L[k] > 0));
    add("revenue", "Revenue", L.revenue, "start", flow.sources.revenue);
    const out = { grossProfit: [["costOfSales", "Cost of sales"]], operatingProfit: [["distributionCosts", "Distribution costs"], ["administrativeCosts", "Administrative costs"]],
      profitBeforeTax: [["financeCosts", "Finance costs"]], netProfit: [["incomeTax", "Income tax"]] };
    const inc = { operatingProfit: [["otherIncome", "Other income"]], profitBeforeTax: [["financeIncome", "Finance income"]] };
    // Each step's own lines; a step that isn't printed hands its lines on to the next one printed.
    const ORDER = ["grossProfit", "operatingProfit", "profitBeforeTax", "netProfit"];
    for (let i = 1; i < steps.length; i++) {
      const [from] = steps[i - 1], [to, toName] = steps[i];
      const keys = ORDER.slice(from === "revenue" ? 0 : ORDER.indexOf(from) + 1, ORDER.indexOf(to) + 1);
      let left = L[from];
      const end = L[to];
      for (const k of keys) {
        for (const [line, name] of out[k]) if (L[line] > 0) {
          add(line, name, L[line], "cost", flow.sources[line]); link(from, line, L[line]); left -= L[line];
        }
        for (const [line, name] of inc[k] || []) if (L[line] > 0) {
          add(line, name, L[line], "income", flow.sources[line]); link(line, to, L[line]); left += L[line];
        }
      }
      // A difference under 0.05% of revenue is rounding in the printed figures, not a line of its own.
      const gap = left - end, tag = to, noise = 0.0005 * L.revenue;
      if (gap > noise) {
        const name = to === "grossProfit" ? "Cost of sales" : to === "operatingProfit" ? (from === "revenue" ? "Operating costs (net)" : "Other costs (net)")
          : to === "profitBeforeTax" ? (from === "revenue" ? "Costs and other items (net)" : "Finance and other (net)") : "Other (net)";
        add("gap-" + tag, name, gap, "cost", "", true); link(from, "gap-" + tag, gap, true);
      } else if (gap < -noise) {
        add("gain-" + tag, to === "operatingProfit" ? "Other income (net)" : "Other gains (net)", -gap, "income", "", true);
        link("gain-" + tag, to, -gap, true);
      }
      add(to, toName, end, to === "netProfit" ? "end" : "step", flow.sources[to]);
      const fromIncome = links.filter((l) => l.to === to).reduce((s, l) => s + l.value, 0);
      if (end - fromIncome < 0) return null;   // figures that don't fit together: draw nothing
      link(from, to, end - fromIncome);
    }
    return { nodes, links };
  }

  /* Positions: revenue on the left; profit steps across the middle, bottom-aligned; every cost and net
     profit stacked in the right-hand column; income joining from below. One unit of value = k pixels. */
  function layout(graph, W, H) {
    const byId = Object.fromEntries(graph.nodes.map((n) => [n.id, n]));
    const steps = graph.nodes.filter((n) => n.kind === "start" || n.kind === "step");
    const right = graph.nodes.filter((n) => n.kind === "cost" || n.kind === "end");
    const incomes = graph.nodes.filter((n) => n.kind === "income");
    const nw = 14, pad = 10, top = 4, labelW = Math.min(230, W * 0.32);
    const inTotal = incomes.reduce((s, n) => s + n.value, 0), rev = byId.revenue.value;
    const k = Math.min((H - top - pad * (right.length - 1) - 4) / (rev + inTotal), (H - top - 4 - (incomes.length ? pad * 2 + 6 : 0)) / (rev + inTotal));
    const cols = steps.length;   // the right column comes after the last middle step
    const x = (i) => (i / cols) * (W - labelW - nw);
    const base = top + rev * k;   // bottom of the revenue bar: profit steps sit on it
    steps.forEach((n, i) => { n.x0 = x(i); n.y0 = n.kind === "start" ? top : base - n.value * k; n.y1 = n.y0 + n.value * k; });
    let y = top;
    right.forEach((n) => { n.x0 = x(cols); n.y0 = y; n.y1 = y + n.value * k; y = n.y1 + pad; });
    let iy = base + pad * 2;
    incomes.forEach((n) => {
      const to = graph.links.find((l) => l.from === n.id).to, col = steps.indexOf(byId[to]);
      n.x0 = x(Math.max(0, col - 1)) + (col - 1 > 0 ? 0 : nw + 20); n.y0 = iy; n.y1 = iy + n.value * k; iy = n.y1 + pad;
    });
    graph.nodes.forEach((n) => { n.x1 = n.x0 + nw; n.y1 = Math.max(n.y1, n.y0 + 1.5); });
    // Each node hands out its outgoing bands top-down (costs first, the next step last) and takes its
    // incoming bands top-down (the previous step first, income after).
    const outY = {}, inY = {};
    graph.nodes.forEach((n) => { outY[n.id] = n.y0; inY[n.id] = n.y0; });
    const order = (l) => (byId[l.to].kind === "step" || byId[l.to].kind === "end" ? 1 : 0);
    [...graph.links].sort((a, b) => order(a) - order(b)).forEach((l) => {
      const h = l.value * k;
      l.sy0 = outY[l.from]; l.sy1 = l.sy0 + h; outY[l.from] = l.sy1;
    });
    const inOrder = (l) => (byId[l.from].kind === "income" ? 1 : 0);
    [...graph.links].sort((a, b) => inOrder(a) - inOrder(b)).forEach((l) => {
      const h = l.value * k;
      l.ty0 = inY[l.to]; l.ty1 = l.ty0 + h; inY[l.to] = l.ty1;
    });
    return { ...graph, byId, k, height: Math.max(base, y - pad, iy - pad) + 4, labelW };
  }

  // A filled band between two vertical segments, with smooth curves.
  function band(x0, a0, a1, x1, b0, b1) {
    const m = (x0 + x1) / 2;
    return `M${x0},${a0}C${m},${a0} ${m},${b0} ${x1},${b0}L${x1},${b1}C${m},${b1} ${m},${a1} ${x0},${a1}Z`;
  }

  const fmt = (v, unit) => (unit === "Rs mn" ? Math.round(v).toLocaleString("en-US")
    : unit === "Rs bn" ? v.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })
      : v.toLocaleString("en-US", { maximumFractionDigits: 1 }));

  function draw(el, research) {
    const flow = pick(research), graph = flow && build(flow);
    if (!graph) {
      el.innerHTML = `<p class="section-lead">This chart appears after the next update or redo, once the income statement lines are in the research record.</p>`;
      return false;
    }
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    const W = Math.max(340, Math.round(el.clientWidth || 700)), H = Math.max(300, Math.min(460, W * 0.55));
    const g = layout(graph, W, H), C = { start: "var(--ink)", step: "#0F9E78", end: "#0F9E78", cost: "var(--flow-cost, #B3B3B3)", income: "#97C459" };
    const col = (n) => C[n.kind];
    const grads = g.links.map((l, i) => `<linearGradient id="fg${i}" gradientUnits="userSpaceOnUse" x1="${g.byId[l.from].x1}" x2="${g.byId[l.to].x0}">
      <stop offset="0" stop-color="${col(g.byId[l.from])}"/><stop offset="1" stop-color="${col(g.byId[l.to])}"/></linearGradient>`).join("");
    const bands = g.links.map((l, i) => {
      const a = g.byId[l.from], b = g.byId[l.to];
      const tip = `${a.name} → ${b.name}: ${flow.unit} ${fmt(l.value, flow.unit)}${l.worked ? " (worked out by subtraction)" : ""}`;
      return `<path class="flow-band" d="${band(a.x1, l.sy0, l.sy1, b.x0, l.ty0, l.ty1)}" fill="url(#fg${i})" data-tip="${esc(tip)}"><title>${esc(tip)}</title></path>`;
    }).join("");
    const bars = g.nodes.map((n) => {
      const tip = `${n.name}: ${flow.unit} ${fmt(n.value, flow.unit)} · ${n.worked ? "worked out by subtraction" : n.source || "printed"}`;
      return `<rect x="${n.x0}" y="${n.y0}" width="${n.x1 - n.x0}" height="${n.y1 - n.y0}" fill="${col(n)}" data-tip="${esc(tip)}"><title>${esc(tip)}</title></rect>`;
    }).join("");
    const lx = (n) => (n.kind === "step" ? n.x0 : n.x1 + 6), ly = (n) => (n.kind === "step" ? n.y0 - 7 : (n.y0 + n.y1) / 2);
    const labels = g.nodes.map((n) => `<text x="${lx(n)}" y="${ly(n)}" dy="${n.kind === "step" ? 0 : "0.35em"}" font-weight="${n.kind === "step" || n.kind === "end" ? 600 : 400}" font-size="12.5" fill="var(--ink)" stroke="var(--surface)" stroke-width="3" paint-order="stroke" stroke-linejoin="round">${esc(n.name)} ${fmt(n.value, flow.unit)}${n.worked ? "*" : ""}</text>`).join("");
    el.innerHTML = `<div class="flow-wrap" style="position:relative">
      <svg viewBox="0 0 ${W} ${g.height}" width="100%" role="img" aria-label="Where the money went: ${esc(flow.period)} revenue ${fmt(flow.lines.revenue, flow.unit)} to net profit ${fmt(flow.lines.netProfit, flow.unit)}, ${esc(flow.unit)}">
      <defs>${grads}</defs><g opacity="0.45">${bands}</g>${bars}${labels}</svg><div class="flow-tip" hidden></div></div>`;
    const wrap = el.querySelector(".flow-wrap"), tipEl = el.querySelector(".flow-tip");
    wrap.addEventListener("mousemove", (e) => {
      const t = e.target.closest("[data-tip]");
      if (!t) { tipEl.hidden = true; return; }
      const r = wrap.getBoundingClientRect();
      tipEl.textContent = t.dataset.tip; tipEl.hidden = false;
      tipEl.style.left = Math.min(e.clientX - r.left + 12, r.width - tipEl.offsetWidth - 4) + "px";
      tipEl.style.top = (e.clientY - r.top - 44) + "px";
    });
    wrap.addEventListener("mouseleave", () => { tipEl.hidden = true; });
    return flow;
  }

  root.IncomeFlow = { pick, build, layout, band, fmt, draw };
})(typeof window !== "undefined" ? window : globalThis);
