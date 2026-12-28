import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {createRequire} from 'node:module';
const {verifyWriteback} = createRequire(import.meta.url)('./verify_compatibility_writeback.cjs');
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
  const snapshotA = 'a'.repeat(40), snapshotB = 'b'.repeat(40);
  const jobs = [job('0.1.0', 10), job('0.1.1', 11), {...job('0.1.2', 12, false),steps:[
      {name:'Install the published wheel',conclusion:'failure'},
      {name:'Install the published wheel and run offline integration',conclusion:'skipped'},
    ]},
    {...job('0.1.3', 16, false),steps:[
      {name:'Install the published wheel',conclusion:'success'},
      {name:'Install the published wheel and run offline integration',conclusion:'failure'},
    ]},
    job('0.1.4',17),
    {...job('0.1.1',14),name:'demo==0.1.1 on DeerFlow 2.3.0-dev (commit '+snapshotA+')'},
    {...job('0.1.1',15),name:'demo==0.1.1 on DeerFlow 2.3.0-dev (commit '+snapshotB+')'},
    {...job('0.1.1', 13), name:'demo==0.1.1 on DeerFlow 2.3.0-dev', steps:[
      {name:'Host API requirement not applicable', conclusion:'success'},
      {name:'Install the published wheel and run offline integration', conclusion:'skipped'},
    ]}];
  const repoId = 1;
  const source = {id: repoId, owner: {login: repo.owner}};
  const oldSha = 'a'.repeat(40), newSha = 'b'.repeat(40);
  const pr = {number: 20, head: {sha: oldSha, repo: source, ref: 'test'}, base: {ref: 'main'}};
  const entry = {
    kind: 'extension', distribution: {type: 'pypi', package: 'demo'},
    compatibility: {'0.1.0': {}, '0.1.1': {}},
  };
  const rest = {
    pulls: {list: async () => ({data: [pr]}), listFiles: async () => [{filename: 'catalog/extensions/demo.json', status: 'modified'}]},
    actions: {listJobsForWorkflowRun: async () => jobs},
    repos: {
      getContent: async ({ref}) => ({data: {type: 'file', encoding: 'base64',
        content: ref === newSha ? commit.fileChanges.additions[0].contents : Buffer.from(JSON.stringify(entry)).toString('base64')}}),
      getCommit: async () => ({data:{sha:newSha,parents:[{sha:oldSha}],files:[{filename:'catalog/extensions/demo.json',status:'modified'}]}}),
    },
    checks: {create: async args => { check = args; }},
    issues: {listComments: async () => [], createComment: async args => { comment = args.body; }},
  };
  let commit, check, comment;
  const context = {
    repo, payload: {repository: {id: repoId, default_branch: 'main'}, workflow_run: {
      id: 1, head_repository: source, head_sha: oldSha, head_branch: 'test',
      conclusion: 'success', html_url: 'https://example.org/run',
    }},
  };
  await vm.runInNewContext(script('compatibility-report.yml'), {
    context, Buffer, structuredClone, process: {env: {GITHUB_SERVER_URL: 'https://github.com',GITHUB_WORKSPACE:'/test'}},
    require: () => ({verifyWriteback: args => {
      const clone = value => JSON.parse(JSON.stringify(value));
      return verifyWriteback({...args,commit:clone(args.commit),
        before:new Map([...args.before].map(([k,v])=>[k,clone(v)])),
        after:new Map([...args.after].map(([k,v])=>[k,clone(v)])),
        verified:new Map([...args.verified].map(([k,v])=>[k,clone(v)]))});
    }}),
    github: {rest, paginate: async (fn, args) => fn(args), graphql: async (_, args) => {
      commit = args.input;
      return {createCommitOnBranch: {commit: {oid:newSha,url: 'https://example.org/commit'}}};
    }}, core: {warning: message => { throw Error(message); },setFailed:message=>{throw Error(message)}},
  });
  assert.equal(check.conclusion,'success');
  assert.equal(check.head_sha,newSha);
  assert.match(comment,/Not applicable/);
  assert.match(comment,/Dependency installation failed/);
  assert.match(comment,/Offline integration failed/);
  const actual = JSON.parse(Buffer.from(commit.fileChanges.additions[0].contents, 'base64')).compatibility;
  assert.deepEqual(actual, {
    '0.1.0': {verified_hosts: [{version: '2.2.0', ci_url: runsUrl + '10'}]},
    '0.1.1': {verified_hosts: [{version: '2.2.0', ci_url: runsUrl + '11'},
      {version:'2.3.0-dev',ci_url:runsUrl+'14',host_commit:snapshotA},
      {version:'2.3.0-dev',ci_url:runsUrl+'15',host_commit:snapshotB}]},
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
    context: {repo, runId: 1}, process: {env: {MATRIX_RESULT:"success", MATRIX: JSON.stringify({include: expected}), GITHUB_RUN_ATTEMPT: '1'}},
    github: {rest: {actions: {listJobsForWorkflowRun: async () => jobs}}, paginate: async fn => fn()},
    core: {summary, setFailed: message => failed.push(message),setOutput(){}},
    require: () => ({writeFileSync() {}}),
  });
  assert.match(failed.join('\n'), /demo==0\.1\.1/);
});

test('not applicable is not passing evidence and required not applicable fails admission', async () => {
  for (const required of [false, true]) {
    const skipped = {...job('0.1.0', 10), steps: [
      {name:'Host API requirement not applicable', conclusion:'success'},
      {name:'Install the published wheel and run offline integration', conclusion:'skipped'},
    ]}
    const passing = {...job('0.1.0', 11), name:'demo==0.1.0 on DeerFlow 2.3.0-dev'}
    const expected = [
      {package:'demo',version:'0.1.0',host_version:'2.2.0',host_ref:'a',required,applicable:false},
      {package:'demo',version:'0.1.0',host_version:'2.3.0-dev',host_ref:'b',required:false,applicable:true},
    ];
    const failed = [];
    let report;
    const summary = {addHeading(){return this;},addRaw(){return this;},addTable(){return this;},async write(){}};
    await vm.runInNewContext(script('released-extension-compatibility.yml'), {
      context:{repo,runId:1},process:{env:{MATRIX_RESULT:"success",MATRIX:JSON.stringify({include:expected}),GITHUB_RUN_ATTEMPT:'1'}},
      github:{rest:{actions:{listJobsForWorkflowRun:async()=>[skipped,passing]}},paginate:async fn=>fn()},
      core:{summary,setFailed:message=>failed.push(message),setOutput(){}},require:()=>({writeFileSync:(_,data)=>{report=JSON.parse(data)}}),
    });
    assert.equal(report.results[0].status,'not_applicable');
    assert.equal(report.results[1].status,'passed');
    assert.equal(failed.length, required ? 1 : 0);
  }
});

test('failed planner fails admission without parsing an empty matrix or publishing false evidence', async () => {
  const failed = [];
  const summary = {addHeading(){return this;},addRaw(){return this;},addTable(){return this;},async write(){}};
  await vm.runInNewContext(script('released-extension-compatibility.yml'), {
    context:{repo,runId:1},process:{env:{MATRIX:'',MATRIX_RESULT:'failure',FULL_RUN:'true',GITHUB_RUN_ATTEMPT:'1'}},
    github:{paginate:async()=>{throw new Error('must not query jobs when planning failed')}},
    core:{summary,setFailed:m=>failed.push(m),setOutput:()=>{throw new Error('must not mark a report as written')}},
    require:()=>({writeFileSync(){throw new Error('must not write a fabricated compatibility report')}}),
  });
  assert.match(failed.join(' '), /planning failed/i);
});

test('successful planner with malformed matrix still fails without fabricating a report', async () => {
  const failed = [];
  await vm.runInNewContext(script('released-extension-compatibility.yml'), {
    process:{env:{MATRIX:'{"include":[]}',MATRIX_RESULT:'success'}},
    core:{setFailed:message=>failed.push(message)},
    require:()=>({writeFileSync(){throw new Error('no false report')}}),
  });
  assert.match(failed.join(' '), /invalid or empty matrix/);
});

test('verdict distinguishes dependency installation and offline integration failures', async () => {
  const install = conclusion => ({name:'Install the published wheel',conclusion});
  const integration = conclusion => ({name:'Install the published wheel and run offline integration',conclusion});
  const jobs = [
    {...job('0.1.0',10,false),steps:[install('failure'),integration('skipped')]},
    {...job('0.1.1',11,false),steps:[install('success'),integration('failure')]},
    {...job('0.1.2',12,false),steps:[install('skipped'),integration('skipped')]},
    {...job('0.1.3',13),steps:[install('success'),integration('success')]},
  ];
  const expected = ['0.1.0','0.1.1','0.1.2','0.1.3'].map(version=>({
    package:'demo',version,host_version:'2.2.0',host_ref:'abc',required:true,applicable:true
  }));
  let report;
  const summary = {addHeading(){return this;},addRaw(){return this;},addTable(){return this;},async write(){}};
  await vm.runInNewContext(script('released-extension-compatibility.yml'), {
    context:{repo,runId:1},process:{env:{MATRIX_RESULT:'success',MATRIX:JSON.stringify({include:expected}),GITHUB_RUN_ATTEMPT:'1'}},
    github:{rest:{actions:{listJobsForWorkflowRun:async()=>jobs}},paginate:async fn=>fn()},
    core:{summary,setFailed(){},setOutput(){}},require:()=>({writeFileSync:(_,data)=>{report=JSON.parse(data)}}),
  });
  assert.deepEqual(report.results.map(({status,failure_stage})=>[status,failure_stage]), [
    ['failed','dependency_install'],['failed','offline_integration'],
    ['setup_failed','setup'],['passed',null]
  ]);
});
