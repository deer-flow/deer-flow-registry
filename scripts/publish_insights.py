"""Build a best-effort, rolling PyPI download snapshot for the static marketplace."""
from datetime import date, datetime, timedelta, timezone
import json
from http.client import HTTPException
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
HISTORY_DAYS = 180
# Public PyPI releases independently verified before marketplace registration.
# Listed catalog packages always take precedence; no arbitrary prefix discovery.
EXTRA_PACKAGES = {
    "deerflow-extension-anysearch",
    "deerflow-extension-notebook-preview",
    "deerflow-extension-skill-review",
}
PACKAGE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def fetch_downloads(package):
    request = Request(
        f"https://pypistats.org/api/packages/{package}/overall?mirrors=false",
        headers={"Accept": "application/json", "User-Agent": "deer-flow-registry/1"},
    )
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def normalize(payload, package, today):
    """Validate the response; keep at most 180 completed UTC days."""
    if not isinstance(payload, dict) or payload.get("package") != package:
        raise ValueError("unexpected PyPIStats package")
    if not isinstance(payload.get("data"), list):
        raise ValueError("missing PyPIStats time series")
    start = today - timedelta(days=HISTORY_DAYS)
    daily = {}
    for row in payload["data"]:
        if not isinstance(row, dict):
            raise ValueError("invalid PyPIStats row")
        if row.get("category") != "without_mirrors":
            continue
        day = date.fromisoformat(row["date"])
        count = row["downloads"]
        if type(count) is not int or count < 0:
            raise ValueError("invalid download count")
        key = day.isoformat()
        if start <= day < today:
            if key in daily:
                raise ValueError("duplicate download date")
            daily[key] = count
    return dict(sorted(daily.items()))


def collect(entries, fetch=fetch_downloads, *, today=None, pause=None):
    """Collect catalog packages and a small curated set of pre-listing releases."""
    now = datetime.now(timezone.utc)
    today = today or now.date()
    pause = pause if pause is not None else lambda: time.sleep(0.8)
    packages = {name: {"package": name, "listed": False} for name in EXTRA_PACKAGES}
    for entry in entries:
        distribution = entry.get("distribution", {})
        if entry.get("kind") != "extension" or distribution.get("type") != "pypi":
            continue
        name = distribution["package"]
        if not isinstance(name, str) or not PACKAGE.fullmatch(name):
            raise ValueError("invalid catalog package name")
        packages[name] = {
            "package": name, "listed": True,
            "version": (entry.get("latest_stable_release") or {}).get("version"),
        }
    output = []
    halted = False
    deadline = time.monotonic() + 180
    for index, package in enumerate(sorted(packages)):
        item = packages[package]
        if halted or time.monotonic() >= deadline:
            item["status"] = "unavailable"
            output.append(item)
            continue
        if index:
            pause()
        try:
            daily = normalize(fetch(package), package, today)
            item["status"] = "available" if daily else "no_data"
            if daily:
                item["daily"] = daily
        except HTTPError as error:
            print(f"Download statistics unavailable for {package}: HTTP {error.code}")
            halted = error.code == 429
            error.close()
            item["status"] = "unavailable"
        except (URLError, OSError, HTTPException, ValueError, TypeError, KeyError) as error:
            # Download analytics must never prevent the marketplace from deploying.
            print(f"Download statistics unavailable for {package}: {type(error).__name__}")
            item["status"] = "unavailable"
        output.append(item)
    as_of = max((day for item in output for day in item.get("daily", {})), default=None)
    return {
        "schema_version": 1,
        "generated_at": now.isoformat(),
        "as_of": as_of,
        "history_days": HISTORY_DAYS,
        "window_start": (today - timedelta(days=HISTORY_DAYS)).isoformat(),
        "source": "https://pypistats.org/api/",
        "packages": output,
    }


def should_publish(env):
    """Match the existing Pages artifact publication gate."""
    return (env.get("GITHUB_ACTIONS") == "true"
            and env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_EVENT_NAME") in {"push", "schedule", "workflow_dispatch"})


def publish(entries, output):
    data = collect(entries)
    target = output / "download-insights.json"
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    available = sum(p["status"] == "available" for p in data["packages"])
    print(f"Download insights: {available}/{len(data['packages'])} packages with data; as of {data['as_of']}.")


def main():
    output = ROOT / "dist"
    catalog = json.loads((output / "catalog.json").read_text(encoding="utf-8"))
    publish(catalog["entries"], output)


if __name__ == "__main__":
    main()
