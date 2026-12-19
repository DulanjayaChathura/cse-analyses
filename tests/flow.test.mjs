// Tests for assets/js/flow.js: "Where the money went" on the company page. The figures are fixed
// copies of printed lines from three research records (LLUB FY 2025, RCL FY 2026, DIAL FY 2025),
// so the tests don't change when a record is updated.
//
// Run:  node --test tests/

import { test } from "node:test";
import assert from "node:assert/strict";
import "../assets/js/flow.js";

const F = globalThis.IncomeFlow;
const fig = (value, unit = "Rs mn", source = "AR, p. 1") => ({ value, unit, source });
const rec = (figures, extra = {}) => ({ periods: [{ period: "FY 2025", type: "annual", end: "2025-03-31", figures }], ...extra });

const LLUB = rec({ revenue: fig(24387.781), grossProfit: fig(8542.222), otherIncome: fig(2.23), distributionCosts: fig(1460.847),
  administrativeCosts: fig(1462.149), operatingProfit: fig(5621.456), financeIncome: fig(237.438), financeCosts: fig(76.813),
  profitBeforeTax: fig(5782.081), incomeTax: fig(1734.988), netProfit: fig(4047.093) });
const RCL = rec({ revenue: fig(68.096, "Rs bn"), grossProfit: fig(22.924, "Rs bn"), distributionCosts: fig(9.988, "Rs bn"),
  administrativeCosts: fig(4.866, "Rs bn"), operatingProfit: fig(12.749, "Rs bn"), financeIncome: fig(0.195, "Rs bn"),
  financeCosts: fig(2.643, "Rs bn"), profitBeforeTax: fig(10.302, "Rs bn"), incomeTax: fig(1.849, "Rs bn"), netProfit: fig(8.274, "Rs bn") });
const DIAL = rec({ revenue: fig(179.641, "Rs bn"), grossProfit: fig(95.878, "Rs bn"), distributionCosts: fig(20.199, "Rs bn"),
  administrativeCosts: fig(34.585, "Rs bn"), operatingProfit: fig(38.608, "Rs bn"), profitBeforeTax: fig(26.67, "Rs bn"),
  incomeTax: fig(5.91, "Rs bn"), netProfit: fig(20.76, "Rs bn") });

const near = (a, b, msg) => assert.ok(Math.abs(a - b) < 1e-6 * Math.max(1, Math.abs(b)), `${msg}: ${a} vs ${b}`);

// Every middle step passes on what flows into it, give or take the rounding allowance (0.05% of revenue).
function balanced(g) {
  const rev = g.nodes.find((n) => n.id === "revenue").value, ok = (a, b, msg) => assert.ok(Math.abs(a - b) <= 0.0005 * rev + 1e-9, `${msg}: ${a} vs ${b}`);
  const near = ok;
  for (const n of g.nodes) {
    const inn = g.links.filter((l) => l.to === n.id).reduce((s, l) => s + l.value, 0);
    const out = g.links.filter((l) => l.from === n.id).reduce((s, l) => s + l.value, 0);
    if (n.kind === "step") { near(inn, n.value, `${n.id} in`); near(out, n.value, `${n.id} out`); }
    if (n.kind === "start" || n.kind === "income") near(out, n.value, `${n.id} out`);
    if (n.kind === "cost" || n.kind === "end") near(inn, n.value, `${n.id} in`);
  }
}

test("a fully printed statement: every band printed except cost of sales", () => {
  const g = F.build(F.pick(LLUB));
  balanced(g);
  assert.deepEqual(g.nodes.filter((n) => n.worked).map((n) => n.name), ["Cost of sales"]);
  near(g.nodes.find((n) => n.name === "Cost of sales").value, 24387.781 - 8542.222, "cost of sales");
  assert.deepEqual(g.nodes.filter((n) => n.kind === "income").map((n) => n.id), ["otherIncome", "financeIncome"]);
});

test("a gap between printed steps becomes one worked-out band, cost or income", () => {
  const r = F.build(F.pick(RCL));
  balanced(r);
  const gain = r.nodes.find((n) => n.name === "Other income (net)");   // GP − costs < operating profit
  near(gain.value, 12.749 - (22.924 - 9.988 - 4.866), "other income");
  assert.equal(gain.worked, true);
  near(r.nodes.find((n) => n.id === "gap-netProfit").value, 10.302 - 1.849 - 8.274, "other after tax");
  const d = F.build(F.pick(DIAL));
  balanced(d);
  near(d.nodes.find((n) => n.name === "Other costs (net)").value, 95.878 - 20.199 - 34.585 - 38.608, "other costs");
  near(d.nodes.find((n) => n.name === "Finance and other (net)").value, 38.608 - 26.67, "finance and other");
});

test("missing middle steps hand their lines to the next printed step", () => {
  const g = F.build(F.pick(rec({ revenue: fig(100), distributionCosts: fig(10), profitBeforeTax: fig(30), incomeTax: fig(8), netProfit: fig(22) })));
  balanced(g);
  assert.deepEqual(g.nodes.filter((n) => n.kind === "step").map((n) => n.id), ["profitBeforeTax"]);
  near(g.nodes.find((n) => n.name === "Costs and other items (net)").value, 60, "rest");   // a bank-like statement: no "finance" label
});

test("pick: the newest annual year with the needed lines, in one unit", () => {
  const r = { periods: [
    { period: "FY 2026", type: "annual", end: "2026-03-31", figures: { revenue: fig(1) } },                    // not enough lines
    { period: "Q2 2026", type: "quarterly", end: "2026-09-30", figures: LLUB.periods[0].figures },
    { period: "FY 2025", type: "annual", end: "2025-03-31", figures: { revenue: fig(2, "Rs bn"), profitBeforeTax: fig(500, "Rs mn"),
      incomeTax: fig(100000, "Rs '000"), netProfit: fig(0.4, "Rs bn"), grossProfit: fig(9, "USD mn") } }] };
  const p = F.pick(r);
  assert.equal(p.period, "FY 2025");
  assert.equal(p.unit, "Rs bn");
  near(p.lines.profitBeforeTax, 0.5, "mn to bn");
  near(p.lines.incomeTax, 0.1, "'000 to bn");
  assert.equal("grossProfit" in p.lines, false);              // another currency is left out
  assert.equal(F.pick({ periods: [] }), null);
  assert.equal(F.pick(null), null);
  assert.equal(F.pick(rec({ revenue: fig(5, "Rs '000"), profitBeforeTax: fig(3, "Rs '000"), incomeTax: fig(1, "Rs '000"), netProfit: fig(2, "Rs '000") })).unit, "Rs mn");
});

test("a rounding difference isn't drawn as a band", () => {
  const g = F.build(F.pick(rec({ revenue: fig(1000), profitBeforeTax: fig(300), incomeTax: fig(80), netProfit: fig(219.9) })));
  assert.equal(g.nodes.some((n) => n.id === "gap-netProfit" || n.id === "gain-netProfit"), false);   // 0.1 < 0.05% of 1,000
});

test("figures that don't fit together draw nothing", () => {
  assert.equal(F.build(F.pick(rec({ revenue: fig(100), financeIncome: fig(500), profitBeforeTax: fig(30), incomeTax: fig(8), netProfit: fig(22) }))), null);
});

test("layout: bars stay inside the drawing and bands match their bars", () => {
  const g = F.layout(F.build(F.pick(LLUB)), 700, 400);
  for (const n of g.nodes) {
    assert.ok(n.x0 >= 0 && n.x1 <= 700 - g.labelW + 20, `${n.id} x`);
    assert.ok(n.y0 >= 0 && n.y1 <= g.height, `${n.id} y`);
  }
  for (const l of g.links) {
    const a = g.byId[l.from], b = g.byId[l.to];
    assert.ok(l.sy0 >= a.y0 - 1e-6 && l.sy1 <= a.y1 + 1e-6, `${l.from} → ${l.to} leaves its bar`);
    assert.ok(l.ty0 >= b.y0 - 1e-6 && l.ty1 <= b.y1 + 1e-6, `${l.from} → ${l.to} reaches its bar`);
  }
  const right = g.nodes.filter((n) => n.kind === "cost" || n.kind === "end");
  assert.equal(new Set(right.map((n) => n.x0)).size, 1);        // one column on the right
  assert.equal(right.at(-1).id, "netProfit");                    // net profit at the bottom of it
});

test("band, fmt and draw without figures", () => {
  assert.equal(F.band(0, 0, 10, 100, 50, 60), "M0,0C50,0 50,50 100,50L100,60C50,60 50,10 0,10Z");
  assert.equal(F.fmt(24387.781, "Rs mn"), "24,388");
  assert.equal(F.fmt(179.641, "Rs bn"), "179.6");
  assert.equal(F.fmt(12.25, "USD mn"), "12.3");
  const el = { innerHTML: "", clientWidth: 600 };
  assert.equal(F.draw(el, { periods: [] }), false);
  assert.match(el.innerHTML, /after the next update or redo/);
});
