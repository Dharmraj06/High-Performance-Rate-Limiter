#!/usr/bin/env bash
# Creates .venv with the pinned Python packages and downloads the vegeta load
# tester. Needs no sudo, and keeps caches and downloads inside the project.
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p .scratch/tmp .scratch/pip-cache .tools
export TMPDIR="$PWD/.scratch/tmp" PIP_CACHE_DIR="$PWD/.scratch/pip-cache"
export PIP_DISABLE_PIP_VERSION_CHECK=1

if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  # --without-pip: Debian and Ubuntu ship Python without ensurepip.
  python3 -m venv --without-pip .venv
  curl -fsS --max-time 60 https://bootstrap.pypa.io/get-pip.py -o .scratch/get-pip.py
  .venv/bin/python .scratch/get-pip.py -q
fi
.venv/bin/python -m pip install -q -r requirements.lock
.venv/bin/python -m pip check

VEGETA_VERSION=12.13.0
VEGETA_SHA256=e8759ce45c14e18374bdccd3ba6068197bc3a9f9b7e484db3837f701b9d12e61   # linux_amd64
if [ ! -x .tools/vegeta ]; then
  if [ "$(uname -sm)" = "Linux x86_64" ]; then
    archive=.scratch/vegeta.tar.gz
    curl -fsSL --max-time 120 -o "$archive" \
      "https://github.com/tsenart/vegeta/releases/download/v${VEGETA_VERSION}/vegeta_${VEGETA_VERSION}_linux_amd64.tar.gz"
    echo "$VEGETA_SHA256  $archive" | sha256sum --check --quiet
    tar -xzf "$archive" -C .tools vegeta
  else
    echo "Note: vegeta was not installed (only linux_amd64 is pinned). Load tests need it."
  fi
fi
echo "Setup complete."
