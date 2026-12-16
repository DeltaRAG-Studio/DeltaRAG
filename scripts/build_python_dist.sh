#!/usr/bin/env bash
# Reuse the already built Studio. Never package a dirty workspace or node_modules.
set -euo pipefail
out=$1
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
test -s frontend/dist/index.html
mkdir "$stage/source"
git archive HEAD | tar -x -C "$stage/source"
cp -R frontend/dist/. "$stage/source/src/deltarag/studio/"
uv build --no-sources --out-dir "$stage/packages" "$stage/source"
mkdir "$out"
mv "$stage/packages/"*.whl "$stage/packages/"*.tar.gz "$out/"
