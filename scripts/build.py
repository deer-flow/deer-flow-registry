"""Validate registry entries and build the public catalog and static site."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import ssl
import sys
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version
from packaging.utils import canonicalize_name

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
    if any(key in entry for key in ("namespace", "icon", "latest_stable_release", "latest_verified_release")):
        raise ValueError("namespace, icon and release summaries are generated fields")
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
        if not registered_versions(entry):
            raise ValueError("register at least one stable extension version under compatibility")
        for version, compatibility in entry.get("compatibility", {}).items():
            if str(Version(version)) != version:
                raise ValueError("expected a normalized extension version")
            if "requires_deerflow" in compatibility:
                SpecifierSet(nonempty(compatibility["requires_deerflow"], "DeerFlow version range"))
            if "required_hosts" in compatibility:
                required = compatibility["required_hosts"]
                if (not isinstance(required, list) or len(required) > 10 or
                        any(not isinstance(host, str) or not re.fullmatch(
                            r"(?:current-main|dev:[0-9a-f]{40}|[0-9]+\.[0-9]+\.[0-9]+)", host) for host in required) or
                        len(set(required)) != len(required)):
                    raise ValueError("required_hosts must contain unique formal versions, dev:<full SHA> or current-main (max 10)")
            for host in compatibility.get("verified_hosts", []):
                host_version = host["version"]
                if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-dev)?", host_version):
                    raise ValueError("expected a DeerFlow release or development version")
                if "host_commit" in host and (not host_version.endswith("-dev") or
                        not isinstance(host["host_commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", host["host_commit"])):
                    raise ValueError("host_commit must be a full SHA for a development host")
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


RETRY_HTTP = {429, 500, 502, 503, 504}
MAX_METADATA_BYTES = 8_000_000


def transient_fetch_error(error):
    if isinstance(error, HTTPError):
        return error.code in RETRY_HTTP
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False
    if isinstance(reason, (TimeoutError, ConnectionError, HTTPException)):
        return True
    if isinstance(reason, socket.gaierror):
        return reason.errno == socket.EAI_AGAIN
    # urllib may wrap a platform-specific TLS/socket timeout in an OSError
    # or plain message rather than TimeoutError.
    return any(text in str(reason).lower() for text in (
        "timed out", "timeout", "connection reset", "temporary failure in name resolution",
    ))


def retry_after_seconds(headers):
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


def request_bytes(url, accept):
    request = Request(url, headers={"Accept": accept, "User-Agent": "deer-flow-registry/1"})
    endpoint = urlsplit(url)
    token = os.environ.get("GH_TOKEN")
    if token and endpoint.scheme == "https" and endpoint.netloc == "api.github.com":
        # Do not forward credentials to redirect targets or other metadata hosts.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    for attempt in range(3):
        try:
            with urlopen(request, timeout=25) as response:
                data = response.read(MAX_METADATA_BYTES + 1)
            if len(data) > MAX_METADATA_BYTES:
                raise ValueError("Registry metadata exceeds size limit")
            return data
        except (URLError, OSError, HTTPException) as error:
            if attempt == 2 or not transient_fetch_error(error):
                raise
            delay = (2, 4)[attempt]
            if isinstance(error, HTTPError):
                delay = max(delay, retry_after_seconds(error.headers))
                if delay > 30:
                    # Never retry sooner than the server requests.
                    raise
                error.close()
            print(f"Transient metadata fetch failure at {endpoint.netloc}; retry {attempt + 1}/2 in {delay}s", file=sys.stderr)
            time.sleep(delay)


def github_contents_url(url):
    """Fallback only to the same official GitHub repo/ref/path."""
    endpoint = urlsplit(url)
    if (endpoint.scheme != "https" or endpoint.netloc != "raw.githubusercontent.com"
            or endpoint.query or endpoint.fragment):
        return None
    parts = endpoint.path.lstrip("/").split("/", 3)
    if len(parts) != 4:
        return None
    owner, repo, ref, path = parts
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", item) and item not in {".", ".."} for item in (owner, repo)):
        return None
    if ref != "main" and not re.fullmatch(r"[0-9a-f]{40}", ref):
        return None
    path = unquote(path)
    if not path or "\\" in path or any(part in {"", ".", ".."} for part in path.split("/")):
        return None
    return f"https://api.github.com/repos/{owner}/{repo}/contents/{quote(path)}?ref={quote(ref)}"


def fetch_bytes(url, accept="application/octet-stream"):
    try:
        return request_bytes(url, accept)
    except (URLError, OSError, HTTPException) as error:
        fallback = github_contents_url(url)
        if not fallback or not transient_fetch_error(error):
            raise
        # Do not treat rate limits or explicit server retry delays as outages.
        if isinstance(error, HTTPError):
            if error.code not in {500, 502, 503, 504} or (error.headers and error.headers.get("Retry-After")):
                raise
            error.close()
    # Retry the official Contents API, not arbitrary mirrors. Decode only a
    # regular file response. Tokens remain restricted to the API origin.
    print("GitHub raw metadata retries exhausted; trying Contents API at the same ref", file=sys.stderr)
    record = json.loads(request_bytes(fallback, "application/vnd.github+json"))
    if record.get("type") != "file" or record.get("encoding") != "base64":
        raise ValueError("GitHub Contents API did not return a base64 file")
    content = base64.b64decode("".join(record["content"].split()), validate=True)
    if len(content) > MAX_METADATA_BYTES:
        raise ValueError("Registry metadata exceeds size limit")
    return content


def fetch_json(url, accept="application/json"):
    return json.loads(fetch_bytes(url, accept))


def registered_versions(entry, *, verified_only=False):
    """The source record, not a PyPI index, is the version authority."""
    return sorted(
        (version for version, record in entry.get("compatibility", {}).items()
         if not Version(version).is_prerelease
         and (not verified_only or record.get("verified_hosts"))),
        key=Version, reverse=True,
    )


def published_release(package, version, *, fetch=None):
    """Check an exact registered version's availability, never discover updates."""
    fetch = fetch or fetch_json
    try:
        release = fetch(f"https://pypi.org/pypi/{quote(package)}/{quote(version)}/json")
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    if Version(release["info"]["version"]) != Version(version):
        raise ValueError(f"{package}=={version}: PyPI returned unexpected version metadata")
    if not any(file["packagetype"] == "bdist_wheel" and file["yanked"] is False
               for file in release["urls"]):
        return None
    return release


def release_summary(entry, version, release):
    package = entry["distribution"]["package"]
    info = release["info"]
    dependencies = [Requirement(value) for value in info.get("requires_dist") or []]
    extension_api = [str(dep.specifier) for dep in dependencies if canonicalize_name(dep.name) == "deerflow-extension-api" and dep.marker is None]
    return {
        "version": version,
        "url": f"https://pypi.org/project/{quote(package)}/{quote(version)}/",
        "requires_python": info.get("requires_python"),
        "compatibility": entry["compatibility"][version],
        "requires_extension_api": ",".join(filter(None, extension_api)) or None,
    }


def extension_metadata(entry):
    latest = verified = None
    for version in registered_versions(entry):
        if latest is not None and not entry["compatibility"][version].get("verified_hosts"):
            continue
        release = published_release(entry["distribution"]["package"], version)
        if release is None:
            continue
        summary = release_summary(entry, version, release)
        if latest is None:
            latest = summary
        if summary["compatibility"].get("verified_hosts"):
            verified = summary
            break
    return {"latest_stable_release": latest, "latest_verified_release": verified}


def enrich(entry):
    manifest_path = entry.get("documentation", {}).get("manifest_path")
    if manifest_path:
        manifest = fetch_json(f"https://raw.githubusercontent.com/{entry['id']}/main/{quote(manifest_path)}")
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
        entry.update(extension_metadata(entry))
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
