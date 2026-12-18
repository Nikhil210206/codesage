"use strict";
const $ = (id) => document.getElementById(id);
const state = { repoId: null, mode: "graph", used: new Set(), network: null, graphLoadedFor: null };

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function setStatus(el, msg, kind = "") {
  el.textContent = msg;
  el.className = "status" + (kind ? " " + kind : "");
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  let body = null;
  try { body = await res.json(); } catch (_) { /* non-JSON error */ }
  if (!res.ok) throw new Error((body && body.detail) || `Request failed (${res.status})`);
  return body;
}

/* ---------- key status ---------- */
api("/api/health").then((h) => {
  const p = $("keyStatus");
  p.textContent = h.api_key ? "Groq key loaded" : "No GROQ_API_KEY in .env";
  p.className = "pill " + (h.api_key ? "ok" : "bad");
}).catch(() => { $("keyStatus").textContent = "server offline"; $("keyStatus").className = "pill bad"; });

/* ---------- upload ---------- */
const drop = $("drop"), zip = $("zip");
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zip.click(); } });
drop.addEventListener("click", (e) => { if (e.target !== zip) zip.click(); });
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
zip.addEventListener("change", () => { if (zip.files[0]) upload(zip.files[0]); });

async function upload(file) {
  const st = $("uploadStatus");
  if (!file.name.toLowerCase().endsWith(".zip")) return setStatus(st, "Please choose a .zip file.", "err");
  setStatus(st, `Uploading ${file.name}…`, "busy");
  $("stats").hidden = true; $("skippedBox").hidden = true;
  state.repoId = null; state.used = new Set(); state.graphLoadedFor = null; state.nodes = null;
  $("question").disabled = true; $("askBtn").disabled = true;
  $("answer").className = "answer empty"; $("answer").textContent = "Upload a repo and ask a question.";
  $("cites").innerHTML = ""; $("snippet").hidden = true; $("ctxBox").hidden = true; setStatus($("answerStatus"), "");
  $("graphBox").textContent = "";
  const fd = new FormData(); fd.append("file", file);
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    state.repoId = r.repo_id; state.used = new Set(); state.graphLoadedFor = null;
    setStatus(st, `Indexed ${file.name}`);
    $("stats").innerHTML = [["Files", r.files], ["Chunks", r.chunks], ["Edges", r.edges], ["Skipped", r.skipped.length]]
      .map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
    $("stats").hidden = false;
    if (r.skipped.length) { $("skipped").innerHTML = r.skipped.map((s) => `<li>${esc(s)}</li>`).join(""); $("skippedBox").hidden = false; }
    $("question").disabled = false; $("askBtn").disabled = false;
    if (!$("tab-graph").hidden) loadGraph();
  } catch (e) { setStatus(st, e.message, "err"); }
}

/* ---------- mode toggle ---------- */
document.querySelectorAll(".toggle button").forEach((b) => b.addEventListener("click", () => {
  state.mode = b.dataset.mode;
  document.querySelectorAll(".toggle button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-checked", x === b); });
  $("modeHint").textContent = state.mode === "graph"
    ? "Graph mode adds callers and callees of the top matches."
    : "Baseline mode uses only the top 5 most similar chunks.";
}));

/* ---------- ask ---------- */
$("askBtn").addEventListener("click", ask);
$("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) ask(); });

function inline(html) {
  // html is already escaped; add inline code and bold safely
  return html.replace(/`([^`\n]+)`/g, '<code class="inline">$1</code>')
             .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
             .replace(/(^|[\s(])\*([^*\s][^*\n]*?)\*(?=[\s).,;:]|$)/gm, "$1<em>$2</em>")
             .replace(/^#{1,4}\s+(.+)$/gm, "<strong>$1</strong>")
             .replace(/^(\s*)[-*]\s+/gm, "$1\u2022 ");
}

function renderAnswer(text) {
  // escape first, then re-introduce code fences / inline formatting safely
  const parts = esc(text).split(/```[\w+-]*\n?/);
  return parts.map((p, i) => (i % 2 ? `<pre><code>${p.replace(/\n+$/, "")}</code></pre>` : inline(p.replace(/^\n+|\n+$/g, "")))).join("");
}

async function ask() {
  const q = $("question").value.trim();
  const st = $("answerStatus");
  if (!state.repoId) return setStatus(st, "Upload a repo first.", "err");
  if (!q) return setStatus(st, "Type a question first.", "err");
  $("askBtn").disabled = true;
  setStatus(st, "Retrieving and asking Groq… (the first question embeds the repo locally, which can take a moment)", "busy");
  $("snippet").hidden = true;
  try {
    const r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode }) });
    setStatus(st, `${r.mode} mode · ${r.retrieved.length} chunks · ${r.citations.filter((c) => c.verified).length}/${r.citations.length} citations verified`);
    const a = $("answer"); a.classList.remove("empty");
    a.innerHTML = r.answer.trim() ? renderAnswer(r.answer) : "(the model returned an empty answer)";
    $("cites").innerHTML = "";
    r.citations.forEach((c) => {
      const b = document.createElement("button");
      b.className = "chip " + (c.verified ? "ok" : "bad");
      b.textContent = (c.verified ? "✓ " : "✗ ") + `${c.file}:${c.start}-${c.end}`;
      b.title = c.verified ? "Verified: inside a retrieved chunk" : "Not verified: not inside any retrieved chunk";
      b.addEventListener("click", () => showSnippet(c));
      $("cites").appendChild(b);
    });
    $("ctx").innerHTML = r.retrieved.map((x) =>
      `<li><code>${esc(x.file)}:${x.start}-${x.end}</code> ${esc(x.name)} <span class="tag ${x.reason}">${x.reason}</span>` +
      `<span class="tag">${x.score}</span></li>`).join("");
    $("ctxCount").textContent = r.retrieved.length; $("ctxBox").hidden = false;
    state.used = new Set(r.retrieved.map((x) => x.id));
    if (!$("tab-graph").hidden) highlight();
  } catch (e) { setStatus(st, e.message, "err"); }
  finally { $("askBtn").disabled = false; }
}

async function showSnippet(c) {
  const box = $("snippet");
  try {
    const r = await api(`/api/repos/${state.repoId}/file?path=${encodeURIComponent(c.file)}&start=${c.start}&end=${c.end}`);
    box.innerHTML = `<div class="head">${esc(r.path)}:${r.start}-${r.end}</div><pre>` +
      r.lines.map((l) => `<span class="ln"><span>${l.n}</span>${esc(l.text)}</span>`).join("") + "</pre>";
  } catch (e) { box.innerHTML = `<div class="head">Could not load snippet: ${esc(e.message)}</div>`; }
  box.hidden = false;
}

/* ---------- tabs + graph ---------- */
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("on", x === t));
  $("tab-answer").hidden = t.dataset.tab !== "answer";
  $("tab-graph").hidden = t.dataset.tab !== "graph";
  if (t.dataset.tab === "graph") loadGraph();
}));

async function loadGraph() {
  const box = $("graphBox");
  if (!state.repoId) { box.textContent = "Upload a repo first."; return; }
  if (typeof vis === "undefined") { box.textContent = "Could not load vis-network from the CDN (offline?)."; return; }
  if (state.graphLoadedFor === state.repoId) return highlight();
  box.textContent = "Loading graph…";
  try {
    const g = await api(`/api/repos/${state.repoId}/graph`);
    const nodes = new vis.DataSet(g.nodes.filter((n) => n.kind !== "module").map((n) => ({
      id: n.id, label: n.name, title: n.id, shape: "dot", size: n.kind === "class" ? 14 : 9,
      color: { background: "#30363d", border: "#58a6ff" }, font: { color: "#e6edf3", size: 11 } })));
    const edges = new vis.DataSet(g.edges.filter((e) => nodes.get(e.from) && nodes.get(e.to)).map((e) => ({
      from: e.from, to: e.to, arrows: "to", color: { color: "#3d4655" } })));
    box.textContent = "";
    state.network = new vis.Network(box, { nodes, edges }, { physics: { stabilization: { iterations: 150 } }, interaction: { hover: true } });
    state.nodes = nodes; state.graphLoadedFor = state.repoId;
    highlight();
  } catch (e) { box.textContent = e.message; }
}

function highlight() {
  if (!state.nodes) return;
  state.nodes.update(state.nodes.getIds().map((id) => {
    const on = state.used.has(id);
    return { id, color: { background: on ? "#3fb950" : "#30363d", border: on ? "#3fb950" : "#58a6ff" }, size: on ? 16 : 9 };
  }));
}
