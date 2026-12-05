"""Shared pieces of the collector: the 29-column lead format, sectors, normalisers and scoring.

The rules are the ones the 2026-11-04 build used (All_Leads_27_Countries): the same sector names, the
same Overture taxonomy keywords, the same score and tier formulas, so a new run lines up with that file.
"""
import json, os, re, unicodedata
from functools import lru_cache
import phonenumbers

HERE = os.path.dirname(os.path.abspath(__file__))
# runs and download caches; on a host that replaces the app folder on deploy, point this outside it
DATA = os.path.abspath(os.environ.get("LC_DATA_DIR") or os.path.join(HERE, "..", "data"))
# DuckDB's share of the machine: shared hosting kills a process that goes over its memory limit, and caps the
# account's threads, while DuckDB on its own takes a thread per server core and most of the RAM. DuckDB 2 also keeps
# a separate I/O pool (async_threads) of 4 per core: 256 on Hostinger's 64-core host, which used up the account's
# threads during a run and left the API unable to start (2026-12-01). Every DuckDB instance gets both caps.
DUCKDB_MEMORY = os.environ.get("LC_DUCKDB_MEMORY", "4GB")
DUCKDB_THREADS = int(os.environ.get("LC_DUCKDB_THREADS", 8))
DUCKDB_ASYNC_THREADS = int(os.environ.get("LC_DUCKDB_ASYNC_THREADS", 4))
DUCKDB = (f"SET memory_limit='{DUCKDB_MEMORY}'; SET threads={DUCKDB_THREADS}; "
          f"SET async_threads={DUCKDB_ASYNC_THREADS};")


def link(src, dst):
    """dst points at src: a symlink, or on Windows (where a symlink needs admin rights) a hard link, else a copy."""
    try:
        os.symlink(os.path.abspath(src), dst)
    except OSError:
        try:
            os.link(src, dst)
        except OSError:
            import shutil
            shutil.copyfile(src, dst)


if os.name == "nt":
    # Windows refuses to replace a file another process has open (the API reads status.json while a run rewrites it):
    # retry for a few seconds, as the rename succeeds at once once the reader closes it. Every module imports lib first.
    import time as _time
    _os_replace = os.replace

    def _replace(src, dst, *a, **k):
        for _ in range(100):
            try:
                return _os_replace(src, dst, *a, **k)
            except PermissionError:
                _time.sleep(0.05)
        return _os_replace(src, dst, *a, **k)
    os.replace = _replace


def db():
    """A DuckDB connection held to that share: use this, never a bare duckdb.connect()."""
    import duckdb
    return duckdb.connect(config={"memory_limit": DUCKDB_MEMORY, "threads": DUCKDB_THREADS,
                                  "async_threads": DUCKDB_ASYNC_THREADS})

COLUMNS = ["Lead ID", "Source File", "Source Lead ID", "Data Source", "Lead Type", "Lead Tier", "Lead Score", "Source Score",
           "Company Name", "Company Name (Arabic)", "Sector", "Sub-Category", "Contact Person", "Job Title", "Country", "Region",
           "City", "Address", "Phone", "Phone 2", "Mobile / WhatsApp", "Email", "Website", "LinkedIn", "Facebook", "Instagram",
           "Google Maps", "Filled Fields", "Duplicate Of"]

S = dict(RE="Real Estate & Construction", FB="Food & Beverage", HC="Healthcare", RT="Retail", BS="Business & Professional Services",
         ED="Education", AU="Automotive", BW="Beauty & Wellness", GOV="Government & Public Sector", HT="Hospitality & Tourism",
         LE="Leisure, Sports & Events", NP="Non-profit & Religious", IN="Industrial & Manufacturing", BF="Banking & Finance",
         TL="Transport & Logistics", AG="Agriculture", EN="Energy, Water & Environment", HV="HVAC & Electromechanical",
         WH="Wholesale & Trade", TC="Technology & Telecom", UN="Unclassified")
SECTORS = [v for k, v in S.items() if k != "UN"] + [S["UN"]]

# ---------------------------------------------------------------- countries

ARAB = "SA AE EG QA KW BH OM JO LB IQ SY PS YE MA DZ TN LY SD SO MR DJ KM".split()
GCC = "SA AE QA KW BH OM".split()
REGIONS = {
    "Arab World": ARAB,
    "Europe": "AL AD AT BY BE BA BG HR CY CZ DK EE FI FR DE GR HU IS IE IT XK LV LI LT LU MT MD MC ME NL MK NO PL PT RO RU SM RS SK SI ES SE CH UA GB VA FO GI GG JE IM AX SJ".split(),
    "Asia": "AF AM AZ BD BT BN KH CN GE IN ID IR IL JP KZ KP KR KG LA MY MV MN MM NP PK PH SG LK TW TJ TH TL TR TM UZ VN HK MO".split(),
    "Africa": "AO BJ BW BF BI CV CM CF TD CD CG CI GQ ER SZ ET GA GM GH GN GW KE LS LR MG MW ML MU NA NE NG RW ST SN SC SL ZA SS TZ TG UG ZM ZW EH RE YT SH".split(),
    "Americas": "AG AR BS BB BZ BO BR CA CL CO CR CU DM DO EC SV GD GT GY HT HN JM MX NI PA PY PE KN LC VC SR TT US UY VE PR AI AW BM BQ VG KY CW FK GF GP MQ MS BL MF PM SX TC VI GL".split(),
    "Oceania": "AU FJ KI MH FM NR NZ PW PG WS SB TO TV VU AS CK GU NC NF NU MP PN PF TK WF".split(),
}
REGION_OF = {c: r for r, cs in REGIONS.items() for c in cs}
PRESETS = {
    "Arab World (22)": ARAB,
    "GCC": GCC,
    "Last run (27)": ARAB[:-2] + ["GB", "ES", "FR", "PT", "IE"],
    "Western Europe": "GB IE FR ES PT DE IT NL BE CH AT LU".split(),
}


@lru_cache(None)
def countries():
    rows = json.load(open(os.path.join(HERE, "countries.json"), encoding="utf-8"))
    for r in rows:
        b = r.pop("boxes")
        x0, x1 = min(x[0] for x in b), max(x[1] for x in b)
        r["bbox"] = [x0, x1, min(x[2] for x in b), max(x[3] for x in b)]
        r["region"] = REGION_OF.get(r["code"], "Other")
    return {r["code"]: r for r in rows}


# ---------------------------------------------------------------- text

AR = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")
_ws = re.compile(r"\s+")


def clean(v):
    if v is None:
        return ""
    v = unicodedata.normalize("NFC", str(v)).replace("‏", "").replace("‎", "")
    return _ws.sub(" ", v).strip()


LEGAL = re.compile(r"\b(ltd|limited|llc|l l c|plc|inc|corp|corporation|co|company|sa|s a|sl|s l|sarl|sas|gmbh|ag|bv|srl|spa|ltda|lda|fze|fzco|fz llc|wll|w l l|est)\b"
                   r"|(شركه|ش م م|ذ م م|مؤسسه|ش م ع)")


def name_key(s):
    s = (s or "").lower()
    s = re.sub(r"[ً-ْـٰ]", "", s)
    s = re.sub(r"[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w؀-ۿ]+", " ", s)
    s = LEGAL.sub(" ", s)
    return _ws.sub(" ", s).strip()


# ---------------------------------------------------------------- activities

# 1,000 activities in 35 groups (activities.json): each has English terms for the sources' sub-category labels
# ("Dental Clinic") and Arabic terms for Arabic company names. A run can keep only the leads that match the ones picked.
ACTIVITIES = json.load(open(os.path.join(HERE, "activities.json"), encoding="utf-8"))
ACTIVITY_TERMS = {a["id"]: a["terms"] for g in ACTIVITIES for a in g["items"]}
_AR = re.compile(r"[؀-ۿ]")


def fold(s):
    """Lower case, no Arabic diacritics, one form of alef / ta marbuta / ya: how activity terms and lead text compare."""
    s = re.sub(r"[ً-ْـٰ]", "", (s or "").lower())
    return re.sub(r"[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")


def activity_regex(ids):
    """One pattern for the terms of the picked activities, run against fold()ed text; None when nothing is picked.
    Terms match at a word start, so a long term works as a stem ("manufactur"); short ones (5 Latin letters or 3
    Arabic ones) must be the whole word, so "spa" skips "space" and "صيد" skips "صيدليه". Arabic terms may carry
    a leading و / ال / بال / لل."""
    terms = {fold(t) for i in ids or [] for t in ACTIVITY_TERMS.get(i, [])}
    if not terms:
        return None
    alt = lambda ts: "|".join(re.escape(t) for t in sorted(ts, key=len, reverse=True))
    ar = {t for t in terms if _AR.search(t)}
    la = terms - ar
    parts = []
    if la_long := {t for t in la if len(t) > 5}:
        parts.append(rf"\b(?:{alt(la_long)})")
    if la_short := la - la_long:
        parts.append(rf"\b(?:{alt(la_short)})(?:e?s)?\b")
    pre = r"(?<!\w)(?:و?(?:ال|بال|لل|ب|ل)?)"
    if ar_long := {t for t in ar if len(t) > 3}:
        parts.append(rf"{pre}(?:{alt(ar_long)})")
    if ar_short := ar - ar_long:
        parts.append(rf"{pre}(?:{alt(ar_short)})(?!\w)")
    return re.compile("|".join(parts))


# ---------------------------------------------------------------- contacts

EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
SOCIAL_HOST = re.compile(r"(facebook\.com|fb\.com|fb\.me|instagram\.com|linkedin\.com|twitter\.com|x\.com|tiktok\.com|youtube\.com|wa\.me|whatsapp\.com)", re.I)
SHARED_HOSTS = {"facebook.com", "instagram.com", "linkedin.com", "google.com", "sites.google.com", "business.site", "wa.me",
                "linktr.ee", "wixsite.com", "blogspot.com", "wordpress.com", "booking.com", "tripadvisor.com"}


@lru_cache(maxsize=500_000)
def norm_phone(raw, cc):
    """'+20 1224241972' style (the 2026-11-04 file), plus whether the number is a mobile."""
    raw = clean(raw)
    if not raw:
        return None
    try:
        p = phonenumbers.parse(raw, cc or None)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_possible_number(p):
        return None
    kind = phonenumbers.number_type(p)
    return f"+{p.country_code} {p.national_number}", kind == phonenumbers.PhoneNumberType.MOBILE


def phones_of(values, cc):
    out, seen = [], set()
    for v in values or []:
        for part in re.split(r"[;,/]| or ", str(v)):
            n = norm_phone(part, cc)
            if n and n[0] not in seen:
                seen.add(n[0]); out.append(n)
    return out


def emails_of(values):
    out = []
    for v in values or []:
        for part in re.split(r"[;,\s]+", str(v)):
            e = part.strip().lower().removeprefix("mailto:")
            if EMAIL.match(e) and e not in out:
                out.append(e)
    return out


def host_of(url):
    m = re.match(r"^(?:[a-z]+://)?(?:www\.)?([^/:?#]+)", (url or "").strip().lower())
    return m.group(1) if m else ""


def split_links(values):
    """Websites and socials arrive mixed: return (website, linkedin, facebook, instagram)."""
    web = li = fb = ig = ""
    for v in values or []:
        v = clean(v)
        if not v or len(v) > 500:
            continue
        if not re.match(r"^https?://", v, re.I):
            v = "https://" + v
        h = host_of(v)
        if re.search(r"facebook\.com|fb\.com|fb\.me", h):
            fb = fb or v
        elif "instagram.com" in h:
            ig = ig or v
        elif "linkedin.com" in h:
            li = li or v
        elif not SOCIAL_HOST.search(h) and not web:
            web = v
    return web, li, fb, ig


# ---------------------------------------------------------------- sectors

PRE = [(re.compile(p), S[k]) for p, k in [
    (r'hvac|air conditioning|heating', 'HV'),
    (r'\bauto\b|automotive|vehicle|\bcar\b|motorcycle|\btire', 'AU'),
    (r'gas station|fueling|\bfuel\b|energy|electric utility|public utility|water utility', 'EN'),
    (r'pharmacy|drug store', 'HC'),
    (r'beauty|barber|\bhair|\bnail|\bspa\b|perfume|cosmetic', 'BW'),
    (r'real estate', 'RE'), (r'building or construction|contractor|construction', 'RE'),
    (r'wholesale|supplier|distributor', 'WH'), (r'manufactur', 'IN'),
    (r'\bbank|financial|insurance|accountant|bureau de change', 'BF'),
    (r'worship|religious|civic organi|social or community|non.?profit|political|charity|youth organi', 'NP'),
    (r'government|embassy|courthouse|police|fire station|post office|townhall', 'GOV'),
    (r'b2b transportation|shipping|storage|warehouse|taxi|airport|train station|air transport|logistics|courier', 'TL'),
    (r'travel service|tour |tourism|travel agency', 'HT'),
    (r'\bfarm|agricultur', 'AG'),
    (r'software|telecom|internet|it service|b2b science and technology', 'TC'),
    (r'gym|fitness|\bsport', 'LE'),
]]
ROOT = {"shopping": "RT", "food_and_drink": "FB", "health_care": "HC", "education": "ED", "lodging": "HT",
        "travel_and_transportation": "TL", "lifestyle_services": "BW", "cultural_and_historic": "LE",
        "sports_and_recreation": "LE", "community_and_government": "GOV", "arts_and_entertainment": "LE",
        "services_and_business": "BS"}
EXCLUDE = re.compile(r'^(atm|parking|mountain|river|beach|lake|park|bridge|monument|historic_site|playground|public_plaza|recreational_trail_or_path|sport_league|sport_team|sport_field|sport_court|food_truck_stand|military_site|bus_stop|public_transit_facility_or_service|national_park|nature_reserve|island|forest|geographic_entities|landmark_and_historical_building|ruin|cemetery)$')


def overture_sector(tax, basic, hier):
    leaf = " ".join(x for x in [tax, basic] if x).replace('_', ' ')
    full = " ".join(x for x in [tax, basic] + list(hier or []) if x).replace('_', ' ')
    for txt in (leaf, full):
        for r, s in PRE:
            if r.search(txt):
                return s
    root = (hier or [None])[0]
    return S[ROOT[root]] if root in ROOT else ""


# OpenStreetMap tags, "key value" text. Specific tags first, then the general keyword rules.
OSM_RULES = [(re.compile(p), S[k]) for p, k in [
    (r'^amenity (restaurant|cafe|fast_food|bar|pub|food_court|ice_cream|biergarten)', 'FB'),
    (r'^shop (bakery|butcher|confectionery|pastry|coffee|tea|deli|beverages|wine|alcohol)', 'FB'),
    (r'^amenity (hospital|clinic|doctors|dentist|pharmacy|veterinary)|^healthcare ', 'HC'),
    (r'^amenity (school|university|college|kindergarten|language_school|driving_school|music_school|training|library)', 'ED'),
    (r'^amenity (bank|bureau_de_change|money_transfer)|^office (insurance|financial|accountant|tax_advisor)', 'BF'),
    (r'^amenity (place_of_worship|social_facility|community_centre)|^office (ngo|association|religion|charity|foundation)', 'NP'),
    (r'^amenity (townhall|police|fire_station|courthouse|post_office|embassy)|^office (government|diplomatic)', 'GOV'),
    (r'^amenity (fuel|charging_station)|^office energy', 'EN'),
    (r'^amenity (car_wash|car_rental|vehicle_inspection)|^shop (car|car_repair|car_parts|tyres|motorcycle)', 'AU'),
    (r'^shop (beauty|hairdresser|cosmetics|perfumery|massage|tattoo)|^leisure (spa|sauna)', 'BW'),
    (r'^tourism ', 'HT'),
    (r'^leisure |^amenity (cinema|theatre|nightclub|arts_centre|events_venue|casino)', 'LE'),
    (r'^office (estate_agent|property_management)|^office construction|^craft (builder|carpenter|roofer|tiler|plasterer)', 'RE'),
    (r'^office (it|telecommunication)|^shop (mobile_phone|computer)', 'TC'),
    (r'^office (logistics|moving_company|courier)|^amenity (taxi|bus_station)', 'TL'),
    (r'^craft (hvac|electrician|plumber)', 'HV'),
    (r'^shop (wholesale|trade)', 'WH'),
    (r'^craft |^industrial ', 'IN'),
    (r'^shop (farm|agrarian)', 'AG'),
    (r'^shop ', 'RT'),
    (r'^office ', 'BS'),
]]

IND_RULES = [(re.compile(p, re.I), S[k]) for p, k in [
    (r'hvac|air.?condition', 'HV'),
    (r'software|information technology|\bit\b|telecom|internet|computer|cloud|technology|digital|data cent', 'TC'),
    (r'real estate|real property|construct|building material|cement|civil engineer|contract', 'RE'),
    (r'bank|financ|insur|invest|asset|accounting|audit|\btax\b|venture|holding', 'BF'),
    (r'grocery|hypermarket|supermarket|retail|fashion|apparel|cloth|electronics|furniture|jewel|e-commerce|\bshop\b|store|mall', 'RT'),
    (r'pharma|health|hospital|clinic|medic|dental|doctor|veterinar', 'HC'),
    (r'education|school|university|training|academy|research', 'ED'),
    (r'\bhotel|hospitality|travel|touris|resort|tour operator|airline', 'HT'),
    (r'food|beverage|restaurant|caf[eé]|coffee|catering|bakery', 'FB'),
    (r'automotive|car wash|\bcar\b|motor', 'AU'),
    (r'fitness|sport|gym|cinema|theatre|entertainment|film|events?\b|music|video game', 'LE'),
    (r'beauty|cosmetic|perfum|personal care|salon|wellness', 'BW'),
    (r'government|public sector|political|administrative|agency', 'GOV'),
    (r'non-profit|association|charity|foundation|religio', 'NP'),
    (r'energy|fuel|petrol|\bgas\b|electric|power|water|renewable|oil', 'EN'),
    (r'logistic|transport|courier|aviation|freight|shipping|railway', 'TL'),
    (r'agri|farm|forest', 'AG'),
    (r'manufactur|industr|steel|aluminium|mining|chemical|aerospace|tobacco', 'IN'),
    (r'wholesale|trade|trading|commercial', 'WH'),
    (r'legal|lawyer|law firm|attorney|consult|marketing|advertis|public relations|business|recruit|print|architect|engineer|security|media|news|publish|television|company|clean', 'BS'),
]]


def sector_from_text(t):
    for r, s in IND_RULES:
        if r.search(t or ""):
            return s
    return ""


def osm_sector(key, value):
    t = f"{key} {value}"
    for r, s in OSM_RULES:
        if r.search(t):
            return s
    return sector_from_text(value.replace("_", " "))


# ---------------------------------------------------------------- score / tier (extend.py)

def score(r):
    nums = {r["Phone"], r["Phone 2"], r["Mobile / WhatsApp"]} - {""}
    s = 0
    if nums: s += 25
    if len(nums) > 1: s += 10
    if r["Email"]: s += 20
    if r["Website"]: s += 15
    if r["LinkedIn"]: s += 10
    if r["Facebook"] or r["Instagram"]: s += 5
    if r["Address"]: s += 5
    if r["Contact Person"]: s += 10
    return s


def tier(r):
    ph = bool(r["Phone"] or r["Mobile / WhatsApp"]); em = bool(r["Email"]); named = bool(r["Contact Person"])
    if (ph and em) or (named and (ph or em or r["Website"])): return "A"
    if ph or em or named: return "B"
    if r["Website"] or r["Facebook"] or r["Instagram"] or r["LinkedIn"]: return "C"
    return "D"


def title_sub(s):
    return (s or "").replace("_", " ").strip().title()
