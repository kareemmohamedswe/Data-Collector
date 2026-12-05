// Runs Leads Collector on this computer. The start files at the top of the repo (Start-Windows.bat, Start-Mac.command,
// Start-Linux.sh) find or download Node.js and call this, which:
//   1. installs the UI's packages and builds it, when missing or older than the code (a fresh download, a git pull),
//   2. sets up Python with its packages (scripts/python.js; minutes on the first start only),
//   3. starts server.js on 127.0.0.1, with no password, so nothing outside this computer can reach it,
//   4. opens the browser once the app answers. Ctrl+C, or closing the window, stops it.
// Runs and downloads stay in data/ next to this folder (LC_DATA_DIR moves them).
const { spawn, spawnSync } = require('child_process')
const fs = require('fs')
const http = require('http')
const net = require('net')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const WEB = path.join(ROOT, 'web')
const WIN = process.platform === 'win32'

function say(en, ar) {
  console.log(`\n» ${en}${ar ? `\n  ${ar}` : ''}`)
}

// the npm that came with this Node: the downloaded one in .tools/node is not on PATH
function npm(args) {
  const dir = path.dirname(process.execPath)
  const cli = [path.join(dir, 'node_modules', 'npm', 'bin', 'npm-cli.js'),
    path.join(dir, '..', 'lib', 'node_modules', 'npm', 'bin', 'npm-cli.js')].find((p) => fs.existsSync(p))
  const env = { ...process.env, PATH: `${dir}${path.delimiter}${process.env.PATH || ''}` }
  const r = cli
    ? spawnSync(process.execPath, [cli, ...args], { stdio: 'inherit', cwd: ROOT, env })
    : spawnSync(WIN ? 'npm.cmd' : 'npm', args, { stdio: 'inherit', cwd: ROOT, env, shell: WIN })
  if (r.status !== 0) throw new Error(`npm ${args.join(' ')} failed (${r.status ?? r.error})`)
}

const mtime = (p) => { try { return fs.statSync(p).mtimeMs } catch { return 0 } }

// the newest file under these paths
function newest(...paths) {
  let t = 0
  const walk = (p) => {
    let st
    try { st = fs.statSync(p) } catch { return }
    if (!st.isDirectory()) { t = Math.max(t, st.mtimeMs); return }
    for (const f of fs.readdirSync(p)) if (f !== 'node_modules' && f !== 'dist') walk(path.join(p, f))
  }
  paths.forEach(walk)
  return t
}

function get(port, p) {
  return new Promise((done) => {
    const r = http.get({ host: '127.0.0.1', port, path: p, timeout: 1500 }, (res) => {
      let b = ''
      res.on('data', (c) => { b += c })
      res.on('end', () => { try { done(JSON.parse(b)) } catch { done(null) } })
    })
    r.on('timeout', () => r.destroy())
    r.on('error', () => done(null))
  })
}

function free(port) {
  return new Promise((done) => {
    const s = net.createServer().once('error', () => done(false))
    s.listen(port, '127.0.0.1', () => s.close(() => done(true)))
  })
}

function openBrowser(url) {
  if (process.env.LC_OPEN === '0') return   // LC_OPEN=0: start without opening a browser
  const [cmd, args, opts] = WIN ? ['cmd', ['/c', 'start', '""', url], { windowsVerbatimArguments: true }]
    : process.platform === 'darwin' ? ['open', [url], {}] : ['xdg-open', [url], {}]
  try {
    spawn(cmd, args, { stdio: 'ignore', detached: true, ...opts }).on('error', () => {}).unref()
  } catch { /* no browser to open: the address is printed */ }
}

async function main() {
  console.log('Leads Collector')

  if (mtime(path.join(WEB, 'node_modules', '.package-lock.json'))
      < Math.max(mtime(path.join(WEB, 'package.json')), mtime(path.join(WEB, 'package-lock.json')))) {
    say('Installing the interface packages…', 'تثبيت حزم الواجهة…')
    npm(['--prefix', 'web', 'install', '--include=dev', '--no-audit', '--no-fund'])
  }
  if (mtime(path.join(WEB, 'dist', 'index.html'))
      < newest(path.join(WEB, 'src'), path.join(WEB, 'public'), path.join(WEB, 'index.html'),
        path.join(WEB, 'vite.config.js'), path.join(WEB, 'package.json'))) {
    say('Building the interface…', 'بناء الواجهة…')
    npm(['--prefix', 'web', 'run', 'build'])
  }

  const python = require('./python')
  if (!python.ready()) say('Setting up Python (first start only, a few minutes)…', 'تجهيز بايثون (أول تشغيل فقط، بضع دقائق)…')
  python.ensure()

  // a copy already running from this folder: open it rather than start another
  const first = Number(process.env.PORT) || 3000
  let port = 0
  for (let p = first; p < first + 50 && !port; p++) {
    const h = await get(p, '/healthz')
    if (h && 'api' in h) {
      say(`Already running: http://127.0.0.1:${p}`, 'التطبيق يعمل بالفعل')
      openBrowser(`http://127.0.0.1:${p}`)
      return
    }
    if (await free(p)) port = p
  }
  if (!port) throw new Error(`ports ${first}–${first + 49} are all taken`)

  // no copy answered on these ports, so a lock left in the data folder is from one that was killed
  // (a closed window on Windows); its pid may belong to another program by now
  fs.rmSync(path.join(process.env.LC_DATA_DIR ? path.resolve(process.env.LC_DATA_DIR) : path.join(ROOT, 'data'), 'api.owner'), { force: true })

  const url = `http://127.0.0.1:${port}`
  const env = { ...process.env, PORT: String(port), HOST: '127.0.0.1' }
  delete env.NODE_ENV   // production would ask for a password and keep the data in the home folder
  delete env.APP_PASSWORD
  const server = spawn(process.execPath, [path.join(ROOT, 'server.js')], { cwd: ROOT, stdio: 'inherit', env })
  server.on('exit', (code) => process.exit(code ?? 0))
  process.on('SIGINT', () => {})   // Ctrl+C reaches the server too: wait for it to stop its API, then leave
  process.on('SIGTERM', () => server.kill('SIGTERM'))

  for (let i = 0; i < 240; i++) {   // the API is up in seconds once Python is ready; open anyway after 2 minutes
    const h = await get(port, '/healthz')
    if (h && h.api === 'up') break
    await new Promise((r) => setTimeout(r, 500))
  }
  openBrowser(url)
  say(`Running at ${url} — keep this window open. Close it or press Ctrl+C to stop.`,
    `يعمل على ${url} — اترك هذه النافذة مفتوحة، وأغلقها أو اضغط Ctrl+C للإيقاف.`)
}

main().catch((e) => {
  console.error(`\nCould not start: ${e.message}\nتعذّر التشغيل، راجع الرسائل أعلاه.`)
  process.exit(1)
})
