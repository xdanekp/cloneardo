// Private, text-only reporting. No report text, email, raw IP or Turnstile
// token is persisted here: durable storage holds rate counters and receipts.
const MINUTE = 60000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const RECEIPT_TTL = 3 * DAY;
const MAX_BODY = 24 * 1024;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const encoder = new TextEncoder();
const response = (body, status = 200, headers = {}) => Response.json(body, {status, headers: {
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', ...headers,
}});
const fail = (message, status = 400, retrySame = false) => Object.assign(new Error(message), {
  status, publicError: true, retrySame,
});

export function reportConfiguration(env) {
  let origin;
  try {
    const url = new URL(env.FEEDBACK_ORIGIN);
    if (url.protocol === 'https:' && url.origin === env.FEEDBACK_ORIGIN) origin = url.origin;
  } catch {}
  const repo = env.FEEDBACK_GITHUB_REPOSITORY || '';
  const sitekey = env.FEEDBACK_TURNSTILE_SITE_KEY || '';
  const valid = env.FEEDBACK_ENABLED === 'true' && origin &&
    /^[a-z\d][a-z\d-]{0,38}\/[a-z\d][a-z\d_.-]{0,99}$/i.test(repo) &&
    repo.split('/')[1].toLowerCase() !== 'cloneardo' &&
    /^[a-z\d_-]{20,100}$/i.test(sitekey) && !/^[123]x0+/.test(sitekey) &&
    typeof env.FEEDBACK_TURNSTILE_SECRET === 'string' && env.FEEDBACK_TURNSTILE_SECRET.length >= 20 &&
    !/^[123]x0+/.test(env.FEEDBACK_TURNSTILE_SECRET) &&
    typeof env.FEEDBACK_GITHUB_TOKEN === 'string' && env.FEEDBACK_GITHUB_TOKEN.startsWith('github_pat_') &&
    typeof env.FEEDBACK_HASH_SECRET === 'string' && env.FEEDBACK_HASH_SECRET.length >= 32;
  return valid ? {origin, repo, sitekey} : null;
}

export function publicReportConfiguration(env) {
  const config = reportConfiguration(env);
  return response(config ? {enabled: true, site_key: config.sitekey, max_description: 5000,
    app_version: env.CF_VERSION_METADATA?.id || 'unknown'} : {enabled: false});
}

function exactFields(value, allowed) {
  return value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).every(key => allowed.includes(key));
}

export function validateReport(value) {
  if (!exactFields(value, ['id', 'description', 'email', 'diagnostics', 'turnstile_token'])) throw fail('Invalid report fields.');
  if (typeof value.id !== 'string' || !UUID.test(value.id)) throw fail('Invalid report identifier.');
  if (typeof value.description !== 'string') throw fail('Describe the issue in plain text.');
  const description = value.description.replace(/\r\n?/g, '\n').trim().normalize('NFC');
  if (description.length < 10 || description.length > 5000 || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(description)) {
    throw fail('Use 10–5,000 characters of plain text for the description.');
  }
  if (value.email !== undefined && typeof value.email !== 'string') throw fail('Invalid email address.');
  const email = (value.email || '').trim();
  if (email && (email.length > 254 || !/^[a-z\d.!#$%&'*+/=?^_`{|}~-]+@[a-z\d](?:[a-z\d.-]*[a-z\d])?\.[a-z]{2,63}$/i.test(email))) {
    throw fail('Enter a valid email address, or leave it blank.');
  }
  let diagnostics = null;
  if (value.diagnostics !== undefined && value.diagnostics !== null) {
    const details = value.diagnostics;
    if (!exactFields(details, ['browser', 'page']) || typeof details.browser !== 'string' ||
        !/^(?:Chrome|Edge|Firefox|Safari)(?: \d{1,3})?$|^Other$/.test(details.browser) ||
        !['analysis', 'methods', 'licenses', 'other'].includes(details.page)) throw fail('Invalid technical details.');
    diagnostics = {browser: details.browser, page: details.page};
  }
  if (typeof value.turnstile_token !== 'string' || !value.turnstile_token.length || value.turnstile_token.length > 2048) {
    throw fail('Complete the anti-spam check and try again.');
  }
  return {id: value.id, description, email, diagnostics, token: value.turnstile_token};
}

async function boundedText(stream, maximum, timeout = 10000) {
  if (!stream) return '';
  const reader = stream.getReader();
  const chunks = [];
  let size = 0, timedOut = false;
  const timer = setTimeout(() => { timedOut = true; reader.cancel().catch(() => {}); }, timeout);
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (timedOut) throw fail('The request timed out. Your report has not been confirmed.', 408);
      if (done) break;
      size += value.byteLength;
      if (size > maximum) { await reader.cancel(); throw fail('The report is too large.', 413); }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    return new TextDecoder('utf-8', {fatal: true}).decode(bytes);
  } finally { clearTimeout(timer); reader.releaseLock(); }
}

// Every user-controlled line is a code-block line, so links, HTML, images,
// @mentions and Markdown fences remain inert in the private GitHub issue.
const plainBlock = text => String(text).split('\n').map(line => '    ' + line).join('\n');
const marker = id => `<!-- cloneardo-report:${id} -->\n`;
export function githubIssue(report, version, now) {
  const sections = [marker(report.id), '## User report', plainBlock(report.description),
    '## Reply address (optional)', plainBlock(report.email || 'Not provided'),
    '## Submitted', plainBlock(new Date(now).toISOString())];
  if (report.diagnostics) sections.push('## Technical details (user opted in)',
    plainBlock(`Browser: ${report.diagnostics.browser}\nPage: ${report.diagnostics.page}\nApp version: ${version}`));
  return {title: `User report ${report.id.slice(0, 8)}`, body: sections.join('\n\n')};
}

export class IssueReportStore {
  constructor(ctx, env, options = {}) {
    this.ctx = ctx; this.storage = ctx.storage; this.env = env;
    this.now = options.now || (() => Date.now());
    this.fetchRemote = options.fetch || globalThis.fetch.bind(globalThis);
    this.inFlight = new Set();
    this.ready = ctx.blockConcurrencyWhile(async () => { await this.prune(); await this.schedule(); });
  }

  async hash(kind, value) {
    const key = await crypto.subtle.importKey('raw', encoder.encode(this.env.FEEDBACK_HASH_SECRET),
      {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
    const bytes = new Uint8Array(await crypto.subtle.sign('HMAC', key, encoder.encode(kind + ':' + value)));
    return [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('');
  }

  async prune() {
    for (const prefix of ['limit:', 'receipt:']) {
      const entries = await this.storage.list({prefix});
      const expired = [...entries].filter(([, value]) => value.expires <= this.now()).map(([key]) => key);
      for (let i = 0; i < expired.length; i += 128) await this.storage.delete(expired.slice(i, i + 128));
    }
  }
  async schedule() {
    const present = (await this.storage.list({limit: 1})).size;
    if (present) {
      const current = await this.storage.getAlarm();
      if (!current || current > this.now() + HOUR) await this.storage.setAlarm(this.now() + HOUR);
    } else await this.storage.deleteAlarm();
  }
  async alarm() { await this.ready; await this.prune(); await this.schedule(); }

  bucket(name, span, limit) {
    const start = Math.floor(this.now() / span) * span;
    return {key: `limit:${name}:${start}`, expires: start + span, limit};
  }
  async increment(transaction, buckets) {
    const rows = [];
    for (const bucket of buckets) {
      const row = await transaction.get(bucket.key);
      const count = row && row.expires > this.now() ? row.count : 0;
      if (count >= bucket.limit) throw fail('Reporting is temporarily rate-limited. Please try again later.', 429);
      rows.push([bucket, count + 1]);
    }
    for (const [bucket, count] of rows) await transaction.put(bucket.key, {count, expires: bucket.expires});
  }

  async remoteJson(url, init, maximum = 64 * 1024) {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 10000);
    try {
      const result = await this.fetchRemote(url, {...init, redirect: 'manual', signal: abort.signal});
      if (!result.ok) console.error('issue-report-upstream', JSON.stringify({
        service: url.startsWith('https://api.github.com/') ? 'github' : 'turnstile',
        status: result.status,
      }));
      const text = await boundedText(result.body, maximum);
      let data;
      try { data = JSON.parse(text); } catch { data = null; }
      return {status: result.status, data};
    } finally { clearTimeout(timer); }
  }
  github(path, method = 'GET', body = undefined, maximum = 64 * 1024) {
    return this.remoteJson('https://api.github.com/repos/' + this.env.FEEDBACK_GITHUB_REPOSITORY + path,
      {method, headers: {'Authorization': 'Bearer ' + this.env.FEEDBACK_GITHUB_TOKEN,
        'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json',
        'X-GitHub-Api-Version': '2026-03-10', 'User-Agent': 'Cloneardo-private-feedback'},
      ...(body === undefined ? {} : {body: JSON.stringify(body)})}, maximum);
  }
  async assertPrivateRepository(config) {
    const result = await this.github('');
    if (result.status !== 200 || result.data?.private !== true || result.data?.visibility !== 'private' ||
        result.data?.full_name?.toLowerCase() !== config.repo.toLowerCase() ||
        result.data?.has_issues !== true || result.data?.archived) throw fail('Private reporting is temporarily unavailable. Your draft has been kept.', 503);
  }
  async findReceipt(record) {
    // REST listing, not eventually indexed search. An uncertain POST is never
    // blindly repeated: only finding its server-generated marker confirms it.
    for (let page = 1; page <= 3; page++) {
      const found = await this.github(`/issues?state=all&sort=created&direction=desc&per_page=100&page=${page}`, 'GET', undefined, 2 * 1024 * 1024);
      if (found.status !== 200 || !Array.isArray(found.data)) break;
      const issue = found.data.find(row => !row.pull_request && typeof row.body === 'string' && row.body.startsWith(marker(record.id)));
      if (issue && Number.isSafeInteger(issue.number) && issue.number > 0) return issue.number;
      if (found.data.length < 100) break;
    }
    return null;
  }

  async submit(request, config, diagnostic = {}) {
    diagnostic.stage = 'hash-ip';
    const ip = request.headers.get('CF-Connecting-IP');
    if (!ip || ip.length > 64 || !/^[\da-f:.]+$/i.test(ip)) throw fail('Reporting is available only through the protected website.', 403);
    const ipKey = await this.hash('ip', Math.floor(this.now() / DAY) + ':' + ip);
    diagnostic.stage = 'attempt-rate-limit';
    await this.storage.transaction(tx => this.increment(tx, [this.bucket('attempt:' + ipKey, 10 * MINUTE, 10),
      this.bucket('attempt-global-minute', MINUTE, 100), this.bucket('attempt-global-day', DAY, 1000)]));
    diagnostic.stage = 'schedule';
    await this.schedule();
    const length = request.headers.get('Content-Length');
    if (length && (!/^\d+$/.test(length) || Number(length) > MAX_BODY)) throw fail('The report is too large.', 413);
    let value;
    try { value = JSON.parse(await boundedText(request.body, MAX_BODY, 5000)); }
    catch (error) { if (error.publicError) throw error; throw fail('Send a valid UTF-8 JSON report.'); }
    const report = validateReport(value);
    diagnostic.stage = 'hash-report';
    const fingerprint = await this.hash('report', JSON.stringify([report.description, report.email, report.diagnostics]));
    const key = 'receipt:' + report.id;
    diagnostic.stage = 'read-receipt';
    let record = await this.storage.get(key);
    if (record && record.expires <= this.now()) { await this.storage.delete(key); record = null; }
    if (record && record.fingerprint !== fingerprint) throw fail('This report identifier belongs to a different draft. Close and start a new report.', 409);
    if (record?.state === 'delivered') return response({ok: true, report_id: report.id});
    if (this.inFlight.has(report.id)) throw fail('This report is still being checked. Please wait before retrying.', 409, true);
    this.inFlight.add(report.id);
    try {
      diagnostic.stage = 'turnstile-verification';
      const verification = await this.remoteJson('https://challenges.cloudflare.com/turnstile/v0/siteverify',
        {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
          secret: this.env.FEEDBACK_TURNSTILE_SECRET, response: report.token,
        })});
      const token = verification.data;
      if (verification.status !== 200 || token?.success !== true || token.hostname !== new URL(config.origin).hostname ||
          token.action !== 'report_issue' || token.cdata !== report.id) throw fail('The anti-spam check expired or failed. Please complete it again.');
      diagnostic.stage = 'github-repository-check';
      await this.assertPrivateRepository(config);
      diagnostic.stage = 'delivery-receipt';
      if (!record) {
        record = {id: report.id, fingerprint, state: 'ready', created: this.now(), expires: this.now() + RECEIPT_TTL};
        await this.storage.transaction(async tx => {
          await this.increment(tx, [this.bucket('report:' + ipKey, HOUR, 5), this.bucket('report-global-day', DAY, 100)]);
          await tx.put(key, record);
        });
      }
      if (record.state === 'sending' || record.state === 'uncertain') {
        const number = await this.findReceipt(record);
        if (!number) throw fail('Delivery could not be confirmed. Your draft has been kept; retry later with the same report. Reference: ' + report.id, 503, true);
        await this.storage.put(key, {...record, state: 'delivered', number});
        return response({ok: true, report_id: report.id});
      }
      record.state = 'sending';
      await this.storage.put(key, record);
      let result;
      try {
        diagnostic.stage = 'github-create-issue';
        result = await this.github('/issues', 'POST', githubIssue(report, this.env.CF_VERSION_METADATA?.id || 'unknown', this.now()));
      } catch {
        console.error('issue-report-failure', JSON.stringify({stage: diagnostic.stage, kind: 'upstream-exception'}));
        await this.storage.put(key, {...record, state: 'uncertain'});
        throw fail('Delivery could not be confirmed. Your draft has been kept; retry with the same report. Reference: ' + report.id, 503, true);
      }
      if (result.status === 201 && Number.isSafeInteger(result.data?.number) && result.data.number > 0) {
        await this.storage.put(key, {...record, state: 'delivered', number: result.data.number});
        return response({ok: true, report_id: report.id}, 201);
      }
      const rejected = [400, 401, 403, 404, 422, 429].includes(result.status);
      await this.storage.put(key, {...record, state: rejected ? 'ready' : 'uncertain'});
      throw fail('Private reporting is temporarily unavailable. Your draft has been kept; please retry later.', 503,
        !rejected);
    } finally { this.inFlight.delete(report.id); await this.schedule(); }
  }

  async fetch(request) {
    await this.ready;
    const config = reportConfiguration(this.env);
    const url = new URL(request.url);
    if (url.pathname !== '/api/issue-reports') return response({error: 'Not found.'}, 404);
    if (request.method !== 'POST') return response({error: 'Use POST.'}, 405, {Allow: 'POST'});
    if (!config) return response({error: 'Issue reporting has not been enabled on this installation.'}, 503);
    if (url.origin !== config.origin || request.headers.get('Origin') !== config.origin ||
        request.headers.get('Sec-Fetch-Site') === 'cross-site') return response({error: 'Submit reports from the Cloneardo website.'}, 403);
    if ((request.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase() !== 'application/json') {
      return response({error: 'Use a text-only JSON report. Attachments are not accepted.'}, 415);
    }
    const diagnostic = {stage: 'submit'};
    try { return await this.submit(request, config, diagnostic); }
    catch (error) {
      // Only fixed stage labels and allowlisted error types: never log exception
      // messages, stacks, request bodies, headers, IPs, email or credentials.
      console.error('issue-report-failure', JSON.stringify({stage: diagnostic.stage,
        kind: error.publicError ? 'rejected' :
          (['TypeError', 'RangeError', 'AbortError', 'OperationError', 'DataError'].includes(error.name) ? error.name : 'internal'),
        status: error.publicError ? error.status : 503}));
      return response({error: error.publicError ? error.message : 'Reporting is temporarily unavailable. Your draft has been kept.',
        retry_same_report: error.publicError ? error.retrySame : true},
        error.publicError ? error.status : 503, error.status === 429 ? {'Retry-After': '600'} : {});
    }
  }
}
