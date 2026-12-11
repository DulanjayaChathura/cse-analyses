"""Health checks: three published scores worked out from the report figures in
research/<CODE>/record.json. They are warnings only; the category still comes from the four
business tests.

Formulas (check any change against these sources; don't improvise):
  Piotroski F-score: Piotroski, J. D. (2000), "Value Investing: The Use of Historical Financial
    Statement Information to Separate Winners from Losers", Journal of Accounting Research 38,
    pp. 1-41. Nine signals, 1 point each, year t against year t-1:
      ROA      net profit ÷ total assets at the start of the year > 0
      CFO      operating cash flow > 0
      dROA     ROA higher than last year
      ACCRUAL  operating cash flow ÷ opening total assets > ROA
      dLEVER   long-term debt ÷ average total assets lower than last year
      dLIQUID  current ratio higher than last year
      EQ_OFFER no new shares issued (stated capital not higher)
      dMARGIN  gross margin higher than last year
      dTURN    revenue ÷ opening total assets higher than last year
    Zones: 7-9 strong, 3-6 middle, 0-2 weak.
    Cash flow is used as the company reports it: purchases the report puts under investing
    (machines, breeder birds, replanting) count like capex, as for any other company.
  Altman Z''-score, the emerging-market / non-manufacturing model (Altman, Hartzell and Peck
    1995; Altman 2018, "Applications of distress prediction models", IJFS 6(3) 70):
      Z'' = 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4
      X1 = (current assets − current liabilities) ÷ total assets
      X2 = retained earnings ÷ total assets
      X3 = operating profit (EBIT) ÷ total assets
      X4 = owners' equity ÷ total liabilities
    Zones: 2.6 or more safe, 1.1-2.6 grey, below 1.1 distress. (Some sources add a 3.25
    constant; their cut-offs are 3.25 higher. This version has no constant.)
  Beneish M-score (eight variables): Beneish, M. D. (1999), "The Detection of Earnings
    Manipulation", Financial Analysts Journal 55(5), pp. 24-36:
      M = −4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI − 0.172 SGAI
          + 4.679 TATA − 0.327 LVGI
    Zones: above −1.78 warning, −2.22 to −1.78 borderline, below −2.22 no sign. The sample
    averages for manipulators and non-manipulators are from the same paper.
None of the three is used for banks, finance companies or insurers (the papers left them out).

Report figures used (printed lines only, from the latest two annual periods, plus total assets
from the one before): revenue, grossProfit, operatingProfit, profitAfterTax (else netProfit),
operatingCashFlow, depreciation, distributionCosts, administrativeCosts, totalAssets,
currentAssets, currentLiabilities, nonCurrentLiabilities, longTermBorrowings, receivables,
retainedEarnings, ppe, statedCapital (else sharesOutstanding), totalEquity, and
longTermInvestments when printed (taken as 0 otherwise).
Total assets not printed for a year (a ten-year summary often gives only its parts): derived.py adds
up the printed ppe + otherNonCurrentAssets + currentAssets; a printed total always wins.

    python scripts/scores.py BFL.N0000      print the three scores and what's missing
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from derived import Record  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FINANCIAL_WORDS = ("bank", "financ", "insurance", "assurance", "leasing", "primary dealer")

BENEISH = {   # coefficient, non-manipulator average, manipulator average (Beneish 1999)
    "DSRI": (0.920, 1.031, 1.465, "Receivables vs sales", "Customers taking longer to pay?"),
    "GMI": (0.528, 1.014, 1.193, "Gross margin change", "Margins falling?"),
    "AQI": (0.404, 1.039, 1.254, "Asset quality", "Costs parked as assets?"),
    "SGI": (0.892, 1.134, 1.607, "Sales growth", "Fast growth to keep up?"),
    "DEPI": (0.115, 1.001, 1.077, "Depreciation rate", "Depreciation slowed?"),
    "SGAI": (-0.172, 1.054, 1.041, "Overheads vs sales", "Overheads rising faster than sales?"),
    "LVGI": (-0.327, 1.037, 1.111, "Leverage", "Debt rising?"),
    "TATA": (4.679, 0.018, 0.031, "Accruals", "Profit not backed by cash?"),
}


class Need(Exception):
    """Figures missing for a score."""


def _zone(value, cuts, names):
    """names[0] below cuts[0], names[1] below cuts[1], names[2] otherwise."""
    for c, n in zip(cuts, names):
        if value < c:
            return n
    return names[-1]


class Figures:
    def __init__(self, rec):
        r = Record(rec)
        a = r.annuals
        self.rec, self.t = r, a[-1] if a else None
        self.t1 = a[-2] if len(a) > 1 else None
        self.t2 = a[-3] if len(a) > 2 else None
        self.missing = set()

    def v(self, p, key, default=None):
        val = self.rec.get(p, key) if p else None
        if val is None and key == "profitAfterTax":
            val = self.rec.get(p, "netProfit") if p else None
        if val is None:
            if default is not None:
                return default
            self.missing.add(f"{key} ({p['period'] if p else 'earlier year'})")
            raise Need(key)
        return val


def piotroski(f):
    t, t1, t2 = f.t, f.t1, f.t2
    ni, ni1 = f.v(t, "profitAfterTax"), f.v(t1, "profitAfterTax")
    ta, ta1, ta2 = f.v(t, "totalAssets"), f.v(t1, "totalAssets"), f.v(t2, "totalAssets")
    cfo = f.v(t, "operatingCashFlow")
    roa, roa1 = ni / ta1, ni1 / ta2
    lev, lev1 = f.v(t, "longTermBorrowings") / ((ta + ta1) / 2), f.v(t1, "longTermBorrowings") / ((ta1 + ta2) / 2)
    cr, cr1 = f.v(t, "currentAssets") / f.v(t, "currentLiabilities"), f.v(t1, "currentAssets") / f.v(t1, "currentLiabilities")
    try:
        sc, sc1 = f.v(t, "statedCapital"), f.v(t1, "statedCapital")
    except Need:
        f.missing = {m for m in f.missing if not m.startswith("statedCapital")}
        sc, sc1 = f.v(t, "sharesOutstanding"), f.v(t1, "sharesOutstanding")
    gm, gm1 = f.v(t, "grossProfit") / f.v(t, "revenue"), f.v(t1, "grossProfit") / f.v(t1, "revenue")
    at, at1 = f.v(t, "revenue") / ta1, f.v(t1, "revenue") / ta2
    pct = lambda x: f"{x * 100:.1f}%"
    sig = [
        ("ROA", "Profit", "Profitable", roa > 0, f"Return on assets {pct(roa)}"),
        ("CFO", "Cash", "Cash from operations", cfo > 0, f"Operating cash flow Rs {cfo * 1000:,.0f}mn"),
        ("dROA", "ROA up", "Profit rate improving", roa > roa1, f"Return on assets {pct(roa1)} → {pct(roa)}"),
        ("ACCRUAL", "Real cash", "Cash backs the profit", cfo / ta1 > roa, f"Cash ÷ assets {pct(cfo / ta1)} vs ROA {pct(roa)}"),
        ("dLEVER", "Debt", "Long-term debt lower", lev < lev1, f"Long-term debt ÷ assets {pct(lev1)} → {pct(lev)}"),
        ("dLIQUID", "Liquidity", "Short-term cover better", cr > cr1, f"Current ratio {cr1:.2f} → {cr:.2f}"),
        ("EQ_OFFER", "No dilution", "No new shares issued", sc <= sc1 * 1.0005, "Share capital unchanged" if sc <= sc1 * 1.0005 else "New shares issued"),
        ("dMARGIN", "Margin", "Margins improving", gm > gm1, f"Gross margin {pct(gm1)} → {pct(gm)}"),
        ("dTURN", "Turnover", "Using assets harder", at > at1, f"Sales ÷ assets {at1:.2f} → {at:.2f}"),
    ]
    score = sum(s[3] for s in sig)
    zone = _zone(score, (3, 7), ("red", "amber", "green"))
    failed = [s[1] for s in sig if not s[3]]
    if not failed:
        say = "Better than last year on all 9 signs."
    elif score >= 5:
        say = f"Better than last year on {score} of 9 signs. Weaker: {', '.join(failed).lower()}."
    else:
        say = f"Weaker than last year on {9 - score} of 9 signs."
    return {"score": score, "outOf": 9, "zone": zone, "say": say,
            "signals": [{"id": s[0], "short": s[1], "label": s[2], "pass": bool(s[3]), "detail": s[4]} for s in sig]}


def altman(f):
    t = f.t
    ta = f.v(t, "totalAssets")
    tl = f.v(t, "currentLiabilities") + f.v(t, "nonCurrentLiabilities")
    x = {
        "X1": ((f.v(t, "currentAssets") - f.v(t, "currentLiabilities")) / ta, 6.56, "Working capital ÷ assets", "Short-term cushion"),
        "X2": (f.v(t, "retainedEarnings") / ta, 3.26, "Retained earnings ÷ assets", "Profits kept over the years"),
        "X3": (f.v(t, "operatingProfit") / ta, 6.72, "Operating profit ÷ assets", "How hard assets earn"),
        "X4": (f.v(t, "totalEquity") / tl, 1.05, "Equity ÷ total liabilities", "Owners' money vs what's owed"),
    }
    parts = [{"id": k, "label": v[2], "meaning": v[3], "value": round(v[0], 4), "weight": v[1], "points": round(v[0] * v[1], 3)}
             for k, v in x.items()]
    z = sum(v[0] * v[1] for v in x.values())
    zone = _zone(z, (1.1, 2.6), ("red", "amber", "green"))
    top = max(parts, key=lambda p: p["points"])["meaning"].lower()
    say = {"green": f"Safe. Biggest support: {top}.", "amber": "Grey zone: not in danger, but not safe either.",
           "red": "Distress zone: the balance sheet needs a close look."}[zone]
    return {"score": round(z, 2), "zone": zone, "say": say, "parts": parts}


def beneish(f):
    t, t1 = f.t, f.t1
    s, s1 = f.v(t, "revenue"), f.v(t1, "revenue")
    sga = lambda p: f.v(p, "administrativeCosts") + f.v(p, "distributionCosts", 0.0)
    aq = lambda p: 1 - (f.v(p, "currentAssets") + f.v(p, "ppe") + f.v(p, "longTermInvestments", 0.0)) / f.v(p, "totalAssets")
    lv = lambda p: (f.v(p, "currentLiabilities") + f.v(p, "longTermBorrowings")) / f.v(p, "totalAssets")
    dep = lambda p: f.v(p, "depreciation") / (f.v(p, "depreciation") + f.v(p, "ppe"))
    gm = lambda p, sales: f.v(p, "grossProfit") / sales
    v = {
        "DSRI": (f.v(t, "receivables") / s) / (f.v(t1, "receivables") / s1),
        "GMI": gm(t1, s1) / gm(t, s),
        "AQI": aq(t) / aq(t1),
        "SGI": s / s1,
        "DEPI": dep(t1) / dep(t),
        "SGAI": (sga(t) / s) / (sga(t1) / s1),
        "LVGI": lv(t) / lv(t1),
        "TATA": (f.v(t, "profitAfterTax") - f.v(t, "operatingCashFlow")) / f.v(t, "totalAssets"),
    }
    m = -4.84 + sum(BENEISH[k][0] * v[k] for k in v)
    parts = []
    for k, val in v.items():
        coef, honest, manip, label, question = BENEISH[k]
        # A part is flagged when it is above the manipulators' sample average: each index above 1
        # (or accruals above 0) is the red-flag direction Beneish describes.
        flagged = val > manip
        parts.append({"id": k, "label": label, "question": question, "value": round(val, 3),
                      "honest": honest, "manipulator": manip, "flag": flagged, "points": round(coef * val, 3)})
    zone = _zone(m, (-2.22, -1.78), ("green", "amber", "red"))
    flags = [p["label"].lower() for p in parts if p["flag"]]
    normal = 8 - len(flags)
    lead = {"green": "No sign.", "amber": "Borderline.", "red": "Warning: read the notes on profit."}[zone]
    say = f"{lead} {normal} of 8 checks look normal" + (f"; watch {', '.join(flags)}." if flags else ".")
    return {"score": round(m, 2), "zone": zone, "say": say, "parts": parts}


FLAG_TEXT = {"piotroski": "Getting weaker", "altman": "Distress risk", "beneish": "Check profits"}


def compute(rec, sector=""):
    """The three scores for one research record. Each score is None (with what's missing) when
    the figures aren't recorded yet."""
    if any(w in (sector or "").lower() for w in FINANCIAL_WORDS):
        return {"skipped": "Not used for banks, finance companies or insurers."}
    f = Figures(rec or {})
    if not f.t or not f.t1:
        return {"skipped": "Needs two annual reports' figures."}
    out = {"period": f.t["period"], "comparedWith": f.t1["period"], "missing": []}
    for name, fn in (("piotroski", piotroski), ("altman", altman), ("beneish", beneish)):
        f.missing = set()
        try:
            out[name] = fn(f)
        except (Need, ZeroDivisionError):
            out[name] = None
            out["missing"] += sorted(f.missing)
    out["missing"] = sorted(set(out["missing"]))
    out["flags"] = [FLAG_TEXT[n] for n in FLAG_TEXT if out.get(n) and out[n]["zone"] == "red"]
    return out


def for_ticker(code, sector="", root=ROOT):
    """compute() for research/<code>/record.json; None when there's no readable record."""
    path = Path(root) / "research" / code / "record.json"
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return compute(rec, sector) if isinstance(rec, dict) else None


def card_summary(health):
    """What the home page card needs: just the red flags."""
    return {"flags": health.get("flags", [])} if isinstance(health, dict) and health.get("flags") else None


def main(argv, root=ROOT):
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[-1])
        return 2
    code = argv[1]
    data_path = Path(root) / "data" / f"{code}.json"
    sector = (json.loads(data_path.read_text(encoding="utf-8")).get("company") or {}).get("sector", "") if data_path.exists() else ""
    out = for_ticker(code, sector, root)
    if out is None:
        print(f"No research record for {code}.")
        return 1
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
