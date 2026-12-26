#!/usr/bin/env python3
"""Report-only Skill Pack admission pilot using an immutable DeerFlow review CLI.

Fetch GitHub Git objects as data, never check out or execute candidate scripts.
Only produce summary evidence; the pilot does not admit catalog entries.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

HOST_REF = "40c0d6a471a050cd57e3a0d0324bec997fdb33e9"
SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
MAX_MEMBERS = 256
MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
PACK_METADATA = {"README.md", "LICENSE", "LICENSE.md", "NOTICE", "NOTICE.md"}


def checked_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or any(ord(c) < 32 for c in value):
        raise ValueError("Unsafe package path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Unsafe package path component")
    return PurePosixPath(value)


def parse_entry(entry: dict) -> tuple[str, str, PurePosixPath]:
    match = REPO.fullmatch(entry["repository_url"])
    dist = entry["distribution"]
    if not match or dist["type"] != "git" or not SHA.fullmatch(dist["ref"]):
        raise ValueError("Expected public GitHub repository and immutable Git commit")
    if any(part in {".", ".."} for part in match.group(1).split("/")):
        raise ValueError("Invalid repository name")
    path = PurePosixPath(".") if dist["path"] == "." else checked_path(dist["path"])
    return match.group(1), dist["ref"], path


def fetch_json(repo: str, resource: str) -> dict:
    url = f"https://api.github.com/repos/{repo}/{resource}"
    request = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "deerflow-skill-admission-pilot"})
    with urlopen(request, timeout=20) as response:
        data = response.read(MAX_RESPONSE + 1)
    if len(data) > MAX_RESPONSE:
        raise ValueError("GitHub response exceeds pilot limit")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Unexpected GitHub response")
    return result


def validated_tree(repo: str, ref: str, path: PurePosixPath, fetch=fetch_json) -> list[dict]:
    commit = fetch(repo, f"git/commits/{ref}")
    if commit.get("sha") != ref:
        raise ValueError("Source commit did not match requested ref")
    tree_sha = commit["tree"]["sha"]
    for part in path.parts:
        tree = fetch(repo, f"git/trees/{tree_sha}")
        if tree.get("truncated"):
            raise ValueError("Incomplete source tree")
        matches = [item for item in tree["tree"] if item["path"] == part and item["type"] == "tree" and item["mode"] == "040000"]
        if len(matches) != 1:
            raise ValueError("Skill pack directory does not exist or is not a regular Git tree")
        tree_sha = matches[0]["sha"]
    tree = fetch(repo, f"git/trees/{tree_sha}?recursive=1")
    items = tree["tree"]
    if tree.get("truncated") or len(items) > MAX_MEMBERS:
        raise ValueError("Incomplete or oversized source tree")
    files = []
    seen = set()
    total = 0
    for item in items:
        rel = checked_path(item["path"])
        normalized = str(rel).casefold()
        if normalized in seen:
            raise ValueError("Duplicate or case-colliding path")
        seen.add(normalized)
        if item["type"] == "tree" and item["mode"] == "040000":
            continue
        if item["type"] != "blob" or item["mode"] not in {"100644", "100755"} or not SHA.fullmatch(item["sha"]):
            raise ValueError("Symlinks, submodules, and other non-regular Git entries are not allowed")
        size = item["size"]
        if not isinstance(size, int) or size < 0 or size > MAX_FILE:
            raise ValueError("Source file exceeds pilot limit")
        total += size
        if total > MAX_TOTAL:
            raise ValueError("Skill pack exceeds pilot size limit")
        files.append(item)
    return files


def skill_roots(files: list[dict]) -> tuple[list[PurePosixPath], list[str]]:
    paths = [PurePosixPath(item["path"]) for item in files]
    roots = sorted({p.parent for p in paths if p.name == "SKILL.md"})
    if not roots:
        raise ValueError("No SKILL.md found")
    if any(a != b and a in b.parents for a in roots for b in roots):
        raise ValueError("Nested skills are not supported in this pilot")
    metadata = []
    for path in paths:
        if any(root == path.parent or root in path.parents for root in roots):
            continue
        if len(path.parts) == 1 and path.name in PACK_METADATA:
            metadata.append(str(path))
        else:
            raise ValueError("Unassigned package file outside a Skill root")
    return roots, sorted(metadata)


def materialize(repo: str, files: list[dict], root: Path, fetch=fetch_json) -> None:
    for item in files:
        result = fetch(repo, f"git/blobs/{item['sha']}")
        if result.get("encoding") != "base64" or result.get("sha") != item["sha"]:
            raise ValueError("Unexpected Git blob response")
        raw = base64.b64decode("".join(result["content"].split()), validate=True)
        actual = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if len(raw) != item["size"] or actual != item["sha"]:
            raise ValueError("Git blob size or object hash mismatch")
        dst = root.joinpath(*checked_path(item["path"]).parts)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("xb") as stream:
            stream.write(raw)
        dst.chmod(0o700 if item["mode"] == "100755" else 0o600)


def summarize(facts: dict, root: str) -> dict:
    if facts.get("schema_version") != "deerflow.skill-review.facts.v1":
        raise ValueError("Unexpected scanner schema")
    completeness = facts["completeness"]
    digest = facts["subject"].get("package_digest")
    if not isinstance(digest, str) or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest):
        raise ValueError("Missing or invalid scanner package digest")
    findings = facts["findings"]
    incomplete = bool(facts.get("reader_errors") or facts.get("analyzer_errors") or completeness.get("truncated") or completeness.get("not_assessed") or not completeness.get("package_enumerated") or not completeness.get("text_content_complete"))
    severity = {f["severity"] for f in findings}
    if not severity <= {"blocker", "error", "warning", "info"}:
        raise ValueError("Unexpected scanner severity")
    status = "incomplete" if incomplete else "blocked" if severity & {"blocker", "error"} else "review" if "warning" in severity else "passed"
    return {"root": root, "package_digest": digest, "status": status, "summary": facts["summary"], "findings": [{k: f[k] for k in ("severity", "rule_id", "path", "line") if k in f} for f in findings]}


def scan_pack(entry: dict, host: Path, python: Path) -> dict:
    repo, ref, path = parse_entry(entry)
    actual = subprocess.check_output(["git", "-C", str(host), "rev-parse", "HEAD"], text=True).strip()
    if actual != HOST_REF:
        raise ValueError("DeerFlow scanner must use the pinned host commit")
    subprocess.run(["git", "-C", str(host), "diff", "--quiet", "HEAD", "--"], check=True)
    files = validated_tree(repo, ref, path)
    roots, metadata = skill_roots(files)
    with tempfile.TemporaryDirectory(prefix="skill-admission-") as tmp:
        source = Path(tmp) / "candidate"
        source.mkdir()
        materialize(repo, files, source)
        env = {"PATH": os.defpath, "HOME": tmp, "PYTHONPATH": os.pathsep.join(str(host / "backend/packages" / p) for p in ("harness", "extension-api")), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
        results = []
        for root in roots:
            command = [str(python), "-m", "deerflow.skills.review.cli", str(source / root), "--profile", "deerflow", "--format", "json", "--fail-on", "never"]
            out = subprocess.run(command, cwd=host / "backend", env=env, text=True, capture_output=True, check=True, timeout=60)
            results.append(summarize(json.loads(out.stdout), str(root)))
    states = {r["status"] for r in results}
    verdict = next(s for s in ("incomplete", "blocked", "review", "passed") if s in states)
    return {"schema_version": "deerflow.registry.skill-admission-pilot.v1", "source": {"repository": repo, "ref": ref, "path": str(path)}, "scanner": {"repository": "bytedance/deer-flow", "commit": HOST_REF, "schema_version": "deerflow.skill-review.facts.v1"}, "pack_metadata_not_scanned": metadata, "verdict": verdict, "skills": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", required=True, type=Path)
    parser.add_argument("--host", required=True, type=Path)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = scan_pack(json.loads(args.entry.read_text()), args.host.resolve(), args.python.absolute())
    except Exception as exc:
        # Do not echo arbitrary source content or scanner stderr into public CI logs.
        print(f"Skill admission pilot failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Pilot verdict: {result['verdict']} ({len(result['skills'])} skills; no registration performed)")
    return int(result["verdict"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
