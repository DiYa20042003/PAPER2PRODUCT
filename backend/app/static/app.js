/* Paper2Product frontend: Upload -> Extract -> Plan -> Run -> Verify.
 * Every value shown comes from the API (SQLite + run artefacts). Nothing is
 * hard-coded; text from the PDF is always HTML-escaped before rendering. */
"use strict";

const STEPS = ["Upload", "Extract", "Plan", "Run", "Verify"];
const STATUS = {
  REPRODUCED: ["Reproduced", "good"],
  PARTIALLY_REPRODUCED: ["Partially reproduced", "warn"],
  NOT_REPRODUCED: ["Not reproduced", "bad"],
  SETUP_MISMATCH: ["Setup mismatch", "neutral"],
  REFERENCE_UNAVAILABLE: ["Reference unavailable", "neutral"],
  BLOCKED: ["Blocked", "bad"],
};
const RUN_STATUS = { queued: "neutral", running: "accent", done: "good", failed: "bad" };
const POLL_MS = 1500;

const state = {
  step: 1,
  paper: null,
  analysis: null,
  plan: null,
  run: null,
  report: null,
  archive: null, // {runId, finishedAt} when showing a stored run
  logCursor: 0,
  pollTimer: null,
  charts: {},
  claimFilter: { kind: "all", numbersOnly: true, query: "", limit: 40 },
};

/* ---------------- utilities ---------------- */
const $ = (sel) => document.querySelector(sel);
const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const pct = (fraction, places = 2) => (fraction == null ? "n/a" : `${(fraction * 100).toFixed(places)}%`);
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "n/a");
const shortId = (id) => (id ? String(id).slice(0, 8) : "");
const pages = (start, end) => (start == null ? "" : start === end || end == null ? `p. ${start}` : `pp. ${start}–${end}`);

function highlight(text) {
  // Escape first, then mark percentages and error/accuracy phrases.
  return esc(text)
    .replace(/(\d+(?:[.,]\d+)?\s?%)/g, "<mark>$1</mark>")
    .replace(/\b(test error rate|error rate|accuracy)\b/gi, "<mark>$1</mark>");
}

function badge(text, tone = "neutral", extra = "") {
  return `<span class="badge badge-${tone} ${extra}">${esc(text)}</span>`;
}
function statusBadge(status, large = false) {
  const [label, tone] = STATUS[status] || [status, "neutral"];
  const icon = { good: "✓", warn: "≈", bad: "✕", neutral: "•" }[tone] || "•";
  return `<span class="badge badge-${tone}${large ? " badge-lg" : ""}">${icon} ${esc(label)}</span>`;
}
function confidenceBadge(level) {
  const tone = { high: "good", medium: "accent", "model-generated": "accent" }[level] || "warn";
  return badge(`${level} confidence`, tone);
}
function modeBadge(method) {
  return method === "llm" ? badge("llm", "accent") : badge("rule_based", "outline");
}
const loading = (text) => `<div class="loading"><span class="spinner"></span>${esc(text)}</div>`;
const errorBox = (title, detail) => `<div class="error-box"><strong>${esc(title)}</strong>${esc(detail || "")}</div>`;

function toast(message) {
  const el = $("#toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), 4000);
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new Error("Cannot reach the Paper2Product server. Is it running?");
  }
  const text = await response.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch (error) {
    body = null;
  }
  if (!response.ok) {
    let detail = body && body.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    const err = new Error(detail || `Request failed (HTTP ${response.status})`);
    err.status = response.status;
    throw err;
  }
  return body;
}
const postJson = (path, payload) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload || {}) });

/* ---------------- navigation ---------------- */
function maxStep() {
  if (state.report) return 5;
  if (state.run) return state.run.status === "done" ? 5 : 4;
  if (state.plan) return 4;
  if (state.analysis) return 3;
  if (state.paper) return 2;
  return 1;
}

function renderStepper() {
  const reachable = maxStep();
  $("#stepper").innerHTML = STEPS.map((name, i) => {
    const n = i + 1;
    const cls = [n === state.step ? "active" : "", n < reachable || (n < state.step) ? "done" : ""].join(" ");
    return `<li class="${cls}"><button type="button" data-goto="${n}" ${n > reachable ? "disabled" : ""}
      aria-current="${n === state.step ? "step" : "false"}"><span class="num">${n < reachable && n !== state.step ? "✓" : n}</span>
      <span class="label">${name}</span></button></li>`;
  }).join("");
}

function goTo(step) {
  state.step = Math.max(1, Math.min(step, maxStep()));
  document.querySelectorAll(".step").forEach((el) => (el.hidden = Number(el.dataset.step) !== state.step));
  renderStepper();
  writeHash();
  if (state.step === 5) loadPastRuns();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function writeHash() {
  const parts = [];
  if (state.paper) parts.push(`paper=${state.paper.paper_id}`);
  if (state.run) parts.push(`run=${state.run.run_id}`);
  parts.push(`step=${state.step}`);
  history.replaceState(null, "", `#${parts.join("&")}`);
}

function setArchive(run) {
  state.archive = run ? { runId: run.run_id, finishedAt: run.finished_at || run.started_at } : null;
  const banner = $("#archive-banner");
  if (!state.archive) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  banner.innerHTML = `<span>📁 <strong>Loaded from run ${esc(shortId(run.run_id))} on ${esc(fmtDate(state.archive.finishedAt))}</strong>
    — a saved result read from SQLite, not a live run.</span>
    <button type="button" class="btn btn-secondary" id="leave-archive">Start a new analysis</button>`;
  $("#leave-archive").onclick = () => resetAll();
}

function resetAll() {
  stopPolling();
  Object.assign(state, { paper: null, analysis: null, plan: null, run: null, report: null, logCursor: 0 });
  setArchive(null);
  ["#paper-view", "#claims-view", "#plan-view", "#run-view", "#report-view"].forEach((s) => ($(s).innerHTML = ""));
  $("#run-toolbar").hidden = false;
  loadLibrary();
  goTo(1);
}

/* ---------------- header ---------------- */
async function loadHealth() {
  const pill = $("#health-pill");
  try {
    const health = await api("/health");
    pill.className = `pill ${health.llm_configured ? "pill-accent" : "pill-muted"}`;
    pill.textContent = health.llm_configured ? "LLM extraction available" : "Rule-based mode (no LLM key)";
    pill.title = `API ${health.version} · ${health.papers} papers · ${health.runs} runs`;
    return health;
  } catch (error) {
    pill.className = "pill badge-bad";
    pill.textContent = "Server offline";
    return null;
  }
}

/* ---------------- step 1: upload ---------------- */
async function loadLibrary() {
  const select = $("#library-select");
  try {
    const { papers } = await api("/papers");
    select.innerHTML =
      `<option value="">${papers.length ? "Select a paper…" : "No papers yet"}</option>` +
      papers
        .map((p) => `<option value="${p.paper_id}">#${p.paper_id} · ${esc(p.title).slice(0, 80)} (${esc(fmtDate(p.created_at))})</option>`)
        .join("");
  } catch (error) {
    select.innerHTML = `<option value="">Library unavailable</option>`;
  }
}

async function uploadFile(file) {
  if (!file) return;
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    $("#paper-view").innerHTML = errorBox("That file is not a PDF.", "Choose a .pdf research paper.");
    return;
  }
  resetAll();
  $("#paper-view").innerHTML = loading(`Uploading and parsing ${file.name}…`);
  const form = new FormData();
  form.append("file", file);
  try {
    state.paper = await api("/papers", { method: "POST", body: form });
    renderPaper();
    loadLibrary();
    toast(`Parsed ${state.paper.page_count} pages and ${state.paper.sections.length} sections.`);
  } catch (error) {
    $("#paper-view").innerHTML = errorBox("Upload failed.", error.message);
  }
}

function renderPaper() {
  const p = state.paper;
  $("#paper-view").innerHTML = `
    <div class="card">
      <div class="card-head"><span class="muted small">Paper #${p.paper_id} · ${esc(p.source_ref || p.source)}</span>
        ${p.analyzed ? badge("analysed", "good") : ""}</div>
      <p class="paper-title">${esc(p.title)}</p>
      ${p.authors.length ? `<p class="muted" style="margin:0">${esc(p.authors.join(", "))}</p>` : ""}
      <div class="stats">
        <div class="stat"><div class="v">${p.page_count ?? "n/a"}</div><div class="k">Pages</div></div>
        <div class="stat"><div class="v">${p.sections.length}</div><div class="k">Sections detected</div></div>
      </div>
      <h3 style="margin-top:14px">Detected sections</h3>
      <ul class="sections">${p.sections
        .map((s) => `<li><span>${esc(s.heading)}</span><span class="muted small">${pages(s.page_start, s.page_end)}</span></li>`)
        .join("")}</ul>
      <div class="toolbar" style="margin-top:16px"><button class="btn btn-primary" type="button" id="to-extract">Next: extract claims →</button></div>
    </div>`;
  $("#to-extract").onclick = () => goTo(2);
  renderStepper();
  writeHash();
}

async function openPaper(paperId, { runId = null, step = null } = {}) {
  stopPolling();
  Object.assign(state, { analysis: null, plan: null, run: null, report: null, logCursor: 0 });
  ["#claims-view", "#plan-view", "#run-view", "#report-view"].forEach((s) => ($(s).innerHTML = ""));
  $("#paper-view").innerHTML = loading("Loading paper…");
  state.paper = await api(`/papers/${paperId}`);
  renderPaper();
  if (state.paper.analyzed) {
    state.analysis = await api(`/papers/${paperId}/claims`);
    renderClaims();
  }
  if (state.paper.latest_plan_id) {
    try {
      state.plan = await api(`/papers/${paperId}/plan`);
      renderPlan();
    } catch (error) {
      state.plan = null; // legacy plan format: user re-creates it
    }
  }
  const targetRun = runId || null;
  if (targetRun) {
    await loadRun(targetRun, { live: false });
  }
  goTo(step || maxStep());
}

/* ---------------- step 2: extract ---------------- */
async function extractClaims() {
  const mode = document.querySelector('input[name="extract-mode"]:checked').value;
  const btn = $("#extract-btn");
  btn.disabled = true;
  $("#claims-view").innerHTML = loading(mode === "auto" ? "Extracting claims (LLM if configured, else rules)…" : "Extracting claims with rules…");
  try {
    state.analysis = await postJson(`/papers/${state.paper.paper_id}/analyze`, { mode });
    state.plan = null;
    state.run = null;
    state.report = null;
    $("#plan-view").innerHTML = "";
    renderClaims();
  } catch (error) {
    $("#claims-view").innerHTML = errorBox("Extraction failed.", error.message);
  } finally {
    btn.disabled = false;
    renderStepper();
  }
}

function renderClaims() {
  const a = state.analysis;
  const f = state.claimFilter;
  const kinds = ["all", ...new Set(a.claims.map((c) => c.kind))];
  const q = f.query.trim().toLowerCase();
  // Rule-based extraction stores one fact per kind for the same sentence; show each quote once.
  const grouped = [];
  const byQuote = new Map();
  for (const c of a.claims) {
    const key = `${c.section_id}|${c.statement}|${c.evidence_quote}`;
    if (byQuote.has(key)) byQuote.get(key).kinds.push(c.kind);
    else { const g = { ...c, kinds: [c.kind] }; byQuote.set(key, g); grouped.push(g); }
  }
  const filtered = grouped.filter(
    (c) =>
      (f.kind === "all" || c.kinds.includes(f.kind)) &&
      (!f.numbersOnly || c.has_percentage) &&
      (!q || c.evidence_quote.toLowerCase().includes(q) || c.statement.toLowerCase().includes(q))
  );
  const shown = filtered.slice(0, f.limit);
  const rows = shown
    .map(
      (c, i) => `<tr>
      <td class="num muted">${i + 1}</td>
      <td>${c.kinds.map((k) => badge(k, "outline")).join(" ")}</td>
      <td>${c.statement !== c.evidence_quote ? `<div style="margin-bottom:6px">${esc(c.statement)}</div>` : ""}
        <div class="quote">“${highlight(c.evidence_quote)}”</div></td>
      <td class="small">${esc(c.section_heading || "")}<br><span class="muted">${pages(c.page_start, c.page_end)}</span></td>
      <td>${badge(c.confidence != null ? c.confidence.toFixed(2) : "n/a", c.confidence >= 0.7 ? "good" : "warn")}</td>
      <td>${modeBadge(c.extraction_method)}</td></tr>`
    )
    .join("");
  $("#claims-view").innerHTML = `
    <div class="card">
      <div class="verdict">
        <div class="stat"><div class="v">${a.claims.length}</div><div class="k">Verified facts</div></div>
        <div class="stat"><div class="v">${grouped.length}</div><div class="k">Unique quoted sentences</div></div>
        <div class="stat"><div class="v">${a.unsupported_count}</div><div class="k">Dropped (quote not found)</div></div>
        <div>${modeBadge(a.extraction_method)} ${confidenceBadge(a.confidence_level)}
          <div class="muted small" style="margin-top:4px">${a.model ? `Model: ${esc(a.model)}` : "Deterministic rules, no external model call"}</div></div>
      </div>
      ${a.llm_fallback_reason ? `<div class="notice" style="margin-top:12px">LLM output failed validation 3 times, so rules were used instead: ${esc(a.llm_fallback_reason)}</div>` : ""}
    </div>
    <div class="toolbar">
      <div class="chips">${kinds.map((k) => `<button type="button" class="chip ${k === f.kind ? "on" : ""}" data-kind="${esc(k)}">${esc(k)}</button>`).join("")}</div>
      <label class="small"><input type="checkbox" id="numbers-only" ${f.numbersOnly ? "checked" : ""}> Only claims with a % value</label>
      <input type="search" id="claim-search" placeholder="Search quotes…" value="${esc(f.query)}">
      <span class="muted small">${filtered.length} of ${grouped.length} sentences</span>
    </div>
    ${
      shown.length
        ? `<div class="table-wrap"><table><thead><tr><th class="num">#</th><th>Kind</th><th>Verbatim evidence</th><th>Source</th><th>Conf.</th><th>Mode</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : `<div class="empty">No claims match these filters.</div>`
    }
    ${filtered.length > shown.length ? `<button type="button" class="btn btn-secondary" id="more-claims">Show ${Math.min(40, filtered.length - shown.length)} more</button>` : ""}
    <div class="toolbar"><button class="btn btn-primary" type="button" id="to-plan">Next: plan the experiment →</button></div>`;
  document.querySelectorAll(".chip").forEach((chip) => (chip.onclick = () => { f.kind = chip.dataset.kind; f.limit = 40; renderClaims(); }));
  $("#numbers-only").onchange = (e) => { f.numbersOnly = e.target.checked; f.limit = 40; renderClaims(); };
  $("#claim-search").oninput = (e) => {
    f.query = e.target.value;
    clearTimeout(renderClaims.t);
    renderClaims.t = setTimeout(() => { renderClaims(); const s = $("#claim-search"); s.focus(); s.setSelectionRange(s.value.length, s.value.length); }, 250);
  };
  if ($("#more-claims")) $("#more-claims").onclick = () => { f.limit += 40; renderClaims(); };
  $("#to-plan").onclick = () => goTo(3);
  renderStepper();
}

/* ---------------- step 3: plan ---------------- */
async function createPlan() {
  const btn = $("#plan-btn");
  btn.disabled = true;
  $("#plan-view").innerHTML = loading("Matching the paper's setup with the vetted experiment…");
  try {
    state.plan = await postJson(`/papers/${state.paper.paper_id}/plan`);
    state.run = null;
    state.report = null;
    renderPlan();
  } catch (error) {
    $("#plan-view").innerHTML = errorBox("Planning failed.", error.message);
  } finally {
    btn.disabled = false;
    renderStepper();
  }
}

function evidenceQuote(ev) {
  return `<blockquote class="evidence"><span class="quote">“${highlight(ev.quote)}”</span>
    <cite>${esc(ev.section_heading)} · ${pages(ev.page_start, ev.page_end)}</cite></blockquote>`;
}

function renderPlan() {
  const p = state.plan;
  const e = p.experiment;
  const ready = p.status === "READY";
  const checks = p.setup_checks
    .map((c) => {
      const mark = c.matches === true ? badge("✓ match", "good") : c.matches === false ? badge("✕ differs", "warn") : badge("? not identified", "neutral");
      const scope = c.applies_to === "all" ? "" : `<div class="muted small">Applies to the ${c.applies_to === "distorted" ? "distorted-data" : "standard-training"} claim only</div>`;
      return `<tr class="${c.matches === false ? "diff" : ""}">
        <td><strong>${esc(c.dimension)}</strong>${scope}</td>
        <td>${esc(c.paper)}${c.evidence.length ? `<details><summary class="small muted">PDF quote</summary>${c.evidence.map(evidenceQuote).join("")}</details>` : ""}</td>
        <td>${esc(c.ours)}</td><td>${mark}</td><td class="small muted">${esc(c.note)}</td></tr>`;
    })
    .join("");
  const refs = p.reference_claims.length
    ? p.reference_claims
        .map(
          (r) => `<div class="claim-card ${r.key === "standard" ? "" : "secondary"}">
        <div class="card-head" style="margin-bottom:4px"><h3>${esc(r.label)}</h3>${r.key === "standard" ? badge("primary comparison", "accent") : badge("needs distorted data", "warn")}</div>
        <div class="metric-box"><div class="k">Reported test error</div><div class="v">${r.error_percent}%</div>
          <div class="conv">${esc(r.conversion)}</div></div>
        ${evidenceQuote(r.evidence)}</div>`
        )
        .join("")
    : `<div class="notice">No reported test-error value was found in the PDF text. The run can still go ahead, but the verdict will be <strong>Reference unavailable</strong>; no value is filled in from memory.</div>`;
  $("#plan-view").innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Plan #${p.plan_id}</h3>${ready ? badge("READY", "good", "badge-lg") : badge("BLOCKED", "bad", "badge-lg")}</div>
      <p style="margin:0 0 6px">${esc(p.objective)}</p>
      ${p.blockers.length ? `<div class="error-box" style="margin-top:10px"><strong>Blocked: the vetted runner cannot test this paper.</strong><ul class="list">${p.blockers.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></div>` : ""}
    </div>
    ${ready ? `
    <div class="grid-2">
      <div class="card"><h3>Experiment (vetted entrypoint)</h3>
        <dl class="kv" style="margin-top:10px">
          <dt>Entrypoint</dt><dd><code>${esc(e.entrypoint)}</code></dd>
          <dt>Model</dt><dd>${esc(e.model)}</dd>
          <dt>Layers</dt><dd class="small">${e.model_spec.layers.map(esc).join("<br>")}</dd>
          <dt>Dataset</dt><dd>${esc(e.dataset)}</dd>
          <dt>Preprocessing</dt><dd>${esc(e.preprocessing)}</dd>
          <dt>Epochs</dt><dd>${e.epochs}</dd><dt>Batch size</dt><dd>${e.batch_size}</dd>
          <dt>Optimiser</dt><dd>${esc(e.optimizer)}, lr ${e.learning_rate}</dd><dt>Seed</dt><dd>${e.seed}</dd>
        </dl></div>
      <div class="stack"><h3>Reference claims from the PDF</h3>${refs}</div>
    </div>
    <div class="card">
      <div class="card-head"><h3>Setup checks</h3><span class="muted small">${p.differences.length} difference(s) · each paper value is quoted from the PDF</span></div>
      <div class="table-wrap"><table><thead><tr><th>Dimension</th><th>Paper</th><th>Ours</th><th>Match</th><th>Note</th></tr></thead><tbody>${checks}</tbody></table></div>
    </div>
    <div class="card"><h3>Not identified in the paper</h3><ul class="list">${p.missing_information.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>
    <div class="toolbar"><button class="btn btn-primary" type="button" id="to-run">Next: run the experiment →</button></div>` : ""}`;
  if ($("#to-run")) $("#to-run").onclick = () => goTo(4);
  renderStepper();
}

/* ---------------- step 4: run ---------------- */
function stopPolling() {
  clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

async function startRun() {
  const mode = document.querySelector('input[name="run-mode"]:checked').value;
  const btn = $("#run-btn");
  btn.disabled = true;
  try {
    const created = await postJson(`/papers/${state.paper.paper_id}/run`, { mode });
    state.report = null;
    setArchive(null);
    await loadRun(created.run_id, { live: true });
  } catch (error) {
    $("#run-view").innerHTML = errorBox("The run could not start.", error.message);
    btn.disabled = false;
  }
}

async function loadRun(runId, { live }) {
  stopPolling();
  state.logCursor = 0;
  state.run = null;
  $("#run-view").innerHTML = loading("Loading run…");
  destroyCharts();
  await pollRun(runId, live);
}

async function pollRun(runId, live) {
  let run;
  try {
    run = await api(`/runs/${runId}?after_log_id=${state.logCursor}`);
  } catch (error) {
    $("#run-view").innerHTML = errorBox("Could not read the run status.", error.message);
    return;
  }
  const firstRender = !state.run || state.run.run_id !== run.run_id;
  state.run = run;
  if (firstRender) renderRunShell(live);
  updateRun(run);
  state.logCursor = run.next_log_id;
  const active = run.status === "queued" || run.status === "running";
  $("#run-btn").disabled = active;
  if (active) {
    state.pollTimer = setTimeout(() => pollRun(runId, live), POLL_MS);
  } else if (run.status === "done") {
    await loadReport(run.run_id);
    if (live) toast("Training finished. The verdict is ready.");
  }
  renderStepper();
  writeHash();
}

function renderRunShell(live) {
  const r = state.run;
  $("#run-toolbar").hidden = !live && !!state.archive;
  $("#run-view").innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Run ${esc(shortId(r.run_id))} ${r.mode === "quick" ? badge("quick smoke run: data subset, not a reproduction", "warn") : badge("full run", "accent")}</h3>
        <span id="run-status"></span></div>
      <div class="progress" aria-label="Training progress"><span id="run-bar" style="width:0%"></span></div>
      <div class="progress-meta"><span id="run-progress-text"></span><span id="run-time"></span></div>
      <div id="run-error"></div>
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-head"><h3>Loss per epoch</h3><span class="muted small">cross-entropy</span></div><div class="chart-box"><canvas id="loss-chart" role="img" aria-label="Train and test loss per epoch"></canvas></div></div>
      <div class="card"><div class="card-head"><h3>Accuracy per epoch</h3><span class="muted small" id="acc-note"></span></div><div class="chart-box"><canvas id="acc-chart" role="img" aria-label="Train and test accuracy per epoch"></canvas></div></div>
    </div>
    <div class="card"><div class="card-head"><h3>Epoch table</h3><span class="muted small">same values as the charts</span></div><div id="epoch-table"></div></div>
    <div class="card"><div class="card-head"><h3>Log</h3><span class="muted small" id="artifact-links"></span></div><pre class="log" id="run-log"></pre></div>
    <div class="toolbar" id="to-verify-bar" hidden><button class="btn btn-primary" type="button" id="to-verify">See the verdict →</button></div>`;
  $("#to-verify").onclick = () => goTo(5);
  buildCharts();
}

function updateRun(r) {
  $("#run-status").innerHTML = badge(r.status, RUN_STATUS[r.status] || "neutral", "badge-lg");
  const fraction = r.status === "done" ? 1 : r.progress ? r.progress.fraction : 0;
  $("#run-bar").style.width = `${(fraction * 100).toFixed(1)}%`;
  $("#run-progress-text").textContent = r.progress
    ? `Epoch ${r.progress.epoch}/${r.progress.total_epochs} · batch ${r.progress.batch}/${r.progress.total_batches} · ${(fraction * 100).toFixed(0)}%`
    : r.status === "queued" ? "Queued…" : r.status === "running" ? "Loading MNIST…" : "";
  const started = r.started_at ? new Date(r.started_at) : null;
  const elapsed = r.duration_seconds ?? (started ? (Date.now() - started.getTime()) / 1000 : null);
  $("#run-time").textContent = [
    started ? `started ${fmtDate(r.started_at)}` : "",
    elapsed != null ? `${Math.floor(elapsed / 60)}m ${Math.round(elapsed % 60)}s` : "",
    r.device ? `device ${r.device}` : "",
  ].filter(Boolean).join(" · ");
  $("#run-error").innerHTML =
    r.status === "failed"
      ? `<div class="error-box" style="margin-top:12px"><strong>Training failed. No result was recorded for this run.</strong>${esc(r.error || "See the log below for details.")}</div>`
      : "";
  const log = $("#run-log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.insertAdjacentHTML(
    "beforeend",
    r.logs
      .map((l) => `<span class="${l.stream === "stderr" ? "err" : /\bepoch=\d+\/\d+ training_loss/.test(l.message) ? "ep" : ""}">${esc(l.message)}</span>\n`)
      .join("")
  );
  if (atBottom || r.status !== "running") log.scrollTop = log.scrollHeight;
  const links = Object.entries(r.artifacts || {});
  $("#artifact-links").innerHTML = links.map(([k, href]) => `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(k)}</a>`).join(" · ");
  $("#epoch-table").innerHTML = r.epochs.length
    ? `<div class="table-wrap"><table><thead><tr><th class="num">Epoch</th><th class="num">Train loss</th><th class="num">Train acc.</th><th class="num">Test loss</th><th class="num">Test acc.</th><th class="num">Test error</th></tr></thead><tbody>${r.epochs
        .map((e) => `<tr><td class="num">${e.epoch}</td><td class="num">${e.train_loss?.toFixed(4) ?? "n/a"}</td><td class="num">${pct(e.train_accuracy)}</td><td class="num">${e.test_loss?.toFixed(4) ?? "n/a"}</td><td class="num">${pct(e.test_accuracy)}</td><td class="num">${e.test_accuracy == null ? "n/a" : pct(1 - e.test_accuracy)}</td></tr>`)
        .join("")}</tbody></table></div>`
    : `<div class="empty">The first epoch's metrics appear here when it finishes.</div>`;
  $("#to-verify-bar").hidden = r.status !== "done";
  updateCharts(r.epochs);
}

function destroyCharts() {
  Object.values(state.charts).forEach((c) => c.destroy());
  state.charts = {};
}

function lineDataset(label, color, dashed = false) {
  return {
    label, data: [], borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: dashed ? 0 : 4,
    pointHoverRadius: 6, pointBorderColor: "#fff", pointBorderWidth: 2, tension: 0, borderDash: dashed ? [6, 5] : [],
  };
}

function chartOptions(yTitle, percent) {
  return {
    responsive: true, maintainAspectRatio: false, animation: { duration: 250 },
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { position: "top", align: "start", labels: { boxWidth: 12, boxHeight: 12, color: "#4b5666", font: { size: 12 } } },
      tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${percent ? `${ctx.parsed.y.toFixed(2)}%` : ctx.parsed.y.toFixed(4)}` } },
    },
    scales: {
      x: { title: { display: true, text: "Epoch", color: "#6b7685" }, grid: { display: false }, ticks: { color: "#6b7685" } },
      y: { title: { display: true, text: yTitle, color: "#6b7685" }, grid: { color: "#eef1f5" }, ticks: { color: "#6b7685", callback: (v) => (percent ? `${+v.toFixed(2)}%` : +v.toFixed(3)) } },
    },
  };
}

function buildCharts() {
  if (typeof Chart === "undefined") return;
  const css = getComputedStyle(document.documentElement);
  const c1 = css.getPropertyValue("--series-1").trim();
  const c2 = css.getPropertyValue("--series-2").trim();
  state.charts.loss = new Chart($("#loss-chart"), {
    type: "line",
    data: { labels: [], datasets: [lineDataset("Train loss", c1), lineDataset("Test loss", c2)] },
    options: chartOptions("Loss", false),
  });
  const accDatasets = [lineDataset("Train accuracy", c1), lineDataset("Test accuracy", c2)];
  const reference = state.plan && state.plan.reference_claims.find((c) => c.key === "standard");
  if (reference) {
    accDatasets.push({ ...lineDataset(`Paper: ${reference.error_percent}% error = ${(reference.accuracy_fraction * 100).toFixed(2)}% acc.`, "#8a94a3", true) });
    $("#acc-note").textContent = "dashed line: value quoted in the PDF";
  }
  state.charts.acc = new Chart($("#acc-chart"), {
    type: "line", data: { labels: [], datasets: accDatasets }, options: chartOptions("Accuracy (%)", true),
  });
}

function updateCharts(epochs) {
  if (!state.charts.loss) return;
  const labels = epochs.map((e) => e.epoch);
  const { loss, acc } = state.charts;
  loss.data.labels = labels;
  loss.data.datasets[0].data = epochs.map((e) => e.train_loss);
  loss.data.datasets[1].data = epochs.map((e) => e.test_loss);
  acc.data.labels = labels;
  acc.data.datasets[0].data = epochs.map((e) => (e.train_accuracy == null ? null : e.train_accuracy * 100));
  acc.data.datasets[1].data = epochs.map((e) => (e.test_accuracy == null ? null : e.test_accuracy * 100));
  if (acc.data.datasets[2]) {
    const ref = state.plan.reference_claims.find((c) => c.key === "standard");
    acc.data.datasets[2].data = epochs.map(() => ref.accuracy_fraction * 100);
  }
  loss.update();
  acc.update();
}

/* ---------------- step 5: verify ---------------- */
async function loadReport(runId) {
  $("#report-view").innerHTML = loading("Loading the verdict…");
  try {
    state.report = await api(`/papers/${state.paper.paper_id}/report?run_id=${encodeURIComponent(runId)}`);
    renderReport();
  } catch (error) {
    state.report = null;
    $("#report-view").innerHTML = errorBox("No verdict for this run yet.", error.message);
  }
  renderStepper();
}

function scoreBar(components, weights) {
  const parts = [
    ["metric", "Metric", components.metric_similarity, weights.metric],
    ["setup", "Setup", components.setup_similarity, weights.setup],
    ["evidence", "Evidence", components.evidence_quality, weights.evidence],
  ];
  return `<div class="scorebar" role="img" aria-label="Score breakdown">${parts
    .map(([k, , value, w]) => `<div class="seg seg-${k}" style="flex:${w}" title="${k}: ${((value ?? 0) * w * 100).toFixed(1)} of ${(w * 100).toFixed(0)}"><span style="width:${((value ?? 0) * 100).toFixed(1)}%"></span></div>`)
    .join("")}</div>
    <div class="score-legend">${parts
      .map(([k, label, value, w]) => `<span><i class="seg-${k}" style="background:${k === "metric" ? "var(--accent)" : k === "setup" ? "#5d86d8" : "#9db6e8"}"></i>${label} ${(w * 100).toFixed(0)}%: <strong>${value == null ? "n/a" : ((value * w) * 100).toFixed(1)}</strong> / ${(w * 100).toFixed(0)} <span class="muted">(${value == null ? "n/a" : value.toFixed(3)})</span></span>`)
      .join("")}</div>`;
}

function renderReport() {
  const rep = state.report;
  const c = rep.comparison;
  const m = c.measured;
  const t = c.thresholds;
  const weights = { metric: t.metric_similarity_weight, setup: t.setup_similarity_weight, evidence: t.evidence_quality_weight };
  const claimCards = c.claims
    .map((cl) => {
      const ref = cl.reference;
      return `<div class="claim-card ${cl.key === c.primary_claim ? "" : "secondary"}">
        <div class="card-head"><h3>${esc(cl.label)} ${cl.key === c.primary_claim ? badge("primary", "accent") : ""}</h3>
          <span>${statusBadge(cl.status)} ${confidenceBadge(cl.confidence)}</span></div>
        <div class="compare">
          <div class="metric-box"><div class="k">Paper (reference)</div><div class="v">${ref.error_percent}% error</div>
            <div class="conv">${esc(ref.conversion)}</div></div>
          <div class="metric-box"><div class="k">Our run (measured)</div><div class="v">${m.test_error_percent.toFixed(2)}% error</div>
            <div class="conv">accuracy ${m.test_accuracy_percent.toFixed(2)}% ⇄ error = 1 − ${m.test_accuracy_fraction.toFixed(4)} = ${m.test_error_fraction.toFixed(4)}</div></div>
          <div class="metric-box"><div class="k">Gap</div><div class="v">${cl.gap_pp.toFixed(2)} pp</div>
            <div class="conv">|${m.test_error_percent.toFixed(2)} − ${ref.error_percent}|</div></div>
        </div>
        ${evidenceQuote(ref.evidence)}
        <p style="margin:10px 0 0">${esc(cl.rationale)}</p>
        <div style="margin-top:12px"><strong>Score ${cl.score.toFixed(2)}</strong> <span class="muted small">/ 100 · setup ${cl.setup.matched}/${cl.setup.checked} checks match</span>
          ${scoreBar(cl.score_components, weights)}</div>
        ${cl.setup.differences.length ? `<p class="small" style="margin:10px 0 0"><strong>Setup differences:</strong> ${cl.setup.differences.map((d) => esc(d)).join(" · ")}</p>` : ""}
      </div>`;
    })
    .join("");
  const run = rep.run;
  $("#report-view").innerHTML = `
    <div class="card">
      <div class="verdict">
        <div>${statusBadge(c.status, true)}<div class="muted small" style="margin-top:6px">Verdict for the primary claim</div></div>
        <div class="score-big">${c.score == null ? "n/a" : c.score.toFixed(2)} <small>/ 100</small></div>
        <div>${confidenceBadge(c.confidence)} ${modeBadge(rep.extraction.method)}
          <div class="muted small" style="margin-top:6px">${esc(rep.paper.title)}</div></div>
      </div>
      <p style="margin:12px 0 0">${esc(c.rationale)}</p>
      ${run.mode === "quick" ? `<div class="notice" style="margin-top:12px">This is a quick smoke run on a data subset. It exercises the pipeline but is not a reproduction result.</div>` : ""}
    </div>
    ${c.status === "REFERENCE_UNAVAILABLE" ? `<div class="card"><h3>Measured result</h3><p>Test accuracy ${m.test_accuracy_percent.toFixed(2)}% ⇄ test error ${m.test_error_percent.toFixed(2)}% (${esc(m.conversion)}). The paper quotes no test-error value, so nothing is compared and no score is given.</p></div>` : ""}
    <div class="stack">${claimCards}</div>
    <div class="grid-2">
      <div class="card"><h3>Observed evidence</h3><ul class="list">${c.verification["OBSERVED EVIDENCE"].map((x) => `<li>${highlight(x)}</li>`).join("")}</ul>
        ${c.verification["POSSIBLE EXPLANATION"].length ? `<h3 style="margin-top:14px">Possible explanations (not proven causes)</h3><ul class="list">${c.verification["POSSIBLE EXPLANATION"].map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>
      <div class="card"><h3>Run</h3>
        <dl class="kv" style="margin-top:10px">
          <dt>Run id</dt><dd class="mono">${esc(run.run_id)}</dd>
          <dt>Finished</dt><dd>${esc(fmtDate(run.finished_at))}</dd>
          <dt>Mode</dt><dd>${esc(run.mode)}${run.full_dataset ? "" : " (subset)"}</dd>
          <dt>Data</dt><dd>${m.training_samples?.toLocaleString()} train / ${m.test_samples?.toLocaleString()} test</dd>
          <dt>Epochs</dt><dd>${m.epochs}</dd><dt>Device</dt><dd>${esc(m.device)}</dd>
          <dt>Duration</dt><dd>${run.duration_seconds != null ? `${(run.duration_seconds / 60).toFixed(1)} min` : "n/a"}</dd>
          <dt>Evidence</dt><dd>${c.evidence_quality.quote_coverage.valid}/${c.evidence_quality.quote_coverage.total} quotes verified verbatim</dd>
          <dt>Artefacts</dt><dd>${Object.entries(rep.artifacts).map(([k, href]) => `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(k)}</a>`).join(" · ") || "n/a"}</dd>
        </dl>
        <div class="toolbar" style="margin-top:14px">
          <a class="btn btn-primary" href="${esc(rep.downloads.markdown)}" download>Download report (.md)</a>
          <a class="btn btn-secondary" href="${esc(rep.downloads.html)}" target="_blank" rel="noopener">Open printable report (HTML/PDF)</a>
        </div></div>
    </div>`;
}

async function loadPastRuns() {
  const box = $("#past-runs");
  box.innerHTML = loading("Loading past runs…");
  try {
    const { runs } = await api("/runs?limit=30");
    if (!runs.length) {
      box.innerHTML = `<div class="empty">No runs have been recorded yet.</div>`;
      return;
    }
    box.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Finished</th><th>Run</th><th>Paper</th><th>Mode</th><th>Status</th><th class="num">Test acc.</th><th>Verdict</th><th class="num">Score</th><th></th></tr></thead><tbody>${runs
      .map((r) => `<tr>
        <td class="small">${esc(fmtDate(r.finished_at || r.started_at))}</td>
        <td class="mono">${esc(shortId(r.run_id))}</td>
        <td class="small">${esc((r.paper_title || "n/a").slice(0, 48))}</td>
        <td>${r.full_dataset ? badge("full", "accent") : badge("subset", "warn")}</td>
        <td>${badge(r.status, RUN_STATUS[r.status] || "neutral")}</td>
        <td class="num">${pct(r.final_test_accuracy)}</td>
        <td>${r.verdict ? statusBadge(r.verdict) : "<span class='muted'>n/a</span>"}</td>
        <td class="num">${r.score == null ? "n/a" : r.score.toFixed(2)}</td>
        <td>${r.paper_id && r.status === "done" ? `<button type="button" class="btn-link" data-open-run="${esc(r.run_id)}" data-paper="${r.paper_id}">Open</button>` : ""}</td></tr>`)
      .join("")}</tbody></table></div>`;
    box.querySelectorAll("[data-open-run]").forEach((b) => (b.onclick = () => openStoredRun(Number(b.dataset.paper), b.dataset.openRun)));
  } catch (error) {
    box.innerHTML = errorBox("Past runs are unavailable.", error.message);
  }
}

async function openStoredRun(paperId, runId) {
  try {
    const { runs } = await api(`/runs?paper_id=${paperId}`);
    const run = runs.find((r) => r.run_id === runId);
    setArchive(run);
    await openPaper(paperId, { runId, step: 5 });
  } catch (error) {
    toast(`Could not open run: ${error.message}`);
  }
}

async function loadLastRealRun() {
  const btn = $("#load-last-run");
  btn.disabled = true;
  try {
    const { runs } = await api("/runs?limit=200");
    const run = runs.find((r) => r.status === "done" && r.full_dataset && r.verdict && r.verdict !== "BLOCKED" && r.paper_id);
    if (!run) {
      toast("No completed full-dataset run with a verdict is stored yet.");
      return;
    }
    await openStoredRun(run.paper_id, run.run_id);
  } catch (error) {
    toast(`Could not load the last run: ${error.message}`);
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- wiring ---------------- */
function wire() {
  const drop = $("#dropzone");
  const input = $("#file-input");
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  input.addEventListener("change", () => uploadFile(input.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("dragover"); }));
  drop.addEventListener("drop", (e) => uploadFile(e.dataTransfer.files[0]));
  $("#library-select").addEventListener("change", async (e) => {
    if (!e.target.value) return;
    setArchive(null);
    try {
      await openPaper(Number(e.target.value), { step: 1 });
    } catch (error) {
      $("#paper-view").innerHTML = errorBox("Could not open that paper.", error.message);
    }
  });
  $("#stepper").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-goto]");
    if (btn && !btn.disabled) goTo(Number(btn.dataset.goto));
  });
  $("#extract-btn").onclick = extractClaims;
  $("#plan-btn").onclick = createPlan;
  $("#run-btn").onclick = startRun;
  $("#load-last-run").onclick = loadLastRealRun;
}

async function restoreFromHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  const step = Number(params.get("step")) || null;
  if (params.get("archive") === "last") {
    await loadLastRealRun();
    if (step) goTo(step);
    return;
  }
  const paperId = Number(params.get("paper"));
  if (!paperId) return goTo(1);
  const runId = params.get("run");
  try {
    if (runId) {
      const { runs } = await api(`/runs?paper_id=${paperId}`);
      const run = runs.find((r) => r.run_id === runId);
      if (run && run.status === "done") setArchive(run);
      await openPaper(paperId, { runId, step });
      if (run && run.status !== "done") pollRun(runId, true);
    } else {
      await openPaper(paperId, { step });
    }
  } catch (error) {
    goTo(1);
    toast(`Could not restore that view: ${error.message}`);
  }
}

(async function init() {
  wire();
  renderStepper();
  await loadHealth();
  await loadLibrary();
  const health = await api("/health").catch(() => null);
  if (health && health.active_run_id && !location.hash) {
    toast("A run is in progress. Open its paper to watch it.");
  }
  await restoreFromHash();
})();
