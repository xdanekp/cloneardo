const form = document.querySelector("#analysisForm");
const statusBox = document.querySelector("#status");
const analysisStatus = document.querySelector("#analysisStatus");
const analysisActivity = document.querySelector("#analysisActivity");
const analysisProgress = document.querySelector("#analysisProgress");
const cloneTabs = document.querySelector("#cloneTabs");
const outcomeCounts = document.querySelector("#outcomeCounts");
const emptyReadout = document.querySelector("#emptyReadout");
const resultsPanel = document.querySelector(".results");
const canvas = document.querySelector("#alleleChart");
const alignmentList = document.querySelector("#alignmentList");
const exportCsvButton = document.querySelector("#exportCsvButton");
const exportJsonButton = document.querySelector("#exportJsonButton");
let latestResult = null;
let allResults = [];
let batchAnalysisParameters = {};
let activeResultIndex = -1;
let showingDemo = false;
const initializedHelp = new WeakSet();

function initializeMoreInfo(root = document) {
  for (const info of root.querySelectorAll("details.more-info")) initializeInfoBox(info);
}

function initializeInfoBox(info) {
  if (initializedHelp.has(info)) return;
  initializedHelp.add(info);
  let pinned = false;
  let hovered = false;
  info.addEventListener("pointerenter", (event) => {
    if (event.pointerType !== "mouse") return;
    hovered = true;
    info.open = true;
  });
  info.addEventListener("pointerleave", () => {
    hovered = false;
    if (!pinned && !info.contains(document.activeElement)) info.open = false;
  });
  info.addEventListener("focusin", () => { info.open = true; });
  info.addEventListener("focusout", (event) => {
    if (!pinned && !hovered && !info.contains(event.relatedTarget)) info.open = false;
  });
  info.querySelector("summary").addEventListener("click", (event) => {
    event.preventDefault();
    pinned = !pinned;
    info.open = pinned;
  });
  info.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      pinned = false;
      info.open = false;
      event.stopPropagation();
    }
  });
}

let analyzing = false;
const filterBreakdown = document.querySelector("#filterBreakdown");

function setBusy(value) {
  analyzing = value;
  form.querySelector('button[type="submit"]').disabled = value;
  document.querySelector("#runTestButton").disabled = value;
  for (const input of form.querySelectorAll("input, textarea")) input.disabled = value;
  setCloneInputsBusy(value);
  form.setAttribute("aria-busy", String(value));
  analysisActivity.hidden = !value;
  analysisProgress.hidden = !value;
  analysisStatus.classList.toggle("is-running", value);
  analysisProgress.removeAttribute("value");
}

document.querySelector("#runTestButton").addEventListener("click", runDemo);

async function runDemo() {
  if (analyzing) return;
  setBusy(true);
  statusBox.textContent = "Loading test results…";
  try {
    const demo = await requestJson("/static/demo-results.json");
    resetResults();
    showingDemo = true;
    document.querySelector("#demoNotice").hidden = false;
    allResults = demo.clones.map((data) => ({ ...data, is_demo: true }));
    batchEntries = allResults.map((data, index) => ({
      id: index + 1, name: data.clone_name, file: { name: data.source_file },
      state: "complete", error: "", result: data, resultIndex: index,
    }));
    renderBatchSummary();
    selectCloneResult(0);
    statusBox.textContent = "Test results ready: four synthetic clones.";
    batchPanel.scrollIntoView({ block: "start" });
  } catch (error) {
    statusBox.textContent = `Could not load test results: ${error.message}`;
  } finally {
    setBusy(false);
  }
}

function updateReadProgress(processed, total) {
  if (Number.isFinite(total) && total > 0 && Number.isFinite(processed)) {
    analysisProgress.max = total;
    analysisProgress.value = Math.min(total, Math.max(0, processed));
  } else {
    analysisProgress.removeAttribute("value");
  }
}

async function requestJson(url, options = {}) {
  if (options.method === "POST" && options.body) return uploadJson(url, options);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 60000);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    let data;
    try {
      data = await response.json();
    } catch (error) {
      if (error.name === "AbortError") throw error;
      throw Object.assign(new Error(`Server returned an unreadable response (HTTP ${response.status}).`),
        { retryable: response.ok || response.status >= 500 });
    }
    if (!response.ok) throw Object.assign(new Error(formatAnalysisError(data)),
      { retryable: response.status >= 500 || [408, 429].includes(response.status), status: response.status });
    return data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The server did not respond within 60 seconds. Please retry.");
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function uploadJson(url, options) {
  // XHR exposes upload progress. A progressing upload has no wall-clock
  // cutoff; the 60 s response deadline starts only after the body is sent.
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let timer, settled = false, sent = 0;
    const finish = (error, data) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (error) reject(error); else resolve(data);
    };
    const watch = (message) => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        finish(new Error(message));
        xhr.abort();
      }, 60000);
    };
    xhr.open("POST", url);
    xhr.upload.addEventListener("progress", (event) => {
      if (event.loaded > sent) {
        sent = event.loaded;
        watch("Upload stopped making progress for 60 seconds. Check your connection.");
      }
      options.onUploadProgress?.(event.loaded, event.lengthComputable ? event.total : null);
    });
    xhr.upload.addEventListener("load", () => {
      watch("Upload finished, but the server did not acknowledge it within 60 seconds.");
    });
    xhr.addEventListener("load", () => {
      let data;
      try { data = JSON.parse(xhr.responseText); }
      catch { finish(new Error(`Server returned an unreadable response (HTTP ${xhr.status}).`)); return; }
      finish(xhr.status >= 200 && xhr.status < 300 ? null : new Error(formatAnalysisError(data)), data);
    });
    xhr.addEventListener("error", () => finish(new Error("The upload connection was interrupted.")));
    xhr.addEventListener("abort", () => finish(new Error("Upload was interrupted.")));
    watch("Upload stopped making progress for 60 seconds. Check your connection.");
    xhr.send(options.body);
  });
}

async function analyzeFile(formData, fileName, entry) {
  updateReadProgress(null, null);
  if (!entry.job_id) {
    const job = await requestJson("/api/analysis-jobs", { method: "POST", body: formData,
      onUploadProgress: (sent, total) => {
        updateReadProgress(sent, total);
        statusBox.textContent = `${fileName}: uploading${total ? ` ${Math.floor(sent * 100 / total)}%` : "..."}`;
      } });
    entry.job_id = job.job_id;
  }
  let failures = 0;
  // The server owns the analysis deadline. Large jobs may legitimately take
  // longer than five minutes; do not abandon a worker that is still running.
  while (true) {
    let job;
    try {
      job = await requestJson(`/api/analysis-jobs/${entry.job_id}`);
      failures = 0;
    } catch (error) {
      if (error.retryable === false) throw error;
      entry.state = "reconnecting";
      renderBatchSummary();
      statusBox.textContent = `${fileName}: connection interrupted; reconnecting to the existing analysis...`;
      await new Promise((resolve) => setTimeout(resolve, Math.min(30000, 1000 * 2 ** Math.min(failures++, 5))));
      continue;
    }
    updateReadProgress(job.processed, job.total);
    if (job.state === "complete") return job.result;
    if (job.state === "failed") throw new Error(formatAnalysisError(job.result));
    if (entry.state !== job.state) {
      entry.state = job.state;
      renderBatchSummary();
    }
    if (job.state === "queued") {
      const message = `${fileName}: queue position ${job.queue_position}. Analysis will start automatically.`;
      if (statusBox.textContent !== message) statusBox.textContent = message;
    } else {
      statusBox.textContent = job.total === null
        ? `${fileName}: reading FASTQ...`
        : `${fileName}: processed ${job.processed}/${job.total} reads...`;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (analyzing) return;
  let clones;
  try {
    clones = collectClones();
  } catch (error) {
    statusBox.textContent = error.message;
    statusBox.scrollIntoView({ block: "center" });
    return;
  }
  // Snapshot shared settings before disabling controls during the batch.
  await analyzeClones(clones, new FormData(form));
});

async function analyzeClones(clones, sharedData) {
  setBusy(true);
  try {
    resetResults();
    batchEntries = clones.map((clone) => ({ ...clone, state: "waiting", error: "", result: null }));
    for (const [parameter, field] of Object.entries({guide: "guide", cut_site: "cut_site",
      min_read_quality: "min_read_quality", min_allele_frequency_percent: "min_allele_frequency", max_reads: "max_reads"})) {
      const value = sharedData.get(field);
      if (value !== undefined && value !== null && value !== "") batchAnalysisParameters[parameter] = value;
    }
    renderBatchSummary();
    const batchId = globalThis.crypto?.randomUUID?.();
    for (const [index, entry] of batchEntries.entries()) {
      entry.state = "uploading";
      renderBatchSummary();
      statusBox.textContent = `Uploading ${index + 1}/${clones.length}: ${entry.name} (${entry.file.name})...`;
      const formData = new FormData();
      for (const [key, value] of sharedData.entries()) formData.append(key, value);
      formData.append("fastq", entry.file, entry.file.name);
      formData.set("sample_name", entry.name);
      if (batchId) {
        formData.set("usage_batch", batchId);
        formData.set("usage_sample", crypto.randomUUID());
      }
      try {
        const data = await analyzeFile(formData, `${index + 1}/${clones.length} · ${entry.name}`, entry);
        data.clone_name = entry.name;
        data.tab_name = clones.filter((clone) => clone.name === entry.name).length > 1
          ? `${entry.name} · clone ${entry.id}` : entry.name;
        data.source_file = entry.file.name;
        allResults.push(data);
        entry.result = data;
        entry.resultIndex = allResults.length - 1;
        entry.state = "complete";
        if (activeResultIndex < 0) selectCloneResult(entry.resultIndex);
        renderTabs();
      } catch (error) {
        entry.state = "failed";
        entry.error = error.message;
      }
      renderBatchSummary();
    }
    const failed = batchEntries.filter((entry) => entry.state === "failed").length;
    statusBox.textContent = `Batch finished: ${allResults.length}/${clones.length} clone tabs ready.` +
      (failed ? ` ${failed} failed; see the batch summary for details.` : "");
  } finally {
    setBusy(false);
  }
}

exportCsvButton.addEventListener("click", () => {
  if (!allResults.length) return;
  const csv = makeBatchCsv(true);
  downloadText(csv, alleleCsvFileName(allResults), "text/csv");
});

exportJsonButton.addEventListener("click", () => {
  if (!allResults.length) return;
  const report = {
    exported_at: new Date().toISOString(),
    clone_count: allResults.length,
    data_source: showingDemo ? "synthetic demo" : "uploaded files",
    batch: { screening_rule: { ...screeningRule }, clones: batchExportRows() },
    clones: allResults.map((result) => ({
      tab_name: result.tab_name,
      source_file: result.source_file,
      sample_name: result.sample_name,
      timestamp: result.timestamp,
      summary: {
        parsed_reads: result.parsed_reads,
        quality_filtered_reads: result.quality_filtered_reads,
        analyzed_reads: result.analyzed_reads,
        filter_breakdown: result.filter_breakdown,
        warnings: result.warnings || [],
        analysis_confidence: result.analysis_confidence,
        good_reads: result.good_reads,
        frameshift_reads: result.frameshift_reads,
        outcome_counts: result.outcome_counts,
        unassigned_reads: result.unassigned_reads || 0, unresolved_reads: result.unresolved_reads || 0,
        screening: screenClone(result), analysis_engine: result.analysis_engine,
        displayed_reads: result.displayed_reads,
        hidden_reads: result.hidden_reads,
        percentage_denominator: "informative two-anchor reads, including unassigned reads (good_reads)",
        cut_site: result.cut_site,
        cut_site_source: result.cut_site_source,
        reference_length: result.reference_length,
      },
      parameters: result.parameters,
      alleles: result.groups,
    })),
  };
  downloadText(JSON.stringify(report, null, 2), `${showingDemo ? "demo_" : ""}cloneardo_all_clones_summary.json`, "application/json");
});

function render(data) {
  latestResult = data;
  document.querySelector("#activeCloneName").textContent = `${data.tab_name || data.sample_name || "Clone"} · ${data.source_file || ""}`;
  resultsPanel.classList.add("has-results");
  emptyReadout.hidden = true;
  canvas.hidden = false;
  const stats = data.filter_breakdown;
  filterBreakdown.textContent = stats ?
    `Parsed: ${stats.parsed}. Analyzed: ${stats.processed}. Accepted: ${stats.aligned}. ` +
    `Excluded by quality: ${stats.rejected_quality}; missing cut site: ${stats.rejected_cut_site}; ` +
    `no unique two-sided anchors: ${stats.rejected_anchors}; low coverage: ${stats.rejected_coverage}; ` +
    `low identity: ${stats.rejected_identity}; ambiguous mapping: ${stats.rejected_ambiguous}; ` +
    `no alignment: ${stats.rejected_no_alignment}; alignment resource limit: ${stats.rejected_resource || 0}. Unassigned ties: ${stats.unassigned_ambiguous || 0}; no-call bases: ${stats.unassigned_no_call || 0}; poor allele fit: ${stats.unassigned_poor_fit || 0}. Not analyzed due to read limit: ${stats.not_analyzed_read_limit}.` +
    (data.warnings?.length ? ` ${data.warnings.join(" ")}` : "") : "";
  exportCsvButton.disabled = false;
  exportJsonButton.disabled = false;
  outcomeCounts.innerHTML = ["wt", "in-frame", "frameshift"].map((effect) => {
    const count = data.outcome_counts[effect] || 0;
    return `<article><span>${frameLabel(effect)} frequency</span><strong>${readPercentage(count, data.good_reads)}%</strong><small>${count} / ${data.good_reads} accepted reads</small></article>`;
  }).join("");
  const chartGroups = chartEntries(data);

  drawChart(chartGroups);
  renderAlignments(data.groups);
}

function formatAnalysisError(data) {
  if (!data) return "Analysis failed.";
  let message = data.error || "Analysis failed.";
  const stats = data.filter_breakdown;
  if (stats) {
    message += ` Parsed: ${stats.parsed}; processed: ${stats.processed}; excluded by quality: ${stats.rejected_quality}; no unique two-sided anchors: ${stats.rejected_anchors}; low identity: ${stats.rejected_identity}; low coverage: ${stats.rejected_coverage}; missed cut site: ${stats.rejected_cut_site}; ambiguous mapping: ${stats.rejected_ambiguous}; no alignment: ${stats.rejected_no_alignment}; alignment resource limit: ${stats.rejected_resource || 0}; not analyzed due to read limit: ${stats.not_analyzed_read_limit}.`;
  }
  if (!data.best_rejected_alignment) return message;
  const best = data.best_rejected_alignment;
  return `${message} Best rejected read: ${best.read}, ${Math.round(best.coverage * 100)}% coverage, ${Math.round(best.identity * 100)}% identity, ${Math.round(best.local_identity * 100)}% local identity, cut site covered: ${best.covers_cut_site ? "yes" : "no"}.`;
}

function resetResults() {
  showingDemo = false;
  document.querySelector("#demoNotice").hidden = true;
  latestResult = null;
  resultsPanel.classList.remove("has-results");
  emptyReadout.hidden = false;
  canvas.hidden = true;
  filterBreakdown.textContent = "";
  outcomeCounts.innerHTML = "";
  allResults = [];
  batchAnalysisParameters = {};
  batchEntries = [];
  for (const clone of cloneInputs) clone.stateLabel.textContent = clone.file ? "Ready" : "No file selected";
  renderBatchSummary();
  activeResultIndex = -1;
  cloneTabs.innerHTML = "";
  document.querySelector("#activeCloneName").textContent = "";
  exportCsvButton.disabled = true;
  exportJsonButton.disabled = true;
  alignmentList.innerHTML = "<p>No alignments yet.</p>";
  drawChart([]);
}

function renderTabs() {
  const restoreFocus = cloneTabs.contains(document.activeElement);
  cloneTabs.innerHTML = "";
  for (const [index, result] of allResults.entries()) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = index === activeResultIndex ? "clone-tab active" : "clone-tab";
    button.textContent = result.tab_name || result.sample_name || `Clone ${index + 1}`;
    button.title = `${button.textContent} · ${result.source_file || ""}`;
    button.setAttribute("aria-pressed", String(index === activeResultIndex));
    button.addEventListener("click", () => {
      selectCloneResult(index);
    });
    button.addEventListener("keydown", (event) => {
      const next = {ArrowRight: (index + 1) % allResults.length,
        ArrowLeft: (index + allResults.length - 1) % allResults.length,
        Home: 0, End: allResults.length - 1}[event.key];
      if (next !== undefined) { event.preventDefault(); selectCloneResult(next); }
    });
    cloneTabs.appendChild(button);
  }
  if (restoreFocus) cloneTabs.children[activeResultIndex]?.focus();
}

function selectCloneResult(index, scroll = false) {
  const result = allResults[index];
  if (!result) return;
  activeResultIndex = index;
  renderTabs();
  render(result);
  if (!analyzing) statusBox.textContent = `Showing ${result.tab_name || result.sample_name}.`;
  if (scroll) cloneTabs.scrollIntoView({ block: "start" });
}

function readPercentage(count, total) {
  return total ? Math.round(count / total * 1000) / 10 : 0;
}

function frameLabel(effect) {
  return { wt: "WT-like", "in-frame": "In-frame", frameshift: "Frameshift", unresolved: "Unresolved structure", unassigned: "Unassigned" }[effect];
}

function frameBadge(group) {
  return `<span class="frame-badge frame-${group.effect}">${frameLabel(group.effect)}</span>`;
}

function chartEntries(data) {
  const entries = data.groups.slice(0, 8).map((group) => ({
    ...group, chartLabel: formatAlleleName(group), chartDetail: frameLabel(group.effect),
  }));
  const remainder = data.good_reads - entries.reduce((sum, group) => sum + group.read_count, 0);
  if (remainder > 0) entries.push({
    chartLabel: data.unassigned_reads ? "Other / unassigned" : "Other alleles", chartDetail: "Included in read accounting", read_count: remainder,
    allele_percentage: readPercentage(remainder, data.good_reads),
  });
  return entries;
}

function drawChart(groups) {
  canvas.height = Math.max(180, 46 + groups.length * 52);
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const left = 240;
  const top = 38;
  const barHeight = 24;
  const gap = 28;
  const width = canvas.width - left - 80;

  ctx.font = "13px Segoe UI, Arial, sans-serif";
  for (let percent = 0; percent <= 100; percent += 25) {
    const x = left + width * percent / 100;
    ctx.strokeStyle = "#d8e1e4";
    ctx.beginPath();
    ctx.moveTo(x + 0.5, top - 8);
    ctx.lineTo(x + 0.5, canvas.height - 8);
    ctx.stroke();
    ctx.fillStyle = "#607077";
    ctx.fillText(`${percent}%`, x, 17);
  }

  groups.forEach((group, index) => {
    const y = top + index * (barHeight + gap);
    const barWidth = Math.max(2, (group.allele_percentage / 100) * width);
    ctx.fillStyle = "#617077";
    ctx.font = "13px Segoe UI, Arial, sans-serif";
    ctx.fillText(group.chartLabel, 8, y + 12, left - 20);
    ctx.font = "11px Segoe UI, Arial, sans-serif";
    ctx.fillText(group.chartDetail, 8, y + 29, left - 20);
    ctx.fillStyle = alleleColor(group);
    ctx.fillRect(left, y, barWidth, barHeight);
    ctx.fillStyle = "#1d2a2f";
    ctx.font = "13px Segoe UI, Arial, sans-serif";
    ctx.fillText(`${group.allele_percentage}%`, left + barWidth + 8, y + 17);
    ctx.font = "11px Segoe UI, Arial, sans-serif";
    ctx.fillText(`${group.read_count} reads`, left, y + 40);
  });
}

function alleleColor(group) {
  if (group.effect === "in-frame") return "#d4a12d";
  if (group.indel_type === "deletion") {
    return "#7c3aed";
  }
  if (group.indel_type === "insertion") {
    return "#45d6a1";
  }
  if (group.indel_type === "complex") {
    return "#587a98";
  }
  return "#607077";
}

function comparisonCsv(results, summaries, includeAlleleDetails = false, requestedParameters = {}) {
  if (!results.length) return "";
  const rows = [["Analysis parameters"], ["Parameter", "Value"]];
  const completed = results.filter(Boolean);
  function fieldName(key) {
    const words = key.replace(/_percent$/, " (%)").replaceAll("_", " ");
    return words[0].toUpperCase() + words.slice(1);
  }
  function addSharedFields(records, skip = [], prefix = "") {
    const keys = new Set(records.flatMap(record => Object.keys(record || {})));
    for (const key of keys) {
      if (skip.includes(key)) continue;
      const values = records.map(record => record?.[key]);
      if (values.every(value => value === undefined || value === "")) continue;
      const value = values.every(value => value === values[0]) ? values[0] : "Varies by clone; see JSON export";
      rows.push([prefix + fieldName(key), value]);
    }
  }

  const parameters = completed.length ? completed.map(data => ({...requestedParameters, ...data.parameters})) : [requestedParameters];
  addSharedFields(parameters, ["sample_name", "allele_discovery"]);
  addSharedFields(completed.map(data => ({
    reference_length: data.reference_length, analysis_engine: data.analysis_engine,
  })));
  addSharedFields(summaries.map(summary => ({
    min_accepted_reads: summary.min_accepted_reads,
    min_major_allele_percent: summary.min_major_allele_percent,
    max_unassigned_percent: summary.max_unassigned_percent,
  })));
  // Candidate counts are per-clone outcomes, not shared analysis settings.
  addSharedFields(completed.map(data => data.parameters?.allele_discovery),
    ["candidates_considered", "candidates_omitted"], "Allele discovery - ");
  rows.push([], ["Allele / indel", ...summaries.map(summary => summary.source_file)]);
  const indels = results.map(data => data?.groups
    .filter(group => group.effect === "in-frame" || group.effect === "frameshift")
    .sort((a, b) => b.read_count - a.read_count));

  if (includeAlleleDetails) {
    const fields = {
      "Call": group => group.label || formatAlleleName(group),
      "Type": group => group.indel_type,
      "Size (nt)": group => group.indel_size,
      "Net length (nt)": group => group.net_length,
      "Frame status": group => frameLabel(group.effect),
      "Frequency (% of accepted reads)": group => group.allele_percentage,
      "Reads": group => group.read_count,
      "Sense reads": group => group.sense_reads,
      "Antisense reads": group => group.antisense_reads,
      "Sequence": group => group.allele_sequence,
    };
    const maxAlleles = Math.max(...results.map(data => data?.groups.length || 0));
    for (let i = 0; i < maxAlleles; i++) {
      for (const [label, value] of Object.entries(fields)) {
        rows.push([`Allele ${i + 1} - ${label}`, ...results.map(data => {
          const group = data?.groups[i];
          return group && value(group);
        })]);
      }
    }
  }

  rows.push(["Number of reported indels", ...indels.map(groups => groups?.length)]);
  const maxIndels = Math.max(...indels.map(groups => groups?.length || 0));
  for (let i = 0; i < maxIndels; i++) {
    const calls = indels.map(groups => groups?.[i]);
    rows.push([`Indel ${i + 1}`, ...calls.map(group => {
      if (!group) return "";
      const events = (group.events || []).map(event => event.type === "insertion"
        ? `ins ${event.sequence} after ${event.position}`
        : `del ${event.position}-${event.position + event.size - 1}`);
      return [formatAlleleName(group), group.label, ...events, frameLabel(group.effect)].filter(Boolean).join(" | ");
    })]);
    rows.push([`Indel ${i + 1} frequency (% of accepted reads)`, ...calls.map(group => group?.allele_percentage)]);
  }
  const width = Math.max(2, summaries.length + 1);
  return rows.map(row => Array.from({length: width}, (_, index) => csvCell(row[index])).join(",")).join("\r\n");
}

function csvCell(value) {
  let text = value !== null && typeof value === "object" ? JSON.stringify(value) : String(value ?? "");
  // Quote CSV syntax separately from spreadsheet formula interpretation.
  // Actual numeric values (including negative indel lengths) remain numeric.
  if (typeof value === "string" && /^[\s\u0000-\u001f]*[=+@-]/.test(text)) text = "'" + text;
  return `"${text.replace(/"/g, '""')}"`;
}

function downloadText(content, filename, mimeType) {
  const blob = new Blob([content], { type: `${mimeType};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function alleleCsvFileName(results) {
  const names = (batchEntries.length ? batchEntries : results).map((result) => (result.name || result.clone_name || "").trim());
  const sharedName = names[0] && names.every((name) => name === names[0]) ? names[0] : "";
  const suffix = Math.max(results.length, batchEntries.length) > 1 ? "all_clones_alleles" : "alleles";
  return `${results.every((result) => result.is_demo) ? "demo_" : ""}${safeFileName(sharedName)}_${suffix}.csv`;
}

function safeFileName(value) {
  return String(value || "").normalize("NFC").replace(/[^\p{L}\p{N}_-]+/gu, "_")
    .slice(0, 100).replace(/^_+|_+$/g, "") || "cloneardo";
}

function renderAlignments(groups) {
  alignmentList.innerHTML = "";
  const frameshiftGroups = groups.filter((group) => group.frameshift_status);
  const inFrameGroups = groups.filter((group) => group.effect === "in-frame");
  const wtGroups = groups.filter((group) => group.effect === "wt");

  if (!groups.length) {
    alignmentList.innerHTML = "<p>All accepted alleles are below Min allele %.</p>";
    return;
  }

  appendAlignmentSection("Frameshift alleles", frameshiftGroups);
  appendAlignmentSection("In-frame alleles", inFrameGroups);
  appendAlignmentSection("WT-like alleles", wtGroups);
  const unresolved = groups.filter(group => group.effect === "unresolved");
  if (unresolved.length) appendAlignmentSection("Unresolved structures: review", unresolved);
  centerAlignmentCuts();
}

function centerAlignmentCuts() {
  for (const block of alignmentList.querySelectorAll('.sequence-block')) {
    const cut = block.querySelector('.cut-site');
    if (!cut?.getBoundingClientRect) continue;
    const marker = cut.getBoundingClientRect(), box = block.getBoundingClientRect();
    block.scrollLeft = Math.max(0, block.scrollLeft + marker.left - box.left - block.clientWidth / 2 + marker.width / 2);
  }
}
globalThis.addEventListener?.('resize', centerAlignmentCuts);

function appendAlignmentSection(title, groups) {
  const section = document.createElement("section");
  section.className = "alignment-section";
  section.innerHTML = `<h3>${escapeHtml(title)}</h3>`;

  if (!groups.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "None above Min allele %.";
    section.appendChild(empty);
    alignmentList.appendChild(section);
    return;
  }

  for (const group of groups) {
    const card = document.createElement("article");
    card.className = `alignment-card ${indelCardClass(group)}`;
    const cutMarker = makeCutMarker(group.alignment_view);
    card.innerHTML = `
      <div class="alignment-card-head">
        <div><strong>${escapeHtml(formatAlleleName(group))}</strong> ${frameBadge(group)}</div>
        <span>${group.allele_percentage}% | ${group.read_count} reads</span>
      </div>
      <div class="sequence-block" tabindex="0" role="region" aria-label="Alignment for ${escapeHtml(formatAlleleName(group))}; scroll horizontally to explore">
        <div><span class="seq-label">CUT</span><code>${cutMarker}</code></div>
        <div><span class="seq-label">REF</span><code>${formatReferenceLine(group.alignment_view)}</code></div>
        <div><span class="seq-label">ALLELE</span><code>${formatAlleleLine(group.alignment_view)}</code></div>
      </div>
    `;
    section.appendChild(card);
  }

  alignmentList.appendChild(section);
}

function indelCardClass(group) {
  if (group.effect === "in-frame") return "in-frame-card";
  if (group.indel_type === "deletion") return "deletion-card";
  if (group.indel_type === "insertion") return "insertion-card";
  if (group.indel_type === "complex") return "complex-card";
  return "wt-card";
}

function makeCutMarker(view) {
  return view.reference.split("").map((_, index) => `<span>${index === view.cut_index ? "|" : " "}</span>`).join("");
}

function formatReferenceLine(view) {
  return view.reference.split("").map((base, index) => {
    const alleleBase = view.allele[index];
    const cutClass = index === view.cut_index ? " cut-site" : "";
    if (base !== "-" && alleleBase === "-") {
      return `<span class="deletion${cutClass}">${escapeHtml(base)}</span>`;
    }
    if (base === "-" && alleleBase !== "-") {
      return `<span class="insertion-pad${cutClass}">-</span>`;
    }
    return `<span class="${cutClass.trim()}">${escapeHtml(base)}</span>`;
  }).join("");
}

function formatAlleleLine(view) {
  return view.allele.split("").map((base, index) => {
    const refBase = view.reference[index];
    const cutClass = index === view.cut_index ? " cut-site" : "";
    if (refBase === "-" && base !== "-") {
      return `<span class="insertion${cutClass}">${escapeHtml(base)}</span>`;
    }
    if (refBase !== "-" && base === "-") {
      return `<span class="deletion${cutClass}">-</span>`;
    }
    return `<span class="${cutClass.trim()}">${escapeHtml(base)}</span>`;
  }).join("");
}

function formatAlleleName(group) {
  if (group.effect === "unresolved") return "Unresolved structure";
  if (group.indel_type === "deletion") {
    return `deletion ${group.indel_size} nt`;
  }
  if (group.indel_type === "insertion") {
    return `insertion ${group.indel_size} nt`;
  }
  if (group.indel_type === "complex") {
    return `complex indel ${group.indel_size} nt`;
  }
  return "WT-like";
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[char]);
}

initializeBatchUploads();
initializeMoreInfo();
