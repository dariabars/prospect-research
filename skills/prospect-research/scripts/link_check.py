"""Check every <a href> (and optionally images/scripts) on a page and report what is really broken.

Usage:
  python -I link_check.py https://example.com
  python -I link_check.py https://example.com --internal --max 200
  python -I link_check.py saved.html --base https://example.com --assets

Verdicts:
  ok           2xx/3xx
  broken       404, 410, DNS failure, refused connection
  error        5xx other than 503
  unverified   401/403/429/503 or a bot wall: a human may see the page fine, check by hand
"""
import argparse
import concurrent.futures
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SKIP_SCHEMES = ("mailto:", "tel:", "javascript:", "#", "viber:", "tg:", "whatsapp:", "sms:", "skype:", "data:")
SOFT = {401, 403, 405, 429, 503}


class Collector(HTMLParser):
    def __init__(self, assets):
        super().__init__()
        self.assets = assets
        self.found = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.found.append(("link", a["href"].strip()))
        if self.assets:
            if tag in ("img", "script", "iframe", "source") and a.get("src"):
                self.found.append((tag, a["src"].strip()))
            if tag == "link" and a.get("href") and (a.get("rel") or "").lower() in ("stylesheet", "icon"):
                self.found.append(("css", a["href"].strip()))


def to_ascii(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    try:
        host_ascii = host.encode("idna").decode("ascii")
    except UnicodeError:
        host_ascii = host
    netloc = host_ascii + (f":{parts.port}" if parts.port else "")
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&%+/:,;-._~")
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, query, ""))


def request(url, method, timeout):
    req = urllib.request.Request(to_ascii(url), method=method,
                                 headers={"User-Agent": UA, "Accept": "*/*", "Accept-Language": "uk,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
        return resp.status, resp.geturl()


def check(url, timeout):
    for method in ("HEAD", "GET"):
        try:
            status, final = request(url, method, timeout)
            return url, "ok", str(status), final if final != to_ascii(url) else ""
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (400, 403, 404, 405, 429, 501):
                continue  # many servers mishandle HEAD, retry with GET
            if e.code in SOFT:
                return url, "unverified", str(e.code), "server refused the script"
            if e.code in (404, 410):
                return url, "broken", str(e.code), ""
            return url, "error", str(e.code), ""
        except urllib.error.URLError as e:
            reason = str(e.reason)
            if "CERTIFICATE" in reason.upper():
                return url, "error", "ssl", reason[:80]
            return url, "broken", "net", reason[:80]
        except (TimeoutError, OSError) as e:
            return url, "unverified", "timeout", str(e)[:80]
    return url, "unverified", "?", ""


def load(target, base):
    if re.match(r"https?://", target):
        req = urllib.request.Request(target, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context()) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset, errors="replace"), resp.geturl()
    with open(target, encoding="utf-8", errors="replace") as fh:
        return fh.read(), base


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="URL or saved .html")
    ap.add_argument("--base", default="", help="base URL when target is a file")
    ap.add_argument("--internal", action="store_true", help="only links on the same domain")
    ap.add_argument("--assets", action="store_true", help="also check img/script/css/iframe")
    ap.add_argument("--max", type=int, default=150, help="max URLs to check")
    ap.add_argument("--timeout", type=float, default=12)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--all", action="store_true", help="print ok links too")
    args = ap.parse_args()

    html, base = load(args.target, args.base)
    if not base:
        sys.exit("pass --base when checking a local file")
    collector = Collector(args.assets)
    collector.feed(html)

    base_host = urllib.parse.urlsplit(base).netloc.lower().removeprefix("www.")
    urls, seen = [], set()
    for kind, href in collector.found:
        if href.lower().startswith(SKIP_SCHEMES) or not href:
            continue
        absolute = urllib.parse.urljoin(base, href).split("#")[0]
        if not absolute.startswith(("http://", "https://")):
            print(f"odd scheme, skipped: {href}")
            continue
        host = urllib.parse.urlsplit(absolute).netloc.lower().removeprefix("www.")
        if args.internal and host != base_host:
            continue
        if absolute not in seen:
            seen.add(absolute)
            urls.append((kind, absolute))
    if len(urls) > args.max:
        print(f"{len(urls)} URLs found, checking first {args.max} (raise --max for more)")
        urls = urls[: args.max]

    kinds = dict((u, k) for k, u in urls)
    counts = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(lambda u: check(u, args.timeout), [u for _, u in urls]))
    order = {"broken": 0, "error": 1, "unverified": 2, "ok": 3}
    for url, verdict, code, note in sorted(results, key=lambda r: order[r[1]]):
        counts[verdict] = counts.get(verdict, 0) + 1
        if verdict != "ok" or args.all:
            extra = f"  ({note})" if note else ""
            print(f"{verdict:<10} {code:<7} {kinds[url]:<6} {url}{extra}")
    summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda kv: order[kv[0]]))
    print(f"\nchecked {len(results)} from {base}  ->  {summary or 'nothing to check'}")
    if counts.get("unverified"):
        print("unverified is NOT broken: open those in a browser before putting them in a report")


if __name__ == "__main__":
    try:
        main()
    except (urllib.error.URLError, OSError) as exc:
        print(f"could not load the page: {exc}", file=sys.stderr)
        sys.exit(1)
