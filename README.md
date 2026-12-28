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
records without contacting external registries. Builds fetch metadata for exact
registered PyPI versions and GitHub manifests; they never discover new extension versions. The site serves only static assets and does not execute
installers or connect to MCP servers.

Required metadata GETs retry temporary connection failures and HTTP
429/500/502/503/504 at most twice (2s and 4s backoff, respecting server
retry delays up to 30s). Builds use three concurrent enrichment workers.
If GitHub Raw still returns a temporary 5xx without a `Retry-After` header
or a transient transport error, required metadata can be read through GitHub's
Contents API at the same repository, ref (main or full commit SHA), and path.
Rate limiting, explicit server retry delays, and permission errors do not
trigger fallback.
Permanent errors, invalid JSON, and exhausted requests still fail the build;
no required metadata is silently dropped. Download statistics remain
best-effort and do not prevent deployment.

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

Each extension registers published versions by adding keys to its
`compatibility` object. Publishing to PyPI alone does not admit a release. For organization-hosted
extensions, DevOps detects matching PyPI wheels and GitHub Releases and
opens a draft Registry PR; external maintainers may open a PR directly.
Register the exact version (an empty object is sufficient to request
verification). New registrations should declare the intended required hosts
for maintainer review; existing automated drafts can still request verification
with an empty record. Preserve older records:

```json
{
  "compatibility": {
    "0.1.0": { "verified_hosts": [{ "version": "2.2.0", "ci_url": "https://github.com/OWNER/REPO/actions/runs/RUN_ID" }] },
    "0.1.1": { "required_hosts": ["2.2.0", "current-main"] }
  }
}
```

Use `requires_deerflow` for a maintainer-declared version range such as
`>=2.1.0`; a declaration is not evidence. Use `verified_hosts` for an
exact tested DeerFlow version with a passing CI result URL. A test against one
release does not establish a version range. Compatibility records only apply
to the matching published extension version. A development host record covers
only the specific snapshot in its linked CI job, not a formal DeerFlow release.
New development evidence records `host_commit` (the full tested SHA), so
different snapshots with the same version string remain distinct.

Declare mandatory admission targets for a package version using optional
`required_hosts`: exact formal versions (without a `v` prefix), `dev:<full 40-hex SHA>` in upstream main
history, and/or `current-main`. For a dev-only extension with a reviewed
pinned baseline, declare `dev:<SHA>` and use the same SHA in the DevOps
version-change check; current-main remains advisory unless explicitly
required. An extension that deliberately tracks main may instead declare
`["current-main"]` and use `host_ref: main`. For stable support,
declare the same formal versions that the extension's candidate CI requires.
These two declarations must be reviewed for agreement; historical
`verified_hosts` are evidence, not a continuing support commitment.
An older explicitly required formal host is included even when it is not
the latest. Required hosts must pass; optional incompatible hosts are
reported separately. Never infer a claimed range from a successful test.

The two declarations control different things. `required_hosts` determines
the compatibility matrix: each claim is resolved to a host and added to the
run, so it can pull in a formal release or a development snapshot the run
would otherwise not test. `requires_deerflow` only filters the matrix that
already exists — it marks the stable hosts in it as required and never adds
a host of its own. A range that names no host in the matrix therefore
requires nothing.

Both declarations shape the automatically discovered matrix. When a run pins
one specific DeerFlow version, that version is the only host it tests and the
declared claims are not resolved into additional hosts; the range then
applies to that single host alone.

```json
{
  "compatibility": {
    "0.2.0": {
      "required_hosts": ["2.1.0", "dev:8b4903f113b6bc13946ac71c524939c526313b4d"],
      "requires_deerflow": ">=2.2.0"
    }
  }
}
```

This record tests four hosts: the latest formal release `2.2.0` and the
current main snapshot `2.3.0-dev` that automatic discovery starts from, plus
the two declared in `required_hosts` — the older formal release `2.1.0` and
the pinned development snapshot. The pinned snapshot carries the same
`2.3.0-dev` version string as the current main but a different commit, so
it is a separate host and a separate job. `requires_deerflow` then marks the
stable releases already in that matrix that satisfy `>=2.2.0`, which here is
`2.2.0` alone. It changes no part of the matrix: `2.1.0` is present
because `required_hosts` asked for it, not because the range mentions it,
and the range cannot bring in a release that was not already planned.

Development snapshots are never filtered by `requires_deerflow`. The range
applies to formal releases only, so it neither marks a `-dev` host as required
nor removes one from the matrix; a development snapshot becomes required only
through `required_hosts`, either as `dev:<full 40-hex SHA>` for a pinned
snapshot or as `current-main` for the current one.

During the transition, scheduled and manual monitoring preserve the old
required checks for previously verified host versions when a record has neither
`required_hosts` nor `requires_deerflow`. Report rows identify this as
`required_source: "legacy_monitor"`, not a formal support declaration or new
registration admission requirement. An explicit declaration (including an empty
list) replaces the fallback. A previous formal release check never implies that
an untagged main commit with the same version is required. Maintainers can
migrate existing records gradually after reviewing their actual support targets.

The generated catalog preserves the registered history and adds two summaries:
`latest_stable_release` is the newest registered non-prerelease with a
non-yanked PyPI wheel, and `latest_verified_release` is the newest such
release with recorded verified hosts. Python and extension API requirements
come from that exact PyPI release's metadata. Both fields can be null.
The Marketplace lists only extensions with a verified release, displays that
version (development-only verification is marked), and pins installation to it.
A newer unregistered or unverified version never displaces the last verified
recommendation. Missing releases and releases without non-yanked wheels are
not recommended.

GitHub Actions validates pull requests and publishes the marketplace on pushes
to `main` and on a daily schedule. Deployments of DeerFlow can consume the same
versioned catalog format and add instance-local installation state.

## Verify a published extension

In Actions, run **Released extension compatibility** with a formal DeerFlow
release version, or a development version and its full upstream commit. Leave the extension input blank to test all catalogued PyPI
extensions at their latest verified registered versions (the Marketplace recommendation). You can select one extension by
package name or registry ID and optionally give an exact published version. Use a comma-separated list to select multiple packages.
The workflow installs the published wheel, pins the host libraries and runs
its GitHub release tag's offline Python tests. Use the individual passing job
URL to record compatibility for that exact extension version.

### Automatic compatibility reports

Pull requests test each newly registered or modified version record against the
latest published DeerFlow release, the current main snapshot, and any
explicitly required older formal releases or pinned development snapshots.
Identical commits are deduplicated; distinct development commits with the same
version are separate jobs and separate evidence. Metadata-only changes test the
newest registered version. Discovery pins host commits for the run.
Each package version needs at least one passing host with recordable evidence,
and every explicitly required target must pass. Before checkout and
installation, the planner compares the wheel's unconditional Extension API
requirements against the API version at each exact host commit. A proven
mismatch is `not_applicable`, not a failure or verification; a required
`not_applicable` target still blocks admission. Marker-dependent requirements
are checked by the actual install. The monitor report includes `failure_stage`
to distinguish dependency installation, offline integration, host/setup failures
and missing jobs, without changing existing result status values. Deletions need no tests.
Leave the manual host version blank to use the same discovery.

A separate default-branch workflow reads GitHub job and step results and
updates one PR comment with links and JSON for the successful hosts.
For a successful same-repository PR targeting the default branch, it adds
missing verified hosts to the changed extension JSON files in a single commit.
Existing evidence, other package versions and declared ranges are preserved.
The commit requires the tested head SHA. For forks or blocked writes, use the
suggested records in the comment. Failed tests never count as verification.
The reporting job never executes extension code. It checks out only its trusted
default-branch workflow revision to load the verifier, never the pull request
or extension. Automatic writeback is restricted to pure catalog-entry PRs.
The job uses its existing repository-scoped `GITHUB_TOKEN`, with `checks: write`
for the evidence check; no additional App or PAT credentials are required.

After a writeback, the reporting job
reads the exact new commit and its catalog JSON through the GitHub API,
requires the tested head as its sole parent, and checks that only the
verified hosts from successful integration jobs were appended. A distinct
`Registry compatibility evidence` check on the new SHA reports that result.
It does not rerun the original host integration matrix or grant a second
approval, and does not replace the original Registry build/compatibility
evidence. A reviewer must still inspect the PR and merge it manually. Any
writeback validation failure needs investigation, not a forced merge.

Run the lightweight verifier regressions locally with:

```sh
node --test scripts/test_verify_compatibility_writeback.cjs
```

### Daily compatibility monitor

[Released extension compatibility](https://github.com/deer-flow/deer-flow-registry/actions/workflows/released-extension-compatibility.yml)
runs daily at 01:37 UTC. Use **Run workflow** on main with all fields blank
to run the same full check on demand. Each run resolves the latest verified registered version with a non-yanked
PyPI wheel for each extension and tests it against the latest formal DeerFlow
release and the current main commit. Entries without a verified release are
not yet Marketplace recommendations and are tested through registration PRs. If all verified wheels
are missing or yanked, the planner logs that the entry is not tested and
omits it from the monitor matrix. An omitted version is not a passing
compatibility result. Identical host commits run once.
The tests come from the extension's matching release tag.

Open the run summary for individual job links. The verdict job uploads
`compat-status.json` for 30 days on scheduled and manual runs, including
failed verdicts. Each result records the package version, host revision,
required flag, job URL and status (`passed`, `failed`, `setup_failed`,
`missing` or `not_applicable`). A failed install or test needs investigation before attributing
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


## Metadata fetch failures

Compatibility planning uses the same retry, concurrency-safe metadata reads,
and fail-closed behavior described in [Build locally](#build-locally).
A missing release/file (404), authorization error, certificate error or invalid
metadata is not treated as a transient failure. Credentials are restricted to
`api.github.com` and are not forwarded on redirects, to PyPI or to raw hosts.

If compatibility planning still fails, the verdict explicitly fails with a
planning/setup message, integration does not run and no compatibility report
artifact is generated. In particular, a network outage cannot become passing
or failing extension compatibility evidence; the latest previously generated
full report remains available until a subsequent actual compatibility run.
