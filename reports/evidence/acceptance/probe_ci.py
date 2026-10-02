"""Read-only GitHub access probe. Never writes credentials to output or disk."""
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
REPO = "AbderrhmanAbdellatif/Atlas-AI"
SHA = "9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4"
env = os.environ.copy()
env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
result = {"repository": REPO, "commit": SHA, "source": "environment" if token else None}
if not token:
    try:
        proc = subprocess.run(["git", "-c", "credential.interactive=never", "credential", "fill"],
            cwd=ROOT, env=env, input="protocol=https\nhost=github.com\n\n", capture_output=True,
            text=True, timeout=30)
        entries = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
        token = entries.get("password")
        result["credential_helper_exit"] = proc.returncode
        result["source"] = "git_credential_helper" if token else None
    except subprocess.TimeoutExpired:
        result["credential_helper_status"] = "timeout; no interactive login requested"
result["credential_available"] = bool(token)

def get(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Atlas-Independent-QA"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request("https://api.github.com/repos/" + REPO + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return {"http_status": response.status, "data": json.load(response)}
    except urllib.error.HTTPError as exc:
        return {"http_status": exc.code, "message": json.loads(exc.read()).get("message")}
    except urllib.error.URLError as exc:
        return {"error": type(exc).__name__, "reason": "Network request failed"}

for key, path in [("repository_access", ""), ("commit_access", "/commits/" + SHA),
                  ("workflow_access", "/actions/workflows/ci.yml"),
                  ("commit_runs", "/actions/runs?head_sha=" + SHA)]:
    response = get(path)
    data = response.pop("data", None)
    if data is not None:
        if key == "repository_access":
            response.update(full_name=data.get("full_name"), permissions=data.get("permissions"), default_branch=data.get("default_branch"))
        elif key == "commit_access":
            response.update(sha=data.get("sha"))
        elif key == "workflow_access":
            response.update(id=data.get("id"), state=data.get("state"), path=data.get("path"))
        else:
            response.update(total_count=data.get("total_count"), runs=[{k: run.get(k) for k in ["id", "head_sha", "head_branch", "status", "conclusion", "html_url", "event"]} for run in data.get("workflow_runs", [])])
    result[key] = response
(OUT / "ci-access.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
