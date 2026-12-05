// Production entry point (Hostinger's startup file): one Node process on $PORT that
//   - signs people in (APP_USER / APP_PASSWORD) from the UI's own sign-in page, with a signed session cookie;
//     HTTP Basic still works for scripts (curl -u), but the browser's pop-up is never asked for,
//   - serves the built UI from web/dist (the UI itself is public; everything under /api needs a session),
//   - runs the API (FastAPI, server/app.py) as a child on a Unix socket in the data folder, and forwards /api to it.
// The socket keeps the API off the loopback port range, which other accounts on shared hosting can reach.
// Collection runs are their own process groups (see server/app.py), so they keep going if this process restarts.
const http = require('http')
const net = require('net')
const fs = require('fs')
const path = require('path')
const crypto = require('crypto')
const os = require('os')
const { spawn } = require('child_process')
const python = require('./scripts/python')

const ROOT = __dirname
const DIST = path.join(ROOT, 'web', 'dist')
// in production, the hosting account's home folder: outside the app folder, so a redeploy keeps runs and caches
const DATA = path.resolve(process.env.LC_DATA_DIR
  || (process.env.NODE_ENV === 'production' ? path.join(os.homedir(), 'leads-data') : path.join(ROOT, 'data')))
const PORT = Number(process.env.PORT || 3000)
const USER = process.env.APP_USER || 'admin'
const PASSWORD = process.env.APP_PASSWORD || ''
// a Unix socket path is limited to ~104 bytes; past that, a private folder in the system temp dir
const SOCK = path.join(DATA, 'api.sock').length < 100 ? path.join(DATA, 'api.sock')
  : path.join(os.tmpdir(), `lc-${crypto.createHash('sha1').update(DATA).digest('hex').slice(0, 12)}`, 'api.sock')
const PIDFILE = path.join(DATA, 'api.pid')
// Windows: Python's asyncio there has no Unix sockets, so the API listens on a free loopback port, kept in this file
// for the other copies. The app is local on Windows (Start-Windows.bat), not on shared hosting.
const WIN = process.platform === 'win32'
const PORTFILE = path.join(DATA, 'api.port')
let apiPort = 0
function target() {
  if (!WIN) return { socketPath: SOCK }
  if (!owner) { try { apiPort = Number(fs.readFileSync(PORTFILE, 'utf8')) || 0 } catch { /* not started yet */ } }
  return { host: '127.0.0.1', port: apiPort }
}
function freePort() {
  return new Promise((done, fail) => {
    const s = net.createServer().once('error', fail)
    s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => done(port)) })
  })
}
// LiteSpeed/Passenger may run several copies of this server at once. They share one API: the copy whose pid is in
// this file owns it (starts, restarts and stops it); the others only forward to it, and take over if the owner dies.
const LOCK = path.join(DATA, 'api.owner')

if (!PASSWORD && process.env.NODE_ENV === 'production') {
  console.error('APP_PASSWORD is not set: refusing to serve the app without a password in production.')
  process.exit(1)
}
fs.mkdirSync(DATA, { recursive: true, mode: 0o700 })
fs.mkdirSync(path.dirname(SOCK), { recursive: true, mode: 0o700 })

// ---------------------------------------------------------------- the API child

let api = null
let apiUp = false
let apiNote = 'starting'
let stopping = false
let owner = false

function alive(pid) {
  if (!pid) return false
  try { process.kill(pid, 0) } catch (e) { if (e.code !== 'EPERM') return false }
  // a reused pid is some other program: only a node process counts as an owner
  try { return fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').includes('node') } catch { return true }
}

function lockPid() {
  try { return Number(fs.readFileSync(LOCK, 'utf8')) || 0 } catch { return 0 }
}

function claim() {
  // atomic: link() fails if another copy got the lock first
  const mine = `${LOCK}.${process.pid}`
  fs.writeFileSync(mine, String(process.pid))
  try {
    for (let i = 0; i < 2; i++) {
      try { fs.linkSync(mine, LOCK); return true } catch (e) {
        if (e.code !== 'EEXIST') {   // no hard links (a FAT or exFAT drive): an exclusive create is the next best thing
          try { fs.writeFileSync(LOCK, String(process.pid), { flag: 'wx' }); return true } catch (e2) { if (e2.code !== 'EEXIST') throw e2 }
        }
      }
      const pid = lockPid()
      if (pid === process.pid) return true
      if (alive(pid)) return false
      fs.rmSync(LOCK, { force: true })   // its owner is gone
    }
    return false
  } finally {
    fs.rmSync(mine, { force: true })
  }
}

function release() {
  if (lockPid() === process.pid) fs.rmSync(LOCK, { force: true })
}

function ping() {
  return new Promise((done) => {
    if (WIN && !target().port) return done(false)
    const r = http.get({ ...target(), path: '/api/ping', timeout: 3000 }, (res) => { res.resume(); done(res.statusCode < 500) })
    r.on('timeout', () => r.destroy())
    r.on('error', () => done(false))
  })
}

// every copy checks the API; a copy that isn't the owner takes over only when the owner is gone
async function watch() {
  const up = await ping()
  if (up !== apiUp) console.log(`[server] API is ${up ? 'up' : 'down'}${owner ? '' : ' (shared)'}`)
  apiUp = up
  if (owner && lockPid() !== process.pid) owner = false   // another copy took over after we looked dead
  if (!owner && !alive(lockPid()) && claim()) {
    owner = true
    console.log('[server] this copy now runs the API')
    startApi()
  } else if (!owner && !up) {
    apiNote = 'starting (another copy runs the API)'
  }
  setTimeout(watch, apiUp ? 5000 : 1000)
}

function killStale() {
  // a previous server killed with SIGKILL leaves its API behind, holding the data folder.
  // Not on Windows: there is no /proc to tell its pid from a reused one, and a stale API there holds only its own port.
  if (WIN) return
  try {
    const pid = Number(fs.readFileSync(PIDFILE, 'utf8'))
    const cmd = fs.existsSync(`/proc/${pid}/cmdline`) ? fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8') : 'uvicorn'
    if (pid && cmd.includes('uvicorn')) process.kill(pid, 'SIGTERM')
  } catch { /* no pid file, or already gone */ }
  fs.rmSync(SOCK, { force: true })
}

async function startApi() {
  const why = python.problem()
  if (why) {
    apiNote = `installing Python packages (first start only; venv: ${why})`
    console.log(`[server] the Python venv can't run the app (${why}), setting it up`)
    // its own process, so the setup's minutes of downloads don't block the UI; its last lines say why it failed
    const tail = []
    const code = await new Promise((done) => {
      const child = spawn(process.execPath, [path.join(ROOT, 'scripts', 'python.js')], { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] })
      for (const [from, to] of [[child.stdout, process.stdout], [child.stderr, process.stderr]]) {
        from.on('data', (b) => {
          to.write(b)
          tail.push(...String(b).split('\n').map((l) => l.trim()).filter(Boolean))
          tail.splice(0, Math.max(0, tail.length - 6))
        })
      }
      child.on('error', (e) => { tail.push(String(e)); done(1) })
      child.on('exit', done)
    })
    if (code !== 0) {
      apiNote = `Python setup failed (retrying in 1 min): ${tail.slice(-3).join(' | ').slice(-400)}`
      setTimeout(startApi, 60_000)
      return
    }
  }
  killStale()
  apiNote = 'starting'
  let where = ['--uds', SOCK]
  if (WIN) {
    apiPort = await freePort()
    fs.writeFileSync(PORTFILE, String(apiPort))
    where = ['--host', '127.0.0.1', '--port', String(apiPort)]
  }
  // PYTHONUTF8: the API and the runs read and write Arabic text files without naming the encoding, and Python on
  // Windows would otherwise use the system code page; elsewhere UTF-8 is already the default
  api = spawn(python.VENV_PY, ['-m', 'uvicorn', 'app:app', '--app-dir', 'server', ...where, '--no-access-log'],
    { cwd: ROOT, stdio: 'inherit', env: { ...process.env, LC_DATA_DIR: DATA, PYTHONUTF8: '1' } })
  fs.writeFileSync(PIDFILE, String(api.pid))
  const started = Date.now()
  api.on('exit', (code, signal) => {
    api = null
    apiUp = false
    if (stopping) return
    if (lockPid() !== process.pid) { owner = false; return }   // another copy owns the API now
    apiNote = `restarting (exited with ${code ?? signal})`
    console.error(`[server] API exited with ${code ?? signal}, restarting`)
    setTimeout(startApi, Date.now() - started < 10_000 ? 15_000 : 1_000)   // back off if it dies on start
  })
}

// LiteSpeed ends an idle copy with process.exit(): the owner still stops its API and frees the lock,
// so the next copy starts the API from its own (possibly newer) build
process.on('exit', () => {
  stopping = true
  if (api) api.kill('SIGTERM')
  release()
})
// SIGHUP: a closed terminal, and on Windows a closed console window; without it the lock keeps a dead pid
for (const sig of ['SIGTERM', 'SIGINT', 'SIGHUP']) process.on(sig, () => process.exit(0))

// ---------------------------------------------------------------- requests

function json(res, status, body, headers = {}) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', ...headers })
  res.end(JSON.stringify(body))
}

function same(a, b) {
  const x = crypto.createHash('sha256').update(a).digest()
  const y = crypto.createHash('sha256').update(b).digest()
  return crypto.timingSafeEqual(x, y)
}

function checkLogin(user, pass) {
  // both compared every time, so a wrong user name takes as long as a wrong password
  const u = same(String(user || ''), USER)
  const p = same(String(pass || ''), PASSWORD)
  return u && p
}

// ---------------------------------------------------------------- sessions

// A cookie holds {user, expiry} signed with a key kept in the data folder, so every copy of this server (and every
// restart) accepts it. The key mixes in the password: changing APP_PASSWORD signs everybody out.
const COOKIE = 'step_session'
const DAY = 86_400_000
const SESSION_KEY = (() => {
  const file = path.join(DATA, 'session.key')
  let secret
  try { secret = fs.readFileSync(file) } catch {
    try { fs.writeFileSync(file, crypto.randomBytes(32), { flag: 'wx', mode: 0o600 }) } catch { /* another copy made it */ }
    secret = fs.readFileSync(file)
  }
  return crypto.createHmac('sha256', secret).update(`${USER}\n${PASSWORD}`).digest()
})()

const sign = (data) => crypto.createHmac('sha256', SESSION_KEY).update(data).digest('base64url')

function makeSession(user, remember) {
  const exp = Date.now() + (remember ? 30 * DAY : DAY / 2)
  const data = Buffer.from(JSON.stringify({ u: user, exp })).toString('base64url')
  return { value: `${data}.${sign(data)}`, maxAge: remember ? 30 * 86_400 : null }
}

function readSession(req) {
  const raw = (req.headers.cookie || '').split(/;\s*/).find((c) => c.startsWith(`${COOKIE}=`))
  if (!raw) return null
  const [data, mac] = raw.slice(COOKIE.length + 1).split('.')
  if (!data || !mac || !same(mac, sign(data))) return null
  try {
    const s = JSON.parse(Buffer.from(data, 'base64url').toString())
    return s.u === USER && s.exp > Date.now() ? s : null
  } catch { return null }
}

function cookie(req, value, maxAge) {
  const secure = req.headers['x-forwarded-proto'] === 'https' || process.env.NODE_ENV === 'production'
  return [`${COOKIE}=${value}`, 'Path=/', 'HttpOnly', 'SameSite=Lax', secure && 'Secure',
    maxAge != null && `Max-Age=${maxAge}`].filter(Boolean).join('; ')
}

function authorised(req) {
  if (!PASSWORD) return true
  if (readSession(req)) return true
  const [kind, value] = (req.headers.authorization || '').split(' ')
  if (kind !== 'Basic' || !value) return false
  const text = Buffer.from(value, 'base64').toString()
  const i = text.indexOf(':')
  return i > 0 && checkLogin(text.slice(0, i), text.slice(i + 1))
}

// at most 8 wrong passwords per address in 15 minutes (per copy of the server: a brake, not a wall)
const failures = new Map()
const WINDOW = 15 * 60_000
function clientIp(req) {
  return String(req.headers['x-forwarded-for'] || req.socket.remoteAddress || '').split(',')[0].trim()
}
function lockedFor(ip) {
  const f = failures.get(ip)
  if (!f || Date.now() - f.first > WINDOW) { failures.delete(ip); return 0 }
  return f.count >= 8 ? Math.ceil((f.first + WINDOW - Date.now()) / 1000) : 0
}
function fail(ip) {
  const f = failures.get(ip)
  if (!f || Date.now() - f.first > WINDOW) failures.set(ip, { first: Date.now(), count: 1 })
  else f.count++
}

function readJson(req, limit = 4096) {
  return new Promise((done) => {
    let body = ''
    req.on('data', (b) => { body += b; if (body.length > limit) req.destroy() })
    req.on('end', () => { try { done(JSON.parse(body)) } catch { done({}) } })
    req.on('error', () => done({}))
  })
}

async function auth(req, res) {
  const route = req.url.split('?')[0]
  if (route === '/auth/me' && req.method === 'GET') {
    return authorised(req) ? json(res, 200, { user: USER, open: !PASSWORD }) : json(res, 401, { detail: 'not signed in' })
  }
  if (route === '/auth/logout' && req.method === 'POST') {
    return json(res, 200, { ok: true }, { 'Set-Cookie': cookie(req, '', 0) })
  }
  if (route === '/auth/login' && req.method === 'POST') {
    const ip = clientIp(req)
    const wait = lockedFor(ip)
    if (wait) return json(res, 429, { detail: 'too many attempts', retryAfter: wait }, { 'Retry-After': String(wait) })
    const { user, password, remember } = await readJson(req)
    if (PASSWORD && !checkLogin(user, password)) {
      fail(ip)
      return json(res, 401, { detail: 'wrong user name or password' })
    }
    failures.delete(ip)
    const s = makeSession(USER, !!remember)
    return json(res, 200, { user: USER }, { 'Set-Cookie': cookie(req, s.value, s.maxAge) })
  }
  json(res, 404, { detail: 'not found' })
}

function forward(req, res) {
  if (!apiUp) return json(res, 503, { detail: `الخادم يبدأ، أعد المحاولة بعد قليل (${apiNote})` }, { 'Retry-After': '5' })
  const headers = { ...req.headers }
  delete headers.authorization
  const up = http.request({ ...target(), path: req.url, method: req.method, headers }, (r) => {
    res.writeHead(r.statusCode, r.headers)
    r.pipe(res)
  })
  up.on('error', () => res.headersSent ? res.destroy() : json(res, 502, { detail: 'تعذّر الوصول إلى الخادم' }))
  req.pipe(up)
}

const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.ico': 'image/x-icon', '.json': 'application/json', '.woff2': 'font/woff2', '.txt': 'text/plain' }

function serveStatic(req, res) {
  const rel = decodeURIComponent(new URL(req.url, 'http://x').pathname)
  let file = path.join(DIST, rel)
  if (!file.startsWith(DIST + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
    file = path.join(DIST, 'index.html')   // the UI's routes (/runs/…) are client-side
  }
  if (!fs.existsSync(file)) return json(res, 500, { detail: 'web/dist is missing: run npm install' })
  const hashed = rel.startsWith('/assets/')
  res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream',
    'Cache-Control': hashed ? 'public, max-age=31536000, immutable' : 'no-cache' })
  fs.createReadStream(file).pipe(res)
}

http.createServer((req, res) => {
  if (req.url === '/healthz') return json(res, 200, { ok: true, api: apiUp ? 'up' : apiNote })
  if (req.url.startsWith('/auth/')) return auth(req, res)
  if (req.url.startsWith('/api/')) {
    // no WWW-Authenticate: the UI shows its own sign-in page instead of the browser's pop-up
    return authorised(req) ? forward(req, res) : json(res, 401, { detail: 'كلمة المرور مطلوبة' })
  }
  serveStatic(req, res)
// HOST: the local launcher (scripts/local.js) sets 127.0.0.1, so the app, which has no password there, stays off the network
}).listen(PORT, process.env.HOST || undefined, () => {
  console.log(`[server] http://localhost:${PORT} · data in ${DATA}${PASSWORD ? '' : ' · no password (APP_PASSWORD unset)'}`)
  watch()
})
