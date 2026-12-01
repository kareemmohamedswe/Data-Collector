"""The four sources. Each `fetch_*` takes a country and the step it reports to, and yields records in one
shape (see `rec`), so the merge never needs to know where a row came from."""
import json, os, re, threading, time
import duckdb, requests
from lib import (db, clean, phones_of, emails_of, split_links, overture_sector, osm_sector, sector_from_text,
                 title_sub, EXCLUDE, S, AR, LATIN, DATA, DUCKDB, countries)

UA = {"User-Agent": "LeadsCollector/1.0 (local research tool; contact: admin@localhost)"}
OVERTURE = "s3://overturemaps-us-west-2/release/{rel}/theme=places/type=place/*"


def rec(**k):
    base = dict(base="", label="", src_id="", conf=0, name="", name_ar="", name_en="", sector="", sub="", cc="",
                region="", city="", address="", phones=[], emails=[], website="", linkedin="", facebook="",
                instagram="", lat=None, lon=None, lei="")
    base.update(k)
    return base


def split_names(primary, ar="", en=""):
    """(display name, Arabic name, English name) the way the 2026-11-04 file fills them."""
    primary, ar, en = clean(primary), clean(ar), clean(en)
    if not ar and AR.search(primary):
        ar = primary
    if not en and LATIN.search(primary) and not AR.search(primary):
        en = primary
    return (en or primary or ar), ar, en


# ================================================================ Overture Maps

def overture_releases():
    """Newest first. One S3 listing of the release folders: globbing every places file through DuckDB took over a
    minute on shared hosting, longer than the proxy waits."""
    r = requests.get("https://overturemaps-us-west-2.s3.amazonaws.com/",
                     params={"list-type": "2", "prefix": "release/", "delimiter": "/"}, timeout=15)
    r.raise_for_status()
    found = re.findall(r"<Prefix>release/([^/<]+)/</Prefix>", r.text)
    return sorted(set(found), reverse=True)


def fetch_overture(cc, cfg, step, raw_dir):
    rel = cfg["overture"]["release"]
    min_conf = float(cfg["overture"].get("minConfidence", 0.5))
    c = countries()[cc]
    x0, x1, y0, y1 = c["bbox"]
    where = [f"bbox.ymin BETWEEN {y0} AND {y1}", f"addresses[1].country = '{cc}'", f"confidence >= {min_conf}",
             "(phones IS NOT NULL OR emails IS NOT NULL OR websites IS NOT NULL OR socials IS NOT NULL)"]
    if x1 - x0 < 300:   # countries over the antimeridian (US, RU, FJ, NZ) are matched on latitude and code only
        where.insert(0, f"bbox.xmin BETWEEN {x0} AND {x1}")
    if cfg.get("excludeClosed", True):
        where.append("coalesce(operating_status,'open') <> 'permanently_closed'")
    # shared by every run with the same release and filters; the run keeps a link so Google Places can find its cities
    shared = os.path.join(DATA, "cache", "overture", rel,
                          f"{cc}_c{int(min_conf * 100)}{'_open' if cfg.get('excludeClosed', True) else ''}.parquet")
    os.makedirs(os.path.dirname(shared), exist_ok=True)
    raw = os.path.join(raw_dir, f"overture_{cc}.parquet")
    if os.path.exists(shared) and not os.path.exists(raw):
        os.symlink(os.path.abspath(shared), raw)
    if not os.path.exists(raw):
        sql = f"""COPY (SELECT id, names."primary" AS name, names.common['ar'] AS name_ar, names.common['en'] AS name_en,
              basic_category, taxonomy."primary" AS tax, taxonomy.hierarchy AS hier, confidence, websites, socials, emails, phones,
              addresses[1].freeform AS address, addresses[1].locality AS locality, addresses[1].region AS region,
              coalesce(sources[1].dataset, '') AS dataset, (bbox.xmin+bbox.xmax)/2 AS lon, (bbox.ymin+bbox.ymax)/2 AS lat
            FROM read_parquet('{OVERTURE.format(rel=rel)}', hive_partitioning=1) WHERE {' AND '.join(where)}
            ) TO '{raw}.tmp' (FORMAT PARQUET, COMPRESSION ZSTD)"""
        for attempt in range(1, 5):
            con = db()
            con.execute(f"SET temp_directory='{raw_dir}/tmp'; {DUCKDB} INSTALL httpfs; LOAD httpfs;"
                        "SET s3_region='us-west-2'; SET http_retries=8; SET http_retry_wait_ms=2000; SET http_timeout=180000;"
                        "SET enable_progress_bar=true; SET enable_progress_bar_print=false;")
            err = []
            th = threading.Thread(target=lambda: _run(con, sql, err), daemon=True)
            th.start()
            t = time.time()
            while th.is_alive():
                th.join(1.0)
                if step.cancelled():
                    con.interrupt(); th.join(); return
                try:
                    p = con.query_progress()
                except Exception:
                    p = -1
                if p is not None and p >= 0:
                    step.progress(p * 0.9, f"قراءة Overture {rel} · {int(time.time() - t)} ث")
            if not err:
                break
            step.log(f"Overture {cc}: فشلت المحاولة {attempt}: {str(err[0])[:160]}", "warn")
            time.sleep(min(30 * attempt, 120))
        else:
            raise RuntimeError("فشل التنزيل من Overture 4 مرات")
        os.replace(raw + ".tmp", shared)
        os.symlink(os.path.abspath(shared), raw)

    con = db()
    total = con.execute(f"SELECT count(*) FROM '{raw}'").fetchone()[0]
    step.progress(90, f"{total:,} مكان · جارٍ التوحيد")
    cur = con.execute(f"SELECT * FROM '{raw}' ORDER BY confidence DESC")
    cols = [d[0] for d in cur.description]
    done = 0
    while True:
        batch = cur.fetchmany(20000)
        if not batch:
            break
        for row in batch:
            r = dict(zip(cols, row))
            done += 1
            hier = list(r["hier"] or [])
            basic, tax = r["basic_category"], r["tax"]
            if (hier and hier[0] == "geographic_entities") or (basic and EXCLUDE.match(basic)) or (tax and EXCLUDE.match(tax)):
                continue
            name, ar, en = split_names(r["name"], r["name_ar"], r["name_en"])
            if len(re.sub(r'[\W\d_]', '', name)) < 2:
                continue
            web, li, fb, ig = split_links(list(r["websites"] or []) + list(r["socials"] or []))
            yield rec(base="Overture Maps", label=f"Overture Maps - {r['dataset']}" if r["dataset"] else "Overture Maps",
                      src_id=r["id"], conf=int(round((r["confidence"] or 0) * 100)), name=name, name_ar=ar, name_en=en,
                      sector=overture_sector(tax, basic, hier), sub=title_sub(tax or basic), cc=cc,
                      region=clean(r["region"]), city=clean(r["locality"]), address=clean(r["address"]),
                      phones=phones_of(r["phones"], cc), emails=emails_of(r["emails"]),
                      website=web, linkedin=li, facebook=fb, instagram=ig, lat=r["lat"], lon=r["lon"])
        step.progress(90 + 10 * done / max(total, 1), f"تم توحيد {done:,} من {total:,} مكان")


def _run(con, sql, err):
    try:
        con.execute(sql)
    except Exception as e:
        err.append(e)


# ================================================================ OpenStreetMap (Overpass)

OVERPASS = ["https://maps.mail.ru/osm/tools/overpass/api/interpreter", "https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]
OSM_KEYS = ["shop", "office", "amenity", "craft", "tourism", "healthcare", "leisure"]
CONTACT_KEYS = "^(phone|contact:phone|mobile|contact:mobile|email|contact:email|website|contact:website|url)$"


def _overpass(query, step, label):
    last = None
    for attempt in range(8):
        url = OVERPASS[attempt % len(OVERPASS)]
        try:
            step.note(f"{label} · بانتظار {url.split('/')[2]}")
            with requests.post(url, data={"data": query}, headers={**UA, "Accept": "application/json"}, stream=True, timeout=(20, 960)) as r:
                if r.status_code in (429, 502, 503, 504):
                    last = f"{url.split('/')[2]} ({r.status_code})"
                    step.log(f"Overpass: الخادم {last} مشغول، تجربة الخادم التالي", "warn")
                    time.sleep(min(10 + 15 * attempt, 120)); continue
                r.raise_for_status()
                buf, t = bytearray(), time.time()
                for chunk in r.iter_content(1 << 16):
                    buf += chunk
                    if step.cancelled():
                        return None
                    if time.time() - t > 1:
                        t = time.time(); step.note(f"{label} · تم تنزيل {len(buf) / 1e6:.1f} MB")
                data = json.loads(buf)
                if "remark" in data and "runtime error" in data["remark"]:
                    raise RuntimeError(data["remark"][:160])
                return data.get("elements", [])
        except Exception as e:
            last = str(e)[:160]
            time.sleep(10 + 10 * attempt)
    raise RuntimeError(f"فشل Overpass: {last}")


def fetch_osm(cc, cfg, step, raw_dir):
    seen = set()
    for i, key in enumerate(OSM_KEYS):
        cache = os.path.join(raw_dir, f"osm_{cc}_{key}.json")
        step.progress(100 * i / len(OSM_KEYS), f"استعلام {key}=*")
        if os.path.exists(cache):
            els = json.load(open(cache))
        else:
            # a modest declared timeout/size gets scheduled quickly; Overpass queues big declarations behind everyone
            q = lambda box="": (f'[out:json][timeout:300];area["ISO3166-1"="{cc}"][admin_level=2]->.a;'
                                f'nwr(area.a){box}["name"]["{key}"][~"{CONTACT_KEYS}"~"."];out center tags;')
            try:
                els = _overpass(q(), step, f"{key}=*")
            except Exception as e:
                # too big for one query: the country's box in tiles
                x0, x1, y0, y1 = countries()[cc]["bbox"]
                k = 4 if (x1 - x0) * (y1 - y0) > 40 else 2
                step.log(f"OpenStreetMap {cc} {key}=*: فشل استعلام الدولة كاملة ({str(e)[:80]})، إعادة المحاولة على {k * k} مربعًا", "warn")
                els = []
                for ti in range(k * k):
                    a, b = divmod(ti, k)
                    box = f"({y0 + (y1 - y0) * a / k},{x0 + (x1 - x0) * b / k},{y0 + (y1 - y0) * (a + 1) / k},{x0 + (x1 - x0) * (b + 1) / k})"
                    try:
                        part = _overpass(q(box), step, f"{key}=* مربع {ti + 1}/{k * k}")
                    except Exception as e2:
                        step.log(f"OpenStreetMap {cc} {key}=* tile {ti + 1}: {str(e2)[:120]}", "warn"); step.partial = True
                        continue
                    if part is None:
                        return
                    els += part
            if els is None:
                return
            json.dump(els, open(cache, "w"))
        step.log(f"OpenStreetMap {cc}: {len(els):,} عنصر {key}=*")
        for el in els:
            oid = f"{el['type']}/{el['id']}"
            if oid in seen:
                continue
            seen.add(oid)
            t = el.get("tags", {})
            g = lambda *ks: next((t[k] for k in ks if t.get(k)), "")
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            name, ar, en = split_names(t.get("name"), t.get("name:ar"), t.get("name:en"))
            web, li, fb, ig = split_links([g("website", "contact:website", "url"), g("contact:facebook", "facebook"),
                                           g("contact:instagram", "instagram"), g("contact:linkedin", "linkedin")])
            street = " ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street")] if x)
            yield rec(base="OpenStreetMap", label="OpenStreetMap", src_id=oid, conf=90, name=name, name_ar=ar, name_en=en,
                      sector=osm_sector(key, t.get(key, "")), sub=title_sub(t.get(key) if t.get(key) != "yes" else key), cc=cc,
                      region=clean(g("addr:state", "addr:province", "addr:region")), city=clean(g("addr:city", "addr:town", "addr:place")),
                      address=clean(g("addr:full") or street), phones=phones_of([g("mobile", "contact:mobile"), g("phone", "contact:phone")], cc),
                      emails=emails_of([g("email", "contact:email")]), website=web, linkedin=li, facebook=fb, instagram=ig,
                      lat=lat, lon=lon)
    step.progress(100, f"{len(seen):,} عنصر")


# ================================================================ Wikidata

WDQS = "https://query.wikidata.org/sparql"


def _wd_query(cc, strict):
    req = "?item wdt:P856 ?website ." if strict else "OPTIONAL { ?item wdt:P856 ?website }"
    return f"""SELECT ?item ?en ?ar ?website ?phone ?email ?lei ?coord ?typeLabel ?cityLabel WHERE {{
  ?country wdt:P297 "{cc}" . ?item wdt:P17 ?country ; wdt:P31 ?type . ?type wdt:P279* wd:Q4830453 .
  {req} OPTIONAL {{ ?item wdt:P1329 ?phone }} OPTIONAL {{ ?item wdt:P968 ?email }}
  OPTIONAL {{ ?item wdt:P1278 ?lei }} OPTIONAL {{ ?item wdt:P625 ?coord }} OPTIONAL {{ ?item wdt:P159 ?city }}
  OPTIONAL {{ ?item rdfs:label ?en FILTER(LANG(?en)="en") }} OPTIONAL {{ ?item rdfs:label ?ar FILTER(LANG(?ar)="ar") }}
  FILTER NOT EXISTS {{ ?item wdt:P576 [] }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". ?type rdfs:label ?typeLabel. ?city rdfs:label ?cityLabel. }}
}}"""


def fetch_wikidata(cc, cfg, step, raw_dir):
    cache = os.path.join(raw_dir, f"wikidata_{cc}.json")
    if os.path.exists(cache):
        rows = json.load(open(cache))
    else:
        rows = None
        for strict in (False, True):
            step.progress(10, "استعلام الأنشطة التجارية" + (" التي لها موقع (استعلام أضيق)" if strict else ""))
            try:
                r = requests.get(WDQS, params={"query": _wd_query(cc, strict), "format": "json"},
                                 headers={**UA, "Accept": "application/sparql-results+json"}, timeout=90)
                r.raise_for_status()
                rows = r.json()["results"]["bindings"]
                break
            except Exception as e:
                step.log(f"Wikidata {cc}: فشل الاستعلام {'الضيق' if strict else 'الكامل'} ({str(e)[:100]})", "warn")
                if step.cancelled():
                    return
        if rows is None:
            raise RuntimeError("انتهت مهلة Wikidata لهذه الدولة")
        json.dump(rows, open(cache, "w"))
    items = {}
    for b in rows:
        v = lambda k: b.get(k, {}).get("value", "")
        qid = v("item").rsplit("/", 1)[-1]
        it = items.setdefault(qid, {"phones": set(), "emails": set(), "web": "", "en": "", "ar": "", "lei": "", "coord": "", "type": "", "city": ""})
        if v("phone"): it["phones"].add(v("phone"))
        if v("email"): it["emails"].add(v("email"))
        for k, src in (("web", "website"), ("en", "en"), ("ar", "ar"), ("lei", "lei"), ("coord", "coord"), ("type", "typeLabel"), ("city", "cityLabel")):
            it[k] = it[k] or v(src)
    step.progress(80, f"{len(items):,} نشاط تجاري")
    for qid, it in items.items():
        if not (it["en"] or it["ar"]):
            continue
        m = re.match(r"Point\(([-\d.]+) ([-\d.]+)\)", it["coord"])
        name, ar, en = split_names(it["en"] or it["ar"], it["ar"], it["en"])
        web, li, fb, ig = split_links([it["web"]])
        city = it["city"] if not re.match(r"^Q\d+$", it["city"]) else ""
        yield rec(base="Wikidata", label="Wikidata", src_id=qid, conf=95, name=name, name_ar=ar, name_en=en,
                  sector=sector_from_text(f"{it['type']} {name}"), sub=it["type"][:1].upper() + it["type"][1:], cc=cc, city=city,
                  phones=phones_of(it["phones"], cc), emails=emails_of(it["emails"]), website=web,
                  lat=float(m.group(2)) if m else None, lon=float(m.group(1)) if m else None, lei=it["lei"])
    step.progress(100, f"{len(items):,} نشاط تجاري")


# ================================================================ GLEIF

GLEIF = "https://api.gleif.org/api/v1/lei-records"


def fetch_gleif(cc, cfg, step, raw_dir):
    cap = int(cfg.get("gleif", {}).get("maxPerCountry", 5000) or 0)
    cache = os.path.join(raw_dir, f"gleif_{cc}.json")
    if os.path.exists(cache):
        data = json.load(open(cache))
    else:
        data, page, pages = [], 1, None
        while True:
            for attempt in range(5):
                try:
                    r = requests.get(GLEIF, params={"filter[entity.legalAddress.country]": cc, "filter[entity.status]": "ACTIVE",
                                                    "page[size]": 200, "page[number]": page}, headers=UA, timeout=60)
                    if r.status_code == 429:
                        time.sleep(10 * (attempt + 1)); continue
                    r.raise_for_status(); break
                except Exception as e:
                    if attempt == 4: raise
                    time.sleep(5 * (attempt + 1))
            j = r.json()
            pages = j.get("meta", {}).get("pagination", {}).get("lastPage", 1)
            total = j.get("meta", {}).get("pagination", {}).get("total", 0)
            for d in j.get("data", []):
                e = d["attributes"]["entity"]
                a = e.get("headquartersAddress") or e.get("legalAddress") or {}
                data.append({"lei": d["attributes"]["lei"], "name": e["legalName"]["name"],
                             "other": [n["name"] for n in e.get("otherNames") or []],
                             "addr": ", ".join(a.get("addressLines") or []), "city": a.get("city") or "",
                             "region": a.get("region") or "", "cat": e.get("category") or ""})
            want = min(total, cap) if cap else total
            step.progress(100 * len(data) / max(want, 1), f"{len(data):,} من {want:,} كيان قانوني")
            if step.cancelled():
                return
            if page >= pages or (cap and len(data) >= cap):
                break
            page += 1
        json.dump(data, open(cache, "w"))
    for d in data:
        ar_other = next((n for n in d["other"] if AR.search(n)), "")
        name, ar, en = split_names(d["name"], ar_other)
        region = d["region"].split("-", 1)[-1] if re.match(r"^[A-Z]{2}-", d["region"]) else d["region"]
        yield rec(base="GLEIF", label="GLEIF", src_id=d["lei"], conf=100, name=name, name_ar=ar, name_en=en,
                  sector=sector_from_text(name), sub="Legal Entity", cc=cc, region=region, city=clean(d["city"]).title(),
                  address=clean(d["addr"]), lei=d["lei"])


FETCHERS = {"osm": fetch_osm, "overture": fetch_overture, "wikidata": fetch_wikidata, "gleif": fetch_gleif}
SOURCE_NAMES = {"osm": "OpenStreetMap", "overture": "Overture Maps", "wikidata": "Wikidata", "gleif": "GLEIF"}
