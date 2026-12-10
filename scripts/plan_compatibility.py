"""Select published Registry wheels for a released-host compatibility run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
from urllib.parse import quote, urlsplit

from packaging.version import Version

from build import fetch_json, read_entries, stable_release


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
    version = requested_version or stable_release(fetch_json(
        f"https://pypi.org/simple/{quote(package)}/",
        "application/vnd.pypi.simple.v1+json",
    ))
    if not version:
        raise ValueError(f"{package}: no stable published version")
    release = fetch_json(f"https://pypi.org/pypi/{quote(package)}/{quote(version)}/json")
    if not any(file["packagetype"] == "bdist_wheel" and not file["yanked"] for file in release["urls"]):
        raise ValueError(f"{package}=={version}: no non-yanked wheel available")
    return {
        "package": package,
        "version": version,
        "repository": url.path.strip("/"),
        "source_tag": "v" + version,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--extension", default="")
    parser.add_argument("--host-commit", default="")
    parser.add_argument("--version", default="")
    args = parser.parse_args()

    version = args.host.removeprefix("v")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-dev)?", version):
        parser.error("--host requires a DeerFlow version")
    selectors = [selector.strip() for selector in args.extension.split(",") if selector.strip()]
    if args.version and len(selectors) != 1:
        parser.error("--version requires exactly one extension")
    requested_version = str(Version(args.version)) if args.version else ""
    if version.endswith("-dev"):
        if not re.fullmatch(r"[0-9a-f]{40}", args.host_commit):
            parser.error("development versions require a full host commit")
        host_ref = args.host_commit
    else:
        if args.host_commit:
            parser.error("--host-commit is only for development versions")
        host_ref = "v" + version
        release = fetch_json(f"https://api.github.com/repos/bytedance/deer-flow/releases/tags/{host_ref}")
        if release["prerelease"] or release["draft"] or release["tag_name"] != host_ref:
            parser.error("--host requires a formal DeerFlow release")

    entries = read_entries()
    if selectors:
        matches = (select_entries(entries, selector)[0] for selector in selectors)
        entries = list({entry["id"]: entry for entry in matches}.values())
    else:
        entries = select_entries(entries, "")
    with ThreadPoolExecutor(max_workers=6) as pool:
        matrix = list(pool.map(lambda entry: matrix_entry(entry, requested_version), entries))
    print(f"host_ref={host_ref}")
    print(f"host_version={version}")
    print("matrix=" + json.dumps({"include": matrix}, separators=(",", ":")))


if __name__ == "__main__":
    main()
