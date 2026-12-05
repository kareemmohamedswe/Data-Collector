"""Run one collection job:  python run.py <job-dir>

<job-dir>/job.json holds the request (countries, sectors, sources, rules). The run writes, as it goes:
  status.json        steps (source x country) with state, % and row counts — what the UI polls
  events.jsonl       the log
  raw/               source downloads, kept so a resumed run skips what it already has
  records/           one normalised file per finished step
  live/              a light line per record as it arrives (map, activity, speed), rewritten when a step restarts
  leads.csv          the result, in the 29 columns of All_Leads_27_Countries_2026-11-04.csv
  leads.parquet      the same rows, for the explorer
  summary.json       counts by country, source, sector, tier
Sources run side by side (one thread each); countries run in order within a source.
"""
import csv, gzip, json, os, re, signal, sys, threading, time, traceback
from collections import Counter, defaultdict
import duckdb
from lib import db, COLUMNS, S, countries, name_key, host_of, score, tier, SHARED_HOSTS, activity_regex, fold
from sources import FETCHERS, SOURCE_NAMES, fetch_osm
import enrich as web
import extra
import apis

# merge order: gives "OpenStreetMap + Overture Maps", "Wikidata + GLEIF"; "web" and "facebook" run on the merged rows
ORDER = ["osm", "overture", "fsq", "atp", "google", "gmaps", "here", "tomtom", "wikidata", "gleif", "companies_house", "web", "facebook"]
ENRICH = ("web", "facebook")
FETCHERS.update(
    osm=lambda cc, cfg, step, raw: (extra.fetch_osm_geofabrik if cfg["sources"]["osm"].get("method", "geofabrik") == "geofabrik"
                                    else fetch_osm)(cc, cfg, step, raw),
    fsq=extra.fetch_fsq, atp=extra.fetch_atp, google=extra.fetch_google, companies_house=extra.fetch_companies_house,
    gmaps=apis.fetch_gmaps, here=apis.fetch_here, tomtom=apis.fetch_tomtom)
SOURCE_NAMES.update(fsq="Foursquare", atp="AllThePlaces", google="Google Places", companies_house="Companies House",
                    gmaps="Google Maps", here="HERE", tomtom="TomTom", web="المواقع الإلكترونية", facebook="صفحات فيسبوك")
STOP = threading.Event()


class Run:
    def __init__(self, d):
        self.d = d
        self.cfg = json.load(open(f"{d}/job.json", encoding="utf-8"))
        self.lock = threading.Lock()
        self.events = open(f"{d}/events.jsonl", "a", encoding="utf-8")
        old = self._read_status()
        C = countries()
        self.status = {
            "state": "running", "phase": "collecting", "pid": os.getpid(),
            "startedAt": old.get("startedAt") or time.time(), "resumedAt": time.time() if old else None,
            "finishedAt": None, "error": None, "total": None, "pausedSecs": old.get("pausedSecs", 0), "pausedAt": None,
            "steps": [{"id": f"{s}:{cc}", "source": s, "cc": cc, "country": C[cc]["name"], "ar": C[cc]["ar"] or C[cc]["name"], "state": "pending",
                       "pct": 0, "rows": 0, "note": "", "secs": 0, "error": "", "started": None}
                      for s in ORDER if self.cfg["sources"].get(s, {}).get("enabled") for cc in self.cfg["countries"]
                      if s != "companies_house" or cc == "GB"],
        }
        self.by_id = {s["id"]: s for s in self.status["steps"]}
        self.pause_file = f"{d}/pause"
        self._last = 0
        os.makedirs(f"{d}/raw/tmp", exist_ok=True)
        os.makedirs(f"{d}/records", exist_ok=True)
        os.makedirs(f"{d}/live", exist_ok=True)

    def _read_status(self):
        try:
            return json.load(open(f"{self.d}/status.json"))
        except Exception:
            return {}

    def save(self, force=False):
        with self.lock:
            if not force and time.time() - self._last < 0.5:
                return
            self._last = time.time()
            tmp = f"{self.d}/status.json.tmp"
            json.dump(self.status, open(tmp, "w"), ensure_ascii=False)
            os.replace(tmp, f"{self.d}/status.json")

    def log(self, msg, level="info"):
        with self.lock:
            self.events.write(json.dumps({"t": time.time(), "level": level, "msg": msg}, ensure_ascii=False) + "\n")
            self.events.flush()

    def hold(self):
        """Wait here while the run is paused (the API creates <run>/pause); returns at once otherwise.
        Every thread stops at its next call, so a pause takes effect between requests, never inside one."""
        if STOP.is_set() or not os.path.exists(self.pause_file):
            return
        with self.lock:
            first = self.status["state"] != "paused"
            if first:
                self.status.update(state="paused", pausedAt=time.time())
        if first:
            self.save(True); self.log("إيقاف مؤقت")
        while os.path.exists(self.pause_file) and not STOP.is_set():
            time.sleep(0.5)
        with self.lock:
            last = self.status["state"] == "paused"
            if last:
                self.status["pausedSecs"] += time.time() - self.status["pausedAt"]
                self.status.update(state="running", pausedAt=None)
        if last:
            self.save(True); self.log("متابعة بعد الإيقاف المؤقت")


class Step:
    def __init__(self, run, s):
        self.run, self.s, self.partial = run, s, False

    def progress(self, pct, note=None):
        self.run.hold()
        self.s["pct"] = round(max(self.s["pct"], min(pct, 100)), 1)
        if note is not None:
            self.s["note"] = note
        self.run.save()

    def note(self, msg):
        self.run.hold()
        self.s["note"] = msg; self.run.save()

    def log(self, msg, level="info"):
        self.run.log(msg, level)

    def cancelled(self):
        self.run.hold()
        return STOP.is_set()


def live_point(r, source, seen):
    """What the live view needs of a record (live/<step>.jsonl): the map, the activity feed, coverage, sectors, speed,
    and whether an earlier run already collected it."""
    return {"t": round(time.time(), 3), "s": source, "id": r["src_id"], "n": r["name_ar"] or r["name"], "sec": r["sector"],
            "sub": r["sub"], "city": r["city"], "cc": r["cc"], "lat": r["lat"], "lon": r["lon"],
            "ph": bool(r["phones"]), "mob": any(m for _, m in r["phones"]), "em": bool(r["emails"]), "web": bool(r["website"]),
            "new": bool(r["src_id"]) and r["src_id"] not in seen}


def seen_before(run, step_id):
    """Ids this source found in this country in earlier runs (their live files; run ids sort by start time)."""
    me, runs = os.path.basename(run.d), os.path.dirname(run.d)
    files = [f"{runs}/{r}/live/{step_id}.jsonl" for r in sorted(os.listdir(runs)) if r < me]
    files = [f for f in files if os.path.exists(f) and os.path.getsize(f)]
    if not files:
        return set()
    try:
        return {r[0] for r in db().execute(
            "SELECT DISTINCT id FROM read_json(?, format='newline_delimited', ignore_errors=true, columns={id: 'VARCHAR'}) WHERE id <> ''",
            [files]).fetchall()}
    except Exception:
        return set()


def worker(run, source):
    for s in [x for x in run.status["steps"] if x["source"] == source]:
        run.hold()
        if STOP.is_set():
            return
        out = f"{run.d}/records/{s['id'].replace(':', '_')}.jsonl.gz"
        if os.path.exists(out + ".n"):
            s.update(state="done", pct=100, rows=int(open(out + ".n").read()), note="من عملية سابقة"); run.save()
            continue
        s.update(state="running", pct=0, rows=0, note="جارٍ البدء", error="", started=time.time())
        run.save(True)
        run.log(f"{SOURCE_NAMES[source]} · {s['ar']}: بدأ")
        step, t = Step(run, s), time.time()
        seen = seen_before(run, s["id"].replace(":", "_"))
        s["new"] = 0
        try:
            with gzip.open(out + ".tmp", "wt", encoding="utf-8") as f, open(f"{run.d}/live/{s['id'].replace(':', '_')}.jsonl", "w", encoding="utf-8") as lf:
                flushed = time.time()
                for r in FETCHERS[source](s["cc"], run.cfg, step, f"{run.d}/raw"):
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    lp = live_point(r, source, seen)
                    lf.write(json.dumps(lp, ensure_ascii=False) + "\n")
                    s["new"] += lp["new"]
                    if time.time() - flushed > 1:
                        lf.flush(); flushed = time.time()
                    s["rows"] += 1
                    if s["rows"] % 500 == 0:
                        run.hold()
                    if s["rows"] % 2000 == 0:
                        run.save()
            if STOP.is_set():
                s.update(state="cancelled"); run.save(True); return
            os.replace(out + ".tmp", out)
            open(out + ".n", "w").write(str(s["rows"]))
            s.update(state="partial" if step.partial else "done", pct=100, secs=round(time.time() - t), note=f"{s['rows']:,} سجل")
            run.log(f"{SOURCE_NAMES[source]} · {s['ar']}: {s['rows']:,} سجل خلال {int(time.time() - t)} ث"
                    + (" — اكتمل جزئيًا، بعض الطلبات فشلت" if step.partial else ""), "note" if step.partial else "ok")
        except Exception as e:
            s.update(state="failed", error=str(e)[:300], secs=round(time.time() - t))
            run.log(f"{SOURCE_NAMES[source]} · {s['ar']}: فشل — {str(e)[:200]}", "error")
            traceback.print_exc()
        run.save(True)


# ================================================================ merge

CELL = 0.002   # ~200 m: the same name inside this cell is the same place


def digits(p):
    return re.sub(r"\D", "", p)[-9:]


def merge_country(cc, recs):
    out, geo, ck, leis, names = [], {}, {}, {}, defaultdict(set)
    merged = Counter()

    def keys(r):
        nks = {k for k in (name_key(r["name"]), name_key(r["name_ar"]), name_key(r["name_en"])) if len(k) >= 3}
        cks = [("p", digits(p)) for p, _ in r["phones"]] + [("e", e) for e in r["emails"]]
        h = host_of(r["website"])
        if h and h not in SHARED_HOSTS:
            cks.append(("d", h))
        return nks, cks

    for r in recs:
        nks, cks = keys(r)
        cell = (round(r["lat"] / CELL), round(r["lon"] / CELL)) if r["lat"] is not None else None
        t = leis.get(r["lei"]) if r["lei"] else None
        if t is None and cell:
            t = next((geo[k] for nk in nks for di in (-1, 0, 1) for dj in (-1, 0, 1)
                      if (k := (nk, cell[0] + di, cell[1] + dj)) in geo), None)
        if t is None:
            t = next((ck[(nk,) + c] for nk in nks for c in cks if (nk,) + c in ck), None)
        if t is None and cell is None and not cks:    # GLEIF: name only, and only when the name is unambiguous
            t = next((next(iter(names[nk])) for nk in nks if len(names[nk]) == 1), None)
        if t is None:
            t = len(out)
            out.append(dict(r, bases=[r["base"]], ids=[r["src_id"]], filled=set()))
        else:
            m = out[t]
            merged[f"{m['bases'][0]} ← {r['base']}"] += 1
            if r["base"] not in m["bases"]:
                m["bases"].append(r["base"])
            for f in ("name_ar", "name_en", "region", "city", "address", "website", "linkedin", "facebook", "instagram", "lei"):
                if r[f] and not m[f]:
                    m[f] = r[f]; m["filled"].add(f)
            if not m["sector"] and r["sector"]:
                m["sector"] = r["sector"]
            for p in r["phones"]:
                if p[0] not in {x[0] for x in m["phones"]}:
                    m["phones"].append(p)
            for e in r["emails"]:
                if e not in m["emails"]:
                    m["emails"].append(e)
            if m["lat"] is None and r["lat"] is not None:
                m["lat"], m["lon"] = r["lat"], r["lon"]
            m["conf"] = max(m["conf"], r["conf"])
        m = out[t]
        if m["lei"]:
            leis[m["lei"]] = t
        if cell:
            for nk in nks:
                geo[(nk,) + cell] = t
        for nk in nks:
            names[nk].add(t)
            for c in cks:
                ck[(nk,) + c] = t
    return out, merged


def vote(counter, min_votes=3, share=0.6):
    if not counter:
        return ""
    v, n = counter.most_common(1)[0]
    return v if n >= min_votes and n / sum(counter.values()) >= share else ""


def fill_places(rows):
    """City from neighbours (~5 km bins), region from the city's usual region, then from neighbours."""
    bins_city, bins_reg, city_reg = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for r in rows:
        r["_b"] = (round(r["lat"] / 0.05), round(r["lon"] / 0.05)) if r["lat"] is not None else None
        if r["_b"] and r["city"]: bins_city[r["_b"]][r["city"]] += 1
        if r["_b"] and r["region"]: bins_reg[r["_b"]][r["region"]] += 1
        if r["city"] and r["region"]: city_reg[r["city"]][r["region"]] += 1
    for r in rows:
        if not r["city"] and r["_b"]:
            g = vote(bins_city[r["_b"]], 5, 0.8)
            if g: r["city"] = g; r["filled"].add("City")
        if not r["region"]:
            g = vote(city_reg.get(r["city"], Counter()), 2, 0.7) if r["city"] else ""
            if not g and r["_b"]:
                g = vote(bins_reg[r["_b"]])
            if g: r["region"] = g; r["filled"].add("Region")


CONTACT_RULES = {
    "phone_or_email": lambda o: o["Phone"] or o["Mobile / WhatsApp"] or o["Email"],
    "phone": lambda o: o["Phone"] or o["Mobile / WhatsApp"],
    "email": lambda o: o["Email"],
    "any": lambda o: o["Phone"] or o["Email"] or o["Website"] or o["Facebook"] or o["Instagram"] or o["LinkedIn"],
    "none": lambda o: True,
}
FILLED_NAMES = {"web:Email": "Email", "web:Phone": "Phone", "fb:Email": "Email", "fb:Phone": "Phone", "name_ar": "Company Name (Arabic)", "region": "Region", "city": "City", "address": "Address", "website": "Website",
                "linkedin": "LinkedIn", "facebook": "Facebook", "instagram": "Instagram", "City": "City", "Region": "Region"}


def to_row(m, country, source_file):
    ph = [p for p, _ in m["phones"]]
    mob = [p for p, is_m in m["phones"] if is_m]
    label = m["label"] if len(m["bases"]) == 1 else " + ".join(m["bases"])
    o = {"Lead ID": "", "Source File": source_file, "Source Lead ID": m["ids"][0], "Data Source": label, "Lead Type": "Company",
         "Source Score": m["conf"], "Company Name": m["name"], "Company Name (Arabic)": m["name_ar"],
         "Sector": m["sector"] or S["UN"], "Sub-Category": m["sub"], "Contact Person": "", "Job Title": "",
         "Country": country, "Region": m["region"], "City": m["city"], "Address": m["address"],
         "Phone": ph[0] if ph else "", "Phone 2": ph[1] if len(ph) > 1 else "", "Mobile / WhatsApp": mob[0] if mob else "",
         "Email": m["emails"][0] if m["emails"] else "", "Website": m["website"], "LinkedIn": m["linkedin"],
         "Facebook": m["facebook"], "Instagram": m["instagram"],
         "Google Maps": f"https://www.google.com/maps?q={m['lat']:.6f},{m['lon']:.6f}" if m["lat"] is not None else "",
         "Filled Fields": "; ".join(sorted({FILLED_NAMES[f] for f in m["filled"] if f in FILLED_NAMES})), "Duplicate Of": ""}
    o["Lead Score"] = score(o)
    o["Lead Tier"] = tier(o)
    return o


def finish(run):
    cfg, d = run.cfg, run.d
    run.status["phase"] = "merging"; run.save(True)
    run.log("دمج المصادر وإزالة المكررات والتقييم…")
    sectors = set(cfg.get("sectors") or [])
    kw = re.compile("|".join(re.escape(k.strip()) for k in cfg.get("keywords", []) if k.strip()), re.I) if any(k.strip() for k in cfg.get("keywords", [])) else None
    act = activity_regex(cfg.get("activities"))
    keep = CONTACT_RULES[cfg.get("requireContact", "phone_or_email")]
    cap = int(cfg.get("maxPerCountry") or 0)
    C = countries()
    web_budget = [int(cfg["sources"].get("web", {}).get("maxSites", 3000) or 0)]
    fb_budget = [int(cfg["sources"].get("facebook", {}).get("maxPages", 2000) or 0)]
    summ = {"byCountry": {}, "bySource": Counter(), "bySector": Counter(), "byTier": Counter(),
            "coverage": Counter(), "dropped": Counter(), "merged": Counter()}
    n = 0
    f = open(f"{d}/leads.csv.tmp", "w", encoding="utf-8-sig", newline="")
    w = csv.DictWriter(f, COLUMNS); w.writeheader()
    for i, cc in enumerate(cfg["countries"]):
        run.hold()
        recs = []
        for s in ORDER:
            p = f"{d}/records/{s}_{cc}.jsonl.gz"
            if os.path.exists(p):
                part = [json.loads(l) for l in gzip.open(p, "rt", encoding="utf-8")]
                part.sort(key=lambda r: -r["conf"])
                recs += part
        if not recs:
            continue
        rows, merged = merge_country(cc, recs)
        summ["merged"].update(merged)
        fill_places(rows)
        ws = run.by_id.get(f"web:{cc}")
        if ws:
            ws.update(state="running", pct=0, note="", error="", started=time.time()); run.save(True)
            t0 = time.time()
            try:
                read, gained = web.enrich(rows, cc, Step(run, ws), web_budget[0])
                web_budget[0] -= read
                ws.update(state="done", pct=100, rows=gained["emails"] + gained["phones"], secs=round(time.time() - t0),
                          note=f"+{gained['emails']:,} بريد · +{gained['phones']:,} هاتف من {read:,} موقع")
                run.log(f"المواقع · {ws['ar']}: قُرئ {read:,} موقع ← +{gained['emails']:,} بريد، +{gained['phones']:,} هاتف", "ok")
            except Exception as e:
                ws.update(state="failed", error=str(e)[:300]); run.log(f"المواقع · {ws['ar']}: فشل — {e}", "error")
            run.save(True)
        fs = run.by_id.get(f"facebook:{cc}")
        if fs and not STOP.is_set():   # after the websites: they add Facebook links, and the free step fills what it can first
            fs.update(state="running", pct=0, note="", error="", started=time.time()); run.save(True)
            t0 = time.time()
            try:
                read, gained = apis.enrich_facebook(rows, cc, cfg, Step(run, fs), fb_budget[0])
                fb_budget[0] -= read
                fs.update(state="done", pct=100, rows=gained["emails"] + gained["phones"], secs=round(time.time() - t0),
                          note=f"+{gained['emails']:,} بريد · +{gained['phones']:,} هاتف من {read:,} صفحة")
                run.log(f"فيسبوك · {fs['ar']}: قُرئت {read:,} صفحة ← +{gained['emails']:,} بريد، +{gained['phones']:,} هاتف", "ok")
            except Exception as e:
                fs.update(state="failed", error=str(e)[:300]); run.log(f"فيسبوك · {fs['ar']}: فشل — {e}", "error")
            run.save(True)
        out = []
        for m in rows:
            o = to_row(m, C[cc]["name"], cfg["name"])
            if sectors and o["Sector"] not in sectors:
                summ["dropped"]["other sector"] += 1; continue
            if kw or act:   # typed keywords and picked activities together: matching any one keeps the lead
                t = f"{o['Company Name']} {o['Company Name (Arabic)']} {o['Sub-Category']}"
                if not ((kw and kw.search(t)) or (act and act.search(fold(t)))):
                    summ["dropped"]["keyword"] += 1; continue
            if not keep(o):
                summ["dropped"]["no contact"] += 1; continue
            out.append(o)
        out.sort(key=lambda o: (o["Lead Tier"], -o["Lead Score"], -o["Source Score"]))
        if cap and len(out) > cap:
            summ["dropped"]["over country cap"] += len(out) - cap
            out = out[:cap]
        for o in out:
            n += 1
            o["Lead ID"] = f"LD-{n:07d}"
            w.writerow(o)
            summ["bySource"][o["Data Source"]] += 1; summ["bySector"][o["Sector"]] += 1; summ["byTier"][o["Lead Tier"]] += 1
            for k, col in (("phone", "Phone"), ("mobile", "Mobile / WhatsApp"), ("email", "Email"), ("website", "Website"), ("address", "Address")):
                summ["coverage"][k] += bool(o[col])
        summ["byCountry"][cc] = {"name": C[cc]["name"], "rows": len(out), "records": len(recs), "unique": len(rows)}
        run.status["note"] = f"{i + 1}/{len(cfg['countries'])} دولة · {n:,} عميل"
        run.status["total"] = n
        run.save(True)
        run.log(f"{C[cc]['ar'] or C[cc]['name']}: {len(recs):,} سجل ← {len(rows):,} فريد ← {len(out):,} عميل", "ok")
    f.close()
    os.replace(f"{d}/leads.csv.tmp", f"{d}/leads.csv")
    run.status["phase"] = "indexing"; run.save(True)
    db().execute(f"COPY (SELECT * FROM read_csv('{d}/leads.csv', all_varchar=true, header=true)) TO '{d}/leads.parquet' (FORMAT PARQUET)")
    summ = {k: (dict(v) if isinstance(v, Counter) else v) for k, v in summ.items()}
    summ["total"] = n
    summ["size"] = os.path.getsize(f"{d}/leads.csv")
    json.dump(summ, open(f"{d}/summary.json", "w"), ensure_ascii=False, indent=1)
    return n


def main():
    d = os.path.abspath(sys.argv[1])
    run = Run(d)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    # the API asks for a stop with this file as well as SIGTERM: Windows has no SIGTERM to catch, only a hard kill
    cancel_file = f"{d}/cancel"
    if os.path.exists(cancel_file): os.remove(cancel_file)   # left from an earlier stop: this is a resume
    run.save(True)
    run.log(f"بدأت العملية: {len(run.cfg['countries'])} دولة × {sum(1 for s in ORDER if run.cfg['sources'].get(s, {}).get('enabled'))} مصادر")
    threads = [threading.Thread(target=worker, args=(run, s), daemon=True)
               for s in ORDER if s not in ENRICH and run.cfg["sources"].get(s, {}).get("enabled")]
    for t in threads: t.start()
    stop_at = None
    while any(t.is_alive() for t in threads):
        for t in threads: t.join(0.5)
        if os.path.exists(cancel_file): STOP.set()
        run.save()
        if STOP.is_set():   # a worker blocked on the network is a daemon thread: give the others 5 s, then leave
            stop_at = stop_at or time.time()
            if time.time() - stop_at > 5:
                break
    if STOP.is_set():
        for s in run.status["steps"]:
            if s["state"] in ("running", "pending"): s["state"] = "cancelled"
        run.status.update(state="cancelled", finishedAt=time.time()); run.save(True)
        run.log("تم إيقاف العملية"); return   # the user stopped it: a log line, not an alert
    try:
        total = finish(run)
        failed = sum(s["state"] == "failed" for s in run.status["steps"])
        run.status.update(state="done", phase="done", finishedAt=time.time(), total=total, failed=failed)
        run.log(f"اكتملت: {total:,} عميل" + (f" (فشلت {failed} خطوات — استأنف لإعادتها)" if failed else ""), "ok")
    except Exception as e:
        traceback.print_exc()
        run.status.update(state="failed", error=str(e)[:400], finishedAt=time.time())
        run.log(f"فشل الدمج: {e}", "error")
    run.save(True)


if __name__ == "__main__":
    main()
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)   # don't wait at shutdown for a worker thread still blocked on the network (cancel)
