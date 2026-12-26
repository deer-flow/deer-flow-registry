"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {verifyWriteback} = require("./verify_compatibility_writeback.cjs");

function fixture() {
  const path = "catalog/extensions/demo.json";
  const host = {version:"2.2.0",ci_url:"https://github.com/deer-flow/deer-flow-registry/actions/runs/123/job/456"};
  const old = {kind:"extension",category:"governance",distribution:{type:"pypi",package:"demo"},compatibility:{"0.1.0":{verified_hosts:[{version:"2.2.0",ci_url:"https://github.com/deer-flow/deer-flow-registry/actions/runs/12/job/34"}]},"0.2.0":{requires_deerflow:">=2.2.0"}}};
  const next = structuredClone(old);
  next.compatibility["0.2.0"].verified_hosts = [host];
  return {testedHead:"a".repeat(40),newHead:"b".repeat(40),
    commit:{sha:"b".repeat(40),parents:[{sha:"a".repeat(40)}],files:[{filename:path,status:"modified"}]},
    before:new Map([[path,old]]),after:new Map([[path,next]]),
    verified:new Map([["demo",{"0.2.0":{verified_hosts:[host]}}]]),path};
}
test("accepts only a verified host appended to the exact tested parent", () => {
  assert.equal(verifyWriteback(fixture()), 1);
});
test("rejects unrelated metadata changes", () => {
  const x=fixture();x.after.get(x.path).category="other";
  assert.throws(()=>verifyWriteback(x));
});
test("rejects altered existing compatibility evidence", () => {
  const x=fixture();x.after.get(x.path).compatibility["0.1.0"].verified_hosts[0].ci_url="https://example.invalid/forged";
  assert.throws(()=>verifyWriteback(x));
});
test("rejects a claimed passing host not supplied by verified jobs", () => {
  const x=fixture();x.after.get(x.path).compatibility["0.2.0"].verified_hosts.push({version:"2.3.0-dev",ci_url:"https://example.invalid/fake"});
  assert.throws(()=>verifyWriteback(x));
});
test("rejects unrelated files or a stale parent", () => {
  const x=fixture();x.commit.files.push({filename:"README.md",status:"modified"}); assert.throws(()=>verifyWriteback(x));
  const y=fixture();y.commit.parents[0].sha="c".repeat(40);assert.throws(()=>verifyWriteback(y));
});
test("rejects missing readback and non-modified catalog files", () => {
  const x=fixture();x.after.clear();assert.throws(()=>verifyWriteback(x));
  const y=fixture();y.commit.files[0].status="renamed";assert.throws(()=>verifyWriteback(y));
});
test("rejects no-op writeback and unrecognized package", () => {
  const x=fixture();x.after.set(x.path,structuredClone(x.before.get(x.path)));assert.throws(()=>verifyWriteback(x));
  const y=fixture();y.verified.clear();assert.throws(()=>verifyWriteback(y));
});

test("does not register a version inferred from extra passing job evidence", () => {
  const x=fixture();
  x.verified.get("demo")["9.9.9"] = x.verified.get("demo")["0.2.0"];
  assert.equal(verifyWriteback(x), 1);
  x.after.get(x.path).compatibility["9.9.9"] = structuredClone(x.after.get(x.path).compatibility["0.2.0"]);
  assert.throws(()=>verifyWriteback(x));
});

test("keeps distinct exact development snapshots with the same version", () => {
  const x=fixture();
  const a={version:"2.3.0-dev",host_commit:"a".repeat(40),ci_url:"https://github.com/deer-flow/deer-flow-registry/actions/runs/123/job/1"};
  const b={...a,host_commit:"b".repeat(40),ci_url:"https://github.com/deer-flow/deer-flow-registry/actions/runs/123/job/2"};
  x.verified.get("demo")["0.2.0"].verified_hosts=[a,b];
  x.after.get(x.path).compatibility["0.2.0"].verified_hosts=structuredClone([a,b]);
  assert.equal(verifyWriteback(x),2);
  x.after.get(x.path).compatibility["0.2.0"].verified_hosts[0].host_commit="c".repeat(40);
  assert.throws(()=>verifyWriteback(x));
});
