#!/usr/bin/env bash
# GitHub-hosted Linux x64 runner. No credentials or OIDC required.
set -euo pipefail
tools=$(mktemp -d)
trap 'rm -rf "$tools"' EXIT
curl --proto '=https' --fail --silent --show-error --location --retry 3 \
  https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz \
  -o "$tools/gitleaks.tar.gz"
echo "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb  $tools/gitleaks.tar.gz" | sha256sum --check
tar -xzf "$tools/gitleaks.tar.gz" -C "$tools" gitleaks
PATH="$tools:$PATH" python scripts/check_pypi.py "$1" "$2"
uvx twine@7.0.0 check --strict "$2/"*.whl "$2/"*.tar.gz
