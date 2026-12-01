"""Leads Collector API (FastAPI on :3001; the UI on :3000 proxies /api here).

Each run is a folder in data/runs/<id> (see collector/run.py). The API starts runs as their own process
group, so a run keeps going if this server reloads, and stops with the group on cancel.
"""
import csv, hashlib, json, os, re, shutil, signal, subprocess, sys, threading, time, traceback, uuid
from collections import Counter, deque
import duckdb
from fastapi import FastAPI, HTTPException, Body, Request
from fastapi.responses import FileResponse, JSONResponse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLLECTOR = os.path.join(ROOT, "collector")
PY = sys.executable   # the venv the API runs in (in production ~/leads-python, see scripts/python.js)
sys.path.insert(0, COLLECTOR)
from lib import db, countries, SECTORS, REGIONS, PRESETS, COLUMNS, DATA  # noqa: E402
RUNS = os.path.join(DATA, "runs")
os.makedirs(RUNS, exist_ok=True)

app = FastAPI(title="Leads Collector")
_releases = {"t": 0, "v": []}
_errors = deque(maxlen=20)   # the latest unhandled errors, for /api/debug


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """A 500 says what went wrong (every /api route is behind the login), and /api/debug keeps the latest ones."""
    tb = traceback.format_exception(exc)
    print(f"[api] {request.method} {request.url.path} failed:\n{''.join(tb)}", file=sys.stderr, flush=True)
    error = f"{type(exc).__name__}: {exc}"[:500]
    _errors.append({"t": time.time(), "path": request.url.path, "error": error, "where": tb[-2].strip()[:400] if len(tb) > 1 else ""})
    return JSONResponse({"detail": f"خطأ في الخادم: {error}"}, status_code=500)


@app.get("/api/debug")
async def debug():
    """Why the API fails on a host: latest errors and the process limits. Async, so it needs no worker thread."""
    def read(p):
        try:
            return open(p).read()
        except OSError:
            return ""
    keep = ("Max processes", "Max open files", "Max address space", "Max stack size")
    limits = {l[:26].strip(): " / ".join(l[26:].split()[:2]) for l in read("/proc/self/limits").splitlines()[1:] if l[:26].strip() in keep}
    threads = re.search(r"Threads:\s+(\d+)", read("/proc/self/status"))
    return {"errors": list(_errors)[::-1], "cpus": os.cpu_count(), "pythonThreads": threading.active_count(),
            "processThreads": int(threads.group(1)) if threads else None, "limits": limits,
            "data": DATA, "python": sys.executable, "pid": os.getpid()}


def run_dir(rid):
    if not re.fullmatch(r"[\w-]+", rid):
        raise HTTPException(400, "bad id")
    d = os.path.join(RUNS, rid)
    if not os.path.isdir(d):
        raise HTTPException(404, "العملية غير موجودة")
    return d


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def read_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def load_status(d):
    st = read_json(f"{d}/status.json", {"state": "queued", "steps": []})
    if st.get("state") in ("running", "paused") and not alive(st.get("pid")):
        st["state"] = "interrupted"   # the process died (machine slept, killed): resume continues from the finished steps
    return st


def overview(rid):
    d = os.path.join(RUNS, rid)
    cfg = read_json(f"{d}/job.json", {})
    st = load_status(d)
    steps = st.get("steps", [])
    return {
        "id": rid, "name": cfg.get("name"), "createdAt": cfg.get("createdAt"), "countries": cfg.get("countries", []),
        "sources": [k for k, v in cfg.get("sources", {}).items() if v.get("enabled")], "sectors": cfg.get("sectors", []),
        "state": st.get("state"), "phase": st.get("phase"), "total": st.get("total"),
        "collected": sum(s.get("rows", 0) for s in steps),
        "progress": round(sum(s.get("pct", 0) for s in steps) / max(len(steps), 1), 1),
        "startedAt": st.get("startedAt"), "finishedAt": st.get("finishedAt"),
        "failed": sum(s.get("state") == "failed" for s in steps),
        "pausedSecs": st.get("pausedSecs") or 0, "pausedAt": st.get("pausedAt"),
        "pauseRequested": os.path.exists(f"{d}/pause"),
    }


# ================================================================ meta

_releases_lock = threading.Lock()


def _refresh_releases():
    try:
        from sources import overture_releases
        found = overture_releases()[:6]
        if found:
            _releases["v"] = found
    except Exception as e:
        print(f"[meta] Overture releases: {e}", file=sys.stderr)
    finally:
        _releases["t"] = time.time()   # a failure waits the same hour; the fallback below covers it
        _releases_lock.release()


@app.get("/api/meta")
def meta():
    # the page waits on this call, so the network lookup never holds it for more than a few seconds
    if time.time() - _releases["t"] > 3600 and _releases_lock.acquire(blocking=False):
        t = threading.Thread(target=_refresh_releases, daemon=True)
        t.start()
        if not _releases["v"]:
            t.join(5)
    if not _releases["v"]:
        _releases["v"] = ["2026-10-21.0"]
    C = countries()
    return {
        "countries": [{k: c.get(k) for k in ("code", "name", "ar", "region", "population", "bbox")} for c in C.values()],
        "regions": list(REGIONS) + ["Other"], "presets": PRESETS, "sectors": SECTORS, "releases": _releases["v"],
        "columns": COLUMNS,
    }


@app.get("/api/ping")
def ping():
    return {"ok": True}


@app.get("/api/stats")
def stats():
    runs = [overview(r) for r in os.listdir(RUNS) if os.path.isdir(os.path.join(RUNS, r))]
    done = [r for r in runs if r["state"] == "done"]
    return {
        "runs": len(runs), "running": sum(r["state"] in ("running", "paused") for r in runs),
        "leads": sum(r["total"] or 0 for r in done),
        "countries": len({c for r in done for c in r["countries"]}),
        "collected": sum(r["collected"] for r in runs),
    }


@app.get("/api/search")
def search(q: str = "", limit: int = 20):
    """Leads across every finished run by company name (Arabic or English), phone (digits anywhere), email or domain."""
    q = q.strip()
    files = [f"{RUNS}/{r}/leads.parquet" for r in sorted(os.listdir(RUNS), reverse=True) if os.path.exists(f"{RUNS}/{r}/leads.parquet")]
    if len(q) < 2 or not files:
        return []
    digits = re.sub(r"\D", "", q)
    args = {"q": f"%{q}%", "files": files}
    where = ['"Company Name" ILIKE $q', '"Company Name (Arabic)" ILIKE $q', '"Email" ILIKE $q', '"Website" ILIKE $q']
    if len(digits) >= 5:
        args["d"] = f"%{digits}%"
        where += ["""regexp_replace("Phone", '\\D', '', 'g') LIKE $d""", """regexp_replace("Mobile / WhatsApp", '\\D', '', 'g') LIKE $d"""]
    rows = db().execute(f"""SELECT filename, "Lead ID", "Company Name", "Company Name (Arabic)", "Sector", "City", "Country",
        "Phone", "Email", "Website" FROM read_parquet($files, filename=true, union_by_name=true) WHERE {' OR '.join(where)}
        LIMIT {max(1, min(limit, 50))}""", args).fetchall()
    names = {}
    out = []
    for r in rows:
        rid = os.path.basename(os.path.dirname(r[0]))
        names.setdefault(rid, read_json(f"{RUNS}/{rid}/job.json", {}).get("name", rid))
        out.append({"run": rid, "runName": names[rid], **dict(zip(("lead", "name", "nameAr", "sector", "city", "country", "phone", "email", "website"), r[1:]))})
    return out


@app.get("/api/alerts")
def all_alerts():
    """Unread errors and warnings of every run, newest first: the notifications bell."""
    out = []
    for rid in os.listdir(RUNS):
        if not os.path.isdir(f"{RUNS}/{rid}"):
            continue
        name = None
        for a in alerts(rid):
            if a["dismissed"] or a["level"] == "note":
                continue
            name = name or read_json(f"{RUNS}/{rid}/job.json", {}).get("name", rid)
            out.append(dict(a, run=rid, runName=name))
    return sorted(out, key=lambda a: -a["last"])[:30]


# ================================================================ runs

@app.get("/api/runs")
def list_runs():
    rows = [overview(r) for r in os.listdir(RUNS) if os.path.isdir(os.path.join(RUNS, r))]
    return sorted(rows, key=lambda r: r["createdAt"] or 0, reverse=True)


def spawn(d):
    log = open(f"{d}/collector.log", "a")
    p = subprocess.Popen([PY, "-u", os.path.join(COLLECTOR, "run.py"), d], cwd=COLLECTOR, stdout=log, stderr=log,
                         start_new_session=True)
    # status.json carries the pid as soon as the process writes it; set it now so the UI never sees a gap
    st = read_json(f"{d}/status.json", {}) or {}
    st.update(state="running", pid=p.pid, phase=st.get("phase") or "starting")
    st.setdefault("steps", [])
    json.dump(st, open(f"{d}/status.json", "w"))


@app.post("/api/runs")
def create_run(body: dict = Body(...)):
    C = countries()
    cc = [c for c in body.get("countries", []) if c in C]
    if not cc:
        raise HTTPException(400, "اختر دولة واحدة على الأقل")
    src = body.get("sources", {})
    if not any(v.get("enabled") for v in src.values()):
        raise HTTPException(400, "فعّل مصدرًا واحدًا على الأقل")
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    name = (body.get("name") or "").strip() or f"Leads_{len(cc)}_Countries_{time.strftime('%Y-%m-%d')}"
    cfg = {"name": re.sub(r"[^\w\- ]", "", name)[:80], "createdAt": time.time(), "countries": cc,
           "sectors": [s for s in body.get("sectors", []) if s in SECTORS],
           "keywords": [k for k in body.get("keywords", []) if k.strip()][:20], "sources": src,
           "overture": {"release": src.get("overture", {}).get("release") or (_releases["v"] or ["2026-10-21.0"])[0],
                        "minConfidence": float(src.get("overture", {}).get("minConfidence", 0.5))},
           "gleif": {"maxPerCountry": int(src.get("gleif", {}).get("maxPerCountry", 5000))},
           "requireContact": body.get("requireContact", "phone_or_email"), "excludeClosed": bool(body.get("excludeClosed", True)),
           "maxPerCountry": int(body.get("maxPerCountry") or 0)}
    d = os.path.join(RUNS, rid)
    os.makedirs(d)
    json.dump(cfg, open(f"{d}/job.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    spawn(d)
    return {"id": rid}


@app.get("/api/runs/{rid}")
def get_run(rid: str):
    d = run_dir(rid)
    cfg = read_json(f"{d}/job.json", {})
    for v in cfg.get("sources", {}).values():   # keys stay on disk for resume, never go back to the browser
        for k in ("token", "apiKey"):
            if v.get(k): v[k] = "••••" + v[k][-4:]
    return {**overview(rid), "config": cfg, "status": load_status(d),
            "summary": read_json(f"{d}/summary.json")}


def event_lines(d):
    try:
        return open(f"{d}/events.jsonl", encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return []


@app.get("/api/runs/{rid}/events")
def events(rid: str, after: int = 0):
    lines = event_lines(run_dir(rid))
    return {"next": len(lines), "events": [json.loads(l) for l in lines[after:] if l.strip()][-500:]}


SEVERITY = {"error": 3, "warn": 2, "note": 1}


@app.get("/api/runs/{rid}/alerts")
def alerts(rid: str):
    """The log's errors, warnings and notes, one entry per message (numbers aside), unread and most severe first.
    A dismissed entry comes back when the same message is logged again after it was dismissed."""
    d = run_dir(rid)
    dismissed = read_json(f"{d}/alerts.json", {})
    groups = {}
    for l in event_lines(d):
        e = json.loads(l) if l.strip() else {}
        if e.get("level") not in SEVERITY:
            continue
        key = hashlib.sha1(f"{e['level']}|{re.sub(r'[0-9][0-9,.]*', '#', e['msg'])[:70]}".encode()).hexdigest()[:12]
        g = groups.setdefault(key, {"key": key, "level": e["level"], "count": 0, "first": e["t"]})
        g.update(count=g["count"] + 1, last=e["t"], msg=e["msg"])
    out = [dict(g, dismissed=dismissed.get(g["key"], 0) >= g["last"]) for g in groups.values()]
    return sorted(out, key=lambda g: (g["dismissed"], -SEVERITY[g["level"]], -g["last"]))


@app.post("/api/runs/{rid}/alerts/dismiss")
def dismiss(rid: str, body: dict = Body(...)):
    d = run_dir(rid)
    dismissed = read_json(f"{d}/alerts.json", {})
    dismissed.update({k: time.time() for k in body.get("keys", []) if re.fullmatch(r"[0-9a-f]{12}", k)})
    json.dump(dismissed, open(f"{d}/alerts.json", "w"))
    return {"ok": True}


@app.post("/api/runs/{rid}/pause")
def pause(rid: str):
    """The collector stops at its next checkpoint (between requests) and waits while this file exists."""
    d = run_dir(rid)
    if load_status(d).get("state") not in ("running", "paused"):
        raise HTTPException(409, "العملية لا تعمل الآن")
    open(f"{d}/pause", "w").close()
    return {"ok": True}


@app.post("/api/runs/{rid}/continue")
def unpause(rid: str):
    d = run_dir(rid)
    if os.path.exists(f"{d}/pause"):
        os.remove(f"{d}/pause")
    return {"ok": True}


@app.post("/api/runs/{rid}/cancel")
def cancel(rid: str):
    d = run_dir(rid)
    st = load_status(d)
    if st.get("state") in ("running", "paused") and alive(st.get("pid")):
        os.killpg(os.getpgid(st["pid"]), signal.SIGTERM)
    unpause(rid)
    return {"ok": True}


@app.post("/api/runs/{rid}/resume")
def resume(rid: str):
    d = run_dir(rid)
    st = load_status(d)
    if st.get("state") in ("running", "paused"):
        raise HTTPException(409, "العملية قيد التشغيل بالفعل")
    unpause(rid)
    for f in ("leads.csv", "leads.parquet", "summary.json"):
        if os.path.exists(f"{d}/{f}"): os.remove(f"{d}/{f}")
    shutil.rmtree(f"{d}/parts", ignore_errors=True)
    spawn(d)
    return {"ok": True}


@app.delete("/api/runs/{rid}")
def delete(rid: str):
    d = run_dir(rid)
    cancel(rid)
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


# ================================================================ data

def _source(d):
    """The finished file, or while a run is collecting, the records gathered so far."""
    if os.path.exists(f"{d}/leads.parquet"):
        return f"'{d}/leads.parquet'", True
    rec = f"{d}/records"
    if os.path.isdir(rec) and any(f.endswith(".jsonl.gz") for f in os.listdir(rec)):
        return f"""(SELECT src_id AS "Lead ID", label AS "Data Source", name AS "Company Name", name_ar AS "Company Name (Arabic)",
            coalesce(nullif(sector,''),'Unclassified') AS "Sector", sub AS "Sub-Category", cc AS "Country", region AS "Region", city AS "City",
            address AS "Address", coalesce(json_extract_string(to_json(phones), '$[0][0]'),'') AS "Phone",
            coalesce(json_extract_string(to_json(emails), '$[0]'),'') AS "Email", website AS "Website",
            facebook AS "Facebook", instagram AS "Instagram", linkedin AS "LinkedIn", CAST(conf AS VARCHAR) AS "Source Score",
            '' AS "Lead Tier", '' AS "Lead Score"
          FROM read_json('{d}/records/*.jsonl.gz', union_by_name=true, format='newline_delimited'))""", False
    return None, False


@app.get("/api/runs/{rid}/rows")
def rows(rid: str, q: str = "", country: str = "", sector: str = "", source: str = "", tier: str = "", contact: str = "",
         page: int = 1, size: int = 50):
    d = run_dir(rid)
    src, final = _source(d)
    if not src:
        return {"rows": [], "total": 0, "final": False}
    where, args = [], []
    if q:
        where.append('("Company Name" ILIKE ? OR "Company Name (Arabic)" ILIKE ? OR "City" ILIKE ? OR "Sub-Category" ILIKE ? OR "Email" ILIKE ? OR "Phone" ILIKE ?)')
        args += [f"%{q}%"] * 6
    for col, v in (("Country", country), ("Sector", sector), ("Lead Tier", tier)):
        if v:
            where.append(f'"{col}" = ?'); args.append(v)
    if source:   # a source's own label ("Overture Maps - places") or a merged one ("OpenStreetMap + Overture Maps")
        where.append("""(starts_with("Data Source", ?) OR contains("Data Source", ' + ' || ?))"""); args += [source, source]
    if contact == "phone": where.append("\"Phone\" <> ''")
    if contact == "email": where.append("\"Email\" <> ''")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    con = db()
    total = con.execute(f"SELECT count(*) FROM {src} {w}", args).fetchone()[0]
    size = max(1, min(size, 200))
    cur = con.execute(f"SELECT * FROM {src} {w} LIMIT {size} OFFSET {(max(page, 1) - 1) * size}", args)
    cols = [c[0] for c in cur.description]
    return {"rows": [dict(zip(cols, r)) for r in cur.fetchall()], "total": total, "final": final}


LIVE_COLUMNS = ("{t: 'DOUBLE', s: 'VARCHAR', id: 'VARCHAR', n: 'VARCHAR', sec: 'VARCHAR', sub: 'VARCHAR', city: 'VARCHAR', "
                "cc: 'VARCHAR', lat: 'DOUBLE', lon: 'DOUBLE', ph: 'BOOLEAN', mob: 'BOOLEAN', em: 'BOOLEAN', web: 'BOOLEAN', new: 'BOOLEAN'}")


def _live(d):
    """The records as they arrived (live/*.jsonl, see collector/run.py); a step's last line may still be half-written."""
    p = f"{d}/live"
    if not os.path.isdir(p) or not any(f.endswith(".jsonl") and os.path.getsize(f"{p}/{f}") for f in os.listdir(p)):
        return None
    return f"read_json('{p}/*.jsonl', format='newline_delimited', ignore_errors=true, columns={LIVE_COLUMNS})"


@app.get("/api/runs/{rid}/live")
def live(rid: str):
    """Coverage, sectors, sources, records per minute and the latest arrivals, over everything collected so far,
    with the latest finished steps (the log's 'ok' lines) for the activity feed."""
    d = run_dir(rid)
    ok = [e for e in (json.loads(l) for l in event_lines(d)[-400:] if l.strip()) if e.get("level") == "ok"][-6:]
    src = _live(d)
    if not src:
        return {"total": 0, "phone": 0, "mobile": 0, "email": 0, "mapped": 0, "new": 0, "bySource": {}, "newBySource": {}, "bySector": {},
                "perMinute": [], "recent": [],
                "milestones": ok}
    con = db()
    con.execute(f"CREATE TEMP TABLE l AS SELECT * FROM {src} WHERE t IS NOT NULL")
    total, phone, mobile, email, mapped, new = con.execute(
        "SELECT count(*), count(*) FILTER (ph), count(*) FILTER (mob), count(*) FILTER (em), count(*) FILTER (lat IS NOT NULL), count(*) FILTER (new) FROM l").fetchone()
    recent = con.execute("SELECT t, s, n, sec, sub, city, cc, ph, em FROM l ORDER BY t DESC LIMIT 60").fetchall()
    return {
        "total": total, "phone": phone, "mobile": mobile, "email": email, "mapped": mapped, "new": new,
        "bySource": dict(con.execute("SELECT s, count(*) FROM l GROUP BY 1").fetchall()),
        "newBySource": dict(con.execute("SELECT s, count(*) FILTER (new) FROM l GROUP BY 1").fetchall()),
        "bySector": dict(con.execute("SELECT coalesce(nullif(sec, ''), 'Unclassified'), count(*) FROM l GROUP BY 1 ORDER BY 2 DESC").fetchall()),
        "perMinute": con.execute("SELECT CAST(floor(t / 60) * 60 AS BIGINT), count(*) FROM l GROUP BY 1 ORDER BY 1").fetchall(),
        "recent": [dict(zip(("t", "s", "n", "sec", "sub", "city", "cc", "ph", "em"), r)) for r in recent],
        "milestones": ok,
    }


@app.get("/api/runs/{rid}/points")
def points(rid: str, since: float = 0):
    """Map points that arrived after `since`, oldest first, as [t, source, lat, lon, name, sector, city, id, phone, email, new]
    (new: no earlier run collected it; null for runs from before that was recorded).
    Callers ask again from a few seconds before the newest point they hold and drop repeats by source and id:
    a point written just before a slower thread's flush can carry an earlier time than one already seen."""
    src = _live(run_dir(rid))
    if not src:
        return {"points": [], "more": False}
    rows = db().execute(f"""SELECT round(t, 3), s, round(lat, 5), round(lon, 5), n, sec, city, id, ph, em, new FROM {src}
        WHERE lat IS NOT NULL AND lon IS NOT NULL AND t > ? ORDER BY t LIMIT 50001""", [since]).fetchall()
    return {"points": rows[:50000], "more": len(rows) > 50000}


@app.get("/api/runs/{rid}/download")
def download(rid: str):
    d = run_dir(rid)
    if not os.path.exists(f"{d}/leads.csv"):
        raise HTTPException(404, "لم تنتهِ العملية بعد")
    name = read_json(f"{d}/job.json", {}).get("name", rid)
    return FileResponse(f"{d}/leads.csv", filename=f"{name}.csv", media_type="text/csv")


@app.post("/api/runs/{rid}/split")
def split(rid: str, body: dict = Body(...)):
    """Equal parts in file order (countries in the order picked), like All_Leads_27_Countries_12_Parts."""
    d = run_dir(rid)
    n = max(1, min(int(body.get("parts", 12)), 100))
    summ = read_json(f"{d}/summary.json")
    if not summ:
        raise HTTPException(404, "لم تنتهِ العملية بعد")
    total, name = summ["total"], read_json(f"{d}/job.json", {}).get("name", rid)
    shutil.rmtree(f"{d}/parts", ignore_errors=True)
    os.makedirs(f"{d}/parts")
    base, extra = divmod(total, n)
    sizes = [base + (1 if i < extra else 0) for i in range(n)]
    out = []
    with open(f"{d}/leads.csv", encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        head = next(rd)
        ci = head.index("Country")
        for i, k in enumerate(sizes, 1):
            fn = f"{name}_Part_{i:02d}_of_{n:02d}.csv"
            cnt = Counter()
            with open(f"{d}/parts/{fn}", "w", encoding="utf-8-sig", newline="") as o:
                w = csv.writer(o); w.writerow(head)
                for _ in range(k):
                    r = next(rd); w.writerow(r); cnt[r[ci]] += 1
            out.append({"part": i, "file": fn, "rows": k, "size": os.path.getsize(f"{d}/parts/{fn}"),
                        "countries": [[c, v] for c, v in cnt.most_common()]})
    json.dump(out, open(f"{d}/parts/parts.json", "w"), ensure_ascii=False)
    return out


@app.get("/api/runs/{rid}/parts")
def parts(rid: str):
    return read_json(f"{run_dir(rid)}/parts/parts.json", [])


@app.get("/api/runs/{rid}/parts/{fn}")
def part_file(rid: str, fn: str):
    d = run_dir(rid)
    p = os.path.join(d, "parts", os.path.basename(fn))
    if not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p, filename=os.path.basename(fn), media_type="text/csv")
