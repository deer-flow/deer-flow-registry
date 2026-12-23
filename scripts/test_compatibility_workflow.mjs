import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {test} from 'node:test';

// Run the actual github-script blocks without calling GitHub or writing files.
function script(path) {
  const yaml = fs.readFileSync(new URL('../.github/workflows/' + path, import.meta.url), 'utf8');
  const lines = yaml.split('\n');
  const start = lines.findIndex(line => /^\s+script: \|$/.test(line));
  const indent = lines[start].match(/^\s*/)[0].length;
  const body = [];
  for (const line of lines.slice(start + 1)) {
    if (line.trim() && line.match(/^\s*/)[0].length <= indent) break;
    body.push(line);
  }
  return '(async () => {\n' + body.join('\n') + '\n})()';
}
const repo = {owner: 'deer-flow', repo: 'deer-flow-registry'};
const runsUrl = 'https://github.com/deer-flow/deer-flow-registry/actions/runs/1/job/';
const job = (version, id, passed = true) => ({
  name: 'demo==' + version + ' on DeerFlow 2.2.0',
  id, html_url: runsUrl + id, conclusion: passed ? 'success' : 'failure',
  steps: [{name: 'Install the published wheel and run offline integration', conclusion: passed ? 'success' : 'failure'}],
});

test('reporter records evidence separately for every registered version', async () => {
  const jobs = [job('0.1.0', 10), job('0.1.1', 11), job('0.1.2', 12)];
  const repoId = 1;
  const source = {id: repoId, owner: {login: repo.owner}};
  const pr = {number: 20, head: {sha: 'a', repo: source, ref: 'test'}, base: {ref: 'main'}};
  const entry = {
    kind: 'extension', distribution: {type: 'pypi', package: 'demo'},
    compatibility: {'0.1.0': {}, '0.1.1': {}},
  };
  const rest = {
    pulls: {list: async () => ({data: [pr]}), listFiles: async () => [{filename: 'catalog/extensions/demo.json', status: 'modified'}]},
    actions: {listJobsForWorkflowRun: async () => jobs},
    repos: {getContent: async () => ({data: {type: 'file', encoding: 'base64', content: Buffer.from(JSON.stringify(entry)).toString('base64')}})},
    issues: {listComments: async () => [], createComment: async () => {}},
  };
  let commit;
  const context = {
    repo, payload: {repository: {id: repoId, default_branch: 'main'}, workflow_run: {
      id: 1, head_repository: source, head_sha: 'a', head_branch: 'test',
      conclusion: 'success', html_url: 'https://example.org/run',
    }},
  };
  await vm.runInNewContext(script('compatibility-report.yml'), {
    context, Buffer, process: {env: {GITHUB_SERVER_URL: 'https://github.com'}},
    github: {rest, paginate: async (fn, args) => fn(args), graphql: async (_, args) => {
      commit = args.input;
      return {createCommitOnBranch: {commit: {url: 'https://example.org/commit'}}};
    }}, core: {warning: message => { throw Error(message); }},
  });
  const actual = JSON.parse(Buffer.from(commit.fileChanges.additions[0].contents, 'base64')).compatibility;
  assert.deepEqual(actual, {
    '0.1.0': {verified_hosts: [{version: '2.2.0', ci_url: runsUrl + '10'}]},
    '0.1.1': {verified_hosts: [{version: '2.2.0', ci_url: runsUrl + '11'}]},
  });
});

test('one successfully tested version cannot satisfy another version with no passing host', async () => {
  const jobs = [job('0.1.0', 10), job('0.1.1', 11, false)];
  const expected = ['0.1.0', '0.1.1'].map(version => ({
    package: 'demo', version, repository: 'owner/demo', host_version: '2.2.0', host_ref: 'abc', required: false,
  }));
  const failed = [];
  const summary = {
    addHeading() {return this;}, addRaw() {return this;}, addTable() {return this;}, async write() {},
  };
  await vm.runInNewContext(script('released-extension-compatibility.yml'), {
    context: {repo, runId: 1}, process: {env: {MATRIX: JSON.stringify({include: expected}), GITHUB_RUN_ATTEMPT: '1'}},
    github: {rest: {actions: {listJobsForWorkflowRun: async () => jobs}}, paginate: async fn => fn()},
    core: {summary, setFailed: message => failed.push(message)},
    require: () => ({writeFileSync() {}}),
  });
  assert.match(failed.join('\n'), /demo==0\.1\.1/);
});
