#!/usr/bin/env python
"""Diagnose a GitHub Actions `startup_failure` for this repository.

Atlas AI's repository is private, so run diagnostics are not readable
anonymously. This script asks GitHub the questions that distinguish the
possible causes, and prints what each answer means. Run it yourself so the
token stays with you:

    # PowerShell
    $env:GITHUB_TOKEN = "<a token with repo + actions:read>"
    .venv/Scripts/python.exe scripts/diagnose_actions.py 35492602927

A fine-grained token needs, for this repository: Metadata read, Actions
read, Contents read, and Administration read (the last only for the
Actions-permissions check; the script degrades gracefully without it).

The script is read-only: every call is a GET.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

OWNER = "AbderrhmanAbdellatif"
REPO = "Atlas-AI"
API = "https://api.github.com"


def get(path: str, token: str) -> tuple[int, object]:
    request = urllib.request.Request(
        f"{API}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "atlas-ai-ci-diagnostics",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except Exception:
            return error.code, {"message": error.reason}
    except Exception as error:  # noqa: BLE001 - diagnostics must not crash
        return 0, {"message": f"{type(error).__name__}: {error}"}


def show(title: str, status: int, payload: object, keys: tuple[str, ...] = ()) -> None:
    print(f"\n--- {title}  (HTTP {status})")
    if isinstance(payload, dict):
        if keys:
            for key in keys:
                if key in payload:
                    print(f"    {key}: {payload[key]}")
        if "message" in payload and status >= 400:
            print(f"    message: {payload['message']}")
    elif isinstance(payload, list):
        print(f"    {len(payload)} entries")


def main() -> int:
    token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    if not token:
        print("Set GITHUB_TOKEN (or GH_TOKEN) first; see this file's docstring.")
        return 2

    run_id = sys.argv[1] if len(sys.argv) > 1 else None
    base = f"/repos/{OWNER}/{REPO}"

    status, payload = get(base, token)
    show("repository", status, payload, ("full_name", "private", "visibility", "default_branch"))
    if status == 401:
        print("\n    The token is invalid or expired - nothing else can be checked.")
        return 1
    if status == 404:
        print("\n    404 with a token means the token cannot see this repository:")
        print("    wrong account, or the fine-grained token does not list it.")
        return 1

    # Cause 1: Actions disabled for the repository.
    status, payload = get(f"{base}/actions/permissions", token)
    show("actions permissions", status, payload, ("enabled", "allowed_actions"))
    if isinstance(payload, dict) and payload.get("enabled") is False:
        print("\n    >>> CAUSE FOUND: Actions is DISABLED for this repository.")
        print("        Settings -> Actions -> General -> Allow all actions.")

    # Cause 2: an allow-list blocking actions/checkout etc.
    if isinstance(payload, dict) and payload.get("allowed_actions") == "selected":
        status_sel, selected = get(f"{base}/actions/permissions/selected-actions", token)
        show("allowed actions list", status_sel, selected)
        print("    >>> Check that actions/checkout@v4, actions/setup-python@v5")
        print("        and actions/upload-artifact@v4 are permitted.")

    # Cause 3: the run's own reported failure.
    if run_id:
        status, payload = get(f"{base}/actions/runs/{run_id}", token)
        show(
            f"run {run_id}",
            status,
            payload,
            ("status", "conclusion", "event", "head_branch", "head_sha", "path", "created_at"),
        )

        status, payload = get(f"{base}/actions/runs/{run_id}/jobs", token)
        if isinstance(payload, dict):
            jobs = payload.get("jobs", [])
            print(f"    jobs reported: {len(jobs)}")
            for job in jobs:
                print(f"      {job.get('name')}: {job.get('conclusion')}")
            if not jobs:
                print("    >>> Zero jobs is consistent with startup_failure: the run")
                print("        never got as far as creating them.")

        # The annotation is where GitHub states the startup reason.
        status, payload = get(f"{base}/check-runs/{run_id}/annotations", token)
        show("annotations", status, payload)
        status, payload = get(f"{base}/actions/runs/{run_id}/timing", token)
        show("timing", status, payload, ("billable", "run_duration_ms"))

    # Cause 4: billing. A private repository with no included minutes left,
    # or no payment method, produces startup_failure with zero jobs.
    status, payload = get(f"/users/{OWNER}/settings/billing/actions", token)
    show(
        "actions billing",
        status,
        payload,
        ("total_minutes_used", "included_minutes", "total_paid_minutes_used"),
    )
    if isinstance(payload, dict) and "included_minutes" in payload:
        used = payload.get("total_minutes_used", 0)
        included = payload.get("included_minutes", 0)
        if included and used >= included:
            print("\n    >>> LIKELY CAUSE: included Actions minutes are exhausted.")
            print("        A private repository then fails at startup with zero jobs.")

    # Cause 5: the workflow file GitHub sees on the branch.
    status, payload = get(f"{base}/actions/workflows", token)
    if isinstance(payload, dict):
        print("\n--- workflows GitHub knows about")
        for workflow in payload.get("workflows", []):
            print(f"    {workflow.get('path')}: state={workflow.get('state')}")
            if workflow.get("state") == "disabled_manually":
                print("    >>> CAUSE FOUND: this workflow was disabled in the UI.")

    print("\nDone. Paste this output back for interpretation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
