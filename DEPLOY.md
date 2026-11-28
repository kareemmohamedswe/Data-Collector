# Deploying Leads Collector on Hostinger

Target: **data.kareemmohamed.online**, a Hostinger **managed Node.js app**, set up the same way as Step (step.elrayes-ac.com).

The app is Python (FastAPI, DuckDB) behind a small Node front door. One `npm install` does the whole build:

1. builds the UI into `web/dist`;
2. downloads **uv** and a standalone **Python 3.12**, then installs `requirements.txt` into a venv. In production that is `~/leads-python`, outside the app folder: Hostinger copies each build into a new `hbuilds/versions/<id>` folder and the copy loses the executable bit, so programs built inside it fail with `EACCES`. Outside it, the venv keeps working and every later deploy reuses it; it is only updated when `requirements.txt` changes.

Nothing is installed system-wide, so the host's own Python doesn't matter.

Tested on Linux (x86-64, Node 22, `NODE_ENV=production`, non-root user, 2026-11-29): the install, the password gate, `/healthz` and a Bahrain Wikidata run all work.

`npm start` runs `server.js`, which:

- asks for a password (`APP_USER` / `APP_PASSWORD`, HTTP Basic);
- serves the UI;
- starts the API on a private Unix socket and forwards `/api` to it.

If `NODE_ENV=production` and no password is set, it refuses to start.

## First deploy

1. **Subdomain.** In hPanel, open **kareemmohamed.online → Domains → Subdomains** and create `data`. If the domain's DNS is not on Hostinger, add a record for `data` where it is managed, as hPanel shows.
2. **Node.js app.** In hPanel, go to **Websites → Add website → Node.js app**, choose `data.kareemmohamed.online`, and pick one source:
   - **GitHub:** connect the repository. It must not contain `hostinger.env`, which `.gitignore` already excludes.
   - **Upload:** run `npm run zip` on your Mac and upload `../leads-collector.zip`. The zip leaves out `.venv`, `node_modules`, `data` and `hostinger.env`.
3. **Build settings.**

   | Setting | Value |
   |---|---|
   | Node version | 22 (or 20.19+; Vite 8 refuses anything older) |
   | Application root | the project root |
   | Install command | `npm install` |
   | Start command / entry file | `npm start` / `server.js` |
   | `PORT` | leave unset; Hostinger provides it |

4. **Environment variables.** Paste the contents of `hostinger.env` into the app's environment panel. Runs and caches go to `~/leads-data` in the hosting account's home folder, so there is no path to fill in.
5. **Deploy.** The first install takes about 3–5 minutes, because it downloads around 120 MB of Python and packages.
6. **Check.**
   - Open `https://data.kareemmohamed.online/healthz`. It should show `{"ok":true,"api":"up"}` and needs no password.
   - Open `https://data.kareemmohamed.online`, sign in as `admin` with the password from `hostinger.env`, and start a small run (e.g. Bahrain, Wikidata only).

## Updating

Push to GitHub or upload a new zip, then redeploy. Runs and caches live in `~/leads-data` (or `LC_DATA_DIR`), outside the app folder, so they survive a redeploy.

If the venv is missing or broken (or `requirements.txt` changed), the server rebuilds it on start. The UI loads at once, and the API answers once the rebuild finishes (`/healthz` shows `installing Python packages`). If the setup fails, `/healthz` shows the error and the server retries every minute.

## When something fails

- `/healthz` (no password) says whether the API is up, and if the Python setup failed, why.
- `/api/debug` (signed in) lists the API's latest errors with the line they came from, plus the process limits Hostinger applies (threads, open files, memory). An API error also comes back in the response, so the browser's Network tab shows it.

## Limits of shared hosting

- **Memory.** Hostinger kills a process that uses more memory than the plan allows. `hostinger.env` therefore caps DuckDB at 1 GB / 2 threads and the website reader at 8 parallel requests. If big countries fail with no error message, lower `LC_DUCKDB_MEMORY`; if the plan allows more, raise it.
- **Disk.** Large countries download hundreds of MB (Overture, Geofabrik), and the UK Companies House file is about 2 GB. Watch disk and inode usage in hPanel and delete old runs from the UI.
- **Restarts.** Runs are separate processes, so they normally outlive a restart of the web app. If Hostinger stops them anyway (restart, idle shutdown), the run shows **interrupted**: press **Resume**, and finished steps are skipped.
- **Very large jobs** (many big countries at once) suit a VPS better. The same code runs there with `npm install && npm start` behind any reverse proxy.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `APP_USER` / `APP_PASSWORD` | `admin` / none | Login. The password is required when `NODE_ENV=production`. |
| `LC_DATA_DIR` | `~/leads-data` in production, `./data` otherwise | Runs and download caches. |
| `LC_PYTHON_DIR` | `~/leads-python` in production, the project folder otherwise | Where uv, Python and the venv live. |
| `LC_DUCKDB_MEMORY` / `LC_DUCKDB_THREADS` | `4GB` / `8` | DuckDB limits for Overture and Foursquare. |
| `LC_WEB_WORKERS` | `32` | Parallel website reads in the enrichment step. |
| `APIFY_TOKEN`, `HERE_API_KEY`, `TOMTOM_API_KEY`, `GOOGLE_MAPS_API_KEY`, `HF_TOKEN` | none | Used when the run form leaves the key empty. |

## Local development (unchanged)

Run `npm run dev`: the API is on :3001 with reload and the UI on :3000. To try the production setup locally:

```
APP_PASSWORD=test npm start   # http://localhost:3000
```
