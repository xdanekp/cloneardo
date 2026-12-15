// Run with: node --test tests/test_results.cjs
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

if (process.env.CLONEARDO_API_RESULTS) {
  test("real API benchmark screening agrees with browser screening", () => {
    const { context } = loadResultsView();
    const results = JSON.parse(fs.readFileSync(process.env.CLONEARDO_API_RESULTS, "utf8"));
    assert.ok(results.length > 0);
    for (const data of results) {
      assert.equal(context.screenClone(data).label, data.screening.label, data.sample_name);
      assert.equal(Object.values(data.outcome_counts).reduce((a, b) => a + b, 0), data.good_reads);
      assert.doesNotMatch(context.majorIndelChart(data), /undefined|NaN/);
    }
  });
}

function loadResultsView() {
  const elements = new Map();
  const chartText = [];
  function element() {
    const scoped = new Map();
    const classes = new Set();
    return {
      textContent: "", children: [], value: "", files: [], listeners: {}, attributes: {},
      get innerHTML() { return this.html || ""; },
      set innerHTML(value) { this.html = value; this.children = []; scoped.clear(); },
      classList: { add(name) { classes.add(name); }, remove(name) { classes.delete(name); }, toggle(name, value) { if (value) classes.add(name); else classes.delete(name); }, contains(name) { return classes.has(name); } },
      addEventListener(name, callback) { this.listeners[name] = callback; },
      setAttribute(name, value) { this.attributes[name] = value; }, removeAttribute() {},
      appendChild(child) { this.children.push(child); child.parent = this; },
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); },
      contains(target) { return target === this || this.children.includes(target); },
      focus() { context.document.activeElement = this; }, scrollIntoView() {}, reportValidity() { return true; },
      querySelector(selector) {
        if (!scoped.has(selector)) scoped.set(selector, element());
        return scoped.get(selector);
      },
      querySelectorAll() { return []; },
      getContext: () => new Proxy({}, {
        get: (_, name) => name === "fillText" ? (text) => chartText.push(text) : () => {},
      }),
    };
  }
  function select(selector) {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  }
  const context = vm.createContext({
    crypto: require("node:crypto").webcrypto,
    document: { querySelector: select, createElement: element, querySelectorAll: () => [] },
    FormData: class {
      constructor() { this.data = new Map(); }
      append(key, value) { this.data.set(key, value); }
      set(key, value) { this.data.set(key, value); }
      get(key) { return this.data.get(key); }
      entries() { return this.data.entries(); }
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/batch.js"), "utf8"), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"), context);
  context.testReadout = element();
  context.testViews = () => vm.runInContext("[...batchViews.values()]", context);
  return { context, elements, chartText };
}

function group(effect, count, net = 0) {
  return {
    effect, read_count: count, allele_percentage: count, net_length: net,
    indel_size: Math.abs(net), indel_type: effect === "wt" ? "none" : "insertion",
    frameshift_status: effect === "frameshift", example_reads: ["read1"],
    allele_sequence: "ACGT", alignment_view: { reference: "ACGT", allele: "ACGT", cut_index: 2 },
  };
}

function result(groups, hidden = 0) {
  return {
    groups, good_reads: 100, parsed_reads: 120, frameshift_reads: 50,
    outcome_counts: { wt: 25, "in-frame": 25, frameshift: 50 },
    cut_site: 3, cut_site_source: "manual", min_allele_frequency: 1, hidden_reads: hidden,
  };
}

test("decimal screening ties include qualifying alleles without rounding nearby values", () => {
  const { context } = loadResultsView();
  const data = {good_reads: 375, groups: [group("frameshift", 342, 1), group("wt", 33)]};
  const rule = {minReads: 100, minMajorAllele: 8.8, maxUnassigned: 25};
  assert.equal(context.screenClone(data, rule).label, "Heterozygous");
  assert.equal(context.screenClone(data, {...rule, minMajorAllele: 8.800000000000002}).label, "Potential KO");
  assert.equal(context.comparePercent(33, 37500000, 8.8e-5), 0);
  data.groups = [group("frameshift", 342, 1)]; data.unassigned_reads = 33;
  assert.equal(context.screenClone(data, {...rule, maxUnassigned: 8.8}).label, "Potential KO");
  assert.equal(context.screenClone(data, {...rule, maxUnassigned: 8.799999}).label, "Review needed");
});

test("a transient status failure reconnects without another upload or usage receipt", async () => {
  const { context, elements } = loadResultsView();
  context.addCloneCard({name: "sample.fastq"});
  const posts = [], urls = [], messages = [];
  context.setTimeout = (resolve) => { messages.push(elements.get("#status").textContent); resolve(); };
  context.requestJson = async (url, options) => {
    if (options?.method === "POST") { posts.push(options.body); return {job_id: "existing"}; }
    urls.push(url);
    if (urls.length === 1) throw new Error("Temporary network failure");
    return {state: "complete", result: result([group("wt", 100)])};
  };
  await context.analyzeClones(context.collectClones(), new context.FormData());
  assert.equal(posts.length, 1);
  assert.ok(posts[0].get("usage_sample"));
  assert.deepEqual(urls, ["/api/analysis-jobs/existing", "/api/analysis-jobs/existing"]);
  assert.match(messages[0], /reconnecting to the existing analysis/);
  assert.equal(context.batchExportRows()[0].state, "complete");
});

test("an expired job fails without automatically resubmitting its reads", async () => {
  const { context } = loadResultsView();
  let submissions = 0;
  context.requestJson = async (_, options) => {
    if (options?.method === "POST") { submissions++; return {job_id: "expired"}; }
    throw Object.assign(new Error("Analysis expired"), {retryable: false, status: 404});
  };
  await assert.rejects(context.analyzeFile({}, "sample.fastq", {}), /expired/);
  assert.equal(submissions, 1);
});

test("status requests distinguish transient server failures from expired jobs", async () => {
  const { context } = loadResultsView();
  context.AbortController = AbortController;
  context.setTimeout = () => 1;
  context.clearTimeout = () => {};
  for (const [status, retryable] of [[404, false], [429, true], [503, true]]) {
    context.fetch = async () => ({status, ok: false, json: async () => ({error: "Unavailable"})});
    await assert.rejects(context.requestJson("/api/analysis-jobs/existing"),
      error => error.status === status && error.retryable === retryable);
  }
  context.fetch = async () => ({status: 200, ok: true, json: async () => { throw new Error("Incomplete response"); }});
  await assert.rejects(context.requestJson("/api/analysis-jobs/existing"), error => error.retryable === true);
});

function uploadHarness(context) {
  let now = 0, serial = 0, xhr;
  const tasks = new Map();
  context.setTimeout = (callback, delay) => { const id = ++serial; tasks.set(id, {at: now + delay, callback}); return id; };
  context.clearTimeout = id => tasks.delete(id);
  const surface = () => ({listeners: {}, addEventListener(name, callback) { this.listeners[name] = callback; }});
  context.XMLHttpRequest = class {
    constructor() { xhr = this; this.upload = surface(); this.listeners = {}; this.aborted = false; }
    open(method, url) { this.method = method; this.url = url; }
    addEventListener(name, callback) { this.listeners[name] = callback; }
    send(body) { this.body = body; }
    abort() { this.aborted = true; this.listeners.abort(); }
  };
  return {
    get xhr() { return xhr; },
    advance(ms) {
      const end = now + ms;
      while (true) {
        const next = [...tasks].filter(([, task]) => task.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) break;
        now = next[1].at; tasks.delete(next[0]); next[1].callback();
      }
      now = end;
    },
  };
}

test("a slow progressing upload survives 60 seconds and gets a separate response deadline", async () => {
  const { context } = loadResultsView();
  const harness = uploadHarness(context);
  const progress = [];
  const pending = context.requestJson("/api/analysis-jobs", {method: "POST", body: new context.FormData(),
    onUploadProgress: (sent, total) => progress.push([sent, total])});
  for (let second = 1; second <= 100; second++) {
    harness.advance(1000);
    harness.xhr.upload.listeners.progress({loaded: second * 70000, total: 7000000, lengthComputable: true});
  }
  assert.equal(harness.xhr.aborted, false);
  assert.equal(progress.length, 100);
  harness.xhr.upload.listeners.load();
  harness.advance(59000);
  assert.equal(harness.xhr.aborted, false);
  harness.xhr.status = 202; harness.xhr.responseText = '{"job_id":"uploaded"}';
  harness.xhr.listeners.load();
  assert.equal((await pending).job_id, "uploaded");
  harness.advance(61000);
  assert.equal(harness.xhr.aborted, false);
});

test("stalled uploads and missing upload acknowledgements still time out", async () => {
  for (const uploaded of [false, true]) {
    const { context } = loadResultsView();
    const harness = uploadHarness(context);
    const pending = context.requestJson("/api/analysis-jobs", {method: "POST", body: new context.FormData()});
    if (uploaded) { harness.advance(30000); harness.xhr.upload.listeners.load(); }
    harness.advance(60000);
    await assert.rejects(pending, uploaded ? /did not acknowledge/ : /stopped making progress/);
    assert.equal(harness.xhr.aborted, true);
  }
});

test("50/50 insertion and WT are both plotted with explicit frame status", () => {
  const { context, chartText, elements } = loadResultsView();
  const data = result([group("frameshift", 50, 2), group("wt", 50)]);
  data.outcome_counts = { wt: 50, "in-frame": 0, frameshift: 50 };
  context.render(data, context.testReadout);
  assert.ok(chartText.includes("Frameshift"));
  assert.ok(chartText.includes("WT-like"));
  assert.equal(chartText.filter((text) => text === "50 reads").length, 2);
  assert.match(context.testReadout.querySelector(".metrics").innerHTML, /In-frame.*?0%/);
  assert.match(context.testReadout.querySelector(".alignment-list").children[0].children[0].innerHTML, /Frameshift/);
});

test("chart accounts for both groups beyond eight and below-threshold reads", () => {
  const { context } = loadResultsView();
  const entries = context.chartEntries(result(Array.from({ length: 9 }, () => group("in-frame", 10, 3)), 10));
  assert.equal(entries.length, 9);
  assert.equal(entries.at(-1).chartLabel, "Other alleles");
  assert.equal(entries.at(-1).read_count, 20);
  assert.equal(entries.reduce((sum, entry) => sum + entry.read_count, 0), 100);
});

test("all hidden alleles still show outcomes and a 100% remainder", () => {
  const { context, elements, chartText } = loadResultsView();
  context.render(result([], 100), context.testReadout);
  assert.match(context.testReadout.querySelector(".metrics").innerHTML, /In-frame frequency<\/span><strong>25%<\/strong><small>25 \/ 100 accepted reads/);
  assert.match(context.testReadout.querySelector(".metrics").innerHTML, /WT-like.*?25%/);
  assert.match(context.testReadout.querySelector(".alignment-list").innerHTML, /below Min allele %/);
  assert.ok(chartText.includes("100%"));
  assert.ok(chartText.includes("Other alleles"));
});

test("in-frame edits and WT retain distinct alignment headings and CSV labels", () => {
  const { context, elements } = loadResultsView();
  const data = result([group("frameshift", 50, 2), group("in-frame", 25, 3), group("wt", 25)]);
  context.render(data, context.testReadout);
  const sections = context.testReadout.querySelector(".alignment-list").children;
  assert.match(sections[1].innerHTML, /In-frame alleles/);
  assert.match(sections[2].innerHTML, /WT-like alleles/);
  const csv = context.comparisonCsv([data], [{source_file: "A.fastq"}], true);
  assert.match(csv, /"Allele 2 - Frame status","In-frame"/);
  assert.match(csv, /"Allele 3 - Frame status","WT-like"/);
  assert.match(csv, /"Allele 1 - Frame status","Frameshift"/);
});

test("CSV starts with shared parameters once and keeps only allele and indel rows in clone columns", () => {
  const { context } = loadResultsView();
  const demo = JSON.parse(fs.readFileSync(path.join(__dirname, "../static/demo-results.json"), "utf8"));
  const results = [demo.clones[0], null, demo.clones[3]];
  const summaries = [{source_file: "A.fastq"}, {source_file: "Failed.fastq"}, {source_file: "D.fastq"}];
  for (const details of [false, true]) {
    const csv = context.comparisonCsv(results, summaries, details);
    assert.doesNotMatch(csv, /\[object Object\]/);
    const [parameters, clones] = csv.split('"Allele / indel"');
    assert.match(parameters, /^"Analysis parameters","","",""\r\n"Parameter","Value","",""/);
    assert.match(parameters, /"Min read quality","7","",""/);
    assert.equal((parameters.match(/"Min read quality"/g) || []).length, 1);
    assert.match(parameters, /"Allele discovery - Discovery policy","shared_indel_evidence_v2","",""/);
    assert.match(parameters, /"Allele discovery - Strict200","false","",""/);
    assert.match(parameters, /"Allele discovery - Report frequency","0.05","",""/);
    assert.doesNotMatch(csv, /"Allele discovery - Candidates (considered|omitted)"/);
    assert.match(clones, /^,"A.fastq","Failed.fastq","D.fastq"\r\n/);
    for (const row of clones.split('\r\n').slice(1)) {
      assert.match(row, /^"(?:Allele \d+ - |Indel \d+|Number of reported indels)/);
    }
    assert.match(clones, /"Number of reported indels","2","","0"/);
    assert.match(clones, /"Indel 1 frequency \(% of accepted reads\)","48","",""/);
    if (details) assert.match(clones, /"Allele 1 - Reads","96","","200"/);
    assert.doesNotMatch(parameters, /"(?:Clone name|Sample name|Timestamp|State|Screening result|Accepted reads)"/);
  }
});

test("CSV does not present per-clone settings as a shared value", () => {
  const {context} = loadResultsView();
  const a = {...result([group('frameshift', 100, 1)]), parameters: {min_read_quality: 7,
    allele_discovery: {seed_minimum: 1, candidates_considered: 1}}};
  const b = {...result([group('wt', 100)]), parameters: {min_read_quality: 9,
    allele_discovery: {seed_minimum: 3, candidates_considered: 4}}};
  const csv = context.comparisonCsv([a, b], [{source_file: 'a.fq'}, {source_file: 'b.fq'}]);
  assert.match(csv, /"Min read quality","Varies by clone; see JSON export",""/);
  assert.match(csv, /"Allele discovery - Seed minimum","Varies by clone; see JSON export",""/);
  assert.doesNotMatch(csv, /"Min read quality","7"|Candidates considered/);
});

test("CSV keeps submitted settings when every clone fails and clears them for the next analysis", async () => {
  const {context} = loadResultsView();
  const inputs = new context.FormData();
  inputs.set('guide', 'ACGTACGTACGTACGTACGT');
  inputs.set('min_read_quality', '9');
  inputs.set('min_allele_frequency', '8.8');
  inputs.set('max_reads', '500');
  context.analyzeFile = async () => { throw new Error('Bad reads'); };
  await context.analyzeClones([{id: 1, name: 'Failed', file: {name: 'fail.fq'}}], inputs);
  inputs.set('min_read_quality', '12');
  const csv = context.makeBatchCsv();
  assert.match(csv, /"Guide","ACGTACGTACGTACGTACGT"/);
  assert.match(csv, /"Min read quality","9"/);
  assert.match(csv, /"Min allele frequency \(%\)","8.8"/);
  assert.match(csv, /"Max reads","500"/);
  assert.match(csv, /"Number of reported indels",""/);
  assert.doesNotMatch(csv, /"(?:State|Error|Screening result)"/);
  await context.analyzeClones([{id: 2, name: 'Next', file: {name: 'next.fq'}}], new context.FormData());
  assert.doesNotMatch(context.makeBatchCsv(), /ACGTACGTACGTACGTACGT|"Max reads","500"/);
});

test("CSV neutralizes formulas in names while keeping negative numeric measurements", () => {
  const { context } = loadResultsView();
  for (const name of ['=HYPERLINK("bad")', '+cmd', '-cmd', '@SUM(1)', '\t=1+1', ' \r@cmd']) {
    const data = {...result([group('frameshift', 100, -1)]), sample_name: name};
    const csv = context.comparisonCsv([data], [{source_file: name, clone_name: name}], true);
    assert.ok(csv.includes(context.csvCell(name)));
    assert.ok(context.csvCell(name).startsWith('"\''));
    assert.match(csv, /"Allele 1 - Net length \(nt\)","-1"/);
  }
});

test("the cut remains visible in a narrow alignment scroll area", () => {
  const {context, elements} = loadResultsView();
  const block = {scrollLeft: 0, clientWidth: 222, getBoundingClientRect: () => ({left: 32})};
  const marker = {getBoundingClientRect: () => ({left: 433 - block.scrollLeft, width: 11})};
  block.querySelector = () => marker;
  context.testReadout.querySelector('.alignment-list').querySelectorAll = () => [block];
  for (const width of [222, 620, 222]) {
    block.clientWidth = width;
    context.centerAlignmentCuts(context.testReadout.querySelector(".alignment-list"));
    const position = marker.getBoundingClientRect();
    assert.ok(position.left >= 32 && position.left + position.width <= 32 + width);
  }
  context.render(result([group('frameshift', 100, 1)]), context.testReadout);
  assert.match(context.testReadout.querySelector('.alignment-list').children[0].children[0].innerHTML,
    /class="sequence-block" tabindex="0" role="region"/);
});

test("placeholder text reaches a contrast ratio of at least 4.5 on white", () => {
  const css = fs.readFileSync(path.join(__dirname, '../static/styles.css'), 'utf8');
  const color = css.match(/input::placeholder, textarea::placeholder\s*\{\s*color:\s*#([a-f0-9]{6})/i)[1];
  const channels = color.match(/../g).map(hex => parseInt(hex, 16) / 255)
    .map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const luminance = channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
  assert.ok(1.05 / (luminance + 0.05) >= 4.5);
});

test("clone expansions are independent and preserve focus and readouts across summary updates", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => result([group('wt', 100)]);
  await context.analyzeClones(['A','B'].map((name, i) => ({id: i + 1, name, file: {name: name + '.fq'}})), new context.FormData());
  const [a, b] = context.testViews();
  a.toggle.focus(); a.toggle.listeners.click();
  b.toggle.listeners.click();
  assert.ok(a.expanded && b.expanded);
  assert.notEqual(a.panel, b.panel);
  assert.equal(a.toggle.attributes['aria-expanded'], 'true');
  assert.equal(a.toggle.attributes['aria-controls'], a.details.id);
  const panel = a.panel;
  const alignment = panel.querySelector('.alignment-list');
  alignment.scrollLeft = 100;
  context.renderBatchSummary();
  assert.equal(a.panel, panel);
  assert.equal(alignment.scrollLeft, 100);
  assert.equal(context.document.activeElement, a.toggle);
  a.toggle.listeners.click();
  assert.ok(a.details.hidden && !b.details.hidden);
  assert.equal(a.toggle.attributes['aria-expanded'], 'false');
  a.toggle.listeners.click();
  assert.equal(a.panel, panel);
  assert.match(context.testViews()[0].row.innerHTML, /<summary class="screen-label/);
});

test("invalid screening controls invalidate the verdict in the UI and both exports", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => result([group('frameshift', 100, 1)]);
  await context.analyzeClones([{id: 1, name: 'A', file: {name: 'a.fq'}}], new context.FormData());
  assert.equal(context.batchExportRows()[0].screening_result, 'Potential KO');
  const floor = elements.get('#koAlleleThreshold'), minimum = elements.get('#koMinReads');
  floor.value = ''; minimum.value = '200'; minimum.listeners.change();
  assert.equal(context.batchExportRows()[0].screening_result, 'Check screening settings');
  assert.doesNotMatch(context.makeBatchCsv(), /Potential KO/);
  let exported;
  context.downloadText = text => { exported = JSON.parse(text); };
  elements.get('#exportJsonButton').listeners.click();
  assert.equal(exported.clones[0].summary.screening.label, 'Check screening settings');
  assert.equal(exported.batch.screening_rule.minMajorAllele, null);
  assert.equal(exported.batch.screening_rule.minReads, 200);
  floor.value = '5'; floor.listeners.input();
  assert.equal(context.batchExportRows()[0].screening_result, 'Low read support');
});

test("a response body timeout is reported as a timeout, not unreadable HTTP 200", async () => {
  const { context } = loadResultsView();
  context.AbortController = AbortController;
  context.setTimeout = () => 1; context.clearTimeout = () => {};
  context.fetch = async () => ({status: 200, ok: true, json: async () => { throw Object.assign(new Error('Aborted'), {name: 'AbortError'}); }});
  await assert.rejects(context.requestJson('/api/analysis-jobs/id'), /did not respond within 60 seconds/);
});

test("mixed-success CSV filenames describe the batch and demo clears stale failed-card pointers", async () => {
  const { context } = loadResultsView();
  const a = context.addCloneCard({name: 'A.fq'}), b = context.addCloneCard({name: 'B.fq'});
  context.analyzeFile = async (_, name) => { if (name.includes('B')) throw new Error('Failure'); return result([group('wt', 100)]); };
  await context.analyzeClones(context.collectClones(), new context.FormData());
  assert.match(b.stateLabel.textContent, /Failed/);
  assert.equal(context.alleleCsvFileName([{clone_name: 'A'}]), 'cloneardo_all_clones_alleles.csv');
  const demo = JSON.parse(fs.readFileSync(path.join(__dirname, '../static/demo-results.json'), 'utf8'));
  context.requestJson = async () => demo;
  await context.runDemo();
  assert.equal(b.stateLabel.textContent, 'Ready');
  assert.equal(a.stateLabel.textContent, 'Ready');
});

test("separate clone readouts keep their own outcome summaries", () => {
  const { context, elements } = loadResultsView();
  context.render(result([group("frameshift", 50, 2), group("wt", 50)]), context.testReadout);
  const first = context.testReadout.querySelector('.metrics').innerHTML;
  const second = context.document.createElement('section');
  const next = result([group("in-frame", 100, 3)]);
  next.outcome_counts = { wt: 0, "in-frame": 100, frameshift: 0 };
  context.render(next, second);
  assert.match(second.querySelector(".metrics").innerHTML, /100 \/ 100 accepted reads/);
  assert.match(second.querySelector(".metrics").innerHTML, /In-frame.*?100%/);
  assert.equal(context.testReadout.querySelector('.metrics').innerHTML, first);
});

test("a queued upload shows its changing position and runs without resubmission", async () => {
  const { context, elements } = loadResultsView();
  const card = context.addCloneCard({ name: "sample.fastq" });
  const polls = [
    { state: "queued", queue_position: 2, total: null },
    { state: "queued", queue_position: 1, total: null },
    { state: "running", processed: 4, total: 10 },
    { state: "complete", result: result([]) },
  ];
  let submissions = 0;
  context.requestJson = async (url, options) => {
    if (options?.method === "POST") {
      submissions++;
      return { job_id: "sample" };
    }
    assert.equal(url, "/api/analysis-jobs/sample");
    return polls.shift();
  };
  const snapshots = [];
  context.setTimeout = (resolve) => {
    snapshots.push([card.stateLabel.textContent, elements.get("#status").textContent]);
    resolve();
  };
  await context.analyzeClones(context.collectClones(), new context.FormData());
  assert.equal(submissions, 1);
  assert.deepEqual(snapshots.map(([label]) => label), ["Queued", "Queued", "Analyzing…"]);
  assert.match(snapshots[0][1], /queue position 2/);
  assert.match(snapshots[1][1], /queue position 1/);
  assert.match(snapshots[2][1], /processed 4\/10 reads/);
  assert.equal(card.stateLabel.textContent, "Complete");
});

test("browser keeps polling a healthy job beyond the old five-minute cutoff", async () => {
  const { context, elements } = loadResultsView();
  let elapsed = 0;
  let polls = 0;
  context.Date = { now: () => elapsed };
  context.setTimeout = (resolve) => { elapsed += 1000; resolve(); };
  context.requestJson = async (url) => {
    if (url === "/api/analysis-jobs") return { job_id: "large-file" };
    polls += 1;
    return polls > 400
      ? { state: "complete", processed: 11000, total: 11000, result: { good_reads: 11000 } }
      : { state: "running", processed: polls * 25, total: 11000 };
  };
  const data = await context.analyzeFile({}, "11000.fastq", { state: "uploading" });
  assert.equal(data.good_reads, 11000);
  assert.ok(elapsed > 330000);
  assert.equal(elements.get("#analysisProgress").value, 11000);
});

test("shared picker accepts multiple files and later selections append clones", () => {
  const { context, elements } = loadResultsView();
  assert.equal(elements.get("#cloneUploadCards").children.length, 0);
  const input = elements.get("#fastqFiles");
  input.files = [{ name: "A.fastq" }, { name: "B.fq" }];
  input.listeners.change();
  input.files = [{ name: "C.FASTQ" }, { name: "D.fasta" }];
  input.listeners.change();
  assert.equal(input.value, "");
  assert.equal(elements.get("#cloneUploadCards").children.length, 4);
  assert.deepEqual(Array.from(context.collectClones(), (clone) => clone.name), ["A", "B", "C", "D"]);
  assert.equal(elements.get("#cloneUploadCount").textContent, "4 clones ready");
});

test("drop handles nested hover, unsupported files, removal and busy state", () => {
  const { context, elements } = loadResultsView();
  const zone = elements.get("#fastqDropZone");
  const event = { preventDefault() {}, dataTransfer: { files: [{ name: "A.fastq" }, { name: "B.fastq.gz" }] } };
  zone.listeners.dragenter(event);
  zone.listeners.dragenter(event);
  zone.listeners.dragleave();
  assert.equal(zone.classList.contains("drag-over"), true);
  zone.listeners.dragover(event);
  assert.equal(event.dataTransfer.dropEffect, "copy");
  zone.listeners.drop(event);
  assert.equal(zone.classList.contains("drag-over"), false);
  assert.equal(context.collectClones().length, 1);
  assert.match(elements.get("#uploadFeedback").textContent, /B.fastq.gz.*uncompressed/);
  context.setCloneInputsBusy(true);
  zone.listeners.drop(event);
  assert.equal(context.collectClones().length, 1);
  assert.equal(elements.get("#fastqFiles").disabled, true);
  context.setCloneInputsBusy(false);
  elements.get("#cloneUploadCards").children[0].querySelector(".remove-clone").listeners.click();
  assert.equal(elements.get("#cloneUploadCards").children.length, 0);
  assert.throws(() => context.collectClones(), /Drop FASTQ/);
  event.dataTransfer.files = [{ name: "C.fq" }];
  zone.listeners.drop(event);
  assert.equal(context.collectClones()[0].name, "C");
  assert.equal(elements.get("#uploadFeedback").hidden, true);
});

test("custom clone names are independent and empty rows are skipped", () => {
  const { context } = loadResultsView();
  const a = context.addCloneCard({ name: "A.fastq" });
  const b = context.addCloneCard({ name: "B.fastq" });
  a.autoName.checked = false;
  a.nameInput.value = " My clone ";
  assert.deepEqual(Array.from(context.collectClones(), (clone) => clone.name), ["My clone", "B"]);
  a.nameInput.value = "";
  assert.throws(() => context.collectClones(), /enter a name/);
  a.autoName.checked = true;
  b.autoName.checked = false;
  b.file = null;
  b.nameInput.value = "Waiting for file";
  assert.throws(() => context.collectClones(), /choose a file/);
});

test("screening requires supported allele evidence and minimum read support", () => {
  const { context } = loadResultsView();
  const data = result([group("frameshift", 96, -1), group("wt", 4)]);
  assert.equal(context.screenClone(data).label, "Potential KO");
  data.good_reads = 99;
  assert.equal(context.screenClone(data).label, "Low read support");
  data.good_reads = 100;
  data.groups = [];
  assert.equal(context.screenClone(data).label, "Review needed");
});

test("mapping or discovery uncertainty cannot be overridden by browser thresholds or JSON exports", async () => {
  const { context, elements } = loadResultsView();
  const data = result([group("frameshift", 100, 1)]);
  data.analysis_confidence = { requires_review: true, reasons: ["Target-like reads could hide another allele."] };
  assert.equal(context.screenClone(data).label, "Review needed");
  assert.equal(context.screenClone(data, { minReads: 1, minMajorAllele: 100, maxUnassigned: 100 }).label, "Review needed");
  assert.match(context.screenClone(data).reason, /hide another allele/);
  context.analyzeFile = async () => data;
  await context.analyzeClones([{ id: 1, name: "Uncertain", file: { name: "uncertain.fastq" } }], new context.FormData());
  assert.match(context.testViews()[0].row.innerHTML, /Review needed/);
  assert.doesNotMatch(context.makeBatchCsv(true), /"Screening result"|"Screening reason"/);
  let exported;
  context.downloadText = text => { exported = JSON.parse(text); };
  elements.get("#exportJsonButton").listeners.click();
  assert.equal(exported.clones[0].summary.analysis_confidence.requires_review, true);
  assert.equal(exported.clones[0].summary.screening.label, "Review needed");
});

test("D1 and D3 main alleles determine screening without pooling minor errors", () => {
  const { context } = loadResultsView();
  assert.equal(context.screenClone(result([group("frameshift", 83, -1)])).label, "Potential KO");
  assert.equal(context.screenClone(result([group("in-frame", 86, -3)])).label, "No frameshift detected");
});

test("Y6 remains heterozygous and both Y7 frameshift alleles support a potential KO", () => {
  const { context } = loadResultsView();
  assert.equal(context.screenClone(result([group("in-frame", 42, -6), group("frameshift", 42, -7)])).label, "Heterozygous");
  assert.equal(context.screenClone(result([group("frameshift", 57, -212), group("frameshift", 29, 2)])).label, "Potential KO");
});

test("distinct alleles below five percent are not pooled into heterozygosity", () => {
  const { context } = loadResultsView();
  const data = result([group("frameshift", 80, -1), ...Array.from({length: 5}, (_, i) => group("in-frame", 4, -3 * (i + 1)))]);
  assert.equal(context.screenClone(data).label, "Potential KO");
  data.groups[0].read_count = 79;
  data.groups[1].read_count = 5;
  assert.equal(context.screenClone(data).label, "Heterozygous");
});

test("unresolved structure and excessive unassigned reads require review", () => {
  const { context } = loadResultsView();
  const data = result([group("frameshift", 70, 2), group("unresolved", 30, -444)]);
  assert.equal(context.screenClone(data).label, "Review needed");
  data.groups = [group("frameshift", 75, 2)]; data.unassigned_reads = 25;
  assert.equal(context.screenClone(data).label, "Potential KO");
  data.unassigned_reads = 26;
  assert.equal(context.screenClone(data).label, "Review needed");
});

test("display filtering never hides screening evidence", () => {
  const { context } = loadResultsView();
  const data = result([]);
  data.screening_alleles = [group("frameshift", 55, -7), group("in-frame", 45, -6)];
  const screen = context.screenClone(data);
  assert.equal(screen.label, "Heterozygous");
  assert.match(screen.reason, /net -7 nt.*net -6 nt/);
});

test("low WT does not turn a major in-frame allele into a KO", () => {
  const { context } = loadResultsView();
  assert.equal(context.screenClone(result([group("in-frame", 98, -6), group("wt", 2)])).label, "No frameshift detected");
  assert.equal(context.screenClone(result([group("frameshift", 85, 1), group("wt", 15)])).label, "Heterozygous");
});

test("the five-percent allele floor uses exact counts before rounding", () => {
  const { context } = loadResultsView();
  const data = result([group("frameshift", 9501, -1), group("wt", 499)]); data.good_reads = 10000;
  assert.equal(context.screenClone(data).label, "Potential KO");
  data.groups[0].read_count = 9500; data.groups[1].read_count = 500;
  assert.equal(context.screenClone(data).label, "Heterozygous");
});

test("batch indel descriptions retain edit and frame status without positions", () => {
  const { context } = loadResultsView();
  const insertion = { ...group("frameshift", 40, 2), events: [{ position: 601 }] };
  const data = result([group("wt", 50), insertion, group("in-frame", 10, 3)]);
  const indels = context.majorIndels(data);
  assert.equal(indels.length, 2);
  assert.match(indels[0], /insertion 2 nt.*net \+2.*40%.*Frameshift/);
  assert.doesNotMatch(indels[0], /pos|601/);
});

test("donuts show alleles above five percent and account for the complete accepted denominator", () => {
  const { context } = loadResultsView();
  const data = result([group("wt", 20), { ...group("frameshift", 40, -2), indel_type: "deletion" },
    group("in-frame", 30, 3), group("frameshift", 5, 1)], 5);
  data.outcome_counts = { wt: 20, "in-frame": 30, frameshift: 50 };
  const slices = context.batchAlleleSlices(data);
  assert.equal(slices.reduce((sum, slice) => sum + slice.count, 0), 100);
  assert.equal(slices.length, 4);
  assert.equal(slices[0].color, "#7c3aed");
  assert.equal(slices[1].color, "#d4a12d");
  assert.notEqual(slices[1].color, slices[2].color);
  const chart = context.majorIndelChart(data);
  assert.equal((chart.match(/class="allele-donut-segment"/g) || []).length, 4);
  assert.match(chart, /stroke-dasharray="40 60"/);
  assert.match(chart, /class="donut-accepted-count">100<\/text>/);
  assert.doesNotMatch(chart, /\+1 nt insertion/);
  assert.match(chart, /donut-slice-percent">40%/);
  assert.doesNotMatch(chart, /allele-donut-legend|<ul|<li/);
  assert.match(chart, /Other alleles.*10%/s);
  assert.doesNotMatch(chart, /indel-mini-bar|width:40%/);
});

test("WT-only and below-threshold edits remain visible in mini charts", () => {
  const { context } = loadResultsView();
  const data = result([group("wt", 100)]);
  data.outcome_counts = { wt: 100, "in-frame": 0, frameshift: 0 };
  assert.match(context.majorIndelChart(data), /WT-like.*100%/s);
  data.groups = [];
  data.hidden_reads = 100;
  data.outcome_counts = { wt: 20, "in-frame": 40, frameshift: 40 };
  const hidden = context.majorIndelChart(data);
  assert.match(hidden, /WT-like.*20%/s);
  assert.match(hidden, /Other alleles.*80%/s);
  assert.match(hidden, /below Min allele %/);
});

test("complex zero-net edits remain in-frame edits in the mini chart", () => {
  const { context } = loadResultsView();
  const data = result([{ ...group("in-frame", 100, 0), indel_type: "complex", events: [{ position: 601 }] }]);
  data.outcome_counts = { wt: 0, "in-frame": 100, frameshift: 0 };
  const chart = context.majorIndelChart(data);
  assert.match(chart, /Complex · net 0 nt/);
  assert.match(chart, /In-frame/);
  assert.doesNotMatch(chart, /position|601/);
  assert.match(chart, /stroke="#d4a12d"/);
  assert.equal(context.batchAlleleSlices(data).length, 1);
});

test("batch submits each named file once, continues failures, and offers completed clone expansions", async () => {
  const { context, elements } = loadResultsView();
  const clones = ["A", "Broken", "C"].map((name, index) => ({ id: index + 1, name, file: { name: `${name}.fastq` } }));
  const submitted = [];
  const batches = new Set(), samples = new Set();
  context.analyzeFile = async (data) => {
    assert.ok(data.get("usage_batch") && data.get("usage_sample"));
    batches.add(data.get("usage_batch"));
    samples.add(data.get("usage_sample"));
    submitted.push([data.get("sample_name"), data.get("fastq").name, data.get("reference")]);
    if (data.get("sample_name") === "Broken") throw new Error("Malformed FASTQ");
    return { ...result([group("frameshift", 95, 2), group("wt", 5)]), parsed_reads: 110,
      outcome_counts: { wt: 5, "in-frame": 0, frameshift: 95 } };
  };
  const params = new context.FormData();
  params.set("reference", "ACGT");
  await context.analyzeClones(clones, params);
  assert.equal(batches.size, 1);
  assert.equal(samples.size, 3);
  assert.deepEqual(submitted, [["A", "A.fastq", "ACGT"], ["Broken", "Broken.fastq", "ACGT"], ["C", "C.fastq", "ACGT"]]);
  assert.match(elements.get("#status").textContent, /2\/3 clone results ready.*1 failed/);
  assert.equal(context.testViews().filter(view => view.toggle).length, 2);
  assert.equal(elements.get("#batchRows").children.length, 3);
  assert.ok(context.testViews().every(view => !view.row.innerHTML.includes('class="more-info"')));
  assert.match(context.testViews()[1].row.innerHTML, /Malformed FASTQ/);
  const records = context.batchExportRows();
  assert.equal(records[1].state, "failed");
  assert.equal(records[1].screening_result, "Not assessed");
  const csv = context.makeBatchCsv();
  assert.match(csv, /"Allele \/ indel","A.fastq","Broken.fastq","C.fastq"/);
  assert.doesNotMatch(csv, /"State"|"Error"/);
  assert.match(csv, /"Indel 1 frequency \(\% of accepted reads\)","95","","95"$/);
  context.testViews()[2].toggle.listeners.click();
  assert.match(context.testViews()[2].panel.querySelector('.clone-readout-title').textContent, /^C/);
  assert.equal(elements.get("#fastqFiles").disabled, false);
});

test("new batch replaces old rows and all-failed batches remain visible and exportable", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => { throw new Error("Read failure"); };
  await context.analyzeClones([{ id: 1, name: "Failed clone", file: { name: "fail.fastq" } }], new context.FormData());
  assert.equal(elements.get("#batchSummary").hidden, false);
  assert.equal(context.batchExportRows()[0].error, "Read failure");
  assert.ok(context.testViews().every(view => !view.toggle));
  context.resetResults();
  assert.equal(elements.get("#batchSummary").hidden, true);
  assert.equal(context.batchExportRows().length, 0);
  assert.equal(context.testViews().length, 0);
  assert.equal(elements.get('#batchRows').children.length, 0);
});

test("screening changes update summary labels and export the same threshold", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => result([group("frameshift", 95, 1), group("wt", 5)]);
  await context.analyzeClones([{ id: 1, name: "A", file: { name: "A.fastq" } }], new context.FormData());
  assert.equal(context.batchExportRows()[0].screening_result, "Heterozygous");
  elements.get("#koAlleleThreshold").value = "6";
  elements.get("#koMinReads").value = "100";
  elements.get("#koAlleleThreshold").listeners.change();
  assert.equal(context.batchExportRows()[0].screening_result, "Potential KO");
  assert.equal(context.batchExportRows()[0].min_major_allele_percent, 6);
  assert.match(context.makeBatchCsv(), /"Min major allele \(%\)","6"/);
  assert.doesNotMatch(context.makeBatchCsv(), /"Unassigned reads"|"Unresolved reads"/);
  assert.match(context.testViews()[0].row.innerHTML, /Potential KO/);
});

test("duplicate clone names keep distinct expansions and original names in exports", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => ({ ...result([]), parsed_reads: 100 });
  await context.analyzeClones([1, 2].map((id) => ({ id, name: "Clone A", file: { name: `reads${id}.fastq` } })), new context.FormData());
  for (const view of context.testViews()) view.toggle.listeners.click();
  assert.deepEqual(Array.from(context.testViews(), view => view.panel.querySelector('.clone-readout-title').textContent), ["Clone A · clone 1", "Clone A · clone 2"]);
  assert.notEqual(context.testViews()[0].details.id, context.testViews()[1].details.id);
  assert.deepEqual(Array.from(context.batchExportRows(), (row) => row.clone_name), ["Clone A", "Clone A"]);
});

test("clone exports contain only that clone and use current screening settings while batch exports retain all clones", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async (_, name) => name.includes('First')
    ? result([group('frameshift', 100, 1)]) : result([group('wt', 100)]);
  await context.analyzeClones(['First', 'Second'].map((name, i) => ({id: i + 1, name, file: {name: `${name}.fastq`}})), new context.FormData());
  const [first, second] = context.testViews();
  first.toggle.listeners.click();
  second.toggle.listeners.click();
  const downloads = [];
  context.downloadText = (text, name, type) => downloads.push({text, name, type});
  second.panel.querySelector('.clone-export-csv').listeners.click();
  assert.match(downloads[0].text, /"Allele \/ indel","Second.fastq"/);
  assert.doesNotMatch(downloads[0].text, /First.fastq/);
  assert.match(downloads[0].name, /Second_clone_2_alleles.csv$/);
  first.panel.querySelector('.clone-export-json').listeners.click();
  let report = JSON.parse(downloads[1].text);
  assert.equal(report.clone_count, 1);
  assert.equal(report.batch.clones.length, 1);
  assert.equal(report.clones[0].source_file, 'First.fastq');
  assert.equal(report.clones[0].summary.screening.label, 'Potential KO');
  elements.get('#koAlleleThreshold').value = '';
  elements.get('#koMinReads').value = '100';
  elements.get('#koAlleleThreshold').listeners.input();
  first.panel.querySelector('.clone-export-json').listeners.click();
  report = JSON.parse(downloads[2].text);
  assert.equal(report.clones[0].summary.screening.label, 'Check screening settings');
  assert.equal(report.batch.screening_rule.valid, false);
  elements.get('#exportJsonButton').listeners.click();
  report = JSON.parse(downloads[3].text);
  assert.equal(report.clone_count, 2);
  assert.equal(report.batch.clones.length, 2);
  elements.get('#exportCsvButton').listeners.click();
  assert.match(downloads[4].text, /"Allele \/ indel","First.fastq","Second.fastq"/);
});

test("a later clone finishing does not recreate or close an expanded readout and a new batch clears it", async () => {
  const { context } = loadResultsView();
  let finishSecond;
  context.analyzeFile = async (_, name) => name.includes('First') ? result([group('wt', 100)])
    : new Promise(resolve => { finishSecond = resolve; });
  const pending = context.analyzeClones(['First', 'Second'].map((name, i) => ({id: i + 1, name, file: {name: `${name}.fq`}})), new context.FormData());
  for (let i=0; i<10 && !finishSecond; i++) await Promise.resolve();
  assert.ok(finishSecond);
  const first = context.testViews()[0];
  first.toggle.listeners.click();
  const panel = first.panel;
  const chart = panel.querySelector('.allele-chart');
  chart.focus();
  finishSecond(result([group('in-frame', 100, 3)]));
  await pending;
  assert.equal(first.panel, panel);
  assert.equal(first.details.hidden, false);
  assert.equal(context.document.activeElement, chart);
  assert.equal(context.testViews()[1].panel, null);
  context.analyzeFile = async () => result([group('frameshift', 100, 1)]);
  await context.analyzeClones([{id: 1, name: 'New', file: {name: 'new.fq'}}], new context.FormData());
  assert.equal(context.testViews().length, 1);
  assert.notEqual(context.testViews()[0], first);
  assert.equal(context.testViews()[0].panel, null);
  assert.equal(context.testViews()[0].details.hidden, true);
});

test("removing a card removes its file from the batch and busy controls retain name mode", () => {
  const { context, elements } = loadResultsView();
  context.addUploadedFiles([{ name: "A.fastq" }]);
  const card = context.addCloneCard({ name: "B.fastq" });
  context.setCloneInputsBusy(true);
  assert.equal(card.autoName.disabled, true);
  context.setCloneInputsBusy(false);
  assert.equal(card.autoName.disabled, false);
  assert.equal(card.nameInput.disabled, true);
  card.removeButton.listeners.click();
  assert.equal(elements.get("#cloneUploadCards").children.length, 1);
  assert.deepEqual(Array.from(context.collectClones(), (clone) => clone.name), ["A"]);
});

test("Run demo loads four complete examples without uploading or changing user inputs", async () => {
  const { context, elements } = loadResultsView();
  const demo = JSON.parse(fs.readFileSync(path.join(__dirname, "../static/demo-results.json"), "utf8"));
  const input = context.addCloneCard({ name: "my_experiment.fastq" });
  const reference = elements.get("#analysisForm").querySelector('[name="reference"]');
  reference.value = "MY EXISTING REFERENCE";
  const requests = [];
  context.requestJson = async (url) => { requests.push(url); return demo; };
  await elements.get("#runTestButton").listeners.click();
  assert.deepEqual(requests, ["/static/demo-results.json"]);
  assert.ok(context.testViews().every(view => !view.expanded && view.panel === null));
  assert.equal(elements.get("#batchRows").children.length, 4);
  assert.equal(elements.get("#demoNotice").hidden, false);
  assert.equal(reference.value, "MY EXISTING REFERENCE");
  assert.equal(input.file.name, "my_experiment.fastq");
  assert.equal(input.stateLabel.textContent, "Ready");
  assert.match(elements.get("#status").textContent, /Test results ready/);
  assert.equal(context.batchExportRows()[0].screening_result, "Potential KO");
  assert.ok(context.batchExportRows().every((row) => row.data_source === "synthetic demo"));
  assert.match(context.makeBatchCsv(true), /"Allele \/ indel","DEMO_clone_1.fastq","DEMO_clone_2.fastq","DEMO_clone_3.fastq","DEMO_clone_4.fastq"/);
  assert.match(context.alleleCsvFileName(demo.clones), /^demo_/);
  for (let index = 0; index < 4; index++) {
    const view = context.testViews()[index];
    view.toggle.listeners.click();
    assert.match(view.panel.querySelector(".clone-readout-title").textContent, /^Demo/);
    const outcomes = view.panel.querySelector(".metrics").innerHTML;
    assert.equal((outcomes.match(/<article>/g) || []).length, 3);
    for (const effect of ["wt", "in-frame", "frameshift"]) {
      assert.ok(outcomes.includes(`${demo.clones[index].outcome_counts[effect]} / ${demo.clones[index].good_reads} accepted reads`));
    }
  }
  context.analyzeFile = async () => ({ ...result([]), parsed_reads: 100 });
  await context.analyzeClones([{ id: 1, name: "Real", file: { name: "real.fastq" } }], new context.FormData());
  assert.equal(elements.get("#demoNotice").hidden, true);
  assert.equal(context.batchExportRows()[0].data_source, "uploaded file");
  assert.equal(context.testViews().length, 1);
  assert.equal(context.testViews()[0].panel, null);
});

test("demo download failure keeps existing results and restores input controls", async () => {
  const { context, elements } = loadResultsView();
  context.analyzeFile = async () => ({ ...result([]), parsed_reads: 100 });
  await context.analyzeClones([{ id: 1, name: "Real", file: { name: "real.fastq" } }], new context.FormData());
  context.requestJson = async () => { throw new Error("Offline"); };
  await context.runDemo();
  assert.equal(context.batchExportRows()[0].clone_name, "Real");
  assert.equal(context.testViews().length, 1);
  assert.equal(context.testViews()[0].panel, null);
  assert.equal(elements.get("#runTestButton").disabled, false);
  assert.match(elements.get("#status").textContent, /Could not load test results: Offline/);
});

test("More info supports hover, focus, click pinning, and Escape dismissal", () => {
  const { context } = loadResultsView();
  const info = context.document.createElement("details");
  const summary = info.querySelector("summary");
  info.appendChild(summary);
  context.initializeInfoBox(info);
  info.listeners.pointerenter({ pointerType: "mouse" });
  assert.equal(info.open, true);
  info.listeners.pointerleave();
  assert.equal(info.open, false);
  info.listeners.focusin();
  assert.equal(info.open, true);
  info.listeners.focusout({ relatedTarget: null });
  assert.equal(info.open, false);
  summary.listeners.click({ preventDefault() {} });
  info.listeners.pointerleave();
  assert.equal(info.open, true);
  info.listeners.keydown({ key: "Escape", stopPropagation() {} });
  assert.equal(info.open, false);
  info.listeners.pointerenter({ pointerType: "touch" });
  assert.equal(info.open, false);
  summary.listeners.click({ preventDefault() {} });
  assert.equal(info.open, true);
  summary.listeners.click({ preventDefault() {} });
  assert.equal(info.open, false);
});

test("Demo B reports read screening without a genotype claim and charts omit allele positions", async () => {
  const { context } = loadResultsView();
  const demo = JSON.parse(fs.readFileSync(path.join(__dirname, "../static/demo-results.json"), "utf8"));
  context.requestJson = async () => demo;
  await context.runDemo();
  assert.equal(context.batchExportRows()[1].screening_result, "Heterozygous");
  for (const data of demo.clones) {
    assert.doesNotMatch(context.majorIndelChart(data), /position|\bpos\b|@\d+/);
    assert.ok(data.groups.some((group) => group.alignment_view));
  }
  const view = { reference: "ACTG", allele: "AC-G", cut_index: 2 };
  assert.equal((context.makeCutMarker(view).match(/<span>/g) || []).length, 4);
  assert.match(context.makeCutMarker(view), /<span>\|<\/span>/);
});

test("only three readout cards use accepted reads while uncertain counts stay in charts and exports", () => {
  const { context, elements } = loadResultsView();
  const data = result([group("frameshift", 60, 2), group("unresolved", 30, -444)]);
  data.outcome_counts = {wt: 0, "in-frame": 0, frameshift: 60, unresolved: 30, unassigned: 10};
  data.unassigned_reads = 10; data.unresolved_reads = 30;
  context.render(data, context.testReadout);
  const cards = context.testReadout.querySelector(".metrics").innerHTML;
  assert.equal((cards.match(/<article>/g) || []).length, 3);
  assert.doesNotMatch(cards, /Unassigned|Unresolved|parsed reads/);
  assert.match(cards, /60 \/ 100 accepted reads/);
  assert.equal(context.batchAlleleSlices(data).reduce((sum, slice) => sum + slice.count, 0), 100);
  assert.match(context.majorIndelChart(data), /Unassigned.*10%/s);
  assert.match(context.comparisonCsv([data], [{source_file: "A.fastq"}], true), /"Allele 2 - Frame status","Unresolved structure"/);
});

test("donuts support an empty sample and large accepted counts without invalid fractions", () => {
  const { context } = loadResultsView();
  const empty = {groups: [], good_reads: 0, outcome_counts: {wt: 0}};
  assert.doesNotMatch(context.majorIndelChart(empty), /NaN|Infinity/);
  assert.match(context.majorIndelChart(empty), /No accepted reads/);
  const data = {groups: [], good_reads: 11000, outcome_counts: {wt: 11000}};
  assert.match(context.majorIndelChart(data), /class="donut-accepted-count">11,000<\/text>/);
  assert.match(context.majorIndelChart(data), /stroke-dasharray="100 0"/);
});

test("compact slice labels track their slices and avoid overlapping neighboring labels", () => {
  const { context } = loadResultsView();
  for (const counts of [[100], [50, 50], [90, ...Array(10).fill(1)], Array(20).fill(5)]) {
    const total = counts.reduce((a, b) => a + b, 0);
    const layout = context.compactDonutLabels(counts.map(count => ({count})), total);
    assert.equal(layout.labels.length, counts.length);
    for (const right of [true, false]) {
      const side = layout.labels.filter(s => s.right === right).sort((a, b) => a.y - b.y);
      side.forEach((label, index) => {
        assert.equal(label.right, Math.cos(label.angle) >= 0);
        assert.ok(label.y >= 14 && label.y <= layout.height - 14);
        if (index) assert.ok(label.y - side[index - 1].y >= 26.999);
      });
    }
  }
});

test("donut threshold uses exact counts, folds minor WT into Other, and preserves unassigned reads", () => {
  const { context } = loadResultsView();
  for (const wt of [2, 50, 51]) {
    const data = {
      good_reads: 1000, groups: [group("frameshift", 900 - wt, 1), group("wt", wt)],
      outcome_counts: {wt, frameshift: 900 - wt}, unassigned_reads: 100,
    };
    const slices = context.batchAlleleSlices(data);
    assert.equal(slices.some(s => s.type === "wt"), wt > 50);
    assert.equal(slices.reduce((sum, s) => sum + s.count, 0), 1000);
    assert.equal(slices.find(s => s.type === "unassigned").count, 100);
    if (wt <= 50) assert.equal(slices.find(s => s.type === "other").count, wt);
    if (wt === 2) {
      const chart = context.majorIndelChart(data);
      assert.doesNotMatch(chart, /class="donut-slice-percent">0.2%/);
      assert.doesNotMatch(chart, /WT-like/);
    }
  }
});

test("in-frame color overrides indel type across donuts, bars and readout styling", () => {
  const { context } = loadResultsView();
  for (const type of ["insertion", "deletion", "complex"]) {
    const allele = {...group("in-frame", 100, type === "deletion" ? -3 : 3), indel_type: type};
    const data = {groups: [allele], good_reads: 100, outcome_counts: {wt: 0}};
    assert.equal(context.batchAlleleSlices(data)[0].color, "#d4a12d");
    assert.equal(context.batchAlleleSlices(data)[0].type, type);
    assert.equal(context.alleleColor(allele), "#d4a12d");
    assert.equal(context.indelCardClass(allele), "in-frame-card");
  }
  for (const [type, color] of [["deletion", "#7c3aed"], ["insertion", "#45d6a1"]]) {
    const allele = {...group("frameshift", 100, 1), indel_type: type};
    assert.equal(context.alleleColor(allele), color);
    assert.equal(context.batchAlleleSlices({groups: [allele], good_reads: 100})[0].color, color);
    assert.equal(context.indelCardClass(allele), `${type}-card`);
  }
  assert.equal(context.alleleColor({...group("wt", 100), indel_type: "none"}), "#607077");
});
