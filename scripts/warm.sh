#!/usr/bin/env bash
# Wake both Lakebase computes (dev and production) so nothing is cold before a live demo.
# Dev suspends after 5 minutes idle; run this about 15 minutes before a live demo and again just before.
set -euo pipefail
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/reset-demo.sh" --warm "$@"
