import json
import runpy
from pathlib import Path

out = Path(__file__).resolve().parent
api = runpy.run_path(str(out / "ci_status.py"))["request"]
result = {}
for name, path in [
    ("suite", "/check-suites/96106803763"),
    ("checks", "/check-suites/96106803763/check-runs"),
    ("workflows", "/actions/workflows"),
    ("permissions", "/actions/permissions"),
]:
    result[name] = api(path)
for check in result.get("checks", {}).get("check_runs", []):
    result["annotations_" + str(check["id"])] = api(f"/check-runs/{check['id']}/annotations")
(out / "ci-startup-diagnostics.json").write_text(json.dumps(result, indent=2))
print(json.dumps(result))
