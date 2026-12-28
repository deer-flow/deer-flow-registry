import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {test} from 'node:test';

class Node {
  constructor() { this.children = []; this.textContent = ''; this.value = ''; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  get text() { return this.textContent + this.children.map(child => typeof child === 'string' ? child : child.text).join(' '); }
}
const source = fs.readFileSync(new URL('../site/app.js', import.meta.url), 'utf8');

async function marketplace(entries, entryId) {
  const nodes = new Map();
  const document = {
    documentElement: {},
    querySelector: key => {
      if (!nodes.has(key)) nodes.set(key, new Node());
      return nodes.get(key);
    },
    querySelectorAll: key => key === '#page-title span' ? [new Node(), new Node()] : [],
    createElement: () => new Node(),
    createTextNode: text => text,
  };
  const context = {
    document, navigator: {language: 'en-US'}, localStorage: {getItem() {}},
    location: {href: 'https://example.com/?entry=' + entryId},
    window: {addEventListener() {}}, URL, console,
    fetch: async () => ({ok: true, json: async () => ({entries})}),
  };
  await vm.runInNewContext('(async () => {' + source + '})()', context);
  return nodes;
}
const base = {
  id: 'owner/demo', kind: 'extension', name: 'Demo', summary: 'Demo extension',
  repository_url: 'https://github.com/owner/demo', support: {level: 'community-listed'},
  distribution: {package: 'demo', type: 'pypi'},
};
const verified = {
  version: '0.1.0', url: 'https://pypi.org/project/demo/0.1.0/',
  compatibility: {verified_hosts: [{version: '2.3.0-dev', ci_url: 'https://example.com/ci'}]},
};

test('list and detail use the older verified version, never the newer unverified one', async () => {
  const entry = {
    ...base, latest_stable_release: {version: '0.1.1'},
    latest_verified_release: verified,
  };
  const nodes = await marketplace([entry], entry.id);
  const grid = nodes.get('#entries').text;
  const detail = nodes.get('#detail-content').text;
  assert.match(grid, /v0\.1\.0/);
  assert.match(grid, /development snapshot/i);
  assert.match(detail, /demo==0\.1\.0/);
  assert.match(detail, /development snapshot/i);
  assert.doesNotMatch(grid + detail, /0\.1\.1/);
});
test('unverified first release is not discoverable even via a direct entry URL', async () => {
  const entry = {...base, latest_stable_release: {version: '0.1.0'}, latest_verified_release: null};
  const nodes = await marketplace([entry], entry.id);
  assert.equal(nodes.get('#entries').children.length, 0);
  assert.ok(!nodes.get('#detail').open);
});
