"""Google Maps business card via the official Places API (New). Needs GOOGLE_MAPS_API_KEY.

Usage:
  python -I places.py search "Dent Plus Lviv" [--lang uk] [--region ua] [--top 5]
  python -I places.py place ChIJxxxxxxxx [--lang uk]
  python -I places.py place "https://www.google.com/maps/place/...?...ChIJxxxx..."

The key is read from the environment or a .env file (current folder, skill folder, repo root).
Without a key the script exits with code 3 and tells the agent to use the browser instead.

Privacy: review author names and photos are never printed. The API returns at most 5 reviews
per place; that is a sample, not the full picture.
"""
import argparse
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://places.googleapis.com/v1"
SEARCH_FIELDS = ",".join(f"places.{f}" for f in (
    "id", "displayName", "formattedAddress", "rating", "userRatingCount", "primaryTypeDisplayName",
    "businessStatus", "websiteUri", "googleMapsUri"))
PLACE_FIELDS = ",".join((
    "id", "displayName", "formattedAddress", "rating", "userRatingCount", "primaryTypeDisplayName",
    "types", "businessStatus", "websiteUri", "googleMapsUri", "nationalPhoneNumber",
    "internationalPhoneNumber", "regularOpeningHours.weekdayDescriptions", "priceLevel",
    "reviews.rating", "reviews.text", "reviews.originalText", "reviews.publishTime",
    "reviews.relativePublishTimeDescription", "editorialSummary", "reservable",
    "photos.name", "accessibilityOptions"))


def load_env():
    here = pathlib.Path(__file__).resolve().parent
    for path in (pathlib.Path.cwd() / ".env", here.parent / ".env", here.parent.parent.parent / ".env"):
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def call(method, path, key, fields, body=None, params=None):
    url = f"{BASE}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "X-Goog-Api-Key": key, "X-Goog-FieldMask": fields, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def place_id_from(value):
    match = re.search(r"(ChIJ[\w-]{10,})", value)
    return match.group(1) if match else value.strip()


def text_of(obj):
    if isinstance(obj, dict):
        return obj.get("text", "")
    return obj or ""


def cmd_search(args, key):
    body = {"textQuery": args.query, "languageCode": args.lang, "pageSize": args.top}
    if args.region:
        body["regionCode"] = args.region.upper()
    data = call("POST", "places:searchText", key, SEARCH_FIELDS, body)
    places = data.get("places", [])
    if args.json:
        print(json.dumps(places, ensure_ascii=False, indent=2))
        return
    if not places:
        print("nothing found; try another spelling, add the city, or search in the browser")
        return
    print("Compare name AND address with what you were given; Maps silently fixes typos.\n")
    for i, p in enumerate(places, 1):
        print(f"{i}. {text_of(p.get('displayName'))}  [{text_of(p.get('primaryTypeDisplayName'))}]")
        print(f"   {p.get('formattedAddress', '')}")
        print(f"   rating {p.get('rating', '-')} from {p.get('userRatingCount', 0)} reviews, {p.get('businessStatus', '')}")
        print(f"   site: {p.get('websiteUri', '(none)')}")
        print(f"   id: {p['id']}  {p.get('googleMapsUri', '')}")


def cmd_place(args, key):
    pid = place_id_from(args.place)
    p = call("GET", f"places/{pid}", key, PLACE_FIELDS, params={"languageCode": args.lang})
    if args.json:
        for r in p.get("reviews", []):
            r.pop("authorAttribution", None)
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return
    print(f"# {text_of(p.get('displayName'))}")
    print(f"type: {text_of(p.get('primaryTypeDisplayName'))} ({', '.join(p.get('types', [])[:6])})")
    print(f"status: {p.get('businessStatus', '')}")
    print(f"address: {p.get('formattedAddress', '')}")
    print(f"phone: {p.get('internationalPhoneNumber') or p.get('nationalPhoneNumber') or '(not in card)'}")
    print(f"site: {p.get('websiteUri', '(not in card)')}")
    print(f"maps: {p.get('googleMapsUri', '')}")
    print(f"rating: {p.get('rating', '-')} from {p.get('userRatingCount', 0)} reviews")
    print(f"photos in card: {len(p.get('photos', []))} (API caps at 10)")
    if p.get("reservable") is not None:
        print(f"reservable flag: {p['reservable']}")
    if p.get("editorialSummary"):
        print(f"summary: {text_of(p['editorialSummary'])}")
    hours = (p.get("regularOpeningHours") or {}).get("weekdayDescriptions") or []
    if hours:
        print("hours: " + "; ".join(hours))
    reviews = p.get("reviews", [])
    print(f"\n## Reviews sample ({len(reviews)}, API max 5, authors hidden)")
    for r in reviews:
        when = (r.get("publishTime") or "")[:10]
        body = text_of(r.get("originalText")) or text_of(r.get("text"))
        body = " ".join(body.split())
        print(f"{r.get('rating', '?')}/5  {when}  {body[:500]}")
    print("\nOwner replies and the full review history are not in the API: read them in the browser.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--top", type=int, default=5)
    s.add_argument("--region", default="")
    p = sub.add_parser("place")
    p.add_argument("place", help="place id (ChIJ...) or a Maps URL containing it")
    for sp in (s, p):
        sp.add_argument("--lang", default="uk")
        sp.add_argument("--json", action="store_true")
    args = ap.parse_args()

    load_env()
    key = os.environ.get("GOOGLE_MAPS_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        print("GOOGLE_MAPS_API_KEY is not set. Open the place in the agent browser instead "
              "(google.com/maps), read the card and reviews like a visitor; do not bypass consent or captcha.")
        sys.exit(3)
    try:
        (cmd_search if args.cmd == "search" else cmd_place)(args, key)
    except urllib.error.HTTPError as e:
        print(f"Places API HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:400]}", file=sys.stderr)
        sys.exit(1)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"network error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
