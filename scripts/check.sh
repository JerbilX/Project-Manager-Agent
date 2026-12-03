#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "[check] Running repository verification..."

while IFS= read -r -d '' sh_file; do
    bash -n "$sh_file"
done < <(find "$REPO_ROOT" -name "*.sh" -not -path "*/.git/*" -print0)

PYTHONPATH=src python3 -m unittest discover -s tests -v

echo "[check] All checks passed."
