// Durable request/result storage is outside the replaceable analysis container.
// Bodies/results are chunked below the Durable Object KV value limit.
const CHUNK = 64 * 1024;
const HOUR = 3600000;
const MAX_UPLOAD = 100 * 1024 * 1024;
const json = (body, status = 200) => Response.json(body, {status});
const key = (prefix, id, index) => `${prefix}:${id}:${String(index).padStart(6, '0')}`;

export class JobStore {
  constructor(ctx, env, now = () => Date.now()) {
    this.ctx = ctx; this.storage = ctx.storage; this.env = env; this.now = now;
    this.busy = null;
    this.ready = ctx.blockConcurrencyWhile(async () => {
      // An interrupted incoming upload was never acknowledged as a queued job.
      for (const [id, job] of await this.jobs()) if (job.state === 'uploading') await this.remove(id, job);
      await this.prune();
      await this.schedule();
    });
  }

  async jobs() { return this.storage.list({prefix: 'job:'}); }
  async drop(prefix) {
    while (true) {
      const entries = await this.storage.list({prefix, limit: 128});
      if (!entries.size) return;
      await this.storage.delete([...entries.keys()]);
    }
  }
  async remove(id, job) {
    await this.drop(`body:${job.id}:`);
    await this.drop(`result:${job.id}:`);
    await this.storage.delete(id);
  }
  async prune() {
    const finished = [];
    for (const [id, job] of await this.jobs()) {
      if (job.expires <= this.now()) { await this.remove(id, job); continue; }
      if (job.finished) {
        finished.push([id, job]);
        // Also finishes cleanup if an eviction happened after saving a result.
        if (job.bodyChunks) {
          await this.drop(`body:${job.id}:`);
          job.bodyChunks = 0;
          await this.storage.put(id, job);
        }
      }
    }
    finished.sort((a, b) => a[1].finished - b[1].finished);
    for (const [id, job] of finished.slice(0, Math.max(0, finished.length - 32))) await this.remove(id, job);
  }
  async writeStream(prefix, id, stream, maximum) {
    let bytes = 0, chunks = 0;
    if (!stream) return {bytes, chunks};
    const reader = stream.getReader();
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        bytes += value.byteLength;
        if (bytes > maximum) throw Object.assign(new Error(prefix === 'body'
          ? 'Upload exceeds the 100 MB request limit.'
          : 'Analysis result exceeds the 16 MB storage limit. Reduce the number of reported alleles.'), {status: 413});
        for (let offset = 0; offset < value.byteLength; offset += CHUNK) {
          await this.storage.put(key(prefix, id, chunks++), value.slice(offset, offset + CHUNK));
        }
      }
    } finally { reader.releaseLock(); }
    return {bytes, chunks};
  }
  stream(prefix, id, chunks) {
    let index = 0;
    const storage = this.storage;
    return new ReadableStream({async pull(controller) {
      if (index >= chunks) { controller.close(); return; }
      const bytes = await storage.get(key(prefix, id, index++));
      if (!bytes) throw new Error('Stored request is incomplete.');
      controller.enqueue(bytes);
    }});
  }
  async saveReceipt(receipt) {
    if (!receipt || !/^[0-9a-f]{32}$/.test(receipt.sample) ||
        (receipt.batch !== null && !/^[0-9a-f]{32}$/.test(receipt.batch)) ||
        !/^\d{4}-(0[1-9]|1[0-2])$/.test(receipt.month)) throw new Error('Invalid usage receipt');
    await this.storage.put(`receipt:${receipt.sample}`, {receipt, attempts: 0, next: this.now()});
  }
  async deliverReceipts() {
    const due = [...await this.storage.list({prefix: 'receipt:'})]
      .filter(([, row]) => row.next <= this.now()).sort((a, b) => a[1].next - b[1].next).slice(0, 16);
    for (const [id, row] of due) {
      try {
        await this.env.USAGE.getByName('production').record(row.receipt);
        await this.storage.delete(id);
      } catch {
        row.attempts++;
        row.next = this.now() + Math.min(HOUR, 1000 * 2 ** Math.min(row.attempts, 12));
        await this.storage.put(id, row);
      }
    }
  }
  async schedule() {
    let next = Infinity;
    for (const [, job] of await this.jobs()) {
      next = Math.min(next, job.expires);
      if (!job.finished) next = Math.min(next, job.state === 'uploading' ? this.now() + 60000 : job.next || this.now() + 2000);
    }
    for (const [, row] of await this.storage.list({prefix: 'receipt:'})) next = Math.min(next, row.next);
    if (Number.isFinite(next)) await this.storage.setAlarm(Math.max(this.now() + 1000, next));
    else await this.storage.deleteAlarm();
  }
  async accept(request) {
    const id = crypto.randomUUID().replaceAll('-', '');
    const job = {id, created: this.now(), expires: this.now() + 24 * HOUR, state: 'uploading',
      processed: 0, total: null, type: request.headers.get('Content-Type'), bodyChunks: 0};
    const admitted = await this.storage.transaction(async transaction => {
      const jobs = await transaction.list({prefix: 'job:'});
      if ([...jobs.values()].filter(row => !row.finished).length >= 9) return false;
      job.order = (await transaction.get('sequence') || 0) + 1;
      await transaction.put('sequence', job.order);
      await transaction.put(`job:${id}`, job);
      return true;
    });
    if (!admitted) return json({error: 'The analysis queue is full. Please try again later.'}, 429);
    try {
      const body = await this.writeStream('body', id, request.body, MAX_UPLOAD);
      Object.assign(job, {state: 'queued', bodyChunks: body.chunks, bytes: body.bytes});
      await this.storage.put(`job:${id}`, job);
      await this.schedule();
      this.ctx.waitUntil(this.pump());
      return json({job_id: id}, 202);
    } catch (error) {
      await this.remove(`job:${id}`, job);
      return json({error: error.status === 413 ? error.message : 'Upload could not be stored. Please retry.'}, error.status || 503);
    }
  }
  async finish(job, payload) {
    let stored;
    try {
      stored = await this.writeStream('result', job.id, new Response(JSON.stringify(payload.result)).body, 16 * 1024 * 1024);
    } catch (error) {
      if (error.status !== 413) throw error;
      await this.drop(`result:${job.id}:`);
      payload = {...payload, state: 'failed', status_code: 422, result: {error: error.message}};
      stored = await this.writeStream('result', job.id, new Response(JSON.stringify(payload.result)).body, 16 * 1024 * 1024);
    }
    Object.assign(job, {state: payload.state, status_code: payload.status_code,
      processed: payload.processed ?? job.processed, total: payload.total ?? job.total,
      finished: this.now(), expires: this.now() + HOUR, resultChunks: stored.chunks});
    // Saving receipt before the terminal state prevents loss on eviction. The
    // counter's sample primary key makes replay after a lost ack idempotent.
    if (payload.state === 'complete' && payload.usage_receipt) await this.saveReceipt(payload.usage_receipt);
    await this.storage.put(`job:${job.id}`, job);
    await this.drop(`body:${job.id}:`);
    job.bodyChunks = 0;
    await this.storage.put(`job:${job.id}`, job);
  }
  async step() {
    await this.prune();
    const pending = [...(await this.jobs()).values()].filter(job => !job.finished && job.state !== 'uploading')
      .sort((a, b) => a.order - b.order);
    const job = pending[0];
    if (job && (!job.next || job.next <= this.now())) {
      try {
        const container = this.env.CLONEARDO.getByName('production');
        let response = job.submitted ? await container.fetch(new Request(`https://container/api/analysis-jobs/${job.id}`)) : null;
        if (!response || response.status === 404) {
          // Persist before POST. The container uses this same id as an
          // idempotency key, so a dropped POST response cannot duplicate work.
          job.submitted = true; job.state = 'running'; job.recoveries = (job.recoveries || 0) + 1;
          await this.storage.put(`job:${job.id}`, job);
          response = await container.fetch(new Request('https://container/api/analysis-jobs', {
            method: 'POST', headers: {'Content-Type': job.type, 'X-Cloneardo-Job-Id': job.id},
            body: this.stream('body', job.id, job.bodyChunks), duplex: 'half'}));
          if (response.status === 202) {
            const accepted = await response.json();
            if (accepted.job_id !== job.id) throw new Error('Container does not support durable job identifiers.');
          } else if (response.status >= 400 && response.status < 500 && response.status !== 429) {
            await this.finish(job, {state: 'failed', status_code: response.status, result: await response.json()});
          } else throw new Error('Container is temporarily unavailable.');
        } else {
          if (!response.ok) throw new Error('Status temporarily unavailable.');
          const status = await response.json();
          if (status.state === 'complete' || status.state === 'failed') await this.finish(job, status);
          else Object.assign(job, {state: status.state, processed: status.processed, total: status.total});
        }
        job.errors = 0; job.next = this.now() + 2000;
      } catch {
        job.errors = (job.errors || 0) + 1;
        job.next = this.now() + Math.min(60000, 2000 * 2 ** Math.min(job.errors, 5));
      }
      await this.storage.put(`job:${job.id}`, job);
    }
    await this.deliverReceipts();
    await this.schedule();
  }
  pump() {
    if (!this.busy) this.busy = this.step().finally(() => { this.busy = null; });
    return this.busy;
  }
  async alarm() { await this.ready; await this.pump(); }
  async fetch(request) {
    await this.ready;
    await this.prune();
    const path = new URL(request.url).pathname;
    if (path === '/api/analysis-jobs' && request.method === 'POST') return this.accept(request);
    if (path === '/api/analyze' && request.method === 'POST') {
      const id = crypto.randomUUID().replaceAll('-', '');
      const headers = new Headers(request.headers); headers.set('X-Cloneardo-Job-Id', id);
      const response = await this.env.CLONEARDO.getByName('production').fetch(new Request(request, {headers}));
      const receipt = response.headers.get('X-Cloneardo-Usage-Receipt');
      if (response.ok && receipt) {
        await this.saveReceipt(JSON.parse(receipt)); await this.schedule(); this.ctx.waitUntil(this.pump());
      }
      const publicHeaders = new Headers(response.headers); publicHeaders.delete('X-Cloneardo-Usage-Receipt');
      return new Response(response.body, {status: response.status, headers: publicHeaders});
    }
    const match = path.match(/^\/api\/analysis-jobs\/([0-9a-f]{32})$/);
    if (!match || request.method !== 'GET') return json({error: 'Not found.'}, 404);
    const job = await this.storage.get(`job:${match[1]}`);
    if (!job) return json({error: 'Analysis expired. Please submit a new analysis.'}, 404);
    const payload = {state: job.state, processed: job.processed, total: job.total};
    if (job.finished) {
      payload.result = await new Response(this.stream('result', job.id, job.resultChunks)).json();
      payload.status_code = job.status_code;
    } else {
      if (job.state === 'queued') payload.queue_position = [...(await this.jobs()).values()]
        .filter(row => row.state === 'queued' && row.order <= job.order).length;
      this.ctx.waitUntil(this.pump());
    }
    return json(payload);
  }
}
