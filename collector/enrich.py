"""Website enrichment: for leads that have a website but no email (or no phone), read the home page and
its contact page and take the emails, phone numbers and social links published there. Results are cached
per domain in data/cache/web so a site is read once across runs."""
import json, os, re, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse
import phonenumbers, requests
from lib import host_of, norm_phone, SHARED_HOSTS
from extra import CACHE

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
           "Accept-Language": "en,ar;q=0.8"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
BAD_EMAIL = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js)$|example\.|sentry|wixpress|domain\.com|email\.com|yourname|@2x|u00", re.I)
CONTACT_LINK = re.compile(r"contact|about|kontakt|contacto|contato|impressum|imprint|تواصل|اتصل|من-نحن", re.I)
HREF = re.compile(r"""href\s*=\s*["']([^"'#]+)["']""", re.I)
SOCIAL = {"facebook": re.compile(r"https?://(?:www\.|m\.)?facebook\.com/(?!sharer|share|dialog|plugins|tr\b)[^\s\"'<>?]+", re.I),
          "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/(?!p/|share)[^\s\"'<>?]+", re.I),
          "linkedin": re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:company|in)/[^\s\"'<>?]+", re.I)}
_lock = threading.Lock()
_cache = None
CACHE_FILE = os.path.join(CACHE, "web", "sites.jsonl")


def cache():
    global _cache
    if _cache is None:
        _cache = {}
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        if os.path.exists(CACHE_FILE):
            for l in open(CACHE_FILE, encoding="utf-8"):
                try:
                    d = json.loads(l); _cache[d["host"]] = d
                except Exception:
                    pass
    return _cache


def get(url):
    r = requests.get(url, headers=HEADERS, timeout=(6, 10), stream=True, allow_redirects=True)
    if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
        return "", r.url
    body = r.raw.read(1_500_000, decode_content=True)
    return body.decode(r.encoding or "utf-8", errors="ignore"), r.url


def read_site(url, cc):
    host = host_of(url)
    out = {"host": host, "emails": [], "phones": [], "facebook": "", "instagram": "", "linkedin": "", "ok": False}
    try:
        html, final = get(url if re.match(r"^https?://", url) else "https://" + url)
        pages = [html]
        if html:
            out["ok"] = True
            links = []
            for h in HREF.findall(html):
                u = urljoin(final, h)
                if urlparse(u).netloc.endswith(host) and CONTACT_LINK.search(u) and u not in links:
                    links.append(u)
            for u in links[:2]:
                try:
                    pages.append(get(u)[0])
                except Exception:
                    pass
        text = "\n".join(pages)
        found = []
        for e in re.findall(r"mailto:([^\"'?>\s]+)", text, re.I) + EMAIL_RE.findall(text):
            e = e.strip().lower().strip(".")
            if not BAD_EMAIL.search(e) and e not in found and len(e) < 80:
                found.append(e)
        # the site's own domain first
        found.sort(key=lambda e: 0 if e.split("@")[-1].endswith(host.split(".", 1)[-1] if host.count(".") > 1 else host) else 1)
        out["emails"] = found[:3]
        phones = []
        for t in re.findall(r"tel:([^\"'>]+)", text, re.I):
            n = norm_phone(t.replace("%20", " "), cc)
            if n and n[0] not in [p[0] for p in phones]:
                phones.append(list(n))
        if not phones:
            plain = re.sub(r"<[^>]+>", " ", text)
            for m in phonenumbers.PhoneNumberMatcher(plain[:300_000], cc, leniency=phonenumbers.Leniency.VALID, max_tries=40):
                n = norm_phone(m.raw_string, cc)
                if n and n[0] not in [p[0] for p in phones]:
                    phones.append(list(n))
                if len(phones) >= 3:
                    break
        out["phones"] = phones[:3]
        for k, rx in SOCIAL.items():
            m = rx.search(text)
            if m:
                out[k] = m.group(0).rstrip("/\\")
    except Exception as e:
        out["error"] = str(e)[:80]
    with _lock:
        cache()[host] = out
        with open(CACHE_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
    return out


def enrich(rows, cc, step, budget, workers=int(os.environ.get("LC_WEB_WORKERS", 32))):
    """Fill emails/phones/socials of merged rows from their websites. Returns how many sites were read."""
    todo, seen = [], set()
    for r in rows:
        h = host_of(r["website"])
        if h and h not in SHARED_HOSTS and (not r["emails"] or not r["phones"]):
            todo.append((r, h))
    hosts = [h for _, h in todo if not (h in seen or seen.add(h))]
    c = cache()
    fresh = [h for h in hosts if h not in c][:max(budget, 0)]
    url_of = {h: r["website"] for r, h in reversed(todo)}
    step.progress(0, f"{len(hosts):,} موقع · {len(hosts) - len([h for h in hosts if h not in c]):,} محفوظ مسبقًا · {len(fresh):,} للقراءة")
    done = 0
    if fresh:
        with ThreadPoolExecutor(workers) as ex:
            futs = [ex.submit(read_site, url_of[h], cc) for h in fresh]
            for _ in as_completed(futs):
                done += 1
                if done % 10 == 0 or done == len(fresh):
                    step.progress(100 * done / len(fresh), f"قراءة المواقع {done:,}/{len(fresh):,}")
                if step.cancelled():
                    for f in futs: f.cancel()
                    break
    gained = {"emails": 0, "phones": 0}
    for r, h in todo:
        d = c.get(h)
        if not d:
            continue
        if not r["emails"] and d["emails"]:
            r["emails"] = list(d["emails"]); r["filled"].add("web:Email"); gained["emails"] += 1
        if not r["phones"] and d["phones"]:
            r["phones"] = [tuple(p) for p in d["phones"]]; r["filled"].add("web:Phone"); gained["phones"] += 1
        for k in ("facebook", "instagram", "linkedin"):
            if not r[k] and d.get(k):
                r[k] = d[k]; r["filled"].add(k)
    return done, gained
