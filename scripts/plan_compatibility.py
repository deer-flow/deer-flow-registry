"""Select published Registry wheels for a released-host compatibility run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit
from urllib.request import urlopen

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from build import ROOT, fetch_json, read_entries, registered_versions, published_release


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
        if published_release(package, version, fetch=fetch_json) is None:
            raise ValueError(f"{package}=={version}: no non-yanked wheel available")
    else:
        # Daily monitoring follows the version recommended by the marketplace.
        versions = registered_versions(entry, verified_only=True)
        version = next((version for version in versions
                        if published_release(package, version, fetch=fetch_json) is not None), None)
        if version is None:
            if versions:
                print(f"Skipping {package}: no registered verified version has a non-yanked wheel (not tested)", file=sys.stderr)
            return None
    return {
        "package": package,
        "version": version,
        "repository": url.path.strip("/"),
        "source_tag": "v" + version,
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
    with urlopen(url, timeout=25) as response:
        version = tomllib.load(response)["project"]["version"]
    if not re.fullmatch(VERSION + "(?:-dev)?", version):
        raise ValueError(f"Unexpected main version: {version}")
    if version.endswith("-dev") or (monitor and commit != stable):
        main = {"host_version": version, "host_ref": commit}
        if version == tag[1:]:
            main["suffix"] = " (main)"
        hosts.append(main)
    return hosts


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
        hosts = discover_hosts(monitor=not args.base)
    elif version.endswith("-dev"):
        if not re.fullmatch(r"[0-9a-f]{40}", args.host_commit):
            parser.error("development versions require a full host commit")
        hosts = [{"host_version": version, "host_ref": args.host_commit}]
    else:
        if args.host_commit:
            parser.error("--host-commit is only for development versions")
        host_ref = "v" + version
        release = fetch_json(f"https://api.github.com/repos/bytedance/deer-flow/releases/tags/{host_ref}")
        if release["prerelease"] or release["draft"] or release["tag_name"] != host_ref:
            parser.error("--host requires a formal DeerFlow release")

        hosts = [{"host_version": version, "host_ref": host_ref}]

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
        claimed = {item["version"] for item in record.get("verified_hosts", [])}
        for host in hosts:
            required = host["host_version"] in claimed
            if "requires_deerflow" in record:
                required |= SpecifierSet(record["requires_deerflow"]).contains(host["host_version"], prereleases=True)
            include.append({**wheel, **host, "required": required})
    if not include:
        print("empty=true")
    else:
        print("matrix=" + json.dumps({"include": include}, separators=(",", ":")))


if __name__ == "__main__":
    main()
