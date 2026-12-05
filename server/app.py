"""Leads Collector API (FastAPI on :3001; the UI on :3000 proxies /api here).

Each run is a folder in data/runs/<id> (see collector/run.py). The API starts runs as their own process
group, so a run keeps going if this server reloads, and stops with the group on cancel.
"""
import csv, hashlib, heapq, json, os, re, shutil, signal, subprocess, sys, threading, time, traceback, uuid
from collections import Counter, deque
from contextlib import asynccontextmanager
import anyio
import duckdb
from fastapi import FastAPI, HTTPException, Body, Request
from fastapi.responses import FileResponse, JSONResponse, Response

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLLECTOR = os.path.join(ROOT, "collector")
PY = sys.executable   # the venv the API runs in (in production ~/leads-python, see scripts/python.js)
sys.path.insert(0, COLLECTOR)
from lib import db as new_db, countries, SECTORS, REGIONS, PRESETS, COLUMNS, DATA, ACTIVITIES, ACTIVITY_TERMS  # noqa: E402
RUNS = os.path.join(DATA, "runs")
os.makedirs(RUNS, exist_ok=True)

# Hostinger caps the whole account at about 200 threads (sites, API and runs together). Each DuckDB instance
# brings its own pool, so the API keeps one instance and gives every caller a cursor on it; and sync endpoints share
# a pool of API_THREADS instead of anyio's 40, so requests piling up behind a slow one can't take the account down.
API_THREADS = int(os.environ.get("LC_API_THREADS", 12))
_duck, _duck_lock = None, threading.Lock()


def db():
    """A cursor on the API's one DuckDB instance (its own connection: temp tables and interrupts stay per caller)."""
    global _duck
    with _duck_lock:
        if _duck is None:
            _duck = new_db()
            # the run beside it needs the account's memory more: snapshots that don't fit spill to disk instead.
            # At 1 GB, a deploy (old and new API overlap, each building snapshots) beside a 0.9 GB run ended with the
            # run killed without a word, most likely by the account's memory limit (2026-12-01).
            os.makedirs(f"{DATA}/tmp", exist_ok=True)
            # 2 threads: fewer buffers in flight, so a snapshot's sort fits in the cap and spills the rest
            _duck.execute(f"SET memory_limit='{os.environ.get('LC_API_DUCKDB_MEMORY', '512MB')}'; "
                          f"SET threads={int(os.environ.get('LC_API_DUCKDB_THREADS', 2))}; "
                          f"SET preserve_insertion_order=false; SET temp_directory='{DATA}/tmp'")
        return _duck.cursor()


@asynccontextmanager
async def lifespan(_app):
    anyio.to_thread.current_default_thread_limiter().total_tokens = API_THREADS
    yield


app = FastAPI(title="Leads Collector", lifespan=lifespan)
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
    if os.name == "nt":   # os.kill(pid, 0) on Windows sends Ctrl+C (signal 0 is CTRL_C_EVENT there) rather than testing
        if not isinstance(pid, int) or pid <= 0:
            return False
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code, name, size = ctypes.c_ulong(), ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        ok = k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259   # STILL_ACTIVE
        # Windows hands a dead run's pid to the next process soon: only a Python process is one of ours
        ok = ok and k.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size)) and "python" in os.path.basename(name.value).lower()
        k.CloseHandle(h)
        return bool(ok)
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def _entries(p):
    """(entry, stat) for a folder's files. On Windows a scandir entry carries the size and time NTFS last wrote to
    the folder, which lag for a file still open for writing (a run's live files), so those are read from the file."""
    for e in os.scandir(p):
        yield e, (os.stat(e.path) if os.name == "nt" else e.stat())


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


@app.get("/api/activities")
def activities():
    """The 35 groups and 1,000 activities a run can be limited to, names only (the match terms stay on the server)."""
    return [{"id": g["id"], "ar": g["ar"], "items": [{"id": a["id"], "ar": a["ar"]} for a in g["items"]]} for g in ACTIVITIES]


@app.get("/api/ping")
async def ping():
    """Async: it answers from the event loop, so a pool busy with slow requests doesn't make the API look dead."""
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


# Starts the run in its own session and exits: the run is then no child of the API. LiteSpeed stops the app's
# process tree when the app restarts (a deploy, restart.txt), which cancelled runs that were children of the API.
_LAUNCH = ("import subprocess, sys; log = open(sys.argv[1], 'a'); "
           "p = subprocess.Popen(sys.argv[3:], cwd=sys.argv[2], stdin=subprocess.DEVNULL, stdout=log, stderr=log, "
           "start_new_session=True); print(p.pid)")


def spawn(d):
    run_py = os.path.join(COLLECTOR, "run.py")
    out = subprocess.run([PY, "-c", _LAUNCH, f"{d}/collector.log", COLLECTOR, PY, "-u", run_py, d],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    pid = int(out.split()[-1])
    # status.json carries the pid as soon as the process writes it; set it now so the UI never sees a gap
    st = read_json(f"{d}/status.json", {}) or {}
    st.update(state="running", pid=pid, phase=st.get("phase") or "starting")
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
           "keywords": [k for k in body.get("keywords", []) if k.strip()][:20],
           "activities": [i for i in body.get("activities", []) if i in ACTIVITY_TERMS], "sources": src,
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
        open(f"{d}/cancel", "w").close()   # the run checks for it twice a second (the only way on Windows)
        if os.name != "nt":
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
    pid = load_status(d).get("pid")
    cancel(rid)
    if os.name == "nt":   # its open files can't be deleted until it has stopped; stop it hard after 10 s
        for _ in range(20):
            if not alive(pid):
                break
            time.sleep(0.5)
        else:
            os.kill(pid, signal.SIGTERM)   # TerminateProcess
            time.sleep(1)
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


# ================================================================ data

SNAPSHOT_EVERY = 120  # seconds a run's records or points snapshot is reused after its files change
_snapshots = {}       # run dir -> {"sig": the records files it was built from, "t": when, "lock": one builder at a time}
_snapshots_lock = threading.Lock()


def _records_snapshot(d):
    """While a run is collecting: its finished steps (records/*.jsonl.gz) in one Parquet file, rebuilt at most every
    SNAPSHOT_EVERY seconds and only when a step has finished since. Reading the gzipped JSON on every poll of the
    table took longer than the poll interval once a run passed a few hundred thousand records."""
    rec = f"{d}/records"
    if not os.path.isdir(rec):
        return None
    files = sorted((e.name, e.stat().st_size, e.stat().st_mtime_ns) for e in os.scandir(rec) if e.name.endswith(".jsonl.gz"))
    if not files:
        return None
    snap = f"{d}/records-snapshot.parquet"
    with _snapshots_lock:
        st = _snapshots.setdefault(d, {"sig": None, "t": 0, "lock": threading.Lock()})
    have = st["sig"] is not None and os.path.exists(snap)
    if have and (st["sig"] == files or time.time() - st["t"] < SNAPSHOT_EVERY):
        return snap
    # with a snapshot in hand, a caller that finds a rebuild under way uses the current one instead of waiting
    if st["lock"].acquire(blocking=not have):
        try:
            if st["sig"] != files:
                paths = "[" + ", ".join("'" + f"{rec}/{f[0]}".replace("'", "''") + "'" for f in files) + "]"
                db().execute(f"""COPY (SELECT src_id AS "Lead ID", label AS "Data Source", name AS "Company Name", name_ar AS "Company Name (Arabic)",
                    coalesce(nullif(sector,''),'Unclassified') AS "Sector", sub AS "Sub-Category", cc AS "Country", region AS "Region", city AS "City",
                    address AS "Address", coalesce(json_extract_string(to_json(phones), '$[0][0]'),'') AS "Phone",
                    coalesce(json_extract_string(to_json(emails), '$[0]'),'') AS "Email", website AS "Website",
                    facebook AS "Facebook", instagram AS "Instagram", linkedin AS "LinkedIn", CAST(conf AS VARCHAR) AS "Source Score",
                    '' AS "Lead Tier", '' AS "Lead Score"
                  FROM read_json({paths}, union_by_name=true, format='newline_delimited')) TO '{snap}.tmp' (FORMAT PARQUET)""")
                os.replace(f"{snap}.tmp", snap)
                st.update(sig=files, t=time.time())
        finally:
            st["lock"].release()
    return snap if os.path.exists(snap) else None


def _source(d):
    """The finished file, or while a run is collecting, a snapshot of the records gathered so far."""
    if os.path.exists(f"{d}/leads.parquet"):
        for f in (f"{d}/records-snapshot.parquet", f"{d}/records-snapshot.parquet.tmp"):
            try:
                os.remove(f)
            except OSError:   # gone, or (Windows) another request is reading it: removed on a later call
                pass
        return f"'{d}/leads.parquet'", True
    snap = _records_snapshot(d)
    return (f"'{snap}'", False) if snap else (None, False)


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


RECENT = 60
_tallies = {}   # run dir -> {"lock", "files": {name: tally}}: /live's counts, kept up to date line by line
_tallies_lock = threading.Lock()


def _tally():
    return {"off": 0, "head": b"", "total": 0, "phone": 0, "mobile": 0, "email": 0, "mapped": 0, "new": 0,
            "bySource": Counter(), "newBySource": Counter(), "bySector": Counter(), "perMinute": Counter(),
            "recent": deque(maxlen=RECENT)}


def _read_new_lines(path, a):
    """Adds to a file's tally the complete lines written since the last call. A step that restarts rewrites its
    file: then it's shorter than what was read, or starts differently, and its tally starts over."""
    with open(path, "rb") as f:
        head = f.read(256)
        if a["off"] and (os.fstat(f.fileno()).st_size < a["off"] or not head.startswith(a["head"])):
            a.clear(); a.update(_tally())
        f.seek(a["off"])
        chunk = f.read()
    end = chunk.rfind(b"\n") + 1   # the last line may still be half-written: it's read next time
    if not end:
        return
    if not a["off"]:
        a["head"] = head[:min(len(head), end)]
    a["off"] += end
    for line in chunk[:end].splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = e.get("t") if isinstance(e, dict) else None
        if not isinstance(t, (int, float)):
            continue
        s, new = e.get("s"), bool(e.get("new"))
        a["total"] += 1
        a["phone"] += bool(e.get("ph")); a["mobile"] += bool(e.get("mob")); a["email"] += bool(e.get("em"))
        a["mapped"] += e.get("lat") is not None; a["new"] += new
        a["bySource"][s] += 1; a["newBySource"][s] += new
        a["bySector"][e.get("sec") or "Unclassified"] += 1
        a["perMinute"][int(t // 60 * 60)] += 1
        a["recent"].append({k: e.get(k) for k in ("t", "s", "n", "sec", "sub", "city", "cc", "ph", "em")})


def _tally_settled(p, files, names):
    """First read of the files no step is writing to (unchanged for a minute), in one DuckDB pass: Python takes
    ~30 s for a run of 800k records on the host's CPUs, DuckDB a few. A file that changes meanwhile, or doesn't
    end in a complete line, is left to _read_new_lines."""
    now, todo = time.time(), {}
    for n in names:
        if n in files:
            continue
        st = os.stat(f"{p}/{n}")
        if st.st_size and now - st.st_mtime > 60:
            with open(f"{p}/{n}", "rb") as f:
                head = f.read(256)
                f.seek(st.st_size - 1)
                if f.read(1) == b"\n":
                    todo[f"{p}/{n}"] = (n, st.st_size, st.st_mtime_ns, head)
    if not todo:
        return
    con = db()
    con.execute(f"""CREATE TEMP TABLE l AS SELECT filename AS f, t, s, n, sec, sub, city, cc, lat, ph, mob, em, new
        FROM read_json($files, format='newline_delimited', ignore_errors=true, columns={LIVE_COLUMNS}, filename=true)
        WHERE t IS NOT NULL""", {"files": list(todo)})
    out = {f: _tally() for f in todo}
    for f, *v in con.execute("""SELECT f, count(*), count(*) FILTER (ph), count(*) FILTER (mob), count(*) FILTER (em),
            count(*) FILTER (lat IS NOT NULL), count(*) FILTER (new) FROM l GROUP BY f""").fetchall():
        out[f].update(zip(("total", "phone", "mobile", "email", "mapped", "new"), v))
    for f, s, c, cn in con.execute("SELECT f, s, count(*), count(*) FILTER (new) FROM l GROUP BY f, s").fetchall():
        out[f]["bySource"][s] = c; out[f]["newBySource"][s] = cn
    for f, sec, c in con.execute("SELECT f, coalesce(nullif(sec, ''), 'Unclassified'), count(*) FROM l GROUP BY 1, 2").fetchall():
        out[f]["bySector"][sec] = c
    for f, m, c in con.execute("SELECT f, CAST(floor(t / 60) * 60 AS BIGINT), count(*) FROM l GROUP BY 1, 2").fetchall():
        out[f]["perMinute"][m] = c
    for f, *r in con.execute("""SELECT f, t, s, n, sec, sub, city, cc, ph, em FROM l
            QUALIFY row_number() OVER (PARTITION BY f ORDER BY t DESC) <= ? ORDER BY f, t""", [RECENT]).fetchall():
        out[f]["recent"].append(dict(zip(("t", "s", "n", "sec", "sub", "city", "cc", "ph", "em"), r)))
    con.close()
    for f, (n, size, mtime, head) in todo.items():
        st = os.stat(f)
        if st.st_size == size and st.st_mtime_ns == mtime:   # else it changed under the read: Python reads it
            files[n] = dict(out[f], off=size, head=head[:size])


@app.get("/api/runs/{rid}/live")
def live(rid: str):
    """Coverage, sectors, sources, records per minute and the latest arrivals, over everything collected so far,
    with the latest finished steps (the log's 'ok' lines) for the activity feed.
    Each live file's counts are kept between calls and only its new lines are read: reading every file on every
    poll took longer than the poll interval once a run passed a few hundred thousand records."""
    d = run_dir(rid)
    ok = [e for e in (json.loads(l) for l in event_lines(d)[-400:] if l.strip()) if e.get("level") == "ok"][-6:]
    p = f"{d}/live"
    names = sorted(f for f in os.listdir(p) if f.endswith(".jsonl")) if os.path.isdir(p) else []
    with _tallies_lock:
        state = _tallies.setdefault(d, {"lock": threading.Lock(), "files": {}})
    out = {"total": 0, "phone": 0, "mobile": 0, "email": 0, "mapped": 0, "new": 0}
    by_source, new_by_source, by_sector, per_minute, recent = Counter(), Counter(), Counter(), Counter(), []
    with state["lock"]:
        files = state["files"]
        for gone in set(files) - set(names):
            del files[gone]
        _tally_settled(p, files, names)
        for n in names:
            a = files.setdefault(n, _tally())
            try:
                _read_new_lines(f"{p}/{n}", a)
            except FileNotFoundError:
                files.pop(n, None)
                continue
            for k in out:
                out[k] += a[k]
            by_source.update(a["bySource"]); new_by_source.update(a["newBySource"])
            by_sector.update(a["bySector"]); per_minute.update(a["perMinute"])
            recent.extend(a["recent"])
    return {
        **out,
        "bySource": dict(by_source), "newBySource": dict(new_by_source),
        "bySector": dict(by_sector.most_common()),
        "perMinute": sorted(per_minute.items()),
        "recent": heapq.nlargest(RECENT, recent, key=lambda r: r["t"]),
        "milestones": ok,
    }


_psnaps = {}   # run dir -> {"sig": {file: (size, mtime_ns)} the snapshot holds, "t": built at, "lock"}


def _points_snapshot(d, p):
    """The map points of the live files no step has written to for a minute, in one Parquet file sorted by time
    (column f: the file each came from). Rebuilt at most every SNAPSHOT_EVERY seconds, when that set of files has
    changed. Returns (path or None, the files it holds)."""
    with _snapshots_lock:
        st = _psnaps.setdefault(d, {"sig": {}, "t": 0, "lock": threading.Lock()})
    snap = f"{d}/points-snapshot.parquet"
    have = bool(st["sig"]) and os.path.exists(snap)
    if not os.path.isdir(p):
        return (snap, st["sig"]) if have else (None, {})
    now = time.time()
    settled = {e.name: (st.st_size, st.st_mtime_ns) for e, st in _entries(p)
               if e.name.endswith(".jsonl") and st.st_size and now - st.st_mtime > 60}
    if not settled or (have and (settled == st["sig"] or now - st["t"] < SNAPSHOT_EVERY)):
        return (snap, st["sig"]) if have else (None, {})
    if st["lock"].acquire(blocking=not have):
        try:
            if settled != st["sig"]:
                paths = [f"{p}/{n}" for n in settled]
                db().execute(f"""COPY (SELECT regexp_extract(filename, '[^/]+$') AS f, t, s, lat, lon, n, sec, city, id, ph, em, new
                    FROM read_json({"[" + ", ".join("'" + x.replace("'", "''") + "'" for x in paths) + "]"},
                                   format='newline_delimited', ignore_errors=true, columns={LIVE_COLUMNS}, filename=true)
                    WHERE lat IS NOT NULL AND lon IS NOT NULL AND t IS NOT NULL ORDER BY t
                    ) TO '{snap}.tmp' (FORMAT PARQUET, ROW_GROUP_SIZE 20000)""")
                os.replace(f"{snap}.tmp", snap)
                st.update(sig=settled, t=time.time())
        finally:
            st["lock"].release()
    return (snap, st["sig"]) if st["sig"] and os.path.exists(snap) else (None, {})


@app.get("/api/runs/{rid}/points")
def points(rid: str, since: float = 0):
    """Map points that arrived after `since`, oldest first, as [t, source, lat, lon, name, sector, city, id, phone, email, new]
    (new: no earlier run collected it; null for runs from before that was recorded).
    Callers ask again from a few seconds before the newest point they hold and drop repeats by source and id:
    a point written just before a slower thread's flush can carry an earlier time than one already seen.
    Files no step is writing to come from a snapshot sorted by time, so a page reads only its own slice (reading
    every file for each 50,000-point page took 11 s a page at 870k points); the others are read as they are,
    and only those written to since `since`: a point's file was last changed at or after the point's time."""
    d = run_dir(rid)
    p = f"{d}/live"
    cur = {e.name: (st.st_size, st.st_mtime_ns) for e, st in _entries(p)
           if e.name.endswith(".jsonl") and st.st_size} if os.path.isdir(p) else {}
    snap, sig = _points_snapshot(d, p)
    drop = [n for n in sig if cur.get(n) != sig[n]]   # changed since the snapshot: read from the file instead
    files = [f"{p}/{n}" for n, (size, mtime) in cur.items() if sig.get(n) != (size, mtime) and mtime / 1e9 >= since - 5]
    parts = []
    if snap and len(drop) < len(sig):
        parts.append(f"SELECT t, s, lat, lon, n, sec, city, id, ph, em, new FROM read_parquet('{snap}') "
                     "WHERE t > $since AND NOT list_contains($drop, f)")
    if files:
        parts.append(f"""SELECT t, s, lat, lon, n, sec, city, id, ph, em, new
            FROM read_json($files, format='newline_delimited', ignore_errors=true, columns={LIVE_COLUMNS})
            WHERE lat IS NOT NULL AND lon IS NOT NULL AND t > $since""")
    if not parts:
        return {"points": [], "more": False}
    args = {"since": since, **({"drop": drop} if snap and len(drop) < len(sig) else {}), **({"files": files} if files else {})}
    rows = db().execute(f"""SELECT round(t, 3), s, round(lat, 5), round(lon, 5), n, sec, city, id, ph, em, new
        FROM ({' UNION ALL '.join(parts)}) ORDER BY t LIMIT 50001""", args).fetchall()
    # encoded here, in the worker thread: FastAPI would encode 50,000 points on the event loop and hold up /api/ping
    return Response(json.dumps({"points": rows[:50000], "more": len(rows) > 50000}, ensure_ascii=False),
                    media_type="application/json")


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
