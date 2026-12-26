"use strict";

const assert = require("node:assert/strict");

const CATALOG_PATH = /^catalog\/extensions\/[a-zA-Z0-9._-]+\.json$/;
const SHA = /^[0-9a-f]{40}$/;
const HOST = /^\d+\.\d+\.\d+(?:-dev)?$/;
const JOB_URL = /^https:\/\/github\.com\/deer-flow\/deer-flow-registry\/actions\/runs\/\d+\/job\/\d+$/;

/**
 * Verify a report-only commit using API-read JSON and successful job evidence.
 * The caller must obtain verified from the trusted compatibility run's actual
 * job/step results, never from PR content or user-supplied links.
 */
function verifyWriteback({testedHead, newHead, commit, before, after, verified}) {
  assert(SHA.test(testedHead) && SHA.test(newHead) && commit.sha === newHead,
    "invalid writeback commit identity");
  assert.deepEqual(commit.parents.map(parent => parent.sha), [testedHead],
    "writeback must have the tested head as its only parent");
  assert(commit.files.length > 0 && commit.files.length < 100,
    "unexpected or potentially truncated writeback file list");
  const paths = commit.files.map(file => {
    assert(CATALOG_PATH.test(file.filename) && file.status === "modified",
      "writeback may only modify existing catalog JSON paths in the tested tree");
    return file.filename;
  });
  assert.equal(new Set(paths).size, paths.length, "duplicate writeback path");
  assert.deepEqual([...before.keys()].sort(), [...paths].sort(), "unexpected pre-writeback paths");
  assert.deepEqual([...after.keys()].sort(), [...paths].sort(), "unexpected readback paths");

  let added = 0;
  for (const path of paths) {
    const entry = before.get(path);
    assert(entry?.kind === "extension" && entry.distribution?.type === "pypi",
      "invalid catalog extension record");
    const evidence = verified.get(entry.distribution.package);
    assert(evidence && Object.keys(evidence).length > 0, "no passing evidence for package");
    const expected = structuredClone(entry);
    expected.compatibility ??= {};
    let changed = false;
    for (const [version, result] of Object.entries(evidence)) {
      assert(/^\d[0-9A-Za-z.+!-]*$/.test(version), "invalid package version");
      // An evidence-only commit must never register a new version.
      if (!Object.hasOwn(expected.compatibility, version)) continue;
      const record = expected.compatibility[version];
      const hosts = record.verified_hosts ??= [];
      for (const host of result.verified_hosts) {
        assert(HOST.test(host.version) && JOB_URL.test(host.ci_url), "invalid verified host evidence");
        if (host.host_commit !== undefined) {
          assert(host.version.endsWith("-dev") && SHA.test(host.host_commit), "invalid development host commit");
        }
        if (hosts.some(old => old.version === host.version && old.host_commit === host.host_commit)) continue;
        hosts.push({version:host.version, ci_url:host.ci_url, ...(host.host_commit ? {host_commit:host.host_commit} : {})});
        changed = true;
        added++;
      }
    }
    assert(changed, "writeback must add at least one new verified host per changed file");
    assert.deepEqual(after.get(path), expected, "writeback differs from verified additions");
  }
  return added;
}

module.exports = {verifyWriteback};
