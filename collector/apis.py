"""Sources behind a key: Google Maps through Apify (no 60-result cap, emails and socials from each place's site),
HERE and TomTom place search (free monthly/daily quotas), and the Facebook pages step that runs after the merge.

HERE and TomTom return at most 100 places per request, so they search circles around the densest cells of the
country (from its Overture download) and split a circle in four whenever it comes back full."""
import json, math, os, re, time
from urllib.parse import urlparse, parse_qs
import duckdb, requests
from lib import clean, phones_of, emails_of, split_links, sector_from_text, title_sub, PRE, countries
from sources import rec, split_names, UA
from extra import CACHE, FileLock, inside, GOOGLE_TERMS

APIFY = "https://api.apify.com/v2"


def sector_of(text):
    t = (text or "").replace("_", " ").lower()
    return next((s for rx, s in PRE if rx.search(t)), "") or sector_from_text(t)


def wait_overture(cc, cfg, step, raw_dir):
    """Wait for this country's Overture step: its places give the cities and the dense cells to search."""
    for _ in range(3600):
        if os.path.exists(os.path.join(raw_dir, f"overture_{cc}.parquet")) or not cfg["sources"].get("overture", {}).get("enabled") or step.cancelled():
            return
        step.note("بانتظار مدن Overture لهذه الدولة"); time.sleep(2)


def hotspots(cc, raw_dir, k, cell):
    """Up to k (lat, lon) centres of the busiest cells of `cell` degrees, busiest first."""
    raw = os.path.join(raw_dir, f"overture_{cc}.parquet")
    if os.path.exists(raw):
        rows = duckdb.connect().execute(f"""SELECT round(lat / {cell}) * {cell}, round(lon / {cell}) * {cell}, count(*) n
            FROM '{raw}' WHERE lat IS NOT NULL GROUP BY 1, 2 ORDER BY 3 DESC LIMIT {k}""").fetchall()
        if rows:
            return [(r[0], r[1]) for r in rows]
    # no Overture: an even grid over the country's box, kept where it falls inside the country
    x0, x1, y0, y1 = countries()[cc]["bbox"]
    nx, ny = max(1, int((x1 - x0) / cell)), max(1, int((y1 - y0) / cell))
    pts = [(y0 + (j + .5) * (y1 - y0) / ny, x0 + (i + .5) * (x1 - x0) / nx) for j in range(ny) for i in range(nx)]
    keep = inside(cc, [(lo, la) for la, lo in pts])
    return [p for i, p in enumerate(pts) if i in keep][:k]


def split_search(points, radius_m, search, step, budget, label, cap=100, min_r=250):
    """Search each circle; a full page means there is more, so its four quarters are searched too. Yields places."""
    todo = [(la, lo, radius_m) for la, lo in points]
    used = 0
    while todo and used < budget and not step.cancelled():
        la, lo, r = todo.pop(0)
        try:
            items = search(la, lo, r)
        except Exception as e:
            step.log(f"{label}: {str(e)[:160]}", "warn"); step.partial = True
            if "401" in str(e) or "403" in str(e):
                raise
            continue
        used += 1
        yield from items
        if len(items) >= cap and r / 2 >= min_r:
            d = r / 2 / 111_320   # quarter centres, r/2 away in each direction
            dl = d / max(0.2, math.cos(math.radians(la)))
            todo += [(la + a * d, lo + b * dl, int(r * 0.71)) for a in (-1, 1) for b in (-1, 1)]   # every cell first, then finer
        step.progress(min(99, 100 * used / max(budget, 1)), f"{label} · {used:,}/{budget:,} طلب · {len(todo):,} منطقة متبقية")
    if used >= budget:
        step.log(f"{label}: انتهى رصيد الطلبات ({budget:,})", "warn")


# ================================================================ Apify

def apify_run(token, actor, body, step, label, max_usd=0, lo=0, hi=100):
    """Run an Apify actor to the end and return its dataset items (None if the run was cancelled)."""
    h = {"Authorization": f"Bearer {token}"}
    params = {"maxTotalChargeUsd": max_usd} if max_usd else {}
    r = requests.post(f"{APIFY}/acts/{actor.replace('/', '~')}/runs", json=body, params=params, headers=h, timeout=60)
    if r.status_code in (401, 403):
        raise RuntimeError("رمز Apify غير صالح")
    r.raise_for_status()
    run = r.json()["data"]
    t = time.time()
    while run["status"] in ("READY", "RUNNING", "TIMING-OUT", "ABORTING"):
        if step.cancelled():
            requests.post(f"{APIFY}/actor-runs/{run['id']}/abort", headers=h, timeout=30)
            return None
        try:
            run = requests.get(f"{APIFY}/actor-runs/{run['id']}", params={"waitForFinish": 20}, headers=h, timeout=60).json()["data"]
            n = requests.get(f"{APIFY}/datasets/{run['defaultDatasetId']}", headers=h, timeout=30).json()["data"].get("itemCount", 0)
        except Exception:
            continue
        step.progress(lo, f"{label} · {n:,} نتيجة · {int(time.time() - t)} ث")
    if run["status"] not in ("SUCCEEDED", "TIMED-OUT", "ABORTED"):
        raise RuntimeError(f"{label}: انتهى تشغيل Apify بحالة {run['status']}")
    items, off = [], 0
    while True:   # a run stopped by its cost cap or timeout still keeps what it collected
        r = requests.get(f"{APIFY}/datasets/{run['defaultDatasetId']}/items", params={"clean": 1, "offset": off, "limit": 5000},
                         headers=h, timeout=120)
        r.raise_for_status()
        part = r.json()
        items += part
        off += len(part)
        if len(part) < 5000:
            break
    step.progress(hi)
    return items


def apify_token(cfg, *keys):
    for k in keys:
        t = (cfg["sources"].get(k, {}).get("token") or "").strip()
        if t:
            return t
    return os.environ.get("APIFY_TOKEN", "").strip()


def fetch_gmaps(cc, cfg, step, raw_dir):
    g = cfg["sources"].get("gmaps", {})
    token = apify_token(cfg, "gmaps", "facebook")
    if not token:
        raise RuntimeError("Google Maps يحتاج رمز Apify — أضفه في إعدادات المصدر")
    wait_overture(cc, cfg, step, raw_dir)
    from extra import google_cities
    C = countries()[cc]
    cities = google_cities(cc, raw_dir, int(g.get("cities", 10)))
    sectors = cfg.get("sectors") or list(GOOGLE_TERMS)
    terms = list(dict.fromkeys([t for s in sectors for t in GOOGLE_TERMS.get(s, [])] + list(cfg.get("keywords", []))))
    max_places = int(g.get("maxPlaces", 5000))
    per_search = max(20, max_places // max(len(cities) * len(terms), 1))
    max_usd = float(g.get("maxUsd", 0) or 0)
    seen, n = set(), 0
    for ci, city in enumerate(cities):
        cache = os.path.join(raw_dir, f"gmaps_{cc}_{ci}.json")
        loc = f"{city}, {C['name']}" if city else C["name"]
        if os.path.exists(cache):
            items = json.load(open(cache))
        else:
            if n >= max_places:
                step.log(f"Google Maps {cc}: بلغ الحد ({max_places:,} مكان)", "warn"); break
            body = {"searchStringsArray": terms, "locationQuery": loc, "maxCrawledPlacesPerSearch": per_search,
                    "language": g.get("language") or "en", "skipClosedPlaces": bool(cfg.get("excludeClosed", True)),
                    "scrapeContacts": bool(g.get("contacts", True)), "scrapePlaceDetailPage": False}
            items = apify_run(token, "compass/crawler-google-places", body, step, f"Google Maps · {loc}",
                              max_usd / len(cities) if max_usd else 0, 100 * ci / len(cities), 100 * (ci + 1) / len(cities))
            if items is None:
                return
            json.dump(items, open(cache, "w"), ensure_ascii=False)
        step.log(f"Google Maps {cc} · {loc}: {len(items):,} مكان")
        for p in items:
            pid = p.get("placeId") or p.get("cid") or p.get("url")
            if not pid or pid in seen or p.get("permanentlyClosed") or not p.get("title"):
                continue
            if p.get("countryCode") and p["countryCode"].upper() != cc:
                continue
            seen.add(pid); n += 1
            name, ar, en = split_names(p["title"])
            cat = p.get("categoryName") or ""
            web, li, fb, ig = split_links([p.get("website")] + list(p.get("facebooks") or []) + list(p.get("instagrams") or [])
                                          + list(p.get("linkedIns") or []))
            loc_ = p.get("location") or {}
            yield rec(base="Google Maps", label="Google Maps", src_id=pid, conf=95, name=name, name_ar=ar, name_en=en,
                      sector=sector_of(" ".join([cat] + list(p.get("categories") or []))), sub=cat, cc=cc,
                      region=clean(p.get("state")), city=clean(p.get("city")), address=clean(p.get("address")),
                      phones=phones_of([p.get("phoneUnformatted") or p.get("phone")] + list(p.get("phones") or []), cc),
                      emails=emails_of(p.get("emails") or []), website=web, linkedin=li, facebook=fb, instagram=ig,
                      lat=loc_.get("lat"), lon=loc_.get("lng"))
    step.progress(100, f"{n:,} مكان من {len(cities)} مدينة")


# ================================================================ Facebook pages (after the merge)

FB_CACHE = os.path.join(CACHE, "facebook", "pages.jsonl")


def fb_key(url):
    """facebook.com/Some.Page/ and m.facebook.com/some.page?ref=x are the same page."""
    u = urlparse(url if re.match(r"^https?://", url or "", re.I) else "https://" + (url or ""))
    path = u.path.lower().rstrip("/")
    if path.endswith("profile.php"):
        return f"id:{(parse_qs(u.query).get('id') or [''])[0]}"
    path = re.sub(r"^/(pg|pages/[^/]+)/", "/", path)
    return path.split("/")[1] if path.count("/") >= 1 and path.split("/")[1] else ""


def fb_cache():
    out = {}
    if os.path.exists(FB_CACHE):
        for l in open(FB_CACHE, encoding="utf-8"):
            try:
                d = json.loads(l); out[d["key"]] = d
            except Exception:
                pass
    return out


def enrich_facebook(rows, cc, cfg, step, budget):
    """Email, phone, website and address from the Facebook page of each lead that has one and lacks an email or phone.
    Every page is read once across runs (data/cache/facebook). Returns (pages read, {'emails': n, 'phones': n})."""
    token = apify_token(cfg, "facebook", "gmaps")
    if not token:
        raise RuntimeError("صفحات فيسبوك تحتاج رمز Apify — أضفه في إعدادات المصدر")
    todo = [(r, fb_key(r["facebook"])) for r in rows if r["facebook"] and (not r["emails"] or not r["phones"])]
    todo = [(r, k) for r, k in todo if k and k not in ("sharer", "share", "groups", "events", "watch")]
    os.makedirs(os.path.dirname(FB_CACHE), exist_ok=True)
    with FileLock(FB_CACHE):
        c = fb_cache()
        url_of = {}
        for r, k in todo:
            url_of.setdefault(k, r["facebook"])
        fresh = [k for k in url_of if k not in c][:max(budget, 0)]
        step.progress(0, f"{len(url_of):,} صفحة · {len(url_of) - len([k for k in url_of if k not in c]):,} محفوظة مسبقًا · {len(fresh):,} للقراءة")
        max_usd = float(cfg["sources"].get("facebook", {}).get("maxUsd", 0) or 0)
        for i in range(0, len(fresh), 500):
            batch = fresh[i:i + 500]
            items = apify_run(token, "apify/facebook-pages-scraper", {"startUrls": [{"url": url_of[k]} for k in batch]}, step,
                              f"صفحات فيسبوك {i + len(batch):,}/{len(fresh):,}", max_usd * len(batch) / len(fresh) if max_usd else 0,
                              100 * i / len(fresh), 100 * (i + len(batch)) / len(fresh))
            if items is None:
                break
            got = {}
            for it in items:
                d = {"email": it.get("email") or "", "phone": it.get("phone") or "", "website": it.get("website") or "",
                     "address": it.get("address") or "", "instagram": it.get("instagram") or "", "title": it.get("title") or ""}
                for u in (it.get("facebookUrl"), it.get("pageUrl"), it.get("inputUrl"), it.get("url")):
                    if u and fb_key(u):
                        got[fb_key(u)] = d
            with open(FB_CACHE, "a", encoding="utf-8") as f:
                for k in batch:   # pages that returned nothing are kept too, so they are not paid for again
                    c[k] = {"key": k, **got.get(k, {"missing": True})}
                    f.write(json.dumps(c[k], ensure_ascii=False) + "\n")
    gained = {"emails": 0, "phones": 0}
    for r, k in todo:
        d = c.get(k)
        if not d or d.get("missing"):
            continue
        if not r["emails"] and (e := emails_of([d["email"]])):
            r["emails"] = e; r["filled"].add("fb:Email"); gained["emails"] += 1
        if not r["phones"] and (p := phones_of([d["phone"]], cc)):
            r["phones"] = p; r["filled"].add("fb:Phone"); gained["phones"] += 1
        web, _, _, ig = split_links([d["website"], d["instagram"]])
        for f, v in (("website", web), ("instagram", ig), ("address", clean(d["address"]))):
            if v and not r[f]:
                r[f] = v; r["filled"].add(f)
    return len(fresh), gained


# ================================================================ HERE

# level-1 HERE categories: eat & drink, going out, accommodation, leisure, shopping, business & services, facilities
HERE_CATS = "100,200,500,550,600,700,800"


def fetch_here(cc, cfg, step, raw_dir):
    h = cfg["sources"].get("here", {})
    key = (h.get("apiKey") or os.environ.get("HERE_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("HERE يحتاج مفتاح API — أضفه في إعدادات المصدر")
    wait_overture(cc, cfg, step, raw_dir)
    cache = os.path.join(raw_dir, f"here_{cc}.jsonl")
    if not os.path.exists(cache):
        def search(la, lo, r):
            q = {"at": f"{la},{lo}", "in": f"circle:{la},{lo};r={r}", "categories": HERE_CATS, "limit": 100, "apiKey": key, "lang": "en"}
            res = requests.get("https://browse.search.hereapi.com/v1/browse", params=q, headers=UA, timeout=30)
            if res.status_code == 429:
                time.sleep(2); res = requests.get("https://browse.search.hereapi.com/v1/browse", params=q, headers=UA, timeout=30)
            if res.status_code != 200:
                raise RuntimeError(f"{res.status_code} {res.text[:120]}")
            return res.json().get("items", [])
        pts = hotspots(cc, raw_dir, int(h.get("cells", 200)), 0.05)
        with open(cache + ".tmp", "w", encoding="utf-8") as f:
            for it in split_search(pts, 3000, search, step, int(h.get("maxRequests", 1000)), "HERE"):
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        if step.cancelled():
            return
        os.replace(cache + ".tmp", cache)
    places = {}
    for l in open(cache, encoding="utf-8"):
        p = json.loads(l)
        if p.get("position"):
            places.setdefault(p["id"], p)
    places = list(places.values())
    # circles near a border reach into the neighbour; HERE codes countries in ISO alpha-3, so the outline decides
    ok = inside(cc, [(p["position"]["lng"], p["position"]["lat"]) for p in places])
    seen = set()
    for i, p in enumerate(places):
        if i not in ok:
            continue
        a = p.get("address") or {}
        seen.add(p["id"])
        ct = {}
        for c in p.get("contacts") or []:
            for k, vs in c.items():
                ct.setdefault(k, []).extend(v["value"] for v in vs if v.get("value"))
        phones, emails = phones_of(ct.get("mobile", []) + ct.get("phone", []), cc), emails_of(ct.get("email", []))
        if not (phones or emails or ct.get("www")):
            continue
        cats = p.get("categories") or []
        cat = next((c["name"] for c in cats if c.get("primary")), cats[0]["name"] if cats else "")
        name, ar, en = split_names(p.get("title"))
        web, li, fb, ig = split_links(ct.get("www", []))
        pos = p.get("position") or {}
        yield rec(base="HERE", label="HERE", src_id=p["id"], conf=90, name=name, name_ar=ar, name_en=en,
                  sector=sector_of(" ".join(c["name"] for c in cats)), sub=cat, cc=cc, region=clean(a.get("state")),
                  city=clean(a.get("city")), address=clean(a.get("label")), phones=phones, emails=emails, website=web,
                  linkedin=li, facebook=fb, instagram=ig, lat=pos.get("lat"), lon=pos.get("lng"))
    step.progress(100, f"{len(seen):,} مكان")


# ================================================================ TomTom

def fetch_tomtom(cc, cfg, step, raw_dir):
    t = cfg["sources"].get("tomtom", {})
    key = (t.get("apiKey") or os.environ.get("TOMTOM_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("TomTom يحتاج مفتاح API — أضفه في إعدادات المصدر")
    wait_overture(cc, cfg, step, raw_dir)
    cache = os.path.join(raw_dir, f"tomtom_{cc}.jsonl")
    if not os.path.exists(cache):
        def search(la, lo, r):
            q = {"key": key, "lat": la, "lon": lo, "radius": r, "limit": 100, "countrySet": cc, "language": "en-GB"}
            for attempt in range(3):
                res = requests.get("https://api.tomtom.com/search/2/nearbySearch/.json", params=q, headers=UA, timeout=30)
                if res.status_code != 429:
                    break
                time.sleep(1 + attempt)   # the free key allows a few requests per second
            if res.status_code != 200:
                raise RuntimeError(f"{res.status_code} {res.text[:120]}")
            return res.json().get("results", [])
        pts = hotspots(cc, raw_dir, int(t.get("cells", 200)), 0.05)
        with open(cache + ".tmp", "w", encoding="utf-8") as f:
            for it in split_search(pts, 3000, search, step, int(t.get("maxRequests", 2000)), "TomTom"):
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        if step.cancelled():
            return
        os.replace(cache + ".tmp", cache)
    seen = set()
    for l in open(cache, encoding="utf-8"):
        p = json.loads(l)
        poi, a = p.get("poi") or {}, p.get("address") or {}
        if p["id"] in seen or not poi.get("name") or (a.get("countryCode") and a["countryCode"] != cc):
            continue
        seen.add(p["id"])
        if not (poi.get("phone") or poi.get("url")):
            continue
        codes = [c.get("code", "") for c in poi.get("classifications") or []]
        cats = list(poi.get("categories") or [])
        name, ar, en = split_names(poi["name"])
        web, li, fb, ig = split_links([poi.get("url")])
        pos = p.get("position") or {}
        yield rec(base="TomTom", label="TomTom", src_id=p["id"], conf=85, name=name, name_ar=ar, name_en=en,
                  sector=sector_of(" ".join(cats + codes)), sub=title_sub(cats[0] if cats else (codes[0] if codes else "")), cc=cc,
                  region=clean(a.get("countrySubdivision")), city=clean(a.get("municipality")), address=clean(a.get("freeformAddress")),
                  phones=phones_of([poi.get("phone")], cc), website=web, linkedin=li, facebook=fb, instagram=ig,
                  lat=pos.get("lat"), lon=pos.get("lon"))
    step.progress(100, f"{len(seen):,} مكان")
