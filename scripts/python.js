// Python for the API and the collector, inside the app folder: .venv, built by uv with its own CPython when the
// host has no suitable one. Nothing is installed system-wide, so it works on managed hosting without root.
//   node scripts/python.js          set up (skipped when .venv already imports everything)
const { spawnSync } = require('child_process')
const fs = require('fs')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const TOOLS = path.join(ROOT, '.tools')
const VENV_PY = path.join(ROOT, '.venv', 'bin', 'python')
const UV_VERSION = '0.13.1'
const PYTHON = '3.12'
const CHECK = 'import duckdb, fastapi, uvicorn, osmium, phonenumbers, requests, pyarrow'

function sh(cmd, args, opts = {}) {
  console.log(`[python] $ ${path.basename(cmd)} ${args.join(' ')}`)
  const r = spawnSync(cmd, args, { stdio: 'inherit', cwd: ROOT, ...opts })
  if (r.status !== 0) throw new Error(`${path.basename(cmd)} exited with ${r.status ?? r.error}`)
}

// why .venv can't run the app (null when it can): missing, or the import check's last line of error
function problem() {
  if (!fs.existsSync(VENV_PY)) return fs.existsSync(path.join(ROOT, '.venv')) ? '.venv/bin/python is missing or a broken link' : 'no .venv yet'
  const r = spawnSync(VENV_PY, ['-c', CHECK], { encoding: 'utf8' })
  if (r.status === 0) return null
  return (r.error && String(r.error)) || (r.stderr || '').trim().split('\n').pop() || `exited with ${r.status}`
}

function ready() {
  return problem() === null
}

function uv() {
  const target = {
    'linux-x64': 'x86_64-unknown-linux-gnu', 'linux-arm64': 'aarch64-unknown-linux-gnu',
    'darwin-x64': 'x86_64-apple-darwin', 'darwin-arm64': 'aarch64-apple-darwin',
  }[`${process.platform}-${process.arch}`]
  if (!target) throw new Error(`no uv build for ${process.platform}-${process.arch}`)
  const bin = path.join(TOOLS, `uv-${target}`, 'uv')
  if (!fs.existsSync(bin)) {
    fs.mkdirSync(TOOLS, { recursive: true })
    const tgz = path.join(TOOLS, 'uv.tar.gz')
    sh('curl', ['-fsSL', '--retry', '3', '-o', tgz, `https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-${target}.tar.gz`])
    sh('tar', ['-xzf', tgz, '-C', TOOLS])
    fs.rmSync(tgz)
  }
  return bin
}

function ensure() {
  if (ready()) {
    console.log('[python] .venv is ready')
    return
  }
  const bin = uv()
  // the interpreter and the cache stay in the app folder; the cache goes once the packages are copied in
  const env = { ...process.env, UV_PYTHON_INSTALL_DIR: path.join(TOOLS, 'python'), UV_CACHE_DIR: path.join(TOOLS, 'cache'),
    UV_LINK_MODE: 'copy', UV_NO_PROGRESS: '1',
    // hosting accounts cap processes and threads (CloudLinux LVE), and uv would start one thread per server core
    UV_CONCURRENT_DOWNLOADS: '4', UV_CONCURRENT_INSTALLS: '2', UV_CONCURRENT_BUILDS: '1', RAYON_NUM_THREADS: '2', TOKIO_WORKER_THREADS: '2' }
  sh(bin, ['venv', '--clear', '--python', PYTHON, path.join(ROOT, '.venv')], { env })
  sh(bin, ['pip', 'install', '--python', VENV_PY, '-r', path.join(ROOT, 'requirements.txt')], { env })
  fs.rmSync(path.join(TOOLS, 'cache'), { recursive: true, force: true })
  const left = problem()
  if (left) throw new Error(`.venv was built but cannot run the app: ${left}`)
  console.log('[python] .venv is ready')
}

module.exports = { ensure, ready, problem, VENV_PY }

if (require.main === module) {
  try { ensure() } catch (e) {
    console.error(`[python] setup failed: ${e.message}`)   // server.js shows this line at /healthz
    process.exit(1)
  }
}
