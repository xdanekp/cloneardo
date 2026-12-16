/*!
 * @cloudflare/containers: MIT license option.
 * Keep this notice in the generated Worker as well as in licenses/Cloudflare-MIT.txt.
 *
 * Copyright (c) 2020 Cloudflare, Inc. <wrangler@cloudflare.com>
 *
 * Permission is hereby granted, free of charge, to any
 * person obtaining a copy of this software and associated
 * documentation files (the "Software"), to deal in the
 * Software without restriction, including without
 * limitation the rights to use, copy, modify, merge,
 * publish, distribute, sublicense, and/or sell copies of
 * the Software, and to permit persons to whom the Software
 * is furnished to do so, subject to the following
 * conditions:
 *
 * The above copyright notice and this permission notice
 * shall be included in all copies or substantial portions
 * of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF
 * ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED
 * TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
 * PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT
 * SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
 * CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
 * OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
 * IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
 * DEALINGS IN THE SOFTWARE.
 */
import { Container } from "@cloudflare/containers";
import { DurableObject } from "cloudflare:workers";
import { JobStore } from './job-store.mjs';
import { IssueReportStore, publicReportConfiguration } from './issue-reports.mjs';
export { ContainerProxy } from "@cloudflare/containers";

export class UsageCounters extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const sql = ctx.storage.sql;
    sql.exec(`CREATE TABLE IF NOT EXISTS completed_uploads (
      sample TEXT PRIMARY KEY, batch TEXT, month TEXT NOT NULL
    )`);
    sql.exec(`CREATE VIEW IF NOT EXISTS monthly_usage AS
      SELECT month, SUM(samples) AS samples_analyzed, SUM(batches) AS successful_batches
      FROM (
        SELECT month, COUNT(*) AS samples, 0 AS batches FROM completed_uploads GROUP BY month
        UNION ALL
        SELECT MIN(month), 0, 1 FROM completed_uploads WHERE batch IS NOT NULL GROUP BY batch
      ) GROUP BY month`);
  }

  record({sample, batch, month}) {
    this.ctx.storage.sql.exec(
      "INSERT INTO completed_uploads (sample, batch, month) VALUES (?, ?, ?) ON CONFLICT(sample) DO NOTHING",
      sample, batch, month
    );
  }
}

export class Cloneardo extends Container {
  defaultPort = 8080;
  sleepAfter = "1h";
  enableInternet = false;
  // The durable gateway owns receipt replay; the container returns the receipt
  // with successful jobs instead of depending on outbound network retries.
  envVars = { CLONEARDO_USAGE: "0" };

  static outboundByHost = {
    "usage.internal": async (request, env) => {
      if (request.method !== "POST" || new URL(request.url).pathname !== "/completed") {
        return new Response(null, {status: 404});
      }
      const {sample, batch, month} = await request.json();
      const id = /^[0-9a-f]{32}$/;
      if (!id.test(sample) || (batch !== null && !id.test(batch)) || !/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) {
        return new Response(null, {status: 400});
      }
      await env.USAGE.getByName("production").record({sample, batch, month});
      return new Response(null, {status: 204});
    }
  };
}

export class AnalysisJobs extends DurableObject {
  constructor(ctx, env) { super(ctx, env); this.jobs = new JobStore(ctx, env); }
  fetch(request) { return this.jobs.fetch(request); }
  alarm() { return this.jobs.alarm(); }
}

export class IssueReports extends DurableObject {
  constructor(ctx, env) { super(ctx, env); this.reports = new IssueReportStore(ctx, env); }
  fetch(request) { return this.reports.fetch(request); }
  alarm() { return this.reports.alarm(); }
}

export default {
  fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === '/api/issue-reports/config' && request.method === 'GET') return publicReportConfiguration(env);
    if (path === '/api/issue-reports' || path.startsWith('/api/issue-reports/')) {
      return env.ISSUE_REPORTS.getByName('production').fetch(request);
    }
    if (path === '/api/analyze' || path === '/api/analysis-jobs' || path.startsWith('/api/analysis-jobs/')) {
      return env.JOBS.getByName('production').fetch(request);
    }
    return env.CLONEARDO.getByName("production").fetch(request);
  },
};
