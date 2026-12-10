import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JobStore} from '../cloudflare/job-store.mjs';
import {checkWorkerNotices} from '../scripts/check_worker_notices.cjs';

test('Worker notice gate rejects missing or incomplete license text', () => {
  const notice = readFileSync(new URL('../licenses/Cloudflare-MIT.txt', import.meta.url), 'utf8');
  checkWorkerNotices('/*!\n' + notice.split('\n').map(line => ' * ' + line).join('\n') + '\n */');
  assert.throws(() => checkWorkerNotices('export default {};'), /complete Cloudflare MIT notice/);
  assert.throws(() => checkWorkerNotices(notice.replace('Permission is hereby granted', 'Permission omitted')),
    /complete Cloudflare MIT notice/);
});

class Storage {
  constructor() { this.data = new Map(); this.tail = Promise.resolve(); }
  async get(id) { return structuredClone(this.data.get(id)); }
  async put(id, value) {
    assert.ok((value instanceof Uint8Array ? value.byteLength : JSON.stringify(value).length) <= 128 * 1024);
    this.data.set(id, structuredClone(value));
  }
  async delete(ids) { for (const id of Array.isArray(ids) ? ids : [ids]) this.data.delete(id); }
  async list({prefix = '', limit = Infinity} = {}) {
    return new Map([...this.data].filter(([id]) => id.startsWith(prefix)).sort(([a],[b]) => a.localeCompare(b))
      .slice(0, limit).map(([id, value]) => [id, structuredClone(value)]));
  }
  async setAlarm(time) { this.alarm = time; }
  async deleteAlarm() { this.alarm = null; }
  transaction(callback) {
    const result = this.tail.then(() => callback(this));
    this.tail = result.catch(() => {});
    return result;
  }
}

function harness() {
  const storage = new Storage();
  let now = 1000000, store, context;
  const container = {jobs: new Map(), posts: [], dropAck: false, unavailable: false,
    async fetch(request) {
      if (this.unavailable) return Response.json({error: 'Unavailable'}, {status: 503});
      const id = request.headers.get('X-Cloneardo-Job-Id') || new URL(request.url).pathname.split('/').at(-1);
      if (request.method === 'POST') {
        const body = await request.text();
        this.posts.push({id, body});
        if (!this.jobs.has(id)) this.jobs.set(id, {state: 'running', processed: 0, total: 100});
        if (this.dropAck) { this.dropAck = false; throw new Error('Dropped POST response'); }
        return Response.json({job_id: id}, {status: 202});
      }
      return this.jobs.has(id) ? Response.json(this.jobs.get(id)) : Response.json({error: 'Restarted'}, {status: 404});
    }};
  const usage = {available: true, loseAck: false, calls: [], samples: new Set(), async record(receipt) {
    this.calls.push(receipt);
    if (!this.available) throw new Error('Usage store unavailable');
    this.samples.add(receipt.sample);
    if (this.loseAck) { this.loseAck = false; throw new Error('Lost receipt acknowledgement'); }
  }};
  const env = {CLONEARDO: {getByName: () => container}, USAGE: {getByName: () => usage}};
  function restart() {
    const pending = [];
    context = {storage, blockConcurrencyWhile: f => f(), waitUntil: p => pending.push(p),
      async flush() { while (pending.length) await Promise.all(pending.splice(0)); }};
    store = new JobStore(context, env, () => now);
    return store.ready;
  }
  restart();
  return {storage, container, usage, restart,
    get store() { return store; },
    advance(ms) { now += ms; },
    async flush() { await context.flush(); },
    async submit(body = 'reads') {
      const response = await store.fetch(new Request('https://app/api/analysis-jobs', {method: 'POST', body,
        headers: {'Content-Type': 'text/plain'}}));
      await context.flush();
      return response;
    },
    status(id) { return store.fetch(new Request('https://app/api/analysis-jobs/' + id)); },
    complete(id, result = {good_reads: 100}) {
      container.jobs.set(id, {state: 'complete', processed: 100, total: 100, status_code: 200, result,
        usage_receipt: {sample: id, batch: null, month: '2026-12'}});
    },
  };
}

test('accepted uploads survive both object and container restart with the same job id', async () => {
  const h = harness(), body = 'ACGT'.repeat(100000);
  const id = (await (await h.submit(body)).json()).job_id;
  assert.equal(h.container.posts.length, 1);
  h.container.jobs.clear();
  h.advance(5000);
  await h.restart();
  await h.store.alarm();
  assert.equal(h.container.posts.length, 2);
  assert.deepEqual(h.container.posts[1], {id, body});
  const result = {good_reads: 100, sequence: 'ACGT'.repeat(50000)};
  h.complete(id, result); h.advance(5000); await h.store.alarm();
  await h.restart();
  assert.deepEqual((await (await h.status(id)).json()).result, result);
  assert.equal((await h.storage.list({prefix: `body:${id}:`})).size, 0);
  assert.equal(h.usage.samples.size, 1);
});

test('a lost submission response polls the same id instead of submitting another analysis', async () => {
  const h = harness(); h.container.dropAck = true;
  const id = (await (await h.submit()).json()).job_id;
  h.complete(id); h.advance(10000); await h.store.alarm();
  assert.equal(h.container.posts.length, 1);
  assert.equal((await (await h.status(id)).json()).state, 'complete');
  assert.equal(h.usage.samples.size, 1);
});

test('finished jobs expire on GET without another POST and remove result chunks', async () => {
  const h = harness(), id = (await (await h.submit()).json()).job_id;
  h.complete(id); h.advance(3000); await h.store.alarm();
  h.advance(3600000);
  assert.equal((await h.status(id)).status, 404);
  assert.equal((await h.storage.list({prefix: `result:${id}:`})).size, 0);
});

test('receipt delivery survives many failures, object restart and job expiry', async () => {
  const h = harness(); h.usage.available = false;
  const id = (await (await h.submit()).json()).job_id;
  h.complete(id); h.advance(3000); await h.store.alarm();
  for (let i = 0; i < 4; i++) { h.advance(3600000); await h.store.alarm(); }
  assert.equal((await h.status(id)).status, 404);
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 1);
  assert.ok(h.usage.calls.length > 3);
  h.usage.available = true; h.advance(3600000); await h.restart(); await h.store.alarm();
  assert.equal(h.usage.samples.size, 1);
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 0);
});

test('receipt replay after a lost acknowledgement cannot increment usage twice', async () => {
  const h = harness(); h.usage.loseAck = true;
  const id = (await (await h.submit()).json()).job_id;
  h.complete(id); h.advance(3000); await h.store.alarm();
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 1);
  h.advance(10000); await h.store.alarm();
  assert.equal(h.usage.calls.length, 2);
  assert.equal(h.usage.samples.size, 1);
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 0);
});

test('synchronous responses save receipts for replay and hide the internal header', async () => {
  const h = harness(); h.usage.available = false;
  h.container.fetch = async request => {
    const sample = request.headers.get('X-Cloneardo-Job-Id');
    return Response.json({good_reads: 100}, {headers: {'X-Cloneardo-Usage-Receipt':
      JSON.stringify({sample, batch: null, month: '2026-12'})}});
  };
  const response = await h.store.fetch(new Request('https://app/api/analyze', {method: 'POST', body: 'reads'}));
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), {good_reads: 100});
  assert.equal(response.headers.get('X-Cloneardo-Usage-Receipt'), null);
  await h.flush();
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 1);
  h.usage.available = true; h.advance(10000); await h.restart(); await h.store.alarm();
  assert.equal(h.usage.samples.size, 1);
});

test('oversized results fail clearly and release the queue and stored upload', async () => {
  const h = harness(), id = (await (await h.submit()).json()).job_id;
  h.complete(id, {sequence: 'A'.repeat(16 * 1024 * 1024)});
  h.advance(3000); await h.store.alarm();
  const status = await (await h.status(id)).json();
  assert.equal(status.state, 'failed');
  assert.equal(status.status_code, 422);
  assert.match(status.result.error, /result exceeds the 16 MB storage limit/);
  assert.equal((await h.storage.list({prefix: `body:${id}:`})).size, 0);
  assert.equal((await h.storage.list({prefix: `result:${id}:`})).size, 1);
  assert.equal(h.usage.samples.size, 0);
});

test('receipts waiting for backoff cannot starve later due receipts', async () => {
  const h = harness();
  await h.store.ready;
  for (let i = 0; i < 17; i++) {
    const sample = i.toString(16).padStart(32, '0');
    await h.storage.put(`receipt:${sample}`, {receipt: {sample, batch: null, month: '2026-12'},
      attempts: 1, next: i < 16 ? 2000000 : 1000000});
  }
  await h.store.alarm();
  assert.equal(h.usage.samples.size, 1);
  assert.ok(h.usage.samples.has('10'.padStart(32, '0')));
  assert.equal((await h.storage.list({prefix: 'receipt:'})).size, 16);
  assert.equal(h.storage.alarm, 2000000);
});

test('admission remains bounded under concurrent uploads and preserves FIFO order', async () => {
  const h = harness(); h.container.unavailable = true;
  const responses = await Promise.all(Array.from({length: 12}, () => h.submit()));
  assert.equal(responses.filter(r => r.status === 202).length, 9);
  assert.equal(responses.filter(r => r.status === 429).length, 3);
  const jobs = [...(await h.storage.list({prefix: 'job:'})).values()].sort((a,b) => a.order - b.order);
  assert.deepEqual(jobs.map(j => j.order), [1,2,3,4,5,6,7,8,9]);
  h.container.unavailable = false; h.advance(120000); await h.restart(); await h.store.alarm();
  assert.equal(h.container.posts[0].id, jobs[0].id);
});
