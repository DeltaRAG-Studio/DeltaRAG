#!/usr/bin/env bash
# Use two fresh, non-editable installs with no project paths in the import search path.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$PWD
version=${1#v}
unset PYTHONPATH VIRTUAL_ENV
for file in "$root/dist/deltarag-$version-py3-none-any.whl" "$root/dist/deltarag-$version.tar.gz"; do
  dir="$work/$(basename "$file")"
  python -m venv "$dir/env"
  (
    cd "$dir"
    export PATH="$dir/env/bin:$PATH"
    python -m pip --isolated install --disable-pip-version-check "$file"
    python -m pip check
    HOME="$dir" python -I "$root/scripts/smoke_pypi.py" "$version"
  )
done
