"""Scan one web page: text outline, contacts, socials, forms and the tech stack it loads.

Usage:
  python -I site_scan.py https://example.com            # fetch and scan
  python -I site_scan.py saved.html --base https://example.com
  python -I site_scan.py https://example.com --json      # machine-readable
  python -I site_scan.py https://example.com --max-chars 4000

Standard library only. Sees the HTML the server returns; content injected later by
JavaScript is invisible here (use browser_audit.mjs for that).
"""
import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

SKIP_TAGS = {"script", "style", "noscript", "svg", "template"}
BREAK_TAGS = {"p", "div", "li", "br", "tr", "section", "article", "header",
              "footer", "nav", "h1", "h2", "h3", "h4", "button", "form", "label"}

# host fragment -> label
SOCIAL_HOSTS = {
    "instagram.com": "Instagram", "facebook.com": "Facebook", "fb.com": "Facebook",
    "tiktok.com": "TikTok", "linkedin.com": "LinkedIn", "youtube.com": "YouTube",
    "youtu.be": "YouTube", "t.me": "Telegram", "telegram.me": "Telegram",
    "wa.me": "WhatsApp", "api.whatsapp.com": "WhatsApp", "viber.com": "Viber",
    "x.com": "X", "twitter.com": "X", "threads.net": "Threads", "pinterest.": "Pinterest",
    "google.com/maps": "Google Maps", "maps.app.goo.gl": "Google Maps", "g.page": "Google Maps",
}

# label -> regex over raw HTML
TECH = {
    "Google Analytics 4": r"gtag\(|googletagmanager\.com/gtag/js\?id=G-",
    "Google Tag Manager": r"googletagmanager\.com/gtm\.js|GTM-[A-Z0-9]{4,}",
    "Google Ads tag": r"AW-\d{6,}|googleadservices\.com",
    "Meta Pixel": r"connect\.facebook\.net/[^\"']*fbevents\.js|fbq\(",
    "TikTok Pixel": r"analytics\.tiktok\.com|ttq\.load",
    "LinkedIn Insight": r"snap\.licdn\.com|_linkedin_partner_id",
    "Microsoft Clarity": r"clarity\.ms",
    "Hotjar": r"static\.hotjar\.com|hjid",
    "Binotel": r"binotel",
    "Ringostat": r"ringostat",
    "Cookiebot": r"cookiebot",
    "OneTrust": r"onetrust|optanon",
    "CookieYes": r"cookieyes",
    "Booksy": r"booksy\.com",
    "Fresha": r"fresha\.com",
    "Treatwell": r"treatwell",
    "Calendly": r"calendly\.com",
    "Doctolib": r"doctolib",
    "Helsi": r"helsi\.me",
    "Doc.ua": r"doc\.ua",
    "Altegio": r"altegio",
    "EasyWeek": r"easyweek",
    "Tawk.to": r"tawk\.to",
    "Intercom": r"intercom(cdn)?\.io|widget\.intercom",
    "Crisp": r"client\.crisp\.chat",
    "HubSpot": r"js\.hs-scripts\.com|hsforms",
    "KeyCRM": r"keycrm",
    "WordPress": r"wp-content|wp-includes",
    "WooCommerce": r"woocommerce",
    "Shopify": r"cdn\.shopify\.com",
    "Wix": r"static\.wixstatic\.com|wix\.com",
    "Webflow": r"webflow\.(com|io)|data-wf-page",
    "Tilda": r"tildacdn|tilda\.ws",
    "Squarespace": r"squarespace",
    "Horoshop": r"horoshop",
    "Prom.ua": r"prom\.ua",
    "reCAPTCHA": r"google\.com/recaptcha|grecaptcha",
    "hCaptcha": r"hcaptcha\.com",
    "Cloudflare Turnstile": r"challenges\.cloudflare\.com/turnstile",
}

PHONE_RE = re.compile(r"(?<![\w-])(?:\+\d{1,3}[ .(-]{0,2})?\(?\d{2,4}\)?[ .-]?\d{2,3}[ .-]?\d{2}[ .-]?\d{2}(?![\w-])")


class Outline(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.chunks = []
        self.title = ""
        self._in_title = False
        self.meta = {}
        self.links = []
        self.headings = []
        self._heading = None
        self.buttons = []
        self._button = None
        self.forms = []
        self._form = None
        self.images_no_alt = 0
        self.images = 0
        self.lang = ""
        self.iframes = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")
        if tag == "link" and a.get("rel", "").lower() == "canonical":
            self.meta["canonical"] = a.get("href", "")
        if tag == "a" and a.get("href"):
            self.links.append((a["href"].strip(), ""))
        if tag in ("h1", "h2", "h3", "h4"):
            self._heading = [tag.upper(), ""]
        if tag == "button" or (tag == "a" and re.search(r"btn|button|cta", a.get("class", ""), re.I)):
            self._button = [""]
        if tag == "input" and a.get("type", "").lower() in ("submit", "button") and a.get("value"):
            self.buttons.append(a["value"].strip())
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(), "fields": []}
        if tag in ("input", "select", "textarea") and self._form is not None:
            ftype = a.get("type", tag).lower()
            if ftype not in ("hidden", "submit", "button"):
                self._form["fields"].append(f"{a.get('name') or a.get('id') or '?'}:{ftype}")
        if tag == "img":
            self.images += 1
            if not a.get("alt", "").strip():
                self.images_no_alt += 1
        if tag == "iframe" and a.get("src"):
            self.iframes.append(a["src"])
        if tag in BREAK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("h1", "h2", "h3", "h4") and self._heading:
            text = " ".join(self._heading[1].split())
            if text:
                self.headings.append((self._heading[0], text))
            self._heading = None
        if tag in ("button", "a") and self._button is not None:
            text = " ".join(self._button[0].split())
            if text:
                self.buttons.append(text)
            self._button = None
        if tag == "form" and self._form is not None:
            self.forms.append(self._form)
            self._form = None
        if tag in BREAK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.skip:
            return
        if self._heading is not None:
            self._heading[1] += data
        if self._button is not None:
            self._button[0] += data
        self.chunks.append(data)

    def text(self):
        raw = "".join(self.chunks)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        out, prev = [], None
        for line in lines:
            if line and line != prev:
                out.append(line)
            prev = line
        return "\n".join(out)


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "uk,en;q=0.8"})
    ctx = ssl.create_default_context()
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = resp.read()
            info = {"status": resp.status, "final_url": resp.geturl(),
                    "seconds": round(time.time() - started, 2), "bytes": len(body),
                    "server": resp.headers.get("Server", ""),
                    "content_type": resp.headers.get("Content-Type", "")}
            charset = resp.headers.get_content_charset() or "utf-8"
            return body.decode(charset, errors="replace"), info
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return body, {"status": e.code, "final_url": url, "seconds": round(time.time() - started, 2),
                      "bytes": len(body), "server": e.headers.get("Server", ""), "content_type": ""}


def classify_links(links, base):
    base_host = urllib.parse.urlsplit(base).netloc.lower().removeprefix("www.")
    res = {"internal": set(), "external": set(), "social": {}, "phones": set(), "emails": set(), "messengers": set()}
    for href, _ in links:
        low = href.lower()
        if low.startswith("tel:"):
            res["phones"].add(urllib.parse.unquote(href[4:]).strip())
            continue
        if low.startswith("mailto:"):
            res["emails"].add(urllib.parse.unquote(href[7:].split("?")[0]).strip())
            continue
        if low.startswith(("viber:", "tg:", "whatsapp:", "skype:", "sms:")):
            res["messengers"].add(href)
            continue
        if low.startswith(("#", "javascript:")):
            continue
        absolute = urllib.parse.urljoin(base, href)
        for frag, label in SOCIAL_HOSTS.items():
            if frag in absolute.lower():
                res["social"].setdefault(label, set()).add(absolute.split("?")[0])
                break
        host = urllib.parse.urlsplit(absolute).netloc.lower().removeprefix("www.")
        (res["internal"] if host == base_host else res["external"]).add(absolute)
    return res


def detect_tech(html):
    return [name for name, pattern in TECH.items() if re.search(pattern, html, re.I)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="URL or path to a saved .html file")
    ap.add_argument("--base", help="base URL when target is a file")
    ap.add_argument("--max-chars", type=int, default=6000, help="cap for the page text block")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if re.match(r"https?://", args.target):
        html, info = fetch(args.target)
        base = info["final_url"]
    else:
        with open(args.target, encoding="utf-8", errors="replace") as fh:
            html = fh.read()
        info = {"status": "file", "final_url": args.base or "", "seconds": None, "bytes": len(html)}
        base = args.base or "https://localhost/"

    page = Outline()
    page.feed(html)
    links = classify_links(page.links, base)
    text_phones = sorted({p.strip() for line in page.text().splitlines() for p in PHONE_RE.findall(line)
                          if 10 <= sum(c.isdigit() for c in p) <= 13})[:10]

    report = {
        "fetch": info,
        "title": " ".join(page.title.split()),
        "lang": page.lang,
        "description": page.meta.get("description", ""),
        "og_title": page.meta.get("og:title", ""),
        "og_image": bool(page.meta.get("og:image")),
        "viewport_meta": "viewport" in page.meta,
        "canonical": page.meta.get("canonical", ""),
        "headings": page.headings[:60],
        "buttons": list(dict.fromkeys(page.buttons))[:40],
        "forms": page.forms,
        "phones_links": sorted(links["phones"]),
        "phones_in_text": text_phones,
        "emails": sorted(links["emails"]),
        "messenger_links": sorted(links["messengers"]),
        "social": {k: sorted(v) for k, v in links["social"].items()},
        "internal_links": len(links["internal"]),
        "external_links": len(links["external"]),
        "images": page.images,
        "images_without_alt": page.images_no_alt,
        "iframes": page.iframes[:10],
        "tech": detect_tech(html),
        "text": page.text()[: args.max_chars],
    }
    if info.get("status") in (401, 403, 429, 503):
        report["warning"] = "server refused the script; check in a real browser before calling it broken"

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    f = report["fetch"]
    print(f"# {base}")
    print(f"status: {f['status']}  time: {f['seconds']}s  size: {f['bytes']} B  server: {f.get('server', '')}")
    if report.get("warning"):
        print("WARNING:", report["warning"])
    print(f"title: {report['title']}")
    print(f"description: {report['description'] or '(none)'}")
    print(f"lang: {report['lang'] or '(none)'}  viewport meta: {report['viewport_meta']}  og:image: {report['og_image']}")
    print(f"canonical: {report['canonical'] or '(none)'}")
    print("\n## Tech detected")
    print(", ".join(report["tech"]) or "(nothing from the known list)")
    print("\n## Contacts")
    print("tel links:", ", ".join(report["phones_links"]) or "(none)")
    print("phones in text:", ", ".join(report["phones_in_text"]) or "(none)")
    print("email:", ", ".join(report["emails"]) or "(none)")
    print("messenger links:", ", ".join(report["messenger_links"]) or "(none)")
    print("\n## Socials and maps")
    for label, urls in report["social"].items():
        print(f"{label}: {', '.join(urls[:3])}")
    if not report["social"]:
        print("(no links found in HTML)")
    print("\n## Forms")
    for i, form in enumerate(report["forms"], 1):
        print(f"{i}. {form['method'].upper()} {form['action'] or '(same page)'} fields: {', '.join(form['fields']) or '(none)'}")
    if not report["forms"]:
        print("(no <form> in HTML; may be a JS widget)")
    print("\n## Headings")
    for tag, text in report["headings"]:
        print(f"[{tag}] {text}")
    print("\n## Buttons")
    print(" | ".join(report["buttons"]) or "(none)")
    print(f"\nlinks: {report['internal_links']} internal, {report['external_links']} external;"
          f" images: {report['images']} ({report['images_without_alt']} without alt)")
    print("\n## Text")
    print(report["text"])


if __name__ == "__main__":
    try:
        main()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"fetch failed: {exc}", file=sys.stderr)
        sys.exit(1)
