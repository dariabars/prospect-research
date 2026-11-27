"""PageSpeed Insights: lab scores, Core Web Vitals from real Chrome users, and the biggest fixes.

Usage:
  python -I pagespeed.py https://example.com                # mobile
  python -I pagespeed.py https://example.com --strategy both
  python -I pagespeed.py https://example.com --json > psi.json

Key is optional: PAGESPEED_API_KEY (or GOOGLE_API_KEY) from the environment or a .env file
in the current folder or the skill folder. Without a key Google allows a small anonymous quota
and may answer 429; then wait a minute or add a free key.
"""
import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


def load_env():
    here = pathlib.Path(__file__).resolve().parent
    for path in (pathlib.Path.cwd() / ".env", here.parent / ".env", here.parent.parent.parent / ".env"):
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def run(url, strategy, key, locale):
    params = [("url", url), ("strategy", strategy), ("locale", locale)]
    for cat in ("performance", "accessibility", "seo", "best-practices"):
        params.append(("category", cat))
    if key:
        params.append(("key", key))
    req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(params)}", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def summarize(data):
    lh = data.get("lighthouseResult", {})
    cats = {k: round((v.get("score") or 0) * 100) for k, v in lh.get("categories", {}).items()}
    audits = lh.get("audits", {})
    lab = {}
    for key in ("first-contentful-paint", "largest-contentful-paint", "total-blocking-time",
                "cumulative-layout-shift", "speed-index"):
        if key in audits:
            lab[key] = audits[key].get("displayValue", "")
    field = {}
    for name, metric in (data.get("loadingExperience", {}).get("metrics") or {}).items():
        field[name] = {"p75": metric.get("percentile"), "category": metric.get("category")}
    fixes = []
    for audit in audits.values():
        details = audit.get("details") or {}
        saving = details.get("overallSavingsMs") or 0
        if details.get("type") == "opportunity" and saving >= 300:
            fixes.append((saving, audit.get("title", "")))
    fixes.sort(reverse=True)
    return {
        "final_url": lh.get("finalDisplayedUrl") or lh.get("finalUrl"),
        "scores": cats,
        "lab": lab,
        "field": field,
        "field_scope": data.get("loadingExperience", {}).get("overall_category", "no field data"),
        "top_fixes": [{"title": t, "saving_ms": int(s)} for s, t in fixes[:6]],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--strategy", choices=("mobile", "desktop", "both"), default="mobile")
    ap.add_argument("--locale", default="uk")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    load_env()
    key = os.environ.get("PAGESPEED_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
    strategies = ("mobile", "desktop") if args.strategy == "both" else (args.strategy,)
    out = {}
    for strategy in strategies:
        try:
            out[strategy] = summarize(run(args.url, strategy, key, args.locale))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            hint = " (anonymous quota is used up: add PAGESPEED_API_KEY to .env or retry later)" if e.code == 429 else ""
            out[strategy] = {"error": f"HTTP {e.code}{hint}", "detail": body}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            out[strategy] = {"error": str(e)}

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    for strategy, res in out.items():
        print(f"# {strategy}  {args.url}")
        if "error" in res:
            print("error:", res["error"])
            continue
        print("scores:", ", ".join(f"{k} {v}" for k, v in res["scores"].items()))
        print("lab:", ", ".join(f"{k} {v}" for k, v in res["lab"].items()))
        if res["field"]:
            print(f"real users (CrUX, overall {res['field_scope']}):")
            for name, m in res["field"].items():
                print(f"  {name}: p75={m['p75']} {m['category']}")
        else:
            print("real users: not enough Chrome traffic for field data")
        for fix in res["top_fixes"]:
            print(f"  fix: {fix['title']} (~{fix['saving_ms']} ms)")
        print()
    if any("error" in r for r in out.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
