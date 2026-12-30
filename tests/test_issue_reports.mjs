import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {IssueReportStore, reportConfiguration, publicReportConfiguration, validateReport, githubIssue} from '../cloudflare/issue-reports.mjs';
import {basicDiagnostics, initIssueReporting} from '../static/report-issue.mjs';

const origin = 'https://cloneardo.example';
const environment = () => ({FEEDBACK_ENABLED: 'true', FEEDBACK_ORIGIN: origin,
  FEEDBACK_GITHUB_REPOSITORY: 'owner/private-feedback', FEEDBACK_TURNSTILE_SITE_KEY: 'sitekey_for_unit_tests_only',
  FEEDBACK_TURNSTILE_SECRET: 'turnstile_secret_for_unit_tests', FEEDBACK_GITHUB_TOKEN: 'github_pat_test_not_a_real_token',
  FEEDBACK_HASH_SECRET: 'hash_secret_for_unit_tests_at_least_32', CF_VERSION_METADATA: {id: 'test-version'}});
const draft = (extra = {}) => {
  const id = crypto.randomUUID();
  return {id, description: 'The button was not responding.', email: '', diagnostics: null, turnstile_token: 'token:' + id, ...extra};
};
function request(body, {headers = {}, path = '/api/issue-reports', method = 'POST', raw = false} = {}) {
  return new Request(origin + path, {method, headers: {'Origin': origin, 'Content-Type': 'application/json',
    'CF-Connecting-IP': '192.0.2.1', ...headers}, ...(method === 'GET' ? {} : {body: raw ? body : JSON.stringify(body), duplex: 'half'})});
}
class Storage {
  constructor() { this.data = new Map(); this.tail = Promise.resolve(); this.alarm = null; }
  async get(key) { return structuredClone(this.data.get(key)); }
  async put(key, value) { this.data.set(key, structuredClone(value)); }
  async delete(keys) { for (const key of Array.isArray(keys) ? keys : [keys]) this.data.delete(key); }
  async list({prefix = '', limit = Infinity} = {}) {
    return new Map([...this.data].filter(([key]) => key.startsWith(prefix)).slice(0, limit).map(([k, v]) => [k, structuredClone(v)]));
  }
  async getAlarm() { return this.alarm; }
  async setAlarm(time) { this.alarm = time; }
  async deleteAlarm() { this.alarm = null; }
  transaction(fn) {
    const result = this.tail.then(async () => {
      const before = structuredClone(this.data);
      try { return await fn(this); } catch (error) { this.data = before; throw error; }
    });
    this.tail = result.catch(() => {});
    return result;
  }
}
function harness(overrides = {}) {
  const env = {...environment(), ...overrides}, storage = new Storage();
  let now = Date.UTC(2026, 11, 15, 12), store;
  const remote = {calls: [], issues: [], tokenOverrides: {}, repoOverrides: {}, postStatus: 201,
    loseAck: false, noCreate: false, listStatus: 200, beforeVerify: null,
    async fetch(url, init) {
      this.calls.push({url, init});
      assert.equal(init.redirect, 'manual');
      if (url.includes('/siteverify')) {
        assert.equal(new URL(url).hostname, 'challenges.cloudflare.com');
        assert.equal(init.headers.Authorization, undefined);
        if (this.beforeVerify) await this.beforeVerify();
        const data = JSON.parse(init.body);
        assert.deepEqual(Object.keys(data).sort(), ['response', 'secret']);
        return Response.json({success: true, hostname: 'cloneardo.example', action: 'report_issue',
          cdata: data.response.slice(6), ...this.tokenOverrides});
      }
      assert.equal(new URL(url).hostname, 'api.github.com');
      assert.equal(init.headers.Authorization, 'Bearer ' + env.FEEDBACK_GITHUB_TOKEN);
      if (init.method === 'POST') {
        assert.equal(url, 'https://api.github.com/repos/owner/private-feedback/issues');
        const issue = {...JSON.parse(init.body), number: this.issues.length + 1};
        if (!this.noCreate && this.postStatus === 201) this.issues.push(issue);
        if (this.loseAck) throw new Error('Secret-bearing upstream error must not be exposed');
        return Response.json({number: issue.number}, {status: this.postStatus});
      }
      if (url.includes('/issues?')) return Response.json(this.issues, {status: this.listStatus});
      return Response.json({private: true, visibility: 'private', full_name: env.FEEDBACK_GITHUB_REPOSITORY,
        has_issues: true, archived: false, ...this.repoOverrides});
    },
    get posts() { return this.calls.filter(call => call.url.includes('api.github.com') && call.init.method === 'POST'); },
  };
  function restart() {
    store = new IssueReportStore({storage, blockConcurrencyWhile: f => f()}, env, {now: () => now, fetch: remote.fetch.bind(remote)});
    return store.ready;
  }
  restart();
  return {env, remote, storage, restart, get store() { return store; }, advance(ms) { now += ms; },
    submit(value = draft(), options = {}) { return store.fetch(request(value, options)); }};
}

test('unexpected failures log a safe stage without sensitive exception details', async () => {
  const h = harness();
  await h.store.ready;
  const logs = [];
  const previous = console.error;
  console.error = (...args) => logs.push(args.join(' '));
  try {
    h.store.hash = async () => { throw new TypeError('sensitive-token-email-report-text'); };
    const result = await h.submit();
    assert.equal(result.status, 503);
    assert.deepEqual(logs, ['issue-report-failure {"stage":"hash-ip","kind":"TypeError","status":503}']);
    assert.ok(!JSON.stringify(await result.json()).includes('sensitive'));
  } finally { console.error = previous; }
});

test('reporting fails closed and public config contains no credentials or private repository', async () => {
  const env = environment();
  assert.ok(reportConfiguration(env));
  for (const [field, value] of Object.entries({FEEDBACK_ENABLED: 'false', FEEDBACK_ORIGIN: origin + '/',
    FEEDBACK_GITHUB_REPOSITORY: 'owner/cloneardo', FEEDBACK_TURNSTILE_SITE_KEY: '1x00000000000000000000AA',
    FEEDBACK_TURNSTILE_SECRET: '', FEEDBACK_GITHUB_TOKEN: 'ghp_broad_classic_token', FEEDBACK_HASH_SECRET: 'short'})) {
    const invalid = {...env, [field]: value};
    assert.equal(reportConfiguration(invalid), null, field);
    assert.deepEqual(await publicReportConfiguration(invalid).json(), {enabled: false});
  }
  assert.deepEqual(await publicReportConfiguration(env).json(), {enabled: true, site_key: env.FEEDBACK_TURNSTILE_SITE_KEY,
    max_description: 5000, app_version: 'test-version'});
  const h = harness({FEEDBACK_ENABLED: 'false'});
  assert.equal((await h.submit()).status, 503);
  assert.equal(h.remote.calls.length, 0);
});

test('same origin, POST, JSON and protected edge IP are required; no upload or report-list endpoint exists', async () => {
  for (const [options, expected] of [
    [{headers: {Origin: 'https://evil.example'}}, 403], [{headers: {'Sec-Fetch-Site': 'cross-site'}}, 403],
    [{headers: {'Content-Type': 'multipart/form-data'}}, 415], [{headers: {'Content-Type': 'text/plain'}}, 415],
    [{headers: {'CF-Connecting-IP': ''}}, 403], [{headers: {'CF-Connecting-IP': 'not-an-ip'}}, 403],
    [{method: 'GET'}, 405], [{path: '/api/issue-reports/private'}, 404],
  ]) {
    const h = harness(), response = await h.submit(draft(), options);
    assert.equal(response.status, expected);
    assert.equal(response.headers.get('Cache-Control'), 'no-store');
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), null);
    assert.equal(h.remote.calls.length, 0);
  }
});

test('strict validation rejects hidden fields, invalid diagnostics and controls before external calls', async () => {
  const cases = [null, [], draft({description: 'short'}), draft({description: 'a'.repeat(5001)}),
    draft({description: 'bad\u0000control character'}), draft({email: 'a@example.com\r\nBcc: other@example.com'}),
    draft({diagnostics: {browser: 'Chrome 123', page: 'analysis', sequence: 'ACGT'}}),
    draft({diagnostics: {browser: {toString: 'Chrome'}, page: 'analysis'}}), draft({diagnostics: {browser: 'Chrome 123', page: '/?name=private'}}),
    draft({attachment: 'file'}), draft({turnstile_token: 'x'.repeat(2049)}), draft({id: '../secrets'})];
  for (const value of cases) {
    const h = harness();
    assert.equal((await h.submit(value)).status, 400);
    assert.equal(h.remote.calls.length, 0);
  }
  assert.equal(validateReport(draft({description: 'Caf\u0065\u0301\r\nbutton did not work'})).description, 'Caf\u00e9\nbutton did not work');
});

test('body cap counts actual streamed bytes without trusting Content-Length, and invalid UTF-8 is rejected', async () => {
  const h = harness();
  const stream = new ReadableStream({start(controller) {
    controller.enqueue(new Uint8Array(16000)); controller.enqueue(new Uint8Array(16000)); controller.close();
  }});
  assert.equal((await h.submit(stream, {raw: true, headers: {'Content-Length': '2'}})).status, 413);
  assert.equal((await h.submit(draft(), {headers: {'Content-Length': '99999'}})).status, 413);
  assert.equal((await h.submit(new Uint8Array([0xff, 0xfe]), {raw: true})).status, 400);
  assert.equal(h.remote.calls.length, 0);
});

test('Turnstile success, hostname, action and report ID all have to match', async () => {
  for (const bad of [{success: false}, {hostname: 'attacker.example'}, {action: 'login'}, {cdata: crypto.randomUUID()}]) {
    const h = harness(); h.remote.tokenOverrides = bad;
    assert.equal((await h.submit()).status, 400);
    assert.equal(h.remote.calls.length, 1);
    assert.equal(h.remote.posts.length, 0);
  }
});

test('a public, mismatched, archived or issue-disabled repository never receives a report', async () => {
  for (const bad of [{private: false}, {visibility: 'public'}, {full_name: 'owner/source'}, {archived: true}, {has_issues: false}]) {
    const h = harness(); h.remote.repoOverrides = bad;
    assert.equal((await h.submit()).status, 503);
    assert.equal(h.remote.posts.length, 0);
  }
});

test('successful private delivery escapes Markdown and persists no report text, email, token or raw IP', async () => {
  const h = harness(), value = draft({description: '@everyone\n![tracking](https://evil.example)\n<script>bad()</script>\n```\n# heading',
    email: 'private.person@example.com', diagnostics: {browser: 'Firefox 140', page: 'analysis'}});
  const result = await h.submit(value);
  assert.equal(result.status, 201);
  assert.deepEqual(await result.json(), {ok: true, report_id: value.id});
  const issue = h.remote.issues[0];
  for (const line of value.description.split('\n')) assert.ok(issue.body.includes('\n    ' + line));
  assert.ok(issue.body.startsWith('<!-- cloneardo-report:' + value.id + ' -->\n'));
  assert.match(issue.body, /Browser: Firefox 140/);
  const saved = JSON.stringify([...h.storage.data]);
  for (const privateText of [value.description, value.email, value.turnstile_token, '192.0.2.1', h.env.FEEDBACK_GITHUB_TOKEN]) {
    assert.equal(saved.includes(privateText), false);
  }
  assert.doesNotMatch(githubIssue(validateReport(draft()), 'private-version', Date.now()).body, /Technical details|private-version/);
});

test('duplicate acknowledgement survives restart, while changed draft IDs are rejected', async () => {
  const h = harness(), value = draft();
  assert.equal((await h.submit(value)).status, 201);
  await h.restart();
  assert.equal((await h.submit(value)).status, 200);
  assert.equal(h.remote.posts.length, 1);
  assert.equal((await h.submit({...value, description: 'Different draft with same identifier'})).status, 409);
});

test('simultaneous same-ID submissions cannot create two issues', async () => {
  const h = harness(), value = draft();
  const results = await Promise.all([h.submit(value), h.submit(value)]);
  assert.ok(results.some(result => result.status === 201));
  assert.ok(results.every(result => [200, 201, 409].includes(result.status)));
  assert.equal(h.remote.posts.length, 1);
});

test('lost GitHub acknowledgement is reconciled after restart without repeating the POST', async () => {
  const h = harness(), value = draft(); h.remote.loseAck = true;
  const failed = await h.submit(value);
  assert.equal(failed.status, 503);
  const error = await failed.json();
  assert.equal(error.retry_same_report, true);
  assert.doesNotMatch(error.error, /Secret-bearing/);
  await h.restart();
  h.remote.loseAck = false;
  assert.equal((await h.submit(value)).status, 200);
  assert.equal(h.remote.posts.length, 1);
});

test('an uncertain send with no found issue stays unconfirmed instead of blindly posting again', async () => {
  const h = harness(), value = draft(); h.remote.noCreate = true; h.remote.loseAck = true;
  assert.equal((await h.submit(value)).status, 503);
  await h.restart(); h.remote.loseAck = false;
  const retry = await h.submit(value);
  assert.equal(retry.status, 503);
  assert.equal((await retry.json()).retry_same_report, true);
  assert.equal(h.remote.posts.length, 1);
});

test('known GitHub rejection permits a later retry; 5xx stays uncertain', async () => {
  const h = harness(), value = draft(); h.remote.postStatus = 403;
  assert.equal((await (await h.submit(value)).json()).retry_same_report, false);
  h.remote.postStatus = 201;
  assert.equal((await h.submit(value)).status, 201);
  const other = harness(); other.remote.postStatus = 500;
  assert.equal((await (await other.submit()).json()).retry_same_report, true);
});

test('per-IP report caps are atomic, persist across restart, and duplicate receipts do not consume them', async () => {
  const h = harness(), values = Array.from({length: 6}, () => draft());
  const results = await Promise.all(values.map(value => h.submit(value)));
  assert.equal(results.filter(result => result.status === 201).length, 5);
  assert.equal(results.filter(result => result.status === 429).length, 1);
  await h.restart();
  assert.equal((await h.submit()).status, 429);
  const successful = values[results.findIndex(result => result.status === 201)];
  assert.equal((await h.submit(successful)).status, 200);
  h.advance(3600000);
  assert.equal((await h.submit()).status, 201);
});

test('failed attempts and global reports have durable caps across many IP addresses', async () => {
  const h = harness(); h.remote.tokenOverrides = {success: false};
  for (let i = 0; i < 10; i++) assert.equal((await h.submit()).status, 400);
  const limited = await h.submit();
  assert.equal(limited.status, 429); assert.ok(limited.headers.get('Retry-After'));
  assert.equal(h.remote.calls.length, 10);
  const global = harness();
  for (let i = 0; i < 100; i++) {
    global.advance(1000);
    assert.equal((await global.submit(draft(), {headers: {'CF-Connecting-IP': '192.0.2.' + (i + 1)}})).status, 201);
  }
  global.advance(60000); await global.restart();
  assert.equal((await global.submit(draft(), {headers: {'CF-Connecting-IP': '198.51.100.1'}})).status, 429);
  assert.equal(global.remote.posts.length, 100);
});

test('cleanup is not postponed by traffic and expires receipts without a new submission', async () => {
  const h = harness(); await h.submit();
  const alarm = h.storage.alarm;
  h.advance(10000); await h.submit();
  assert.equal(h.storage.alarm, alarm);
  h.advance(4 * 86400000); h.storage.alarm = null; await h.store.alarm();
  assert.equal(h.storage.data.size, 0); assert.equal(h.storage.alarm, null);
});

test('basic diagnostics allow only browser family/major and page category, never URL, OS or full UA', () => {
  assert.deepEqual(basicDiagnostics('secret-machine Windows Chrome/143.4.5 Edg/143.1.2', '/'), {browser: 'Edge 143', page: 'analysis'});
  assert.deepEqual(basicDiagnostics('private agent Version/18.5 Safari/604', '/how-it-works'), {browser: 'Safari 18', page: 'methods'});
  assert.deepEqual(basicDiagnostics('private device', '/?clone=private'), {browser: 'Other', page: 'other'});
});

function browserHarness() {
  const nodes = new Map();
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, {id, value: '', checked: false, hidden: false, clientWidth: 260, listeners: {},
      addEventListener(event, fn) { this.listeners[event] = fn; }, focus() { doc.activeElement = this; },
      checkValidity() { return get('reportDescription').value.length >= 10; },
      reset() { get('reportDescription').value = ''; get('reportEmail').value = ''; get('reportDiagnostics').checked = false; },
      showModal() { this.open = true; }, close() { this.open = false; this.listeners.close(); },
      async fire(event) { await this.listeners[event]?.({preventDefault() {}}); },
    });
    return nodes.get(id);
  };
  const doc = {getElementById: get, head: {append() { throw new Error('Unexpected third-party script'); }}};
  const calls = [], widgets = [];
  let mode = 'success';
  const win = {crypto, navigator: {userAgent: 'Chrome/143.0 secret OS'}, location: {pathname: '/', search: '?private'},
    setTimeout, clearTimeout, turnstile: {render(target, options) { widgets.push(options); options.callback('verified'); return widgets.length; }, remove() {}},
    async fetch(path, init) {
      calls.push({path, init});
      if (path.endsWith('/config')) return Response.json({enabled: true, site_key: 'test', app_version: 'v1'});
      if (mode === 'network') throw new Error('Network failed');
      if (mode === 'known-error') return Response.json({error: 'Try later', retry_same_report: false}, {status: 429});
      return Response.json({ok: true, report_id: JSON.parse(init.body).id}, {status: 201});
    }};
  initIssueReporting(doc, win);
  return {get, doc, calls, widgets, win, setMode(value) { mode = value; },
    async open() { await get('reportIssueOpen').fire('click'); for (let i = 0; i < 10; i++) await new Promise(setImmediate); },
    async fill() { get('reportDescription').value = 'An example private issue report.'; await get('reportIssueForm').fire('input'); },
    post() { return get('reportIssueForm').fire('submit'); }};
}

test('footer form is lazy, fits compact verification, restores focus, and submits only opted-in fields', async () => {
  const h = browserHarness();
  assert.equal(h.calls.length, 0);
  await h.open(); await h.fill();
  assert.equal(h.widgets[0].size, 'compact');
  await h.post();
  const body = JSON.parse(h.calls.at(-1).init.body);
  assert.deepEqual(Object.keys(body).sort(), ['description', 'diagnostics', 'email', 'id', 'turnstile_token']);
  assert.equal(body.diagnostics, null);
  assert.match(h.get('reportIssueStatus').textContent, /Report received/);
  assert.equal(h.get('reportDescription').value, '');
  await h.get('reportIssueClose').fire('click');
  assert.equal(h.doc.activeElement, h.get('reportIssueOpen'));
});

test('unconfirmed browser send retains draft and identical ID across close, reopen and retry', async () => {
  const h = browserHarness(); await h.open(); await h.fill(); h.setMode('network');
  await h.post();
  const first = JSON.parse(h.calls.at(-1).init.body);
  assert.equal(h.get('reportDescription').readOnly, true);
  assert.equal(h.get('reportDescription').value, first.description);
  await h.get('reportIssueClose').fire('click'); await h.open(); h.setMode('success'); await h.post();
  assert.deepEqual(JSON.parse(h.calls.at(-1).init.body), first);
});

test('definite rejection allows editing with a new ID; token expiry disables submission', async () => {
  const h = browserHarness(); await h.open(); await h.fill(); h.setMode('known-error'); await h.post();
  const first = JSON.parse(h.calls.at(-1).init.body);
  assert.equal(h.get('reportDescription').readOnly, false);
  h.widgets.at(-1)['expired-callback'](); assert.equal(h.get('reportIssueSend').disabled, true);
  await h.get('reportVerificationRetry').fire('click'); await new Promise(setImmediate);
  h.get('reportDescription').value = 'Changed description for the next attempt';
  h.setMode('success'); await h.post();
  assert.notEqual(JSON.parse(h.calls.at(-1).init.body).id, first.id);
});

test('stale widget callbacks and delayed close events cannot disturb a reopened report', async () => {
  const h = browserHarness(); await h.open(); await h.fill();
  const old = h.widgets.at(-1);
  await h.get('reportIssueClose').fire('click'); await h.open();
  const focused = h.doc.activeElement;
  await h.get('reportIssueDialog').fire('close');
  assert.equal(h.doc.activeElement, focused);
  h.widgets.at(-1)['expired-callback']();
  old.callback('expired-widget-token');
  assert.equal(h.get('reportIssueSend').disabled, true);
});

test('Worker routes feedback separately with its own migration and no secrets in configuration', () => {
  const source = readFileSync(new URL('../cloudflare/worker.js', import.meta.url), 'utf8');
  assert.match(source, /env\.ISSUE_REPORTS\.getByName\('production'\)/);
  const config = JSON.parse(readFileSync(new URL('../wrangler.jsonc', import.meta.url), 'utf8'));
  assert.ok(['false', 'true'].includes(config.vars.FEEDBACK_ENABLED));
  assert.deepEqual(config.migrations.at(-1), {tag: 'v4', new_sqlite_classes: ['IssueReports']});
  assert.equal(Object.keys(config.vars).some(key => /SECRET|TOKEN/.test(key)), false);
});
