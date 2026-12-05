"""The sources beyond the first four: OpenStreetMap from Geofabrik extracts, Foursquare Open Source Places,
AllThePlaces, UK Companies House and Google Places. Downloads that serve every run (a country's .osm.pbf,
the AllThePlaces index, the Companies House file) live in data/cache and are fetched once."""
import csv, gzip, io, json, os, re, threading, time, zipfile
if os.name == "nt":
    import msvcrt
else:
    import fcntl
import duckdb, requests
from lib import (db, clean, phones_of, emails_of, split_links, osm_sector, sector_from_text, overture_sector, title_sub,
                 S, PRE, DATA, DUCKDB, countries)
from sources import rec, split_names, UA, OSM_KEYS, _run

CACHE = os.path.join(DATA, "cache")
os.makedirs(CACHE, exist_ok=True)


class FileLock:
    """Two runs needing the same download wait for each other instead of writing the same file."""
    def __init__(self, path):
        self.f = open(path + ".lock", "w")

    def __enter__(self):
        if os.name == "nt":   # msvcrt locks a byte range and gives up after 10 tries: keep trying, as flock waits
            while True:
                try:
                    self.f.seek(0); msvcrt.locking(self.f.fileno(), msvcrt.LK_LOCK, 1); return
                except OSError:
                    time.sleep(1)
        fcntl.flock(self.f, fcntl.LOCK_EX)

    def __exit__(self, *a):
        if os.name == "nt":
            self.f.seek(0); msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1); return
        fcntl.flock(self.f, fcntl.LOCK_UN)


def download(url, path, step, label, lo=0, hi=100):
    """Resumable download with progress between lo% and hi%."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with FileLock(path):
        if os.path.exists(path):
            return path
        tmp = path + ".part"
        for attempt in range(6):
            have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
            try:
                h = {**UA, **({"Range": f"bytes={have}-"} if have else {})}
                with requests.get(url, headers=h, stream=True, timeout=(30, 120)) as r:
                    if r.status_code == 416:
                        break
                    r.raise_for_status()
                    if have and r.status_code != 206:
                        have = 0
                    total = have + int(r.headers.get("content-length", 0))
                    t = 0
                    with open(tmp, "ab" if have else "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                            have += len(chunk)
                            if step.cancelled():
                                return None
                            if time.time() - t > 1:
                                t = time.time()
                                step.progress(lo + (hi - lo) * have / max(total, 1), f"{label} · {have / 1e6:,.0f} / {total / 1e6:,.0f} MB")
                break
            except Exception as e:
                step.log(f"{label}: انقطع التنزيل ({str(e)[:80]})، إعادة المحاولة", "warn")
                time.sleep(10 * (attempt + 1))
        else:
            raise RuntimeError(f"فشل تنزيل {label}")
        os.replace(tmp, path)
        return path


def country_polygon(cc):
    """The country's outline (Overture divisions), as WKB, cached."""
    p = os.path.join(CACHE, "countries", f"{cc}.wkb")
    if os.path.exists(p):
        return open(p, "rb").read()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = db()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    wkb = con.execute(f"""SELECT ST_AsWKB(ST_Union_Agg(geometry)) FROM read_parquet(
        's3://overturemaps-us-west-2/release/2026-10-21.0/theme=divisions/type=division_area/*', hive_partitioning=1)
        WHERE subtype='country' AND country='{cc}'""").fetchone()[0]
    open(p, "wb").write(bytes(wkb))
    return bytes(wkb)


def inside(cc, pts):
    """Indexes of (lon, lat) points that fall inside the country."""
    if not pts:
        return set()
    con = db()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute("CREATE TABLE pt (i INTEGER, lon DOUBLE, lat DOUBLE)")
    con.executemany("INSERT INTO pt VALUES (?, ?, ?)", [(i, lo, la) for i, (lo, la) in enumerate(pts)])
    con.execute("CREATE TABLE poly AS SELECT ST_GeomFromWKB(?) g", [country_polygon(cc)])
    return {r[0] for r in con.execute("SELECT i FROM pt, poly WHERE ST_Contains(poly.g, ST_Point(pt.lon, pt.lat))").fetchall()}


# ================================================================ OpenStreetMap — Geofabrik extracts

def geofabrik_extract(cc):
    p = os.path.join(CACHE, "geofabrik", "index.json")
    if not os.path.exists(p) or time.time() - os.path.getmtime(p) > 7 * 86400:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        r = requests.get("https://download.geofabrik.de/index-v1-nogeom.json", headers=UA, timeout=60)
        r.raise_for_status()
        open(p, "w").write(r.text)
    best = None
    for f in json.load(open(p))["features"]:
        pr = f["properties"]
        iso = pr.get("iso3166-1:alpha2") or []
        if cc in iso and "pbf" in pr.get("urls", {}):
            if best is None or len(iso) < len(best["iso3166-1:alpha2"]):
                best = pr
    return best


def fetch_osm_geofabrik(cc, cfg, step, raw_dir):
    import osmium
    ex = geofabrik_extract(cc)
    if not ex:
        raise RuntimeError("لا يوجد ملف Geofabrik لهذه الدولة")
    path = os.path.join(CACHE, "geofabrik", f"{ex['id']}-latest.osm.pbf")
    if download(ex["urls"]["pbf"], path, step, f"Geofabrik {ex['name']}", 0, 50) is None:
        return
    shared = len(ex["iso3166-1:alpha2"]) > 1
    step.progress(50, f"قراءة {ex['name']}" + (" (ملف مشترك بين عدة دول)" if shared else ""))
    big = os.path.getsize(path) > 800e6
    idx = f"sparse_file_array,{raw_dir}/tmp/nodes_{cc}.idx" if big else "flex_mem"
    fp = (osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY).with_locations(osmium.index.create_map(idx))
          .with_filter(osmium.filter.KeyFilter(*OSM_KEYS)))
    found, n, t = [], 0, time.time()
    contact = ("phone", "contact:phone", "mobile", "contact:mobile", "email", "contact:email", "website", "contact:website", "url")
    for o in fp:
        n += 1
        if time.time() - t > 1:
            t = time.time()
            step.progress(min(95, 50 + 45 * n / max(n + 50000, 1)), f"{n:,} عنصر مقروء · {len(found):,} نشاط")
            if step.cancelled():
                return
        tags = {tg.k: tg.v for tg in o.tags}
        if not tags.get("name") or not any(tags.get(k) for k in contact):
            continue
        if o.is_node():
            if not o.location.valid():
                continue
            lon, lat = o.location.lon, o.location.lat
        else:
            locs = [nd.location for nd in o.nodes if nd.location.valid()]
            if not locs:
                continue
            lon, lat = sum(l.lon for l in locs) / len(locs), sum(l.lat for l in locs) / len(locs)
        key = next(k for k in OSM_KEYS if k in tags)
        found.append((f"{'node' if o.is_node() else 'way'}/{o.id}", key, tags, lon, lat))
    del fp   # closes the node index, which Windows won't delete while it is open
    try:
        os.remove(f"{raw_dir}/tmp/nodes_{cc}.idx")
    except OSError:
        pass
    keep = inside(cc, [(f[3], f[4]) for f in found]) if shared else set(range(len(found)))
    step.log(f"OpenStreetMap {cc}: {len(keep):,} نشاط من ملف Geofabrik {ex['name']}")
    for i, (oid, key, t, lon, lat) in enumerate(found):
        if i not in keep:
            continue
        g = lambda *ks: next((t[k] for k in ks if t.get(k)), "")
        name, ar, en = split_names(t.get("name"), t.get("name:ar"), t.get("name:en"))
        web, li, fb, ig = split_links([g("website", "contact:website", "url"), g("contact:facebook", "facebook"),
                                       g("contact:instagram", "instagram"), g("contact:linkedin", "linkedin")])
        street = " ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street")] if x)
        yield rec(base="OpenStreetMap", label="OpenStreetMap", src_id=oid, conf=90, name=name, name_ar=ar, name_en=en,
                  sector=osm_sector(key, t.get(key, "")), sub=title_sub(t.get(key) if t.get(key) != "yes" else key), cc=cc,
                  region=clean(g("addr:state", "addr:province", "addr:region")), city=clean(g("addr:city", "addr:town", "addr:place")),
                  address=clean(g("addr:full") or street), phones=phones_of([g("mobile", "contact:mobile"), g("phone", "contact:phone")], cc),
                  emails=emails_of([g("email", "contact:email")]), website=web, linkedin=li, facebook=fb, instagram=ig, lat=lat, lon=lon)
    step.progress(100, f"{len(keep):,} نشاط")


# ================================================================ Foursquare Open Source Places (Hugging Face)

FSQ_ROOT = {"Dining and Drinking": "FB", "Retail": "RT", "Health and Medicine": "HC", "Business and Professional Services": "BS",
            "Travel and Transportation": "TL", "Arts and Entertainment": "LE", "Sports and Recreation": "LE",
            "Community and Government": "GOV", "Event": "LE"}


def fetch_fsq(cc, cfg, step, raw_dir):
    token = (cfg["sources"].get("fsq", {}).get("token") or os.environ.get("HF_TOKEN", "")).strip()
    if not token:
        raise RuntimeError("Foursquare يحتاج رمز Hugging Face (مجاني) — أضفه في إعدادات المصدر")
    x0, x1, y0, y1 = countries()[cc]["bbox"]
    raw = os.path.join(raw_dir, f"fsq_{cc}.parquet")
    con = db()
    con.execute(f"SET temp_directory='{raw_dir}/tmp'; {DUCKDB} INSTALL httpfs; LOAD httpfs; "
                "SET enable_progress_bar=true; SET enable_progress_bar_print=false; SET http_retries=8;")
    con.execute(f"CREATE SECRET hf (TYPE huggingface, TOKEN '{token}')")
    if not os.path.exists(raw):
        step.progress(1, "البحث عن أحدث إصدار من Foursquare")
        files = [r[0] for r in con.execute("SELECT file FROM glob('hf://datasets/foursquare/fsq-os-places/release/*/places/parquet/*.parquet')").fetchall()]
        if not files:
            raise RuntimeError("لا يمكن الوصول إلى Foursquare — تأكد من الرمز ومن قبول شروط البيانات على Hugging Face")
        dt = max(re.search(r"release/([^/]+)/", f).group(1) for f in files)
        url = f"hf://datasets/foursquare/fsq-os-places/release/{dt}/places/parquet/*.parquet"
        lon = "" if x1 - x0 > 300 else f"AND longitude BETWEEN {x0} AND {x1}"
        sql = f"""COPY (SELECT COLUMNS(c -> c NOT IN ('geom', 'bbox')) FROM read_parquet('{url}')
            WHERE country = '{cc}' AND latitude BETWEEN {y0} AND {y1} {lon} AND date_closed IS NULL
              AND (tel IS NOT NULL OR email IS NOT NULL OR website IS NOT NULL OR facebook_id IS NOT NULL OR instagram IS NOT NULL)
            ) TO '{raw}.tmp' (FORMAT PARQUET)"""
        err = []
        th = threading.Thread(target=lambda: _run(con, sql, err), daemon=True)
        th.start()
        t = time.time()
        while th.is_alive():
            th.join(1)
            if step.cancelled():
                con.interrupt(); return
            p = con.query_progress()
            if p is not None and p >= 0:
                step.progress(p * 0.9, f"قراءة Foursquare {dt} · {int(time.time() - t)} ث")
        if err:
            raise RuntimeError(str(err[0])[:200])
        os.replace(raw + ".tmp", raw)
    cur = con.execute(f"SELECT * FROM '{raw}'")
    cols = [d[0] for d in cur.description]
    for row in cur.fetchall():
        r = dict(zip(cols, row))
        labels = list(r.get("fsq_category_labels") or [])
        if labels and all(l.startswith("Landmarks and Outdoors") for l in labels):
            continue
        name, ar, en = split_names(r.get("name"))
        lab = labels[0] if labels else ""
        sector = next((s for rx, s in PRE if rx.search(lab.lower())), "") or (S["HT"] if re.search(r"Lodging|Hotel", lab) else "")
        sector = sector or S.get(FSQ_ROOT.get(lab.split(" > ")[0], ""), "")
        socials = [r.get("website")]
        if r.get("facebook_id"): socials.append(f"https://www.facebook.com/{r['facebook_id']}")
        if r.get("instagram"): socials.append(f"https://www.instagram.com/{r['instagram']}")
        web, li, fb, ig = split_links(socials)
        yield rec(base="Foursquare", label="Foursquare OS Places", src_id=r.get("fsq_place_id", ""), conf=85, name=name,
                  name_ar=ar, name_en=en, sector=sector, sub=lab.split(" > ")[-1], cc=cc, region=clean(r.get("region")),
                  city=clean(r.get("locality")), address=clean(r.get("address")), phones=phones_of([r.get("tel")], cc),
                  emails=emails_of([r.get("email")]), website=web, facebook=fb, instagram=ig,
                  lat=r.get("latitude"), lon=r.get("longitude"))
    step.progress(100)


# ================================================================ AllThePlaces (brand store locators)

def atp_spiders(cc):
    """The brands (spiders) AllThePlaces has in this country, from the run's insights file — no 2.9 GB download."""
    meta = requests.get("https://data.alltheplaces.xyz/runs/latest.json", headers=UA, timeout=60).json()
    run = meta["run_id"]
    base = meta["output_url"].rsplit("/", 1)[0]
    p = os.path.join(CACHE, "atp", run, "_insights.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with FileLock(p):
        if not os.path.exists(p):
            r = requests.get(f"{base}/stats/_insights.json", headers=UA, timeout=300)
            r.raise_for_status()
            open(p, "w").write(r.text)
    spiders = {}
    for b in json.load(open(p))["data"]:
        for sp, k in ((b.get("atp_splits") or {}).get(cc) or {}).items():
            spiders[sp] = spiders.get(sp, 0) + k
    return run, base, spiders


def fetch_atp(cc, cfg, step, raw_dir):
    run, base, spiders = atp_spiders(cc)
    step.log(f"AllThePlaces {cc}: {len(spiders):,} علامة تجارية لها {sum(spiders.values()):,} فرع في هذه الدولة")
    rows = []
    for i, sp in enumerate(sorted(spiders, key=spiders.get)):
        if step.cancelled():
            return
        step.progress(90 * i / max(len(spiders), 1), f"{i:,}/{len(spiders):,} علامة · {sp}")
        p = os.path.join(CACHE, "atp", run, f"{sp}.geojson")
        if not os.path.exists(p):
            try:
                r = requests.get(f"{base}/output/{sp}.geojson", headers=UA, timeout=(20, 300))
                r.raise_for_status()
                open(p, "wb").write(r.content)
            except Exception as e:
                step.log(f"AllThePlaces {sp}: {str(e)[:100]}", "warn"); step.partial = True
                continue
        try:
            fc = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        for f in fc.get("features") or []:
            pr, g = f.get("properties") or {}, f.get("geometry") or {}
            c = g.get("coordinates") if g.get("type") == "Point" else None
            country = (pr.get("addr:country") or "").upper()[:2]
            if country and country != cc:
                continue
            if not (pr.get("name") or pr.get("brand")) or not (pr.get("phone") or pr.get("email") or pr.get("website")):
                continue
            rows.append((sp, pr, c, bool(country)))
    unsure = [i for i, r in enumerate(rows) if not r[3] and r[2]]
    ok = inside(cc, [tuple(rows[i][2][:2]) for i in unsure]) if unsure else set()
    pos = {i: j for j, i in enumerate(unsure)}
    for i, (sp, p, c, _) in enumerate(rows):
        if (i in pos and pos[i] not in ok) or (not c and not rows[i][3]):
            continue
        key = next((k for k in OSM_KEYS if p.get(k)), "")
        name, ar, en = split_names(p.get("name") or p.get("brand"), p.get("name:ar"), p.get("name:en"))
        web, li, fb, ig = split_links([p.get("website"), p.get("contact:facebook"), p.get("contact:instagram")])
        yield rec(base="AllThePlaces", label="AllThePlaces", src_id=f"{sp}/{p.get('ref', i)}", conf=95, name=name, name_ar=ar,
                  name_en=en, sector=osm_sector(key, p.get(key, "")) if key else sector_from_text(f"{sp} {name}"),
                  sub=title_sub(p.get(key) if key else (p.get("brand") or sp)), cc=cc, region=clean(p.get("addr:state")),
                  city=clean(p.get("addr:city")), address=clean(p.get("addr:full") or p.get("addr:street_address")),
                  phones=phones_of([p.get("phone")], cc), emails=emails_of([p.get("email")]), website=web, facebook=fb,
                  instagram=ig, lat=c[1] if c else None, lon=c[0] if c else None)
    step.progress(100, f"{len(spiders):,} علامة تجارية")


# ================================================================ UK Companies House

SIC_RULES = [(re.compile(p), S[k]) for p, k in [
    (r"^(41|42|43|68)", "RE"), (r"^(55|79)", "HT"), (r"^56", "FB"), (r"^(86|87|88|75)", "HC"), (r"^85", "ED"),
    (r"^(45)", "AU"), (r"^47", "RT"), (r"^46", "WH"), (r"^(10|11|12|13|14|15|16|17|18|19|2\d|3[0-3])", "IN"),
    (r"^(64|65|66)", "BF"), (r"^(49|50|51|52|53)", "TL"), (r"^(58|59|60|61|62|63)", "TC"), (r"^(01|02|03)", "AG"),
    (r"^(35|36|37|38|39)", "EN"), (r"^(84)", "GOV"), (r"^(94)", "NP"), (r"^(90|91|92|93)", "LE"), (r"^96", "BW"),
    (r"^(69|70|71|72|73|74|77|78|80|81|82)", "BS"),
]]


def companies_house(step):
    page = requests.get("https://download.companieshouse.gov.uk/en_output.html", headers=UA, timeout=60).text
    name = re.search(r"BasicCompanyDataAsOneFile-[\d-]+\.zip", page).group(0)
    out = os.path.join(CACHE, "companies_house", name.replace(".zip", ".parquet"))
    if os.path.exists(out):
        return out
    z = download(f"https://download.companieshouse.gov.uk/{name}", os.path.join(CACHE, "companies_house", name), step,
                 "Companies House (مرة واحدة)", 0, 60)
    if z is None:
        return None
    with FileLock(out):
        if os.path.exists(out):
            return out
        step.progress(60, "تجهيز ملف Companies House (مرة واحدة)")
        csv_path = z[:-4] + ".csv"
        with zipfile.ZipFile(z) as zf:
            with zf.open(zf.namelist()[0]) as src, open(csv_path, "wb") as dst:
                while chunk := src.read(1 << 22):
                    dst.write(chunk)
        head = next(csv.reader(open(csv_path, encoding="utf-8-sig")))
        col = {h.strip(): h.replace('"', '""') for h in head}   # some headers carry a leading space
        sel = ", ".join(f'"{col[a]}" AS {b}' for a, b in [("CompanyName", "name"), ("CompanyNumber", "num"),
              ("RegAddress.AddressLine1", "a1"), ("RegAddress.AddressLine2", "a2"), ("RegAddress.PostTown", "town"),
              ("RegAddress.County", "county"), ("RegAddress.PostCode", "postcode"), ("SICCode.SicText_1", "sic")])
        db().execute(f"""COPY (SELECT {sel} FROM read_csv('{csv_path}', all_varchar=true, header=true, ignore_errors=true)
            WHERE "{col['CompanyStatus']}" = 'Active') TO '{out}' (FORMAT PARQUET)""")
        os.remove(csv_path); os.remove(z)
    return out


def fetch_companies_house(cc, cfg, step, raw_dir):
    if cc != "GB":
        step.progress(100, "للمملكة المتحدة فقط")
        return
    p = companies_house(step)
    if p is None:
        return
    cap = int(cfg["sources"].get("companies_house", {}).get("maxRows", 50000) or 0)
    sectors = set(cfg.get("sectors") or [])
    con = db()
    cur = con.execute(f"SELECT * FROM '{p}'")
    cols = [d[0] for d in cur.description]
    n = 0
    while batch := cur.fetchmany(50000):
        for row in batch:
            r = dict(zip(cols, row))
            code = (r["sic"] or "")[:5]
            sector = next((s for rx, s in SIC_RULES if rx.match(code)), "") or sector_from_text(r["sic"] or "")
            if sectors and sector not in sectors:
                continue
            n += 1
            yield rec(base="Companies House", label="Companies House", src_id=r["num"], conf=100, name=clean(r["name"]).title(),
                      name_en=clean(r["name"]).title(), sector=sector, sub=(r["sic"] or "").split(" - ", 1)[-1], cc=cc,
                      region=clean(r["county"]).title(), city=clean(r["town"]).title(),
                      address=", ".join(x for x in [clean(r["a1"]), clean(r["a2"]), clean(r["postcode"])] if x))
            if cap and n >= cap:
                step.progress(100, f"{n:,} شركة (الحد)")
                return
        step.progress(min(99, 60 + 40 * n / max(cap or 5_000_000, 1)), f"{n:,} شركة")
    step.progress(100, f"{n:,} شركة")


# ================================================================ Google Places (paid, needs your key)

GOOGLE_TERMS = {
    S["FB"]: ["restaurants", "cafes", "bakeries"], S["HC"]: ["hospitals", "clinics", "pharmacies", "dentists"],
    S["ED"]: ["schools", "training centers", "universities"], S["RE"]: ["real estate agencies", "construction companies", "contractors"],
    S["RT"]: ["supermarkets", "clothing stores", "electronics stores", "furniture stores", "jewelry stores"],
    S["AU"]: ["car dealers", "car repair"], S["BW"]: ["beauty salons", "barbershops", "spas"], S["HT"]: ["hotels", "travel agencies"],
    S["LE"]: ["gyms", "event venues"], S["BF"]: ["banks", "insurance companies", "accounting firms"],
    S["BS"]: ["law firms", "marketing agencies", "consulting firms", "engineering consultants"], S["TC"]: ["software companies", "IT services"],
    S["TL"]: ["logistics companies", "shipping companies"], S["IN"]: ["factories", "manufacturers"], S["WH"]: ["wholesalers", "trading companies"],
    S["HV"]: ["HVAC contractors", "air conditioning companies"], S["EN"]: ["gas stations"], S["AG"]: ["farms"],
    S["GOV"]: ["government offices"], S["NP"]: ["charities"],
}
FIELDS = ("places.id,places.displayName,places.formattedAddress,places.addressComponents,places.internationalPhoneNumber,"
          "places.websiteUri,places.location,places.primaryType,places.primaryTypeDisplayName,places.businessStatus,places.types,nextPageToken")


def google_cities(cc, raw_dir, k):
    """Biggest localities for the country, from the Overture download of this run, else the country itself."""
    raw = os.path.join(raw_dir, f"overture_{cc}.parquet")
    if os.path.exists(raw):
        rows = db().execute(f"""SELECT locality, count(*) n, median(lat), median(lon) FROM '{raw}'
            WHERE locality IS NOT NULL AND lat IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT {k * 4}""").fetchall()
        # the same city under its Arabic and English names (المنامة / Manama) has the same centre: keep the bigger one
        out = []
        for name, _, la, lo in rows:
            if all(abs(la - a) > 0.03 or abs(lo - b) > 0.03 for _, a, b in out):
                out.append((name, la, lo))
        if out:
            return [c[0] for c in out[:k]]
    return [""]


def fetch_google(cc, cfg, step, raw_dir):
    g = cfg["sources"].get("google", {})
    key = (g.get("apiKey") or os.environ.get("GOOGLE_MAPS_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("Google Places يحتاج مفتاح API — أضفه في إعدادات المصدر")
    budget = int(g.get("maxRequests", 300))
    # wait for this country's Overture step so the city list comes from its places
    for _ in range(3600):
        if os.path.exists(os.path.join(raw_dir, f"overture_{cc}.parquet")) or not cfg["sources"].get("overture", {}).get("enabled") or step.cancelled():
            break
        step.note("بانتظار مدن Overture لهذه الدولة"); time.sleep(2)
    C = countries()[cc]
    sectors = cfg.get("sectors") or list(GOOGLE_TERMS)
    terms = [t for s in sectors for t in GOOGLE_TERMS.get(s, [])] + [k for k in cfg.get("keywords", [])]
    cities = google_cities(cc, raw_dir, int(g.get("cities", 10)))
    queries = [f"{t} in {c + ', ' if c else ''}{C['name']}" for c in cities for t in terms]
    seen, used = set(), 0
    for qi, q in enumerate(queries):
        token = None
        for _page in range(3):
            if used >= budget or step.cancelled():
                step.log(f"Google Places {cc}: انتهى رصيد الطلبات ({budget})", "warn") if used >= budget else None
                step.progress(100, f"{used} طلب · {len(seen):,} نشاط"); return
            body = {"textQuery": q, "regionCode": cc, "pageSize": 20, **({"pageToken": token} if token else {})}
            r = requests.post("https://places.googleapis.com/v1/places:searchText", json=body, timeout=30,
                              headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": FIELDS, "Content-Type": "application/json"})
            used += 1
            if r.status_code != 200:
                raise RuntimeError(f"Google Places: {r.status_code} {r.text[:160]}")
            j = r.json()
            for p in j.get("places", []):
                if p["id"] in seen or p.get("businessStatus") == "CLOSED_PERMANENTLY":
                    continue
                seen.add(p["id"])
                comp = {t: c.get("longText") for c in p.get("addressComponents", []) for t in c.get("types", [])}
                name, ar, en = split_names(p.get("displayName", {}).get("text"))
                typ = p.get("primaryTypeDisplayName", {}).get("text") or title_sub(p.get("primaryType"))
                web, li, fb, ig = split_links([p.get("websiteUri")])
                yield rec(base="Google Places", label="Google Places", src_id=p["id"], conf=95, name=name, name_ar=ar, name_en=en,
                          sector=sector_from_text(f"{typ} {' '.join(p.get('types', []))}".replace("_", " ")), sub=typ, cc=cc,
                          region=comp.get("administrative_area_level_1", ""), city=comp.get("locality", ""),
                          address=p.get("formattedAddress", ""), phones=phones_of([p.get("internationalPhoneNumber")], cc),
                          website=web, linkedin=li, facebook=fb, instagram=ig,
                          lat=p.get("location", {}).get("latitude"), lon=p.get("location", {}).get("longitude"))
            step.progress(100 * (qi + 1) / len(queries), f"{used}/{budget} طلب · {len(seen):,} نشاط · «{q}»")
            token = j.get("nextPageToken")
            if not token:
                break
    step.progress(100, f"{used} طلب · {len(seen):,} نشاط")
