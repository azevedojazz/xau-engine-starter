#!/usr/bin/env bash
# Wrapper fino do smoke (critério 41). Chaves: XAU_READ_KEY / XAU_VERDICTS_KEY.
# URL: --base-url ou env XAU_API_URL.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
exec uv run python scripts/smoke.py "$@"
