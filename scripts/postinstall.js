// `npm install` at the root is the whole deploy (Hostinger runs it): build the UI into web/dist, then set up Python.
// NODE_ENV=production on the host makes npm skip devDependencies, and Vite is one, hence --include=dev.
const { spawnSync } = require('child_process')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'

function sh(args) {
  console.log(`[postinstall] $ npm ${args.join(' ')}`)
  // Node refuses to start a .cmd without a shell on Windows (since 20.12 / 18.20)
  const r = spawnSync(npm, args, { stdio: 'inherit', cwd: ROOT, shell: process.platform === 'win32' })
  if (r.status !== 0) process.exit(r.status || 1)
}

sh(['--prefix', 'web', 'install', '--include=dev', '--no-audit', '--no-fund'])
sh(['--prefix', 'web', 'run', 'build'])
// Python is not fatal here: server.js sets it up on start when this didn't, and says why at /healthz
try { require('./python').ensure() } catch (e) { console.warn(`[postinstall] Python setup failed, server.js will retry on start: ${e.message}`) }
