"""Read and preserve GitHub Actions evidence for the exact submitted SHA."""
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
credential = subprocess.run(["git", "-c", "credential.interactive=never", "credential", "fill"], cwd=ROOT,
    env=env, input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, timeout=30)
fields = dict(line.split("=", 1) for line in credential.stdout.splitlines() if "=" in line)
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or fields.get("password")
assert token, "GitHub authentication unavailable"

def request(path, binary=False):
    url = "https://api.github.com/repos/" + REPO + path
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "Authorization": "Bearer " + token, "User-Agent": "Atlas-Independent-QA"})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read()
            return raw if binary else json.loads(raw)
    except urllib.error.HTTPError as exc:
        return {"http_error": exc.code, "message": "GitHub request failed"}

runs = request("/actions/runs?head_sha=" + SHA)
summary = []
for run in runs.get("workflow_runs", []):
    assert run["head_sha"] == SHA
    run_id = run["id"]
    jobs = request(f"/actions/runs/{run_id}/jobs?per_page=100")
    (OUT / f"ci-run-{run_id}.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
    (OUT / f"ci-jobs-{run_id}.json").write_text(json.dumps(jobs, indent=2), encoding="utf-8")
    brief = {k: run.get(k) for k in ["id", "head_sha", "status", "conclusion", "html_url", "event"]}
    brief["jobs"] = [{"id": job["id"], "name": job["name"], "status": job["status"], "conclusion": job["conclusion"],
                       "steps": [{k: step.get(k) for k in ["name", "status", "conclusion"]} for step in job.get("steps", [])]}
                      for job in jobs.get("jobs", [])]
    if run["status"] == "completed":
        for job in jobs.get("jobs", []):
            target = OUT / f"ci-job-{job['id']}.log"
            if not target.exists():
                data = request(f"/actions/jobs/{job['id']}/logs", binary=True)
                if isinstance(data, bytes):
                    target.write_bytes(data)
        artifacts = request(f"/actions/runs/{run_id}/artifacts")
        (OUT / f"ci-artifacts-{run_id}.json").write_text(json.dumps(artifacts, indent=2))
        for artifact in artifacts.get("artifacts", []):
            target = OUT / f"ci-artifact-{artifact['id']}.zip"
            if not target.exists():
                data = request(f"/actions/artifacts/{artifact['id']}/zip", binary=True)
                if isinstance(data, bytes):
                    target.write_bytes(data)
    summary.append(brief)
(OUT / "ci-status.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps(summary))
