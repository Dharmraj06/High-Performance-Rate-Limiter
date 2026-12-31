#!/usr/bin/env bash
# Downloads the recorded traffic (121 MB) from the GitHub release into data/raw.
# Only needed to repeat the training or the evaluation.
set -euo pipefail
cd "$(dirname "$0")/.."

URL=https://github.com/Dharmraj06/High-Performance-Rate-Limiter/releases/download/riskgate-v1.0/riskgate-recordings.tar
SHA256=bc31cb80efb9e15623b62a3b8a890b11488204266b6a535e5cba196fe050e920
ARCHIVE=.scratch/riskgate-recordings.tar

if [ -e data/raw ]; then
  echo "Error: data/raw exists already. Nothing was changed." >&2
  exit 1
fi
mkdir -p .scratch
curl -fL --max-time 1800 -o "$ARCHIVE" "$URL"
echo "$SHA256  $ARCHIVE" | sha256sum --check --quiet
tar -xf "$ARCHIVE" data/raw
rm "$ARCHIVE"
echo "The recordings are in data/raw."
