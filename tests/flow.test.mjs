// Tests for assets/js/flow.js: "Where the money went" on the company page, laid out like inwestout.com's
// hotel Sankeys (revenue → operating costs + EBITDA → pre-tax pool → D&A, finance costs, tax, profit).
// The figures are fixed copies of printed lines from research records (LLUB FY 2025, RCL FY 2026,
// VONE FY 2026, BRWN FY 2026, COMB FY 2025), so the tests don't change when a record is updated, plus
// inwestout's own hotel figures to check the chart comes out like theirs.
//
// Run:  node --test tests/

import { test } from "node:test";
import assert from "node:assert/strict";
import "../assets/js/flow.js";

const F = globalThis.IncomeFlow;
const fig = (value, unit = "Rs mn", source = "AR, p. 1") => ({ value, unit, source });
const rec = (figures, extra = {}) => ({ periods: [{ period: "FY 2025", type: "annual", end: "2025-03-31", figures }], ...extra });
const bn = (v) => fig(v, "Rs bn");

const LLUB = rec({ revenue: fig(24387.781), grossProfit: fig(8542.222), otherIncome: fig(2.23), distributionCosts: fig(1460.847),
  administrativeCosts: fig(1462.149), operatingProfit: fig(5621.456), financeIncome: fig(237.438), financeCosts: fig(76.813),
  profitBeforeTax: fig(5782.081), incomeTax: fig(1734.988), netProfit: fig(4047.093) });
const RCL = rec({ revenue: bn(68.096), grossProfit: bn(22.924), distributionCosts: bn(9.988), administrativeCosts: bn(4.866),
  operatingProfit: bn(12.749), financeIncome: bn(0.195), financeCosts: bn(2.643), profitBeforeTax: bn(10.302), incomeTax: bn(1.849),
  netProfit: bn(8.274), depreciation: bn(2.513) });
const VONE = rec({ revenue: bn(149.346), operatingProfit: bn(38.255), depreciation: bn(3.837), financeCosts: bn(2.919),
  profitBeforeTax: bn(30.581), incomeTax: bn(9.531), netProfit: bn(13.165) });
const BRWN = rec({ revenue: bn(154.386612), operatingProfit: bn(19.252282), depreciation: bn(8.92555), financeCosts: bn(46.18791),
  profitBeforeTax: bn(-26.935628), incomeTax: bn(0.068706), netProfit: bn(-27.804709) });
const BANK = rec({ revenue: bn(365.181), profitBeforeTax: bn(92.787), incomeTax: bn(31.85), netProfit: bn(60.938) });   // COMB FY 2025

const near = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-6 * Math.max(1, Math.abs(b)), `${msg}: ${a} vs ${b}`);
const node = (g, id) => g.nodes.find((n) => n.id === id);

// Revenue and the middle bars pass on all they take in, give or take the rounding allowance (0.05% of revenue).
function balanced(g) {
  const rev = node(g, "revenue").value, ok = (a, b, msg) => assert.ok(Math.abs(a - b) <= 0.0005 * rev + 1e-9, `${msg}: ${a} vs ${b}`);
  for (const n of g.nodes) {
    const inn = g.links.filter((l) => l.to === n.id).reduce((s, l) => s + l.value, 0);
    const out = g.links.filter((l) => l.from === n.id).reduce((s, l) => s + l.value, 0);
    if (n.kind === "mid" || n.kind === "pool") { ok(inn, out, `${n.id} in = out`); ok(out, n.value, `${n.id} value`); }
    if (["start", "in", "loss"].includes(n.kind)) ok(out, n.value, `${n.id} out`);
    if (n.kind === "cost" || n.kind === "end") ok(inn, n.value, `${n.id} in`);
  }
}

test("EBITDA = operating profit + depreciation and amortisation (as scripts/derived.py), then the pool", () => {
  const g = F.build(F.pick(VONE));
  balanced(g);
  assert.equal(g.mid, "ebitda");
  near(node(g, "ebitda").value, 38.255 + 3.837, "EBITDA");
  near(node(g, "costs").value, 149.346 - 38.255 - 3.837, "operating costs");
  assert.equal(node(g, "ebitda").worked, true);
  assert.equal(node(g, "costs").worked, true);
  assert.deepEqual(g.links.filter((l) => l.from === "pool").map((l) => l.to), ["da", "financeCosts", "incomeTax", "netProfit", "otherOut"]);
  near(node(g, "otherOut").value, 38.255 + 3.837 - 3.837 - 2.919 - 9.531 - 13.165, "other items (net) out");
  near(node(g, "pool").value, 38.255 + 3.837, "pool");
});

test("a printed depreciationAmortisation wins over depreciation, and profit before depreciation is EBITDA", () => {
  const g = F.build(F.pick(rec({ revenue: fig(100), operatingProfit: fig(20), depreciationAmortisation: fig(8), depreciation: fig(5),
    profitBeforeTax: fig(28), incomeTax: fig(8), netProfit: fig(20) })));
  near(node(g, "ebitda").value, 28, "EBITDA from depreciationAmortisation");
  const j = F.build(F.pick(rec({ revenue: fig(100), profitBeforeDepreciation: fig(37), depreciationAmortisation: fig(7),
    profitBeforeTax: fig(30), incomeTax: fig(9), netProfit: fig(21) })));   // Jetwing-style statement
  assert.equal(node(j, "ebitda").worked, false);
  near(node(j, "ebitda").value, 37, "printed EBITDA");
  balanced(j);
});

test("a loss comes in from the left, red, and there's no profit after tax bar", () => {
  const g = F.build(F.pick(BRWN));
  balanced(g);
  assert.equal(node(g, "loss").kind, "loss");
  near(node(g, "loss").value, 27.804709, "loss");
  assert.equal(node(g, "netProfit"), undefined);
  near(node(g, "financeCosts").value, 46.18791, "finance costs");
  const notes = F.notes(F.pick(BRWN), g);
  assert.match(notes[0], /loss of Rs 27\.8 bn/);
  assert.match(notes[1], /are 1\.6× EBITDA/);
});

// inwestout.com's own figures (research/sri-lanka-hotels, section 8, FY2025/26, Rs mn), entered as the printed
// lines they come from (operating profit = their EBITDA − their D&A): the chart must come out the same.
const TRANS_ASIA = rec({ revenue: fig(4912), operatingProfit: fig(782 - 309), depreciation: fig(309), financeIncome: fig(3),
  financeCosts: fig(63), profitBeforeTax: fig(632), incomeTax: fig(140), netProfit: fig(492) });
const AITKEN = rec({ revenue: fig(52349), operatingProfit: fig(14824 - 5533), depreciation: fig(5533), financeIncome: fig(522),
  financeCosts: fig(3193), profitBeforeTax: fig(6576), incomeTax: fig(1547), netProfit: fig(5029) });
const RENUKA = rec({ revenue: fig(599), operatingProfit: fig(559 - 31), depreciation: fig(31), financeIncome: fig(1345),
  profitBeforeTax: fig(1873), incomeTax: fig(45), netProfit: fig(1828) });

test("inwestout's own figures give inwestout's charts", () => {
  const t = F.build(F.pick(TRANS_ASIA));   // more paid out than came in: other items come in from the left
  balanced(t);
  assert.equal(node(t, "otherIn").value, 219);
  assert.equal(node(t, "otherIn").kind, "in");
  assert.equal(node(t, "pool").value, 1004);
  assert.equal(node(t, "costs").value, 4130);
  const a = F.build(F.pick(AITKEN));       // more came in than paid out: other items go out on the right
  balanced(a);
  assert.equal(node(a, "otherOut").value, 44);
  assert.equal(node(a, "pool").value, 15346);
  assert.equal(node(a, "costs").value, 37525);
  const r = F.build(F.pick(RENUKA));       // finance income bigger than revenue sits above it
  balanced(r);
  assert.equal(node(r, "pool").value, 1904);
  assert.equal(r.nodes.some((n) => n.id === "otherIn" || n.id === "otherOut"), false);
  const g = F.layout(r, 760, 400);
  assert.ok(g.byId.financeIncome.y0 < g.byId.revenue.y0);
});

test("no depreciation recorded: operating profit is the middle bar, and depreciation stays inside costs", () => {
  const g = F.build(F.pick(LLUB));
  balanced(g);
  assert.equal(g.mid, "operatingProfit");
  assert.equal(node(g, "da"), undefined);
  assert.equal(node(g, "operatingProfit").worked, false);
});

test("a bank (no operating profit): revenue feeds the pool directly", () => {
  const g = F.build(F.pick(BANK));
  balanced(g);
  assert.equal(g.mid, null);
  assert.equal(node(g, "costs").name, "Costs and other items");
  near(node(g, "costs").value, 365.181 - 92.787, "costs");
});

test("more reaches EBITDA than revenue: other operating income makes up the rest", () => {
  const g = F.build(F.pick(rec({ revenue: fig(100), operatingProfit: fig(110), depreciation: fig(10), profitBeforeTax: fig(120),
    incomeTax: fig(30), netProfit: fig(90) })));
  balanced(g);
  near(node(g, "otherIncome").value, 20, "other income");
  assert.equal(node(g, "costs"), undefined);
});

test("a tax credit is an inflow; rounding isn't drawn", () => {
  const g = F.build(F.pick(rec({ revenue: fig(1000), operatingProfit: fig(300), depreciation: fig(50), profitBeforeTax: fig(300),
    incomeTax: fig(-20), netProfit: fig(320.1) })));
  balanced(g);
  near(node(g, "taxCredit").value, 20, "tax credit");
  assert.equal(g.nodes.some((n) => n.id === "otherIn" || n.id === "otherOut"), false);   // 0.1 < 0.05% of 1,000
});

test("figures that can't be drawn this way draw nothing", () => {
  assert.equal(F.build(F.pick(rec({ revenue: fig(100), financeIncome: fig(500), profitBeforeTax: fig(30), incomeTax: fig(8), netProfit: fig(22) }))), null);
  assert.equal(F.build(F.pick(rec({ revenue: fig(0), profitBeforeTax: fig(3), incomeTax: fig(1), netProfit: fig(2) }))), null);
});

test("pick: the newest annual year with the needed lines, in one unit", () => {
  const r = { periods: [
    { period: "FY 2026", type: "annual", end: "2026-03-31", figures: { revenue: fig(1) } },                    // not enough lines
    { period: "Q2 2026", type: "quarterly", end: "2026-09-30", figures: LLUB.periods[0].figures },
    { period: "FY 2025", type: "annual", end: "2025-03-31", figures: { revenue: fig(2, "Rs bn"), profitBeforeTax: fig(500, "Rs mn"),
      incomeTax: fig(100000, "Rs '000"), netProfit: fig(0.4, "Rs bn"), operatingProfit: fig(9, "USD mn") } }] };
  const p = F.pick(r);
  assert.equal(p.period, "FY 2025");
  assert.equal(p.unit, "Rs bn");
  near(p.lines.profitBeforeTax, 0.5, "mn to bn");
  near(p.lines.incomeTax, 0.1, "'000 to bn");
  assert.equal("operatingProfit" in p.lines, false);              // another currency is left out
  assert.equal(F.pick({ periods: [] }), null);
  assert.equal(F.pick(null), null);
  assert.equal(F.pick(rec({ revenue: fig(5, "Rs '000"), profitBeforeTax: fig(3, "Rs '000"), incomeTax: fig(1, "Rs '000"), netProfit: fig(2, "Rs '000") })).unit, "Rs mn");
});

test("layout: side columns biggest first, middle bars between them, bands match their bars", () => {
  for (const R of [VONE, BRWN, RCL, BANK, TRANS_ASIA, AITKEN, RENUKA]) {
    const g = F.layout(F.build(F.pick(R)), 760, 400);
    for (const n of g.nodes) assert.ok(n.y0 >= 0 && n.y1 <= g.height + 1e-6 && n.x1 <= 760 - g.labelW, `${n.id} inside`);
    for (const l of g.links) {
      const a = g.byId[l.from], b = g.byId[l.to];
      assert.ok(l.sy0 >= a.y0 - 1e-6 && l.sy1 <= a.y1 + 1e-6, `${l.from} → ${l.to} leaves its bar`);
      assert.ok(l.ty0 >= b.y0 - 1e-6 && l.ty1 <= b.y1 + 1e-6, `${l.from} → ${l.to} reaches its bar`);
    }
    for (const kinds of [["start", "in", "loss"], ["cost", "end"]]) {
      const col = g.nodes.filter((n) => kinds.includes(n.kind)).sort((a, b) => a.y0 - b.y0);
      assert.equal(new Set(col.map((n) => n.x0)).size, 1, "one column");
      col.slice(1).forEach((n, i) => assert.ok(col[i].value >= n.value, `${col[i].id} above ${n.id}`));
    }
    const x = (id) => g.byId[id].x0, left = x("revenue"), right = Math.max(...g.nodes.map((n) => n.x0));
    assert.ok(left < x("pool") && x("pool") < right, "pool in the middle");
    if (g.mid) assert.ok(left < x(g.mid) && x(g.mid) < x("pool"), "EBITDA before the pool");
  }
});

test("band, fmt, amount, money, notes and draw without figures", () => {
  assert.equal(F.band(0, 0, 10, 100, 50, 60), "M0,0C50,0 50,50 100,50L100,60C50,60 50,10 0,10Z");
  assert.equal(F.fmt(24387.781, "Rs mn"), "24,388");
  assert.equal(F.fmt(179.641, "Rs bn"), "179.6");
  assert.equal(F.fmt(12.25, "USD mn"), "12.3");
  assert.equal(F.amount(14824, "Rs mn"), "Rs 14,824 mn");
  assert.equal(F.amount(1.547, "Rs bn"), "Rs 1.5 bn");
  assert.equal(F.amount(3, "USD mn"), "3 USD mn");
  assert.equal(F.money(4927, "Rs mn"), "Rs 4.9 bn");
  assert.equal(F.money(0.602, "Rs bn"), "Rs 602 mn");
  assert.equal(F.money(2, "USD mn"), "2 USD mn");
  const v = F.pick(VONE), n = F.notes(v, F.build(v));
  assert.equal(n[0], "EBITDA is 28% of revenue, and 9% of revenue is left as profit after tax.");
  assert.equal(n[1], "Finance costs of Rs 2.9 bn take 7% of EBITDA.");
  assert.equal(n[2], "Tax takes 31% of profit before tax.");
  const t = F.pick(TRANS_ASIA);
  assert.equal(F.notes(t, F.build(t)).at(-1), "Other items add Rs 219 mn: profit isn't all from the business itself.");
  const el = { innerHTML: "", clientWidth: 600 };
  assert.equal(F.draw(el, { periods: [] }), false);
  assert.match(el.innerHTML, /after the next update or redo/);
});

// Stand-ins for SVG elements: a class list, data attributes and closest(), enough for hoverTarget.
const elem = (cls, data = {}, parent = null) => ({
  classList: { contains: (c) => cls.split(" ").includes(c) }, dataset: data,
  closest(sel) { const want = sel.split(",").map((x) => x.trim().slice(1)); for (let e = this; e; e = e.parent) if (want.some((w) => e.classList.contains(w))) return e; return null; },
  parent,
});

test("hover: a label stands for its bar, so pointing at 'Tax 9.5' highlights the tax bar", () => {
  const svg = elem("flow-svg"), bars = { incomeTax: elem("flow-node", { id: "incomeTax" }, svg) };
  const label = elem("flow-label", { id: "incomeTax" }, svg), tspan = elem("", {}, label);
  assert.equal(F.hoverTarget(label, (id) => bars[id]), bars.incomeTax);   // before the fix: null, and everything cleared
  assert.equal(F.hoverTarget(tspan, (id) => bars[id]), bars.incomeTax);   // something inside a label
  const bandEl = elem("flow-band", { from: "pool", to: "incomeTax" }, svg);
  assert.equal(F.hoverTarget(bandEl, () => null), bandEl);                // a band is itself
  assert.equal(F.hoverTarget(bars.incomeTax, () => null), bars.incomeTax);
  assert.equal(F.hoverTarget(svg, (id) => bars[id]), null);               // empty space
  assert.equal(F.hoverTarget(elem("flow-label", { id: "gone" }), () => undefined), null);
  assert.equal(F.hoverTarget(null, () => null), null);
});

test("profit saved as profitAfterTax (BFL's record) still draws; netProfit wins when both are there", () => {
  // BFL FY2026 as its record saves it (Annual Report 2025/26, statement of profit or loss), Rs mn.
  const BFL = rec({ revenue: fig(15291.341), operatingProfit: fig(1082), depreciation: fig(373.207), financeCosts: fig(208.613),
    profitBeforeTax: fig(1224.461), incomeTax: fig(223.535), profitAfterTax: fig(1000.926), netProfitOwners: fig(1030.583) });
  const p = F.pick(BFL);
  assert.ok(p, "before the fix: no year with netProfit, so no chart");
  assert.equal(p.lines.netProfit, 1000.926);                     // the profit for the year, not the owners' share
  assert.equal("profitAfterTax" in p.lines, false);
  const g = F.build(p);
  balanced(g);
  near(node(g, "netProfit").value, 1000.926, "profit after tax");
  near(node(g, "otherIn").value, 1000.926 + 223.535 + 208.613 + 373.207 - 1082 - 373.207, "other items in (share of joint ventures)");
  const both = F.pick(rec({ revenue: fig(100), profitBeforeTax: fig(30), incomeTax: fig(8), netProfit: fig(22), profitAfterTax: fig(21) }));
  assert.equal(both.lines.netProfit, 22);
});

// Operating losses: fixed copies of the records' printed lines (PARA, CPRT and DOCK, FY 2026), Rs mn.
const PARA = rec({ revenue: fig(11.150121), operatingProfit: fig(-2.130198), depreciation: fig(0), financeIncome: fig(0.179164),
  financeCosts: fig(0.049203), profitBeforeTax: fig(-2.000237), incomeTax: fig(0), netProfit: fig(-2.000237) });
const CPRT = rec({ revenue: fig(6.192653), operatingProfit: fig(-6.475927), depreciation: fig(0.043501), financeIncome: fig(0.017743),
  financeCosts: fig(0.612366), profitBeforeTax: fig(-7.070549), incomeTax: fig(-10.807141), netProfit: fig(3.736592) });
const DOCK = rec({ revenue: fig(36196.077), depreciation: fig(892.509), financeIncome: fig(417.457), financeCosts: fig(2767.727),
  profitBeforeTax: fig(-2874.717), incomeTax: fig(46.011), netProfit: fig(-2920.728) });

test("an operating loss draws: all the revenue and the loss go into the costs, with no EBITDA bar", () => {
  const p = F.pick(PARA), g = F.build(p);
  assert.ok(g, "before the fix: null, so no chart for PARA");
  balanced(g);
  assert.equal(g.mid, null);
  assert.equal(node(g, "ebitda"), undefined);
  near(node(g, "costs").value, 11.150121 + 2.130198, "operating costs");
  near(node(g, "loss").value, 2.000237, "loss");
  near(node(g, "pool").value, 11.150121 + 0.179164 + 2.000237, "total");
  assert.equal(node(g, "pool").name, "Total");
  assert.deepEqual(g.links.filter((l) => l.from === "revenue").map((l) => l.to), ["pool"]);
  assert.deepEqual(F.notes(p, g), ["Running the business cost Rs 13 mn, Rs 2.1 mn more than its revenue of Rs 11 mn.",
    "The year ended in a loss of Rs 2.0 mn, shown as an inflow: it's the gap the balance sheet had to fund."]);
  const l = F.layout(g, 760, 400);
  assert.ok(l.byId.revenue.x0 < l.byId.pool.x0 && l.byId.pool.x0 < l.byId.costs.x0);
});

test("an operating loss turned into a profit by a tax credit says so", () => {
  const p = F.pick(CPRT), g = F.build(p);
  balanced(g);
  near(node(g, "taxCredit").value, 10.807141, "tax credit");
  near(node(g, "da").value, 0.043501, "depreciation kept apart from operating costs");
  near(node(g, "netProfit").value, 3.736592, "profit after tax");
  assert.equal(F.notes(p, g)[1], "The profit after tax of Rs 3.7 mn comes from a tax credit of Rs 11 mn, not from the business itself.");
});

test("an operating loss with no operating profit line saved (DOCK)", () => {
  const g = F.build(F.pick(DOCK));
  balanced(g);
  assert.equal(node(g, "costs").name, "Costs and other items");
  near(node(g, "costs").value, 36196.077 + 2874.717 - 2767.727 + 417.457, "costs");
});

test("a small company's figures keep two decimals; others are unchanged", () => {
  assert.equal(F.decimals(F.pick(PARA)), 2);
  assert.equal(F.decimals(F.pick(DOCK)), undefined);
  assert.equal(F.decimals({ unit: "USD mn", lines: { revenue: 5 } }), undefined);
  assert.equal(F.fmt(0.049203, "Rs mn", 2), "0.05");
  assert.equal(F.amount(13.280319, "Rs mn", 2), "Rs 13.28 mn");
});
