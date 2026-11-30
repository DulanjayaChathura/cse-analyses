"""Fetch the official company name and logo from the CSE for new tickers.

Only tickers not yet in generated/companies.json are fetched, so this runs once
per company. To refresh a company, delete its entry (and logo) and push.
"""
import json
import re
import sys

import cse
from common import GENERATED, ROOT, note_problem, read_json, tickers_and_symbols, write_json

EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/svg+xml": ".svg", "image/webp": ".webp", "image/gif": ".gif"}


def save_logo(code, logo_path, quiet=False):
    """Download a company's CSE logo to generated/logos/<code>.<ext>; returns its site path or None.
    quiet: a missing logo is only printed, not reported as a problem (shares only seen on the
    broker pages; the page shows initials and nothing needs fixing)."""
    if not logo_path:
        (print if quiet else note_problem)(f"{code}: the CSE has no logo for this company; initials are shown instead.")
        return None
    try:
        content, ctype = cse.download(cse.LOGO_BASE + logo_path.lstrip("/"))
        ext = EXT.get(ctype.split(";")[0].strip().lower()) or ("." + logo_path.rsplit(".", 1)[-1].lower() if "." in logo_path else ".png")
        out = GENERATED / "logos" / f"{code}{ext}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(content)
        try:
            from trim_logos import trim
            trim(out)  # drop the empty margin; skipped if Pillow isn't installed
        except Exception:
            pass
        return f"generated/logos/{code}{ext}"
    except Exception as e:
        note_problem(f"{code}: logo download failed ({e}); initials are shown instead.")
        return None


def main():
    path = GENERATED / "companies.json"
    companies = read_json(path, {})
    changed = False
    for ticker in tickers_and_symbols():
        if ticker in companies and companies[ticker].get("name"):
            continue
        try:
            name, logo_path, _, _ = cse.company_info(ticker)
        except Exception as e:
            note_problem(f"{ticker}: could not fetch the company name and logo from the CSE ({e}). Will retry on the next run.")
            continue
        entry = {"name": cse.nice_name(name) if name else None, "cseName": name, "logo": None, "fetchedAt": cse.now_utc()}
        entry["logo"] = save_logo(ticker, logo_path)
        if not name:
            note_problem(f"{ticker}: the CSE returned no company name; using the name in the analysis file.")
        companies[ticker] = entry
        changed = True
        print(f"{ticker}: {entry['name']} logo={entry['logo']}")
    if changed:
        write_json(path, companies)
    return 0


def full_code(code):
    """Broker pages sometimes give a short code ("CTEA", "SEYB.X"); make it a full CSE code."""
    code = str(code or "").strip().upper()
    if not code:
        return None
    if re.fullmatch(r"[A-Z0-9]+\.[NXRWZ]\d{4}", code):
        return code
    if re.fullmatch(r"[A-Z0-9]+\.[NX]", code):
        return code + "0000"
    if re.fullmatch(r"[A-Z0-9]+", code):
        return code + ".N0000"
    return None


def broker_codes():
    """Every share code mentioned on the broker pages: calls, dividends, research, and the
    market section (foreign flows, momentum, heat map, gainers and losers)."""
    codes = set()
    for path in sorted((ROOT / "broker").glob("*.json")):
        day = read_json(path, {}) or {}
        m = day.get("market") or {}
        items = (day.get("calls") or []) + (day.get("dividends") or []) + (day.get("research") or []) + \
            (m.get("foreignFlows") or []) + (m.get("momentum") or []) + (m.get("heatmap") or [])
        codes |= {full_code(i.get("code")) for i in items if isinstance(i, dict)}
        codes |= {full_code(c) for c in (m.get("gainers") or []) + (m.get("losers") or [])}
    return sorted(c for c in codes if c)


def share_names():
    """generated/share-names.json: {code: {name, logo}} for every code on the broker pages, so
    the page shows "Access Engineering" with its logo instead of "AEL". Fetched once per code
    from the CSE; companies already on the site reuse their saved name and logo."""
    path = GENERATED / "share-names.json"
    names = read_json(path, {})
    companies = read_json(GENERATED / "companies.json", {})
    changed = False
    for code in broker_codes():
        have = names.get(code)
        if isinstance(have, dict) and "logo" in have:   # done (name None = not a CSE code)
            continue
        known = companies.get(code) or {}
        if known.get("name"):
            entry = {"name": known["name"], "logo": known.get("logo")}
        else:
            raw = logo_path = err = None
            # A short code like "HNBX" in the broker's charts means the non-voting share (HNB.X0000).
            tries = [code] + ([code.split(".")[0][:-1] + ".X0000"] if code.endswith(".N0000") and code.split(".")[0].endswith("X") else [])
            for c in tries:
                try:
                    raw, logo_path, _, _ = cse.company_info(c)
                    break
                except Exception as e:
                    err = e
            if not raw:
                if "404" in str(err):
                    print(f"{code}: not a CSE share code; left as it is.")
                    names[code] = {"name": None, "logo": None}
                    changed = True
                else:
                    note_problem(f"{code}: could not fetch its company name from the CSE ({err}). Will retry on the next run.")
                continue
            entry = {"name": cse.nice_name(raw), "logo": save_logo(code, logo_path, quiet=True)}
        names[code] = entry
        changed = True
        print(f"{code}: {entry['name']} logo={entry['logo']}")
    if changed:
        write_json(path, dict(sorted(names.items())))


def logo_overrides():
    """research/logo-overrides.json: {code: {url, why, added}} for companies whose CSE logo is
    missing or only plain text. Each url is downloaded once into generated/logos/<code>.<ext>
    (again when the url changes) and used in companies.json and share-names.json instead of the
    CSE's logo. A failed download keeps whatever logo the company had."""
    wanted = {k: v for k, v in read_json(ROOT / "research" / "logo-overrides.json", {}).items() if not k.startswith("_") and isinstance(v, dict) and v.get("url")}
    if not wanted:
        return
    files = {name: read_json(GENERATED / name, {}) for name in ("companies.json", "share-names.json")}
    changed = set()
    for code, o in wanted.items():
        url = o["url"]
        current = (files["companies.json"].get(code) or {}) if code in files["companies.json"] else (files["share-names.json"].get(code) or {})
        if current.get("logoFrom") == url and current.get("logo") and (ROOT / current["logo"]).exists():
            continue
        try:
            content, ctype = cse.download(url)
        except Exception as e:
            note_problem(f"{code}: the logo in research/logo-overrides.json could not be downloaded ({e}); keeping the old one.")
            continue
        ext = EXT.get(ctype.split(";")[0].strip().lower()) or "." + url.rsplit(".", 1)[-1].split("?")[0].lower()
        folder = GENERATED / "logos"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{code}.*"):
            old.unlink()
        out = folder / f"{code}{ext}"
        out.write_bytes(content)
        try:
            from trim_logos import trim
            trim(out)
        except Exception:
            pass
        site_path = f"generated/logos/{code}{ext}"
        for name, data in files.items():
            if code in data and isinstance(data[code], dict):
                data[code]["logo"] = site_path
                data[code]["logoFrom"] = url
                changed.add(name)
        print(f"{code}: logo from {url}")
    for name in changed:
        write_json(GENERATED / name, files[name] if name == "companies.json" else dict(sorted(files[name].items())))


if __name__ == "__main__":
    code = main()
    share_names()
    logo_overrides()
    sys.exit(code)
