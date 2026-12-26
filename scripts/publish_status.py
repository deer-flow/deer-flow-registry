"""Copy the latest full monitor report into the Pages build without extracting a ZIP."""

import io
import json
import os
import subprocess
import zipfile

from build import ROOT, read_entries


def api(path):
    return subprocess.check_output(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/{path}"])


def read_report(blob, run, packages):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        info = archive.getinfo("compat-status.json")
        if info.file_size > 2_000_000:
            raise ValueError("Unexpected report size")
        report = json.loads(archive.read(info))
    if (report["schema_version"], report["run_id"], report["run_attempt"]) != (1, run["id"], run["run_attempt"]):
        raise ValueError("Report does not match its workflow run")
    rows = report["results"]
    if not rows or any(row["status"] not in {"passed", "failed", "setup_failed", "missing", "not_applicable"} for row in rows):
        raise ValueError("Invalid compatibility results")
    # Reports produced before the full_run flag must cover the entire current catalog.
    if "full_run" not in report:
        pairs = {(row["package"], row["host_ref"]) for row in rows}
        hosts = {host for _, host in pairs}
        if len(hosts) < 2 or pairs != {(package, host) for package in packages for host in hosts}:
            return None
    elif report["full_run"] is not True:
        return None
    return report


def latest_report(packages):
    path = "workflows/released-extension-compatibility.yml/runs?branch=main&status=completed&per_page=100"
    for run in json.loads(api(path))["workflow_runs"]:
        if run["event"] not in {"schedule", "workflow_dispatch"} or run["conclusion"] not in {"success", "failure"}:
            continue
        name = f"compat-status-{run['run_attempt']}"
        artifacts = json.loads(api(f"runs/{run['id']}/artifacts?name={name}"))["artifacts"]
        for artifact in artifacts:
            if artifact["expired"] or artifact["name"] != name:
                continue
            report = read_report(api(f"artifacts/{artifact['id']}/zip"), run, packages)
            if report:
                return report
    return None


if __name__ == "__main__":
    packages = {entry["distribution"]["package"] for entry in read_entries() if entry["kind"] == "extension"}
    report = latest_report(packages)
    if report is None:
        print("::warning::No full report available. Run compatibility with blank inputs.")
        raise SystemExit(0)
    (ROOT / "dist/compat-status.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    index = ROOT / "dist/index.html"
    index.write_text(index.read_text().replace('class="compat-status" hidden', 'class="compat-status"'))
    print(f"Publishing {len(report['results'])} results from run {report['run_id']}")
