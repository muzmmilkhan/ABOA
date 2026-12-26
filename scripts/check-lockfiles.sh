#!/usr/bin/env bash
# Fail if a lockfile records a package registry other than the public ones.
# Lockfiles must be buildable anywhere (CI runners, containers) and must not leak internal
# mirror hostnames. Use `make lock` to relock Python deps against public PyPI.
set -euo pipefail

cd "$(dirname "$0")/.."

allowed='^https://(pypi\.org|files\.pythonhosted\.org|registry\.npmjs\.org)$'
# Only fields that record where packages are downloaded from (not e.g. npm "funding" links).
hosts=$(
  {
    grep -oE '(registry|url) = "https://[^/"]+' uv.lock | grep -oE 'https://[^/"]+'
    grep -oE '"resolved": "https://[^/"]+' apps/web/package-lock.json | grep -oE 'https://[^/"]+'
  } | sort -u
)
bad=$(printf '%s\n' "$hosts" | grep -vE "$allowed" || true)

if [ -n "$bad" ]; then
  echo "Lockfiles reference non-public registries:"
  printf '  %s\n' $bad
  echo "Fix: 'make lock' for uv.lock; keep npm resolved URLs on registry.npmjs.org."
  exit 1
fi
echo "lockfiles OK (public registries only)"
