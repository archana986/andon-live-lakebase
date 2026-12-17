#!/usr/bin/env bash
# Scan the files a public export would publish for private values.
#
#   scripts/scan_private.sh            exit 0 when clean, 1 with one line per hit
#
# Scanned: every tracked file (git ls-files) minus the paths in .publicignore.
# Looked for: CLI profile names, workspace hosts, customer and personal names, emails,
# 15-16 digit ids, and UUIDs that are not obvious fakes (00000000-..., 11111111-..., 0000-0000 groups).
# Run it before the public push and in the PR dry-run workflow (F3).
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Tracked files, minus the .publicignore entries (a trailing slash means "everything under this folder").
files=()
while IFS= read -r f; do
  skip=0
  while IFS= read -r pat; do
    [ -z "$pat" ] && continue
    case "$pat" in
      \#*) continue ;;
      */) case "$f" in "$pat"*) skip=1 ;; esac ;;
      *)  [ "$f" = "$pat" ] && skip=1 ;;
    esac
  done < .publicignore
  [ "$skip" -eq 0 ] && files+=("$f")
done < <(git ls-files)

[ "${#files[@]}" -eq 0 ] && { echo "scan_private: no files to scan"; exit 0; }

# The scanner itself is excluded: its patterns would match it.
python3 - "${files[@]}" <<'PY'
import re
import sys
from pathlib import Path

PATTERNS = [
    (r"adb-[0-9]{10,}", "workspace host id"),
    (r"azuredatabricks\.net|databricksapps\.com|cloud\.databricks\.com/", "workspace host"),
    (r"@databricks\.com", "work email"),
    (r"azure-aiquery|akrishn|archana", "personal or CLI profile name"),
    (r"(?<![0-9])[0-9]{15,16}(?![0-9])", "15-16 digit id"),
]
UUID = re.compile(r"\b([0-9a-f]{8})-([0-9a-f]{4})-([0-9a-f]{4})-([0-9a-f]{4})-([0-9a-f]{12})\b")
SELF = "scripts/scan_private.sh"

def fake_uuid(m):
    """Obvious fakes: the first group is one repeated character (00000000, 11111111, ...), or groups 2-4 are all zeros."""
    first_group_repeats = len(set(m.group(1))) == 1
    zero_middle = m.group(2) == m.group(3) == m.group(4) == "0000"
    return first_group_repeats or zero_middle

hits = []
for name in sys.argv[1:]:
    if name == SELF:
        continue
    p = Path(name)
    if not p.is_file():
        continue
    try:
        text = p.read_text()
    except UnicodeDecodeError:
        continue
    for i, line in enumerate(text.splitlines(), 1):
        for pat, label in PATTERNS:
            if re.search(pat, line, re.I if label.startswith("personal") else 0):
                hits.append(f"{name}:{i}: {label}")
        for m in UUID.finditer(line):
            if not fake_uuid(m):
                hits.append(f"{name}:{i}: uuid")

for h in hits:
    print(h)
print(f"scan_private: {len(hits)} hit(s) in {len(sys.argv) - 1} file(s)")
sys.exit(1 if hits else 0)
PY
