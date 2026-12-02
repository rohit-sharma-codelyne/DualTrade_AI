#!/usr/bin/env bash
# Runs all automated suites. Usage: deploy/run_tests.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
(cd "$ROOT/backend" && python -m pytest -q)
(cd "$ROOT" && python -m pytest worker/tests -q -o asyncio_mode=auto)
(cd "$ROOT/frontend" && npx tsc --noEmit && npx next build)
