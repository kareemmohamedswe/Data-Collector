#!/bin/sh
# Start-Mac.command and Start-Linux.sh run this: it uses the Node.js on this computer when it is recent enough
# (20.19+ or 22.12+, what the interface's build tool needs), otherwise downloads one into .tools/node, then hands
# over to scripts/local.js.
set -e
cd "$(dirname "$0")/.."
NODE_VER=v24.11.1
recent() {
  "$1" -e "const [a,b]=process.versions.node.split('.').map(Number);process.exit(a>22||(a===22&&b>=12)||(a===20&&b>=19)?0:1)" 2>/dev/null
}
if [ -x .tools/node/bin/node ]; then
  NODE=.tools/node/bin/node
elif command -v node >/dev/null 2>&1 && recent node; then
  NODE=node
else
  case "$(uname -s)" in Darwin) OS=darwin ;; Linux) OS=linux ;; *) echo "Unsupported system: $(uname -s)"; exit 1 ;; esac
  case "$(uname -m)" in x86_64|amd64) ARCH=x64 ;; arm64|aarch64) ARCH=arm64 ;; *) echo "Unsupported processor: $(uname -m)"; exit 1 ;; esac
  echo "Downloading Node.js $NODE_VER (first start only)…"
  echo "تنزيل Node.js (أول تشغيل فقط)…"
  mkdir -p .tools
  curl -fL --retry 3 -o .tools/node.tar.gz "https://nodejs.org/dist/$NODE_VER/node-$NODE_VER-$OS-$ARCH.tar.gz"
  tar -xzf .tools/node.tar.gz -C .tools
  rm -f .tools/node.tar.gz
  rm -rf .tools/node
  mv ".tools/node-$NODE_VER-$OS-$ARCH" .tools/node
  NODE=.tools/node/bin/node
fi
exec "$NODE" scripts/local.js
