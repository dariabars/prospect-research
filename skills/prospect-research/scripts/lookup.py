"""Ready-made links to public sources for one company: maps, registries, ads libraries, jobs, archive.

Usage:
  python -I lookup.py --name "Dent Plus" --city "Lviv" --domain dentplus.ua --country ua
  python -I lookup.py --name "Acme Dental" --country gb --companies-house   # API search, needs key
  python -I lookup.py --code 12345678 --country ua                         # EDRPOU code known
  python -I lookup.py --name "Acme" --country de --md                       # markdown table

Countries: ua, gb, and any other ISO code (EU registries go through North Data).
Companies House search uses COMPANIES_HOUSE_API_KEY (free) from env or .env; without it only links.
The script never opens the links itself except the optional Companies House API call.
"""
import argparse
import base64
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

q = urllib.parse.quote_plus


def load_env():
    here = pathlib.Path(__file__).resolve().parent
    for path in (pathlib.Path.cwd() / ".env", here.parent / ".env", here.parent.parent.parent / ".env"):
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def gsearch(query):
    return f"https://www.google.com/search?q={q(query)}"


def build(name, city, domain, country, code):
    cc = country.lower()
    who = " ".join(x for x in (name, city) if x)
    rows = []

    def add(group, label, url):
        rows.append((group, label, url))

    if who:
        add("maps", "Google Maps search", f"https://www.google.com/maps/search/?api=1&query={q(who)}")
    if domain:
        add("site", "Indexed pages", gsearch(f"site:{domain}"))
        add("site", "Wayback Machine history", f"https://web.archive.org/web/*/{domain}*")
        add("site", "PageSpeed Insights", f"https://pagespeed.web.dev/analysis?url={q('https://' + domain)}")
        add("site", "Mentions outside the site", gsearch(f'"{domain}" -site:{domain}'))

    if cc == "ua":
        if code:
            add("registry", "Opendatabot", f"https://opendatabot.ua/c/{code}")
            add("registry", "YouControl", f"https://youcontrol.com.ua/catalog/company_details/{code}/")
            add("registry", "Clarity Project (tenders, EDR)", f"https://clarity-project.info/edr/{code}")
        if name:
            add("registry", "Opendatabot by name", gsearch(f"site:opendatabot.ua {name} {city}".strip()))
            add("registry", "YouControl by name", gsearch(f"site:youcontrol.com.ua {name}"))
            add("registry", "Clarity Project by name", gsearch(f"site:clarity-project.info {name}"))
            add("jobs", "Work.ua", gsearch(f"site:work.ua {name}"))
            add("jobs", "Robota.ua", gsearch(f"site:robota.ua {name}"))
            add("jobs", "Djinni / DOU (IT)", gsearch(f"(site:djinni.co OR site:jobs.dou.ua) {name}"))
    elif cc in ("gb", "uk"):
        if name:
            add("registry", "Companies House",
                f"https://find-and-update.company-information.service.gov.uk/search/companies?q={q(name)}")
    if name and cc not in ("ua",):
        add("registry", "North Data (EU registers)", f"https://www.northdata.com/search?query={q(name)}")
        add("jobs", "LinkedIn jobs", f"https://www.linkedin.com/jobs/search/?keywords={q(name)}")

    region = "UA" if cc == "ua" else ("GB" if cc in ("gb", "uk") else cc.upper())
    if domain:
        add("ads", "Google Ads Transparency", f"https://adstransparency.google.com/?region=anywhere&domain={q(domain)}")
    if name:
        add("ads", "Meta Ad Library",
            "https://www.facebook.com/ads/library/?active_status=all&ad_type=all"
            f"&country={region}&q={q(name)}&search_type=keyword_unordered")
        add("ads", "TikTok Ads Library (EU only)", "https://library.tiktok.com/ads")
        for net, site in (("Instagram", "instagram.com"), ("Facebook", "facebook.com"),
                          ("TikTok", "tiktok.com"), ("LinkedIn", "linkedin.com/company")):
            add("social", net, gsearch(f"site:{site} {who}"))
        not_own = f" -site:{domain}" if domain else ""
        add("reviews", "Reviews elsewhere", gsearch(f'"{name}" {city} відгуки OR reviews{not_own}'.replace("  ", " ")))
    return rows


def companies_house(name, key):
    url = "https://api.company-information.service.gov.uk/search/companies?" + urllib.parse.urlencode(
        {"q": name, "items_per_page": 5})
    token = base64.b64encode(f"{key}:".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp).get("items", [])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="")
    ap.add_argument("--city", default="")
    ap.add_argument("--domain", default="", help="bare domain, e.g. example.com")
    ap.add_argument("--country", default="ua")
    ap.add_argument("--code", default="", help="EDRPOU (UA) or company number")
    ap.add_argument("--companies-house", action="store_true", help="query Companies House API (gb)")
    ap.add_argument("--md", action="store_true", help="print a markdown table")
    args = ap.parse_args()
    if not (args.name or args.domain or args.code):
        ap.error("give at least --name, --domain or --code")
    domain = args.domain.replace("https://", "").replace("http://", "").strip("/")

    rows = build(args.name, args.city, domain, args.country, args.code)
    if args.md:
        print("| група | джерело | посилання |\n|---|---|---|")
        for g, label, url in rows:
            print(f"| {g} | {label} | {url} |")
    else:
        group = None
        for g, label, url in rows:
            if g != group:
                print(f"\n## {g}")
                group = g
            print(f"{label}: {url}")

    if args.companies_house:
        load_env()
        key = os.environ.get("COMPANIES_HOUSE_API_KEY")
        if not key:
            print("\nCOMPANIES_HOUSE_API_KEY not set: open the Companies House link above instead.")
            return
        try:
            items = companies_house(args.name, key)
        except (urllib.error.URLError, OSError) as e:
            print(f"\nCompanies House API error: {e}", file=sys.stderr)
            sys.exit(1)
        print("\n## Companies House matches")
        for it in items:
            print(f"{it.get('title')}  #{it.get('company_number')}  {it.get('company_status')}  "
                  f"since {it.get('date_of_creation', '?')}  {it.get('address_snippet', '')}")
        if not items:
            print("no matches")


if __name__ == "__main__":
    main()
