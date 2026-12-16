const uploadCards = document.querySelector("#cloneUploadCards");
const fastqFiles = document.querySelector("#fastqFiles");
const fastqDropZone = document.querySelector("#fastqDropZone");
const batchPanel = document.querySelector("#batchSummary");
const batchRows = document.querySelector("#batchRows");
const cloneInputs = [];
let nextCloneId = 1;
let batchEntries = [];
const batchViews = new Map();
let screeningRule = { minReads: 100, minMajorAllele: 5, maxUnassigned: 25 };

function filenameCloneName(filename) {
  return filename.replace(/\.(fastq|fq|fasta|fa|txt)$/i, "") || filename;
}

function addCloneCard(file = null) {
  const card = document.createElement("article");
  const clone = { id: nextCloneId++, file, card };
  card.className = "clone-input-row";
  card.innerHTML = `
    <div class="clone-row-main">
      <label>Clone ${clone.id}<input class="clone-name" type="text" placeholder="Name from file" /></label>
      <button type="button" class="remove-clone secondary" aria-label="Remove clone ${clone.id}">×</button>
    </div>
    <div class="clone-row-options"><label class="filename-option"><input class="filename-name" type="checkbox" checked />Use filename</label><p class="clone-state"></p></div>
    <p class="clone-filename"></p>`;
  clone.nameInput = card.querySelector(".clone-name");
  clone.autoName = card.querySelector(".filename-name");
  clone.removeButton = card.querySelector(".remove-clone");
  clone.stateLabel = card.querySelector(".clone-state");
  clone.autoName.checked = true;
  clone.nameInput.value = "";
  clone.autoName.addEventListener("change", () => updateCloneCard(clone));
  clone.removeButton.addEventListener("click", () => {
    if (analyzing) return;
    cloneInputs.splice(cloneInputs.indexOf(clone), 1);
    card.remove();
    updateUploadCount();
  });
  cloneInputs.push(clone);
  uploadCards.appendChild(card);
  updateCloneCard(clone);
  return clone;
}

function updateCloneCard(clone) {
  clone.nameInput.disabled = clone.autoName.checked;
  if (clone.autoName.checked) clone.nameInput.value = clone.file ? filenameCloneName(clone.file.name) : "";
  clone.card.querySelector(".clone-filename").textContent = clone.file ? clone.file.name : "";
  clone.stateLabel.textContent = clone.file ? "Ready" : "No file selected";
  updateUploadCount();
}

function updateUploadCount() {
  const count = cloneInputs.filter((clone) => clone.file).length;
  document.querySelector("#cloneUploadCount").textContent = `${count} clone${count === 1 ? "" : "s"} ready`;
  document.querySelector("#analyzeButtonLabel").textContent = "Run analysis";
}

function collectClones() {
  const selected = [];
  for (const clone of cloneInputs) {
    const name = clone.autoName.checked && clone.file ? filenameCloneName(clone.file.name) : clone.nameInput.value.trim();
    if (!clone.file) {
      if (!clone.autoName.checked && name) throw new Error(`Clone ${clone.id}: choose a file for ${name}, or clear its name to skip it.`);
      continue;
    }
    if (!name) {
      clone.nameInput.focus();
      throw new Error(`Clone ${clone.id}: enter a name or select “Use FASTQ filename”.`);
    }
    selected.push({ id: clone.id, name, file: clone.file });
  }
  if (!selected.length) throw new Error("Drop FASTQ files into the upload field or choose Browse files.");
  return selected;
}

function setCloneInputsBusy(value) {
  fastqFiles.disabled = value;
  fastqDropZone.setAttribute("aria-disabled", String(value));
  fastqDropZone.classList.remove("drag-over");
  for (const clone of cloneInputs) {
    clone.nameInput.disabled = value || clone.autoName.checked;
    clone.autoName.disabled = value;
    clone.removeButton.disabled = value;
  }
}

function comparePercent(count, total, percent) {
  // Decimal input denotes an exact threshold, not a binary floating-point
  // product. Counts remain integers; no rounded display value is involved.
  const [mantissa, exponent = "0"] = String(percent).toLowerCase().split("e");
  const decimals = (mantissa.split(".")[1] || "").length;
  const power = Number(exponent) - decimals;
  const numerator = BigInt(mantissa.replace(".", "")) * 10n ** BigInt(Math.max(0, power));
  const denominator = 10n ** BigInt(Math.max(0, -power));
  const difference = BigInt(count) * 100n * denominator - numerator * BigInt(total);
  return difference < 0n ? -1 : difference > 0n ? 1 : 0;
}

function screenClone(data, rule = screeningRule) {
  if (rule.valid === false) return {label: "Check screening settings", kind: "review",
    reason: "Enter a supported-allele percentage from 5 to 100 and a positive whole number of accepted reads."};
  if (data.analysis_confidence?.requires_review) {
    return { label: "Review needed", kind: "review", reason: data.analysis_confidence.reasons.join(" ") };
  }
  const total = data.good_reads || 0;
  if (total < rule.minReads) return { label: "Low read support", kind: "review", reason: `${total} informative reads; at least ${rule.minReads} required.` };
  const floor = rule.minMajorAllele ?? 5;
  const major = (data.screening_alleles ?? data.groups ?? []).filter(g => comparePercent(g.read_count, total, floor) >= 0);
  const unassigned = data.unassigned_reads || 0;
  const evidence = major.map(g => `${frameLabel(g.effect)}, net ${g.net_length} nt: ${readPercentage(g.read_count, total)}%`).join("; ");
  const reason = `Supported alleles at or above ${floor}%: ${evidence || "none"}. ${unassigned} unassigned reads remain in the denominator. Screening assumes a coding-region target; functional KO and chromosome phase are not established.`;
  if (!major.length || comparePercent(unassigned, total, rule.maxUnassigned ?? 25) > 0 || major.some(g => g.effect === "unresolved")) {
    return { label: "Review needed", kind: "review", reason };
  }
  const frameshift = major.some(g => g.effect === "frameshift");
  const other = major.some(g => g.effect === "wt" || g.effect === "in-frame");
  if (frameshift && other) return { label: "Heterozygous", kind: "review", reason };
  if (frameshift && major.every(g => g.effect === "frameshift")) return { label: "Potential KO", kind: "candidate", reason };
  return { label: major.every(g => g.effect === "wt") ? "WT-like" : "No frameshift detected", kind: "neutral", reason };
}

function majorIndels(data) {
  return data.groups.filter((group) => group.effect !== "wt")
    .sort((a, b) => b.read_count - a.read_count).slice(0, 3).map((group) => {
      const net = `${group.net_length > 0 ? "+" : ""}${group.net_length}`;
      return `${formatAlleleName(group)} · net ${net} · ${group.allele_percentage}% · ${frameLabel(group.effect)}`;
    });
}

function batchAlleleSlices(data) {
  const total = data.good_reads || 0;
  const palettes = {
    "in-frame": ["#d4a12d", "#b98519", "#e8bd59", "#9d7117"],
    deletion: ["#7c3aed", "#a477ee", "#5825ae", "#c1a4f5"],
    insertion: ["#45d6a1", "#20966d", "#8be4c2", "#14694e"],
    complex: ["#587a98", "#8ca6bd"],
    unresolved: ["#9a879c", "#b7a6b9"],
  };
  const used = {};
  const slices = (data.groups || []).filter(g => g.effect !== "wt" && g.read_count * 100 > 5 * total)
    .sort((a, b) => b.read_count - a.read_count).map(g => {
      const type = g.effect === "unresolved" ? "unresolved" : palettes[g.indel_type] ? g.indel_type : "complex";
      const colorType = g.effect === "in-frame" ? "in-frame" : type;
      const index = used[colorType] || 0;
      used[colorType] = index + 1;
      const sign = g.net_length > 0 ? "+" : g.net_length < 0 ? "\u2212" : "";
      const length = `${sign}${Math.abs(g.net_length)} nt`;
      const label = type === "unresolved" ? "Unresolved structure" : type === "complex" ? `Complex \u00b7 net ${length}` : `${length} ${type}`;
      return { label, count: g.read_count, type, color: palettes[colorType][index % palettes[colorType].length], detail: frameLabel(g.effect) };
    });
  const wtCount = data.outcome_counts?.wt || 0;
  const wt = wtCount * 100 > 5 * total ? wtCount : 0;
  const unassigned = data.unassigned_reads || 0;
  const other = Math.max(0, total - wt - unassigned - slices.reduce((sum, slice) => sum + slice.count, 0));
  if (wt) slices.push({ label: "WT-like", count: wt, type: "wt", color: "#607077", detail: "No detected indel" });
  if (other) slices.push({ label: "Other alleles", count: other, type: "other", color: "#b5c3ca", detail: "Alleles at or below 5%, or below Min allele %" });
  if (unassigned) slices.push({ label: "Unassigned", count: unassigned, type: "unassigned", color: "#e2e8ec", detail: "No confident allele assignment" });
  return slices;
}

function compactDonutLabels(slices, total) {
  let offset = 0;
  const labels = slices.map(slice => {
    const percent = total ? slice.count / total * 100 : 0;
    const angle = (offset + percent / 2) * Math.PI / 50 - Math.PI / 2;
    const entry = { ...slice, percent, offset, angle, right: Math.cos(angle) >= 0 };
    offset += percent;
    return entry;
  });
  const sides = [labels.filter(s => !s.right), labels.filter(s => s.right)];
  const height = Math.max(144, Math.max(...sides.map(side => side.length)) * 27 + 16);
  const cy = height / 2;
  for (const side of sides) {
    side.sort((a, b) => Math.sin(a.angle) - Math.sin(b.angle));
    let previous = -13;
    for (const label of side) {
      label.y = Math.max(14, cy + Math.sin(label.angle) * 57, previous + 27);
      previous = label.y;
    }
    let next = height + 13;
    for (const label of [...side].reverse()) {
      label.y = Math.min(label.y, height - 14, next - 27);
      next = label.y;
    }
  }
  return { labels, height, cy };
}

function majorIndelChart(data, rule = screeningRule) {
  const total = data.good_reads || 0;
  if (total < rule.minReads) {
    const message = `${total ? `${total} accepted reads.` : "No accepted reads."} Not enough reference-matched reads for an allele chart; at least ${rule.minReads} accepted reads required.`;
    return `<div class="allele-donut-chart" role="img" aria-label="${escapeHtml(message)}">
      <svg viewBox="0 0 260 144" aria-hidden="true">
        <circle cx="130" cy="56" r="40.5" fill="none" stroke="#e2e8ec" stroke-width="14.4" />
        <text x="130" y="50" text-anchor="middle" class="donut-accepted-count">${total.toLocaleString("en-US")}</text>
        <text x="130" y="63" text-anchor="middle" class="donut-accepted-caption">accepted</text>
        <text x="130" y="74" text-anchor="middle" class="donut-accepted-caption">reads</text>
        <text x="130" y="123" text-anchor="middle" class="donut-low-support-message">Not enough reference-matched</text>
        <text x="130" y="137" text-anchor="middle" class="donut-low-support-message">reads for an allele chart</text>
      </svg>
    </div>`;
  }
  const slices = batchAlleleSlices(data);
  const { labels, height, cy } = compactDonutLabels(slices, total);
  // Same ring dimensions as the previous 108px chart: 45 * .9, 16 * .9.
  const segments = labels.map(slice => `<circle class="allele-donut-segment" cx="130" cy="${cy}" r="40.5" pathLength="100" fill="none" stroke="${slice.color}" stroke-width="14.4" stroke-dasharray="${slice.percent} ${100 - slice.percent}" stroke-dashoffset="${-slice.offset}" transform="rotate(-90 130 ${cy})" />`).join("");
  const annotations = labels.filter(slice => slice.count * 100 > 5 * total).map(slice => {
    const x = slice.right ? 188 : 72;
    const px = 130 + Math.cos(slice.angle) * 49;
    const py = cy + Math.sin(slice.angle) * 49;
    const ex = 130 + Math.cos(slice.angle) * 53;
    const ey = cy + Math.sin(slice.angle) * 53;
    const label = ["deletion", "insertion"].includes(slice.type) ? slice.label.split(" ").slice(0, 2).join(" ")
      : slice.type === "complex" ? slice.label.replace("Complex \u00b7 net ", "Net ")
      : slice.type === "unresolved" ? "Unresolved" : slice.label;
    return `<g class="donut-slice-label">
      <title>${escapeHtml(`${slice.label}: ${slice.count} accepted reads. ${slice.detail}`)}</title>
      <path d="M ${px} ${py} L ${ex} ${ey} L ${slice.right ? x - 4 : x + 4} ${slice.y}" fill="none" stroke="${slice.color}" stroke-width="1" />
      <text x="${x}" y="${slice.y - 3}" text-anchor="${slice.right ? "start" : "end"}" class="donut-slice-size">${escapeHtml(label)}</text>
      <text x="${x}" y="${slice.y + 9}" text-anchor="${slice.right ? "start" : "end"}" class="donut-slice-percent">${readPercentage(slice.count, total)}%</text>
    </g>`;
  }).join("");
  return `<div class="allele-donut-chart" role="img" aria-label="${escapeHtml((total ? `${total} accepted reads. ` : "No accepted reads. ") + slices.map(s => `${s.label}: ${readPercentage(s.count, total)}%`).join('; '))}">
    <svg viewBox="0 0 260 ${height}" aria-hidden="true">
      <circle cx="130" cy="${cy}" r="40.5" fill="none" stroke="#edf1f3" stroke-width="14.4" />${segments}${annotations}
      <text x="130" y="${cy - 6}" text-anchor="middle" class="donut-accepted-count">${total.toLocaleString("en-US")}</text>
      <text x="130" y="${cy + 7}" text-anchor="middle" class="donut-accepted-caption">${total ? "accepted" : "No accepted"}</text>
      <text x="130" y="${cy + 18}" text-anchor="middle" class="donut-accepted-caption">reads</text>
    </svg>
  </div>`;
}

function batchReadNotes(data) {
  const stats = data.filter_breakdown;
  const notes = [];
  if (stats) {
    const excluded = stats.parsed - data.good_reads - stats.not_analyzed_read_limit;
    if (excluded) notes.push(`${excluded} excluded`);
    if (stats.not_analyzed_read_limit) notes.push(`${stats.not_analyzed_read_limit} not analyzed (read limit)`);
  }
  if (data.hidden_reads) notes.push(`${data.hidden_reads} accepted reads below Min allele %`);
  if (data.warnings?.length) notes.push(...data.warnings);
  return notes.join("; ");
}

function renderBatchSummary() {
  batchPanel.hidden = !batchEntries.length;
  for (const [entry, view] of batchViews) {
    if (!batchEntries.includes(entry)) {
      view.group.remove();
      batchViews.delete(entry);
    }
  }
  const hasResults = batchEntries.some(entry => entry.result);
  document.querySelector("#exportCsvButton").disabled = !hasResults;
  document.querySelector("#exportJsonButton").disabled = !hasResults;
  const completed = batchEntries.filter((entry) => entry.state === "complete").length;
  const failed = batchEntries.filter((entry) => entry.state === "failed").length;
  const candidates = batchEntries.filter((entry) => entry.result && screenClone(entry.result).kind === "candidate").length;
  document.querySelector("#batchProgress").textContent = `${completed}/${batchEntries.length} complete · ${failed} failed · ${candidates} potential KO candidates`;
  for (const entry of batchEntries) {
    const card = cloneInputs.find((clone) => clone.id === entry.id);
    const stateLabel = {
      reconnecting: "Reconnecting...", waiting: "Waiting to upload", uploading: "Uploading…", queued: "Queued",
      running: "Analyzing…", complete: "Complete", failed: "Failed · see summary",
    }[entry.state];
    if (card && !showingDemo) card.stateLabel.textContent = stateLabel;
    let view = batchViews.get(entry);
    if (!view) {
      const group = document.createElement("div");
      group.className = "batch-clone";
      group.setAttribute("role", "rowgroup");
      const row = document.createElement("div");
      row.className = "batch-comparison-row";
      row.setAttribute("role", "row");
      const details = document.createElement("div");
      details.className = "clone-detail-row";
      details.id = `clone-details-${entry.id}`;
      details.setAttribute("role", "row");
      details.hidden = true;
      group.appendChild(row);
      group.appendChild(details);
      batchRows.appendChild(group);
      view = { group, row, details, expanded: false, panel: null, markup: null, toggle: null };
      batchViews.set(entry, view);
    }
    const row = view.row;
    const name = `<strong>${escapeHtml(entry.name)}</strong><small>Clone ${entry.id} · ${escapeHtml(entry.file.name)}</small>`;
    let markup;
    if (!entry.result) {
      markup = `<div role="cell" data-label="Clone / file" class="batch-identity">${name}</div><div role="cell" data-label="Status" aria-colspan="6" class="batch-state batch-${entry.state === "failed" ? "error" : "pending"}">${escapeHtml(entry.error || stateLabel)}</div>`;
    } else {
      const data = entry.result;
      const screen = screenClone(data);
      markup = `<div role="cell" data-label="Clone / file" class="batch-identity">${name}</div>
        <div role="cell" data-label="Screening result" class="batch-screen"><details class="verdict-details"><summary class="screen-label screen-${screen.kind}" title="${escapeHtml(screen.reason)}" aria-label="${escapeHtml(`Show reason for ${screen.label}`)}">${screen.label}</summary><p class="verdict-reason">${escapeHtml(screen.reason)}</p></details></div>
        <div role="cell" data-label="Accepted / parsed">${data.good_reads} / ${data.parsed_reads}<small>${readPercentage(data.good_reads, data.parsed_reads)}% accepted</small></div>
        ${["frameshift", "in-frame", "wt"].map((effect) => `<div role="cell" data-label="${frameLabel(effect)}"><strong>${readPercentage(data.outcome_counts[effect], data.good_reads)}%</strong><small>${data.outcome_counts[effect]} reads</small></div>`).join("")}
        <div role="cell" data-label="Major indels" class="major-indels">${majorIndelChart(data)}</div>`;
      if (!view.toggle) {
        view.toggle = document.createElement("button");
        view.toggle.type = "button";
        view.toggle.className = "secondary expand-clone";
        view.toggle.textContent = "Show details";
        view.toggle.setAttribute("aria-label", `Show details for ${entry.name}, clone ${entry.id}`);
        view.toggle.setAttribute("aria-controls", view.details.id);
        view.toggle.setAttribute("aria-expanded", "false");
        view.toggle.addEventListener("click", () => toggleCloneDetails(entry));
      }
    }
    // Keep expanded readouts and their scroll/focus state intact during polling.
    if (markup !== view.markup) {
      const verdict = row.querySelector(".verdict-details");
      const verdictOpen = verdict?.open;
      const focused = document.activeElement;
      const focusVerdict = verdict?.contains(focused);
      row.innerHTML = markup;
      view.markup = markup;
      if (view.toggle) row.querySelector(".batch-identity").appendChild(view.toggle);
      const nextVerdict = row.querySelector(".verdict-details");
      if (nextVerdict) nextVerdict.open = Boolean(verdictOpen);
      if (focused === view.toggle) view.toggle.focus({ preventScroll: true });
      else if (focusVerdict && nextVerdict) nextVerdict.querySelector("summary").focus({ preventScroll: true });
    }
  }
}

function toggleCloneDetails(entry) {
  const view = batchViews.get(entry);
  if (!view || !entry.result) return;
  view.expanded = !view.expanded;
  const label = view.expanded ? "Collapse" : "Show details";
  view.toggle.textContent = label;
  view.toggle.setAttribute("aria-label", `${view.expanded ? "Collapse" : "Show"} details for ${entry.name}, clone ${entry.id}`);
  view.toggle.setAttribute("aria-expanded", String(view.expanded));
  view.group.classList.toggle("is-expanded", view.expanded);
  view.details.hidden = !view.expanded;
  if (view.expanded && !view.panel) {
    const cell = document.createElement("div");
    cell.className = "clone-detail-cell";
    cell.setAttribute("role", "cell");
    cell.setAttribute("aria-colspan", "7");
    const panel = document.createElement("section");
    panel.className = "clone-readout";
    panel.setAttribute("aria-label", `Results for ${entry.name}, clone ${entry.id}`);
    panel.innerHTML = document.querySelector("#cloneReadoutTemplate").innerHTML;
    panel.querySelector(".clone-readout-title").textContent = `${entry.name} · clone ${entry.id}`;
    panel.querySelector(".clone-readout-file").textContent = entry.file.name;
    cell.appendChild(panel);
    view.details.appendChild(cell);
    view.panel = panel;
    render(entry.result, panel);
    const filename = `${entry.result.is_demo ? "demo_" : ""}${safeFileName(entry.name)}_clone_${entry.id}`;
    panel.querySelector(".clone-export-csv").addEventListener("click", () => {
      const csv = comparisonCsv([entry.result], batchExportRows([entry]), true, batchAnalysisParameters);
      downloadText(csv, `${filename}_alleles.csv`, "text/csv");
    });
    panel.querySelector(".clone-export-json").addEventListener("click", () => {
      downloadText(JSON.stringify(makeJsonReport([entry.result], [entry]), null, 2), `${filename}_summary.json`, "application/json");
    });
    panel.querySelector(".collapse-clone").addEventListener("click", () => {
      view.toggle.focus({ preventScroll: true });
      toggleCloneDetails(entry);
      view.toggle.scrollIntoView({ block: "nearest" });
    });
  }
  if (view.expanded) centerAlignmentCuts(view.panel);
}

function batchExportRows(entries = batchEntries) {
  return entries.map((entry) => {
    const data = entry.result;
    return {
      clone_number: entry.id, clone_name: entry.name, source_file: entry.file.name, state: entry.state,
      data_source: data?.is_demo ? "synthetic demo" : "uploaded file",
      screening_result: data ? screenClone(data).label : "Not assessed", error: entry.error || "",
      screening_reason: data ? screenClone(data).reason : "",
      accepted_reads: data?.good_reads ?? "", parsed_reads: data?.parsed_reads ?? "",
      frameshift_percent: data ? readPercentage(data.outcome_counts.frameshift, data.good_reads) : "",
      in_frame_percent: data ? readPercentage(data.outcome_counts["in-frame"], data.good_reads) : "",
      wt_like_percent: data ? readPercentage(data.outcome_counts.wt, data.good_reads) : "",
      major_indels: data ? majorIndels(data).join(" | ") : "", read_notes: data ? batchReadNotes(data) : "",
      unassigned_reads: data ? (data.unassigned_reads ?? 0) : "",
      unresolved_reads: data ? (data.unresolved_reads ?? 0) : "",
      min_accepted_reads: screeningRule.minReads,
      min_major_allele_percent: screeningRule.minMajorAllele,
      max_unassigned_percent: screeningRule.maxUnassigned,
    };
  });
}

function makeBatchCsv(includeAlleleDetails = false) {
  return comparisonCsv(batchEntries.map(entry => entry.result), batchExportRows(), includeAlleleDetails, batchAnalysisParameters);
}

function addUploadedFiles(files) {
  if (analyzing || fastqFiles.disabled) return;
  const rejected = [];
  for (const file of files) {
    if (!/\.(fastq|fq|fasta|fa|txt)$/i.test(file.name)) {
      rejected.push(file.name);
      continue;
    }
    addCloneCard(file);
  }
  const feedback = document.querySelector("#uploadFeedback");
  feedback.textContent = rejected.length
    ? `Not added: ${rejected.join(", ")}. Use uncompressed FASTQ, FQ, FASTA, FA or TXT files.` : "";
  feedback.hidden = !rejected.length;
}

function initializeBatchUploads() {
  updateUploadCount();
  fastqFiles.addEventListener("change", () => {
    addUploadedFiles(fastqFiles.files);
    fastqFiles.value = "";
  });
  let dragDepth = 0;
  fastqDropZone.addEventListener("dragenter", (event) => {
    event.preventDefault();
    if (analyzing || fastqFiles.disabled) return;
    dragDepth++;
    fastqDropZone.classList.add("drag-over");
  });
  fastqDropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = analyzing || fastqFiles.disabled ? "none" : "copy";
  });
  fastqDropZone.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) fastqDropZone.classList.remove("drag-over");
  });
  fastqDropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dragDepth = 0;
    fastqDropZone.classList.remove("drag-over");
    addUploadedFiles(event.dataTransfer?.files || []);
  });
  const alleleThreshold = document.querySelector("#koAlleleThreshold");
  const minReads = document.querySelector("#koMinReads");
  const updateScreening = () => {
    const floor = Number(alleleThreshold.value), minimum = Number(minReads.value);
    const validFloor = alleleThreshold.value.trim() !== '' && Number.isFinite(floor) && floor >= 5 && floor <= 100;
    const validMinimum = minReads.value.trim() !== '' && Number.isInteger(minimum) && minimum >= 1;
    screeningRule = { ...screeningRule, minMajorAllele: validFloor ? floor : null,
      minReads: validMinimum ? minimum : null, valid: validFloor && validMinimum };
    alleleThreshold.setAttribute('aria-invalid', String(!validFloor));
    minReads.setAttribute('aria-invalid', String(!validMinimum));
    renderBatchSummary();
  };
  for (const input of [alleleThreshold, minReads]) for (const event of ['input', 'change']) input.addEventListener(event, updateScreening);
  document.querySelector("#exportBatchButton").addEventListener("click", () => {
    if (batchEntries.length) downloadText(makeBatchCsv(), `${showingDemo ? "demo_" : ""}cloneardo_batch_summary.csv`, "text/csv");
  });
}
