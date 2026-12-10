# DeerFlow Registry

A curated directory for DeerFlow extensions, Skill packs, and MCP servers.
Each record under `catalog/` identifies an independently maintained project.
GitHub Pages serves both the public marketplace and `catalog.json`.

## Build locally

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/build.py
python -m http.server 8000 --directory dist
```

Open http://localhost:8000. Use `python scripts/build.py --validate` to validate
records without contacting external registries. Builds fetch public PyPI and
GitHub metadata. The site serves only static assets and does not execute
installers or connect to MCP servers.

## Contribute an entry

Add one JSON file under `catalog/extensions/`, `catalog/skills/`, or `catalog/mcp/`.
Use an ID based on the owning repository and keep it stable. Include a repository,
the source used for distribution, and a public issue URL. Confirm who maintains
the entry before listing their GitHub user or team in `support.maintainers`.
The default support level is `community-listed`. Registry maintainers can approve
`deerflow-community` when ongoing support and validation are agreed.

- **Extensions:** Use `distribution.type: pypi` and the exact PyPI package name.
  Supply `documentation.manifest_path` for package-owned localized copy, or
  provide `name`, `summary`, and `docs_url` directly.
- **Skills:** Use `distribution.type: git`, a full commit SHA in `ref`, and
  the package directory in `path`. Supply `name`, `summary`, and `docs_url`.
- **MCP:** Use `distribution.type: mcp-registry` with a server ID and version.
  Supply `name`, `summary`, and `docs_url`. The entry links to the registered
  server and its documentation.

PyPI releases are fetched during the build. The recommended release excludes
prereleases and yanked files. Python and extension API requirements come from
PyPI metadata. Add optional `compatibility` keyed by the published extension version.
Use `requires_deerflow` for a maintainer-declared version range such as `>=2.1.0`.
Use `verified_hosts` for released DeerFlow versions such as `2.2.0`, with a passing
CI run URL for each. Tests against unreleased commits do not establish release
compatibility. A test against one release does not establish a version range.
Compatibility records only apply to the matching published extension version. A development host record covers only the specific snapshot in its linked CI job.

GitHub Actions validates pull requests and publishes the marketplace on pushes
to `main` and on a daily schedule. Deployments of DeerFlow can consume the same
versioned catalog format and add instance-local installation state.

## Verify a published extension

In Actions, run **Released extension compatibility** with a formal DeerFlow
release version, or a development version and its full upstream commit. Leave the extension input blank to test all catalogued PyPI
extensions at their latest stable versions. You can select one extension by
package name or registry ID and optionally give an exact published version. Use a comma-separated list to select multiple packages.
The workflow installs the published wheel, pins the host libraries and runs
its GitHub release tag's offline Python tests. Use the individual passing job
URL to record compatibility for that exact extension version.
