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

Marketplace cards and details show the GitHub owner from `repository_url`,
or the hostname for other hosts. Hosting and maintenance are separate.
Only `deerflow-community` entries receive the community maintenance badge.

- **Extensions:** Use `distribution.type: pypi` and the exact PyPI package name.
  Supply `documentation.manifest_path` for package-owned localized copy, or
  provide `name`, `summary`, and `docs_url` directly.
- **Skills:** Use `distribution.type: git`, a full commit SHA in `ref`, and
  the package directory in `path`. Supply `name`, `summary`, and `docs_url`.
- **MCP:** Use `distribution.type: mcp-registry` with a server ID and version.
  Supply `name`, `summary`, and `docs_url`. The entry links to the registered
  server and its documentation.

For extensions with a manifest, the generated `catalog.json` keeps the registry
`id` (for example, `deer-flow/deerflow-extension-agent-teams`) and adds two
fields from `deerflow-extension.json`:

- `namespace` copies the manifest ID (for example, `community.agent-teams`).
  Match it against Gateway `GET /api/plugins` results, including documentation
  IDs such as `catalog/weknora` for backend-only extensions. Only the Gateway
  can confirm installation, enabled state and available pages.
- `icon` is an optional icon name. Use a fallback for absent or unknown names.

These fields are generated at build time. Omit them from registry submissions.
Entries without manifests retain their existing shape. The build rejects duplicate
namespaces so a client can associate each Gateway result with a single listing.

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

### Automatic compatibility reports

Pull requests test added and modified extension records against the latest
published DeerFlow release and the current main snapshot when its version
ends in `-dev`. Discovery pins both commits for the run. Each package needs
at least one passing host. A failed check on a tested host covered by its
declared range or verified list also fails the verdict. Deletions need no tests.
Leave the manual host version blank to use the same discovery.

A separate default-branch workflow reads GitHub job and step results and
updates one PR comment with links and JSON for the successful hosts.
For a successful same-repository PR targeting the default branch, it adds
missing verified hosts to the changed extension JSON files in a single commit.
Existing evidence, other package versions and declared ranges are preserved.
The commit requires the tested head SHA. For forks or blocked writes, use the
suggested records in the comment. Failed tests never count as verification.
The reporting job has no checkout and never executes extension code.

### Daily compatibility monitor

[Released extension compatibility](https://github.com/deer-flow/deer-flow-registry/actions/workflows/released-extension-compatibility.yml)
runs daily at 01:37 UTC. Use **Run workflow** on main with all fields blank
to run the same full check on demand. Each run resolves the latest stable
PyPI wheel for every listed extension and tests it against the latest formal
DeerFlow release and the current main commit. Identical host commits run once.
The tests come from the extension's matching release tag.

Open the run summary for individual job links. The verdict job uploads
`compat-status.json` for 30 days on scheduled and manual runs, including
failed verdicts. Each result records the package version, host revision,
required flag, job URL and status (`passed`, `failed`, `setup_failed` or
`missing`). A failed install or test needs investigation before attributing
it to the host. An optional failure can coexist with a passing verdict when
the extension passes on another host. The monitor does not modify listings
or open upstream issues.

### Public compatibility report

The [compatibility report](https://deer-flow.github.io/deer-flow-registry/compat-status.json)
is refreshed with each Pages deployment, including the daily build at 03:24 UTC.
It uses the latest full scheduled or manual run on main, including failed verdicts.
PR results and targeted reruns stay out of this feed. Check `generated_at` for
freshness and `run_id` for provenance. A failed job alone does not establish a host regression.

For a local preview, run `GITHUB_REPOSITORY=deer-flow/deer-flow-registry python scripts/publish_status.py`
after building the catalog. The footer link is hidden without a report.

### Extension download insights

The marketplace's [Insights page](https://deer-flow.github.io/deer-flow-registry/insight.html)
shows rolling download history (up to 180 completed UTC days), daily and
cumulative trends, package rankings, and individual extension details. The
existing Pages workflow refreshes `download-insights.json` on main, including
its scheduled 03:24 UTC deployment. No additional scheduled job, permissions,
or API key is needed.

Data comes from the public PyPIStats API and excludes known mirrors. CI and
repeat downloads are included; counts are not unique users. The current catalog is
the sole source of package names: all entries with extension kind and PyPI
distribution are included and deduplicated at build time. New entries and
removals automatically change the collection scope. Skill packs, MCP servers
and unlisted packages are excluded. Individual data failures are
reported as unavailable or without data, never as zero, and do not block
marketplace publication. Partial totals omit unavailable packages.

For local preview, first build the marketplace, then run
`python scripts/publish_insights.py` and serve `dist` as described above.
The latest observed UTC date and snapshot generation date are shown on the page.

## Experimental Skill Pack admission pilot

The `Skill admission pilot` is an experiment, not an open registration or
admission policy. The proposed workflow is provided as an inactive
[example](docs/examples/skill-admission-pilot.yml) for review. A maintainer
with workflow write permission must install it under `.github/workflows/`
before it can run automatically. Its fixture copies only the immutable source
coordinates from [Registry PR #18](https://github.com/deer-flow/deer-flow-registry/pull/18)
(head `7795712f9a1167e9b2371d6204e883cae0e118f1`). It never adds that entry to
`catalog/skills` or changes the generated marketplace.

The pilot fetches bounded public GitHub Git objects at the declared commit and
path, verifies each blob's size and Git hash, rejects links/submodules and
ambiguous or oversized packages, and finds each independent Skill root. A
root-level README/LICENSE/NOTICE outside the Skill directories is reported as
pack metadata, not scanned as a skill. Each Skill's complete directory is
passed as data to the existing `deerflow.skills.review.cli` at a pinned
upstream DeerFlow commit. It does not install or execute Skill scripts,
initialize an agent, contact MCP servers, or use an LLM API key.

The uploaded JSON contains source and scanner commits, per-Skill package
digests, severity counts and rule/location summaries. Raw excerpts and model
or scanner diagnostics are intentionally not published. `blocked`, `review`,
`passed` and `incomplete` are *pilot observations*. Infrastructure errors or
incomplete scans fail the workflow; complete scans with findings are reported
without implying admission. A static pass is not proof of operational safety,
privacy, functionality or compatibility with an external service.

To reproduce locally after checking out the pinned DeerFlow commit in `host`
and running `uv sync --locked --no-dev` inside `host/backend`:

```sh
python scripts/skill_admission.py \
  --entry tests/fixtures/health-vietnam-skill-admission.json \
  --host host --python host/backend/.venv/bin/python \
  --output skill-admission-pilot.json
```

Before opening Skill Pack registration, follow up separately on the required
CI gate, review/waiver policy, published evidence schema, source-to-install
identity, scanner updates, and any privacy or external-service checks.
