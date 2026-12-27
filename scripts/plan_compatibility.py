"""Select published Registry wheels for a released-host compatibility run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from functools import lru_cache
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from build import ROOT, fetch_bytes, fetch_json, read_entries, registered_versions, published_release


def select_entries(entries, selector):
    entries = [entry for entry in entries if entry["kind"] == "extension"]
    if not selector:
        return entries
    matches = [
        entry for entry in entries
        if selector in (entry["id"], entry["distribution"]["package"], entry["distribution"]["package"].removeprefix("deerflow-extension-"))
    ]
    if len(matches) != 1:
        raise ValueError("select one Registry extension by its ID or package name")
    return matches


def matrix_entry(entry, requested_version):
    package = entry["distribution"]["package"]
    url = urlsplit(entry["repository_url"])
    if url.netloc != "github.com" or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", url.path.strip("/")):
        raise ValueError(f"{package}: compatibility CI requires a GitHub source repository")
    if requested_version:
        version = requested_version
        release = published_release(package, version, fetch=fetch_json)
        if release is None:
            raise ValueError(f"{package}=={version}: no non-yanked wheel available")
    else:
        # Daily monitoring follows the version recommended by the marketplace.
        versions = registered_versions(entry, verified_only=True)
        release = None
        for version in versions:
            release = published_release(package, version, fetch=fetch_json)
            if release is not None:
                break
        if release is None:
            if versions:
                print(f"Skipping {package}: no registered verified version has a non-yanked wheel (not tested)", file=sys.stderr)
            return None
    return {
        "package": package,
        "version": version,
        "repository": url.path.strip("/"),
        "source_tag": "v" + version,
        # Only unconditional API constraints can prove incompatibility. A
        # marker-dependent requirement must go through the actual install.
        "extension_api_requirements": [
            str(dep.specifier) for dep in map(Requirement, release["info"].get("requires_dist") or [])
            if canonicalize_name(dep.name) == "deerflow-extension-api" and dep.marker is None
            and dep.specifier
        ],
    }


UPSTREAM = "https://api.github.com/repos/bytedance/deer-flow"
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"


def discover_hosts(*, monitor=False):
    release = fetch_json(f"{UPSTREAM}/releases/latest")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch("v" + VERSION, tag):
        raise ValueError(f"Unexpected latest release: {tag}")
    stable = fetch_json(f"{UPSTREAM}/commits/{tag}")["sha"]
    hosts = [{"host_version": tag[1:], "host_ref": stable}]
    commit = fetch_json(f"{UPSTREAM}/commits/main")["sha"]
    url = f"https://raw.githubusercontent.com/bytedance/deer-flow/{commit}/backend/pyproject.toml"
    version = tomllib.loads(fetch_bytes(url).decode("utf-8"))["project"]["version"]
    if not re.fullmatch(VERSION + "(?:-dev)?", version):
        raise ValueError(f"Unexpected main version: {version}")
    if version.endswith("-dev") or (monitor and commit != stable):
        main = {"host_version": version, "host_ref": commit, "current_main": True}
        if version == tag[1:]:
            main["suffix"] = " (main)"
        hosts.append(main)
    elif commit == stable:
        hosts[0]["current_main"] = True
    return hosts


@lru_cache(maxsize=32)
def formal_host(version):
    tag = "v" + version
    release = fetch_json(f"{UPSTREAM}/releases/tags/{tag}")
    if release["draft"] or release["prerelease"] or release["tag_name"] != tag:
        raise ValueError(f"{version}: required host must be a formal DeerFlow release")
    return {"host_version": version, "host_ref": fetch_json(f"{UPSTREAM}/commits/{tag}")["sha"]}


@lru_cache(maxsize=32)
def development_host(ref):
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        raise ValueError("development baseline requires a full commit SHA")
    # Only accept a commit in the official upstream main history, never an
    # arbitrary commit from a fork sharing the same GitHub network.
    comparison = fetch_json(f"{UPSTREAM}/compare/{ref}...main?per_page=1")
    if comparison["status"] not in {"ahead", "identical"} or comparison["merge_base_commit"]["sha"] != ref:
        raise ValueError(f"{ref}: development baseline must be in upstream main history")
    url = f"https://raw.githubusercontent.com/bytedance/deer-flow/{ref}/backend/pyproject.toml"
    version = tomllib.loads(fetch_bytes(url).decode("utf-8"))["project"]["version"]
    if not re.fullmatch(VERSION + "-dev", version):
        raise ValueError("pinned development baseline must identify a -dev host; use a formal version otherwise")
    return {"host_version": version, "host_ref": ref}


@lru_cache(maxsize=32)
def host_api(ref):
    url = f"https://raw.githubusercontent.com/bytedance/deer-flow/{ref}/backend/packages/extension-api/pyproject.toml"
    metadata = tomllib.loads(fetch_bytes(url).decode("utf-8"))["project"]
    if metadata["name"] != "deerflow-extension-api":
        raise ValueError("Unexpected host extension API package")
    return str(Version(metadata["version"]))


def hosts_for_record(hosts, record, *, include_claims):
    result = list(hosts)
    if include_claims:
        for claim in record.get("required_hosts", []):
            if claim == "current-main":
                if not any(host.get("current_main") for host in result):
                    raise ValueError("required current-main target was not resolved")
            elif claim.startswith("dev:"):
                ref = claim.removeprefix("dev:")
                if not re.fullmatch(r"[0-9a-f]{40}", ref):
                    raise ValueError("development baseline requires a full commit SHA")
                matches = [host for host in result if host["host_ref"] == ref]
                if matches and not all(host["host_version"].endswith("-dev") for host in matches):
                    raise ValueError("pinned development baseline must identify a -dev host")
                if not matches:
                    result.append(development_host(ref))
            elif not any(host["host_version"] == claim and not host.get("suffix") for host in result):
                result.append(formal_host(claim))
    return result


def plan_rows(wheel, record, hosts, *, legacy_monitor=False):
    declared = set(record.get("required_hosts", []))
    # Legacy evidence preserves regression monitoring only. It never becomes
    # an admission claim, and an explicit declaration (including []) wins.
    legacy_versions = (
        {item["version"] for item in record.get("verified_hosts", [])}
        if legacy_monitor and "required_hosts" not in record and "requires_deerflow" not in record
        else set()
    )
    requirements = wheel.get("extension_api_requirements", [])
    rows = []
    for host in hosts:
        required = (host["host_version"] in declared and not host.get("suffix")) or (
            "current-main" in declared and host.get("current_main", False)
        ) or ("dev:" + host["host_ref"] in declared and host["host_version"].endswith("-dev"))
        if "requires_deerflow" in record and not host.get("suffix") and not host["host_version"].endswith("-dev"):
            required |= SpecifierSet(record["requires_deerflow"]).contains(host["host_version"])
        required_source = "declared" if required else None
        if not required and host["host_version"] in legacy_versions and not host.get("suffix"):
            required = True
            required_source = "legacy_monitor"
        api = host.get("host_api") or host_api(host["host_ref"])
        applicable = all(SpecifierSet(spec).contains(api, prereleases=True) for spec in requirements)
        row = {**wheel, **host, "host_api": api, "required": bool(required), "required_source": required_source, "applicable": applicable}
        if host["host_version"].endswith("-dev"):
            row["suffix"] = " (commit " + host["host_ref"] + ")"
        rows.append(row)
    return rows


def versions_changed(previous, entry):
    old_records = previous.get("compatibility", {})
    versions = registered_versions(entry)
    # A new or modified version record needs its own job; unrelated metadata
    # edits still confirm the newest registered version.
    return [version for version in versions if entry["compatibility"][version] != old_records.get(version)] or versions[:1]


def changed_versions(base):
    paths = subprocess.check_output(
        ["git", "diff", "--no-renames", "--diff-filter=AM", "--name-only", "-z",
         base, "HEAD", "--", "catalog/extensions/*.json"], cwd=ROOT, text=True,
    )
    changes = {}
    for path in paths.split("\0"):
        if not path:
            continue
        entry = json.loads((ROOT / path).read_text())
        previous = subprocess.run(["git", "show", f"{base}:{path}"], cwd=ROOT,
                                  capture_output=True, text=True)
        if previous.returncode != 0:
            # Only an added file may lack a record at the base commit.
            exists = subprocess.run(["git", "ls-tree", base, "--", path], cwd=ROOT,
                                    check=True, capture_output=True, text=True)
            if exists.stdout.strip():
                previous.check_returncode()
            old = {}
        else:
            old = json.loads(previous.stdout)
        changes[entry["id"]] = versions_changed(old, entry)
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="")
    parser.add_argument("--base", default="")
    parser.add_argument("--extension", default="")
    parser.add_argument("--host-commit", default="")
    parser.add_argument("--version", default="")
    args = parser.parse_args()

    version = args.host.removeprefix("v")
    if args.host and not re.fullmatch(VERSION + "(?:-dev)?", version):
        parser.error("--host requires a DeerFlow version")
    selectors = [selector.strip() for selector in args.extension.split(",") if selector.strip()]
    if args.version and len(selectors) != 1:
        parser.error("--version requires exactly one extension")
    requested_version = str(Version(args.version)) if args.version else ""
    entries = read_entries()
    changed = {}
    if args.base:
        changed = changed_versions(args.base)
        entries = [entry for entry in entries if entry["id"] in changed]
        if not entries:
            print("empty=true")
            return
    if not version:
        if args.host_commit:
            parser.error("--host-commit requires --host")
        hosts = discover_hosts(monitor=True)
    elif version.endswith("-dev"):
        if not re.fullmatch(r"[0-9a-f]{40}", args.host_commit):
            parser.error("development versions require a full host commit")
        hosts = [{"host_version": version, "host_ref": args.host_commit}]
    else:
        if args.host_commit:
            parser.error("--host-commit is only for development versions")
        hosts = [formal_host(version)]

    if selectors:
        matches = (select_entries(entries, selector)[0] for selector in selectors)
        entries = list({entry["id"]: entry for entry in matches}.values())
    else:
        entries = select_entries(entries, "")
    targets = [(entry, version) for entry in entries
               for version in (changed[entry["id"]] if args.base else [requested_version])]
    with ThreadPoolExecutor(max_workers=6) as pool:
        matrix = list(pool.map(lambda target: matrix_entry(*target), targets))
    include = []
    for (entry, _), wheel in zip(targets, matrix, strict=True):
        if wheel is None:
            continue
        record = entry.get("compatibility", {}).get(wheel["version"], {})
        selected_hosts = hosts_for_record(hosts, record, include_claims=not args.host)
        include.extend(plan_rows(wheel, record, selected_hosts, legacy_monitor=not args.base))
    if not include:
        print("empty=true")
    else:
        print("matrix=" + json.dumps({"include": include}, separators=(",", ":")))


if __name__ == "__main__":
    main()
