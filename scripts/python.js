// Python for the API and the collector: a venv built by uv with its own CPython, so nothing is installed system-wide
// and it works on managed hosting without root.
//   node scripts/python.js          set up (skipped when the venv already runs the app)
//
// Where it lives:
//   - production: ~/leads-python (or LC_PYTHON_DIR). Hostinger builds each deploy and copies it into a new
//     hbuilds/versions/<id> folder, and that copy drops the executable bit, so uv and python built inside the app
//     folder fail with EACCES. Outside it, the venv keeps its permissions and is reused by every later deploy.
//   - otherwise: .venv and .tools in the project, as `npm run api` expects.
const { spawnSync } = require('child_process')
const crypto = require('crypto')
const fs = require('fs')
const os = require('os')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const BASE = path.resolve(process.env.LC_PYTHON_DIR
  || (process.env.NODE_ENV === 'production' ? path.join(os.homedir(), 'leads-python') : ROOT))
const TOOLS = path.join(BASE, '.tools')
const VENV = path.join(BASE, '.venv')
const WIN = process.platform === 'win32'
const VENV_PY = WIN ? path.join(VENV, 'Scripts', 'python.exe') : path.join(VENV, 'bin', 'python')
const STAMP = path.join(VENV, '.requirements-sha256')   // the requirements.txt the venv was last installed from
const REQUIREMENTS = path.join(ROOT, 'requirements.txt')
const UV_VERSION = '0.13.1'
const PYTHON = '3.12'
const CHECK = 'import duckdb, fastapi, uvicorn, osmium, phonenumbers, requests'

function sh(cmd, args, opts = {}) {
  console.log(`[python] $ ${path.basename(cmd)} ${args.join(' ')}`)
  const r = spawnSync(cmd, args, { stdio: 'inherit', cwd: ROOT, ...opts })
  if (r.status !== 0) throw new Error(`${path.basename(cmd)} exited with ${r.status ?? r.error}`)
}

function wanted() {
  return crypto.createHash('sha256').update(fs.readFileSync(REQUIREMENTS)).digest('hex')
}

// why the interpreter can't run the app's imports (null when it can)
function broken() {
  if (!fs.existsSync(VENV_PY)) return fs.existsSync(VENV) ? `${VENV_PY} is missing or a broken link` : `no venv yet in ${BASE}`
  const r = spawnSync(VENV_PY, ['-c', CHECK], { encoding: 'utf8' })
  if (r.status === 0) return null
  return (r.error && String(r.error)) || (r.stderr || '').trim().split('\n').pop() || `exited with ${r.status}`
}

// why the venv can't run the app as it is now (null when it can)
function problem() {
  const why = broken()
  if (why) return why
  if (fs.existsSync(STAMP) && fs.readFileSync(STAMP, 'utf8').trim() !== wanted()) return 'requirements.txt changed'
  return null
}

function ready() {
  return problem() === null
}

function uv() {
  const target = {
    'linux-x64': 'x86_64-unknown-linux-gnu', 'linux-arm64': 'aarch64-unknown-linux-gnu',
    'darwin-x64': 'x86_64-apple-darwin', 'darwin-arm64': 'aarch64-apple-darwin',
    'win32-x64': 'x86_64-pc-windows-msvc', 'win32-arm64': 'aarch64-pc-windows-msvc',
  }[`${process.platform}-${process.arch}`]
  if (!target) throw new Error(`no uv build for ${process.platform}-${process.arch}`)
  const dir = path.join(TOOLS, `uv-${target}`)
  const bin = path.join(dir, WIN ? 'uv.exe' : 'uv')
  if (fs.existsSync(bin) && spawnSync(bin, ['--version'], { stdio: 'ignore' }).status !== 0) {
    fs.rmSync(path.dirname(bin), { recursive: true, force: true })   // copied without its executable bit, or damaged
  }
  if (!fs.existsSync(bin)) {
    fs.mkdirSync(TOOLS, { recursive: true })
    // the .tar.gz holds a uv-<target> folder; the Windows .zip holds uv.exe at its top, so it goes into that folder
    // (Windows 10 and later ship curl and a tar that reads zip)
    const file = path.join(TOOLS, WIN ? 'uv.zip' : 'uv.tar.gz')
    sh('curl', ['-fsSL', '--retry', '3', '-o', file, `https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-${target}${WIN ? '.zip' : '.tar.gz'}`])
    fs.mkdirSync(WIN ? dir : TOOLS, { recursive: true })
    sh('tar', ['-xf', file, '-C', WIN ? dir : TOOLS])
    fs.rmSync(file)
  }
  return bin
}

function ensure() {
  const why = problem()
  if (!why) {
    if (!fs.existsSync(STAMP)) fs.writeFileSync(STAMP, wanted())
    console.log(`[python] venv is ready (${VENV})`)
    return
  }
  console.log(`[python] setting up ${VENV}: ${why}`)
  const bin = uv()
  // the interpreter and the cache stay next to the venv; the cache goes once the packages are copied in
  const env = { ...process.env, UV_PYTHON_INSTALL_DIR: path.join(TOOLS, 'python'), UV_CACHE_DIR: path.join(TOOLS, 'cache'),
    UV_LINK_MODE: 'copy', UV_NO_PROGRESS: '1',
    // hosting accounts cap processes and threads (CloudLinux LVE), and uv would start one thread per server core
    UV_CONCURRENT_DOWNLOADS: '4', UV_CONCURRENT_INSTALLS: '2', UV_CONCURRENT_BUILDS: '1', RAYON_NUM_THREADS: '2', TOKIO_WORKER_THREADS: '2' }
  // a working venv is updated in place, so a running app on the old version keeps its interpreter
  if (broken()) sh(bin, ['venv', '--clear', '--python', PYTHON, VENV], { env })
  sh(bin, ['pip', 'install', '--python', VENV_PY, '-r', REQUIREMENTS], { env })
  fs.rmSync(path.join(TOOLS, 'cache'), { recursive: true, force: true })
  const left = broken()
  if (left) throw new Error(`the venv was built but cannot run the app: ${left}`)
  fs.writeFileSync(STAMP, wanted())
  console.log(`[python] venv is ready (${VENV})`)
}

module.exports = { ensure, ready, problem, VENV_PY }

if (require.main === module) {
  try { ensure() } catch (e) {
    console.error(`[python] setup failed: ${e.message}`)   // server.js shows this line at /healthz
    process.exit(1)
  }
}
