"""Print the text output of a finished notebook run, for evidence files.

Usage:
  databricks jobs export-run <task_run_id> --views-to-export ALL -o json \
    | python scripts/export_run_log.py

UUIDs (for example service principal client IDs) are replaced with <uuid>.
"""
import base64
import json
import re
import sys
import urllib.parse

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def outputs(export):
    for view in export.get("views", []):
        m = re.search(r"__DATABRICKS_NOTEBOOK_MODEL = '([^']*)'", view["content"])
        if not m:
            continue
        model = json.loads(urllib.parse.unquote(base64.b64decode(m.group(1)).decode()))
        for cmd in model.get("commands", []):
            results = cmd.get("results") or {}
            for item in results.get("data") or []:
                if item.get("name") == "stdout" or item.get("type") == "ansi":
                    text = item.get("data", "")
                    if "pip's dependency resolver" in text:
                        continue
                    yield text.rstrip()


def main():
    for text in outputs(json.load(sys.stdin)):
        print(UUID.sub("<uuid>", text))


if __name__ == "__main__":
    main()
