"""Validate registry entries and build the public catalog and static site."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import errno
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version
from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename

import publish_insights

ROOT = Path(__file__).resolve().parents[1]
KINDS = {
    "extensions": ("extension", "pypi"),
    "skills": ("skill_pack", "git"),
    "mcp": ("mcp", "mcp-registry"),
}
CATEGORIES = {"orchestration", "knowledge", "workspace", "governance", "examples", "other"}
SUPPORT_LEVELS = {"community-listed", "deerflow-community"}


def https_url(value):
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("expected a credential-free HTTPS URL")
    return value


def relative_path(value):
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError("expected a repository-relative path")
    return value


def nonempty(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be nonempty")
    return value


def validate(entry, directory):
    if "namespace" in entry or "icon" in entry:
        raise ValueError("namespace and icon are generated from the extension manifest")
    kind, distribution_type = KINDS[directory]
    if entry["kind"] != kind or entry["distribution"]["type"] != distribution_type:
        raise ValueError("kind and distribution must match the catalog directory")
    if not re.fullmatch(r"[a-z\d][a-z\d._-]*/[a-z\d][a-z\d._-]*", entry["id"]):
        raise ValueError("entry ID must have lowercase owner/name form")
    https_url(entry["repository_url"])
    if entry["category"] not in CATEGORIES:
        raise ValueError("unknown category")
    support = entry["support"]
    if support["level"] not in SUPPORT_LEVELS:
        raise ValueError("unknown support level")
    https_url(support["issue_url"])
    maintainers = support.get("maintainers", [])
    if support["level"] == "deerflow-community" and not maintainers:
        raise ValueError("community support requires a maintainer")
    for maintainer in maintainers:
        if maintainer["type"] == "github-user":
            nonempty(maintainer["login"], "GitHub login")
        elif maintainer["type"] == "github-team":
            nonempty(maintainer["organization"], "GitHub organization")
            nonempty(maintainer["slug"], "GitHub team slug")
        else:
            raise ValueError("unsupported maintainer type")

    distribution = entry["distribution"]
    if kind == "extension":
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", distribution["package"]):
            raise ValueError("expected a normalized PyPI package name")
        for version, compatibility in entry.get("compatibility", {}).items():
            Version(version)
            if "requires_deerflow" in compatibility:
                SpecifierSet(nonempty(compatibility["requires_deerflow"], "DeerFlow version range"))
            for host in compatibility.get("verified_hosts", []):
                host_version = host["version"]
                if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-dev)?", host_version):
                    raise ValueError("expected a DeerFlow release or development version")
                ci_url = https_url(host["ci_url"])
                extension_runs = entry["repository_url"].rstrip("/") + "/actions/runs/"
                registry_job = re.fullmatch(
                    r"https://github\.com/deer-flow/deer-flow-registry/actions/runs/[0-9]+/job/[0-9]+", ci_url
                )
                if not ci_url.startswith(extension_runs) and not registry_job:
                    raise ValueError("verified host evidence must link to extension CI or a registry compatibility job")
    elif kind == "skill_pack":
        if not re.fullmatch(r"[0-9a-f]{40}", distribution["ref"]):
            raise ValueError("Git Skill sources require a full commit SHA")
        relative_path(nonempty(distribution["path"], "Skill path"))
    else:
        nonempty(distribution["server_id"], "MCP Registry server ID")
        nonempty(distribution["version"], "MCP Registry version")

    manifest_path = entry.get("documentation", {}).get("manifest_path")
    if manifest_path:
        url = urlsplit(entry["repository_url"])
        if kind != "extension" or url.netloc != "github.com" or url.path.strip("/") != entry["id"] or url.query or url.fragment:
            raise ValueError("a manifest requires a matching GitHub extension repository")
        relative_path(manifest_path)
        if PurePosixPath(manifest_path).name != "deerflow-extension.json":
            raise ValueError("expected a deerflow-extension.json manifest")
    else:
        nonempty(entry["name"], "name")
        nonempty(entry["summary"], "summary")
        https_url(entry["docs_url"])


def read_entries():
    entries = []
    seen = set()
    for directory in KINDS:
        for path in sorted((ROOT / "catalog" / directory).glob("*.json")):
            try:
                entry = json.loads(path.read_text())
                validate(entry, directory)
                if entry["id"] in seen:
                    raise ValueError("duplicate entry ID")
                seen.add(entry["id"])
                entries.append(entry)
            except (ValueError, TypeError, KeyError) as error:
                raise ValueError(f"{path.relative_to(ROOT)}: {error}") from error
    if not entries:
        raise ValueError("the registry is empty")
    return entries


def transient_network_error(error):
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, socket.gaierror):
        return reason.errno == socket.EAI_AGAIN
    return isinstance(reason, (TimeoutError, ConnectionError)) or (
        isinstance(reason, OSError)
        and reason.errno in {errno.ETIMEDOUT, errno.ENETUNREACH, errno.EHOSTUNREACH}
    )


def retry_after(headers):
    value = headers.get("Retry-After") if headers else None
    if not value:
        return 0
    try:
        if value.isascii() and value.isdecimal():
            return int(value)
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, date.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return 0


def fetch_json(url, accept="application/json"):
    """Read required metadata, retrying only transient failures."""
    request = Request(url, headers={"Accept": accept, "User-Agent": "deer-flow-registry/1"})
    endpoint = urlsplit(url)
    token = os.environ.get("GH_TOKEN")
    if token and endpoint.scheme == "https" and endpoint.netloc == "api.github.com":
        # Do not forward credentials to redirect targets or other metadata hosts.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    for attempt in range(3):
        delay = 2 ** (attempt + 1)
        try:
            with urlopen(request, timeout=25) as response:
                return json.load(response)
        except HTTPError as error:
            if attempt == 2 or error.code not in {429, 500, 502, 503, 504}:
                raise
            delay = max(delay, retry_after(error.headers))
            if delay > 30:
                # Do not retry sooner than the server requests or stall the build.
                raise
            reason = f"HTTP {error.code}"
            error.close()
        except OSError as error:
            if attempt == 2 or not transient_network_error(error):
                raise
            reason = type(error).__name__
        print(f"Temporary error fetching {url} ({reason}); retrying in {delay:g}s",
              file=sys.stderr, flush=True)
        time.sleep(delay)


def stable_release(index):
    versions = set()
    for file in index["files"]:
        if file.get("yanked", False) is not False:
            continue
        name = file["filename"]
        try:
            parsed = parse_wheel_filename(name) if name.endswith(".whl") else parse_sdist_filename(name)
        except ValueError:
            continue
        version = parsed[1]
        if not version.is_prerelease:
            versions.add(version)
    return str(max(versions)) if versions else None


def extension_metadata(entry):
    package = entry["distribution"]["package"]
    base = f"https://pypi.org/pypi/{quote(package)}/"
    index = fetch_json(f"https://pypi.org/simple/{quote(package)}/", "application/vnd.pypi.simple.v1+json")
    version = stable_release(index)
    if version is None:
        return None
    info = fetch_json(base + quote(version) + "/json")["info"]
    dependencies = [Requirement(value) for value in info.get("requires_dist") or []]
    extension_api = [str(dep.specifier) for dep in dependencies if canonicalize_name(dep.name) == "deerflow-extension-api" and dep.marker is None]
    return {
        "version": version,
        "url": f"https://pypi.org/project/{quote(package)}/{quote(version)}/",
        "requires_python": info.get("requires_python"),
        "compatibility": entry.get("compatibility", {}).get(version, {}),
        "requires_extension_api": ",".join(filter(None, extension_api)) or None,
    }


def fetch_manifest(repository, manifest_path):
    """Read the same public main-branch file through Contents API if Raw is unavailable."""
    path = quote(manifest_path)
    raw_url = f"https://raw.githubusercontent.com/{repository}/main/{path}"
    try:
        return fetch_json(raw_url)
    except HTTPError as error:
        # A temporary Raw backend outage is distinct from a missing file,
        # denied access, or throttling. Do not route around those responses.
        if error.code not in {500, 502, 503, 504} or (error.headers and error.headers.get("Retry-After")):
            raise
        reason = f"HTTP {error.code}"
        error.close()
    print(f"GitHub Raw unavailable for {repository}/{path} ({reason}); trying Contents API",
          file=sys.stderr, flush=True)
    return fetch_json(f"https://api.github.com/repos/{repository}/contents/{path}?ref=main",
                      "application/vnd.github.raw+json")


def enrich(entry):
    manifest_path = entry.get("documentation", {}).get("manifest_path")
    if manifest_path:
        manifest = fetch_manifest(entry["id"], manifest_path)
        # Gateway discovery uses the documentation ID even for backend-only entries.
        namespace = nonempty(manifest.get("id"), "manifest id")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", namespace):
            raise ValueError(f"{entry['id']}: invalid manifest id")
        entry["namespace"] = namespace
        if "icon" in manifest:
            icon = nonempty(manifest["icon"], "manifest icon")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", icon):
                raise ValueError(f"{entry['id']}: invalid manifest icon")
            entry["icon"] = icon
        locales = manifest["locales"]
        entry["locales"] = locales
        copy = locales.get("en-US") or next(iter(locales.values()))
        entry["name"] = nonempty(copy["title"], "manifest title")
        entry["summary"] = nonempty(copy["description"], "manifest description")
        entry["docs_url"] = https_url(manifest.get("docs_url") or entry["repository_url"])
    if entry["kind"] == "extension":
        entry["latest_stable_release"] = extension_metadata(entry)
    return entry


def check_namespaces(entries):
    owners = {}
    for entry in entries:
        namespace = entry.get("namespace")
        if namespace is None:
            continue
        if namespace in owners:
            raise ValueError(f"duplicate namespace {namespace}: {owners[namespace]} and {entry['id']}")
        owners[namespace] = entry["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    entries = read_entries()
    if args.validate:
        print(f"Validated {len(entries)} catalog entries.")
        return

    # Keep concurrent public metadata requests modest to avoid Raw overload.
    with ThreadPoolExecutor(max_workers=3) as pool:
        entries = list(pool.map(enrich, entries))
    check_namespaces(entries)
    entries.sort(key=lambda entry: entry["name"].casefold())
    output = ROOT / "dist"
    shutil.copytree(ROOT / "site", output, dirs_exist_ok=True)
    catalog = {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(), "entries": entries}
    (output / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Built {len(entries)} entries into {output.name}/catalog.json.")
    if publish_insights.should_publish(os.environ):
        publish_insights.publish(entries, output)


if __name__ == "__main__":
    main()
