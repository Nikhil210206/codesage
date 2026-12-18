"use strict";
const $ = (id) => document.getElementById(id);
const state = { repoId: null, repoName: "", mode: "graph", busy: false, history: [], current: null, last: null, graphData: null, network: null, mapFor: null, view: "ask" };
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function setStatus(el, msg, kind = "") {
  el.textContent = msg;
  el.className = "status" + (kind ? " " + kind : "");
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  let body = null;
  try { body = await res.json(); } catch (_) { /* non-JSON error body */ }
  if (!res.ok) throw new Error((body && body.detail) || `Request failed (${res.status})`);
  return body;
}

/* ---------- motion: Lenis + GSAP (the system's required pair), always optional ---------- */
let lenis = null;
const ease = () => (window.CustomEase ? "settle" : "power3.out");

function lift(targets, opts = {}) {
  if (!window.gsap || reduceMotion) return;
  gsap.from(targets, { opacity: 0, y: 14, duration: 0.7, ease: ease(), stagger: 0.06, clearProps: "opacity,transform", ...opts });
}

function toTop() {
  if (lenis) lenis.scrollTo(0, { immediate: true });
  else $("work").scrollTop = 0;
}

if (window.gsap) {
  try {
    gsap.registerPlugin(...[window.ScrollTrigger, window.CustomEase, window.SplitText].filter(Boolean));
    if (window.CustomEase) {
      CustomEase.create("settle", ".2,.8,.2,1");
      CustomEase.create("spring", ".3,1.35,.4,1");
    }
    gsap.matchMedia().add("(prefers-reduced-motion: no-preference)", () => {
      if (window.Lenis) {
        lenis = new Lenis({ wrapper: $("work"), content: $("workInner"), lerp: 0.1 });
        const tick = (t) => lenis.raf(t * 1000);
        gsap.ticker.add(tick);
        gsap.ticker.lagSmoothing(0);
        return () => { gsap.ticker.remove(tick); lenis.destroy(); lenis = null; };
      }
    });
    gsap.from(".tabs", { clipPath: "inset(0 50% 0 50% round 999px)", duration: 0.8, ease: ease(), clearProps: "clipPath" });
    gsap.from(".side .block", { opacity: 0, y: 14, duration: 0.7, ease: ease(), stagger: 0.08, clearProps: "opacity,transform" });
    gsap.from("#composer", { opacity: 0, y: -10, duration: 0.7, ease: ease(), clearProps: "opacity,transform" });
    if (window.SplitText && !reduceMotion) {
      const split = SplitText.create("#headline", { type: "words" });
      gsap.from(split.words, { opacity: 0, y: 12, duration: 0.8, ease: ease(), stagger: 0.08 });
    }
    gsap.from("#empty .lead, #ideas button, #step", { opacity: 0, y: 12, duration: 0.7, ease: ease(), stagger: 0.06, delay: 0.25, clearProps: "opacity,transform" });
  } catch (_) { /* the page works without motion */ }
}

/* ---------- tabs: Ask / Map (and Repo on small screens) ---------- */
const tabs = $("tabs"), tabInd = tabs.querySelector(".ind"), tabBtns = [...tabs.querySelectorAll("button")];

function placeTab() {
  const b = tabBtns.find((x) => x.dataset.view === state.view && x.offsetWidth);
  if (!b) return;
  tabInd.style.width = b.offsetWidth + "px";
  tabInd.style.transform = `translateX(${b.offsetLeft}px)`;
}

function setView(v) {
  state.view = v;
  $("app").dataset.view = v;
  tabBtns.forEach((b) => { const on = b.dataset.view === v; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
  $("askView").hidden = v === "map";
  $("mapView").hidden = v !== "map";
  placeTab();
  if (v === "map") renderMap();
}
tabBtns.forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
window.addEventListener("resize", () => {
  placeTab();
  if (window.innerWidth > 860 && state.view === "repo") setView("ask"); // the repo panel is always visible on wide screens
});
if (document.fonts) document.fonts.ready.then(placeTab);
setView("ask");

/* ---------- header: key status ---------- */
api("/api/health").then((h) => {
  const p = $("keyStatus");
  p.className = "keypill " + (h.api_key ? "ok" : "bad");
  p.lastElementChild.textContent = h.api_key ? "Groq connected" : "Add GROQ_API_KEY to .env";
}).catch(() => { $("keyStatus").className = "keypill bad"; $("keyStatus").lastElementChild.textContent = "Server offline"; });

/* ---------- repository: link or zip ---------- */
const drop = $("drop"), zip = $("zip");
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zip.click(); } });
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
zip.addEventListener("change", () => { if (zip.files[0]) upload(zip.files[0]); zip.value = ""; });

function newRepo(r, name) {
  state.repoId = r.repo_id; state.repoName = name; state.last = null; state.graphData = null; state.mapFor = null;
  state.history = []; state.current = null;
  if (state.network) { state.network.destroy(); state.network = null; }
  renderHistory();
  $("result").hidden = true; $("empty").hidden = false; $("empty").classList.add("ready");
  $("repoName").textContent = name;
  $("stats").innerHTML = [["Files", r.files], ["Chunks", r.chunks], ["Links", r.edges], ["Skipped", r.skipped.length]]
    .map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
  $("repoCard").hidden = false;
  $("skippedBox").hidden = !r.skipped.length;
  $("skipped").innerHTML = r.skipped.map((s) => `<li>${esc(s)}</li>`).join("");
  const q = $("question");
  q.disabled = false; q.placeholder = `Ask anything about ${name}`;
  $("askBtn").disabled = false;
  lift("#repoCard");
  if (state.view === "map") renderMap();
  if (window.innerWidth <= 860) setView("ask");
  q.focus({ preventScroll: true });
}

async function indexRepo(busyMsg, call, fallbackName) {
  const st = $("uploadStatus");
  setStatus(st, busyMsg, "busy");
  $("importBtn").disabled = true;
  try {
    const r = await call();
    newRepo(r, r.source || fallbackName);
    setStatus(st, "");
  } catch (e) { setStatus(st, e.message, "err"); }
  finally { $("importBtn").disabled = false; }
}

function upload(file) {
  if (!file.name.toLowerCase().endsWith(".zip")) return setStatus($("uploadStatus"), "Choose a .zip file, or paste a GitHub link.", "err");
  const fd = new FormData(); fd.append("file", file);
  return indexRepo(`Uploading ${file.name}`, () => api("/api/upload", { method: "POST", body: fd }), file.name);
}

function importUrl(url) {
  url = url.trim();
  if (!url) return setStatus($("uploadStatus"), "Paste a GitHub link first.", "err");
  return indexRepo("Fetching the repository from GitHub", () => api("/api/import", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) }), url);
}
$("importBtn").addEventListener("click", () => importUrl($("repoUrl").value));
$("repoUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); importUrl($("repoUrl").value); } });

/* ---------- retrieval mode ---------- */
const seg = $("seg");
seg.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  state.mode = b.dataset.mode;
  seg.dataset.mode = state.mode;
  seg.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-checked", x === b); });
  $("modeHint").textContent = state.mode === "graph"
    ? "Graph adds the callers and callees of the top matches, so cross-file questions get fuller answers."
    : "Baseline uses only the 5 most similar chunks of code.";
}));

/* ---------- answer text: numbered references ---------- */
function inline(html) {
  // html is already escaped; add inline code, bold, headings and bullets safely
  return html.replace(/`([^`\n]+)`/g, '<code class="inline">$1</code>')
             .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
             .replace(/^#{1,4}\s+(.+)$/gm, "<strong>$1</strong>")
             .replace(/^(\s*)[-*]\s+/gm, "$1• ");
}

function linkCites(html, cites) {
  // swap each cited label for a private-use marker first, so shorter labels can't match inside longer ones
  [...cites.keys()].sort((a, b) => (cites[b].label || "").length - (cites[a].label || "").length).forEach((i) => {
    const label = cites[i].label;
    if (!label) return;
    const L = reEsc(esc(label));
    html = html.replace(new RegExp(`\\s*(?:\\[${L}\\]|\`${L}\`|\\(${L}\\)|${L})`, "g"), `\uE000${i}\uE001`);
  });
  return html;
}

function renderAnswer(text, cites) {
  const parts = esc(text).split(/```[\w+-]*\n?/);
  const html = parts.map((p, i) => (i % 2
    ? `<pre><code>${p.replace(/\n+$/, "")}</code></pre>`
    : inline(linkCites(p.replace(/^\s+|\s+$/g, ""), cites)))).join("");
  return html.replace(/\uE000(\d+)\uE001/g, (_, i) => {
    const c = cites[+i];
    return `<button type="button" class="cite-n${c.verified ? "" : " bad"}" data-i="${i}" title="${esc(c.file)}:${c.start}-${c.end}${c.verified ? "" : " (not verified)"}">${+i + 1}</button>`;
  });
}

/* ---------- evidence: the cited code, with a light Python highlight ---------- */
const TOKEN = /(#.*$)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(def|class|return|if|elif|else|for|while|in|not|and|or|is|import|from|as|try|except|finally|raise|with|lambda|yield|None|True|False|pass|break|continue|async|await|global|assert)\b|\b(\d+(?:\.\d+)?)\b/g;
function highlight(line) {
  let out = "", last = 0, m;
  TOKEN.lastIndex = 0;
  while ((m = TOKEN.exec(line))) {
    out += esc(line.slice(last, m.index));
    const cls = m[1] ? "tk-c" : m[2] ? "tk-s" : m[3] ? "tk-k" : "tk-n";
    out += `<span class="${cls}">${esc(m[0])}</span>`;
    last = m.index + m[0].length;
  }
  return out + esc(line.slice(last));
}

const EV_MAX = 40; // lines shown per card
async function evidenceCard(c, i, repoId) {
  const head = `<header><span class="num">${i + 1}</span><span class="path" title="${esc(c.file)}">${esc(c.file)}</span><span class="rng">${c.start}-${c.end}</span>` +
    `<span class="state ${c.verified ? "ok" : "bad"}">${c.verified ? "Verified" : "Not verified"}</span></header>`;
  try {
    const to = Math.min(c.end, c.start + EV_MAX - 1);
    const r = await api(`/api/repos/${repoId}/file?path=${encodeURIComponent(c.file)}&start=${c.start}&end=${to}`);
    const lines = r.lines.map((l) => `<span class="ln on"><i>${l.n}</i>${highlight(l.text)}</span>`).join("");
    const more = c.end > to ? `<div class="more">Showing the first ${EV_MAX} of ${c.end - c.start + 1} cited lines.</div>` : "";
    return `<article class="ev" id="ev-${i}" data-i="${i}">${head}<pre>${lines}</pre>${more}</article>`;
  } catch (_) {
    return `<article class="ev" id="ev-${i}" data-i="${i}">${head}<p class="note">${c.verified ? "Could not load this code." : "This file or line range is not in the retrieved code."}</p></article>`;
  }
}

function focusEvidence(i) {
  const el = $(`ev-${i}`);
  if (!el) return;
  el.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "nearest" });
  el.classList.add("flash");
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove("flash")));
}
document.addEventListener("click", (e) => {
  const b = e.target.closest(".cite-n");
  if (b) focusEvidence(+b.dataset.i);
});

/* ---------- history ---------- */
function renderHistory() {
  const box = $("historyBox");
  box.hidden = !state.history.length;
  $("history").innerHTML = state.history.map((h, i) =>
    `<li><button type="button" data-i="${i}" class="${h === state.current ? "on" : ""}" title="${esc(h.q)}">${esc(h.q)}</button></li>`).reverse().join("");
}
$("history").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b && state.history[+b.dataset.i]) { showItem(state.history[+b.dataset.i]); if (window.innerWidth <= 860) setView("ask"); }
});

/* ---------- showing one question with its answer and evidence ---------- */
function showItem(item) {
  state.current = item;
  $("empty").hidden = true; $("result").hidden = false;
  $("qTitle").textContent = item.q;
  renderHistory();
  toTop();
  if (!item.r && !item.err) {
    $("aBody").className = "abody busy";
    $("aBody").innerHTML = '<span class="dots"><i></i><i></i><i></i></span><span>Reading the code</span>';
    $("aMeta").innerHTML = ""; $("ctxBox").hidden = true;
    $("evCount").textContent = "";
    $("evList").innerHTML = '<p class="ev-empty">The code behind each reference will appear here.</p>';
    return;
  }
  if (item.err) {
    $("aBody").className = "abody err"; $("aBody").textContent = item.err;
    $("aMeta").innerHTML = ""; $("ctxBox").hidden = true;
    $("evCount").textContent = ""; $("evList").innerHTML = "";
    return;
  }
  const r = item.r;
  const ok = r.citations.filter((c) => c.verified).length, total = r.citations.length, bad = total - ok;
  $("aBody").className = "abody";
  $("aBody").innerHTML = r.answer.trim() ? renderAnswer(r.answer, r.citations) : "The model returned an empty answer.";
  $("aMeta").innerHTML = (!total ? '<span>No references in this answer</span>' : bad
    ? `<span class="verdict bad">${bad} of ${total} not verified</span>`
    : `<span class="verdict ok">${ok}/${total} references verified</span>`) +
    `<span>${r.mode === "graph" ? "Graph" : "Baseline"} · ${r.retrieved.length} chunks</span>`;
  $("ctx").innerHTML = r.retrieved.map((x) =>
    `<li><span class="where"><b>${esc(x.name)}</b>${esc(x.file)}:${x.start}-${x.end}</span><span class="role ${esc(x.reason)}">${esc(x.reason)}</span></li>`).join("");
  $("ctxCount").textContent = r.retrieved.length; $("ctxBox").hidden = false;
  $("evCount").textContent = total ? `${total} ${total === 1 ? "reference" : "references"}` : "";
  state.last = r;
  lift("#aBody, #aMeta", { y: 10 });
  if (item.evHtml) { $("evList").innerHTML = item.evHtml; return; }
  if (!total) { $("evList").innerHTML = '<p class="ev-empty">This answer has no references. Try asking about a specific function or file.</p>'; return; }
  $("evList").innerHTML = '<p class="ev-empty">Loading the cited code</p>';
  Promise.all(r.citations.map((c, i) => evidenceCard(c, i, state.repoId))).then((cards) => {
    item.evHtml = cards.join("");
    if (state.current === item) { $("evList").innerHTML = item.evHtml; lift("#evList .ev", { y: 10 }); }
  });
}

/* ---------- ask ---------- */
const composer = $("composer"), qbox = $("question");
function autosize() { qbox.style.height = "auto"; qbox.style.height = Math.min(qbox.scrollHeight, 120) + "px"; }
qbox.addEventListener("input", autosize);
qbox.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); composer.requestSubmit(); } });
composer.addEventListener("submit", (e) => { e.preventDefault(); ask(); });
$("ideas").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  qbox.value = b.textContent; autosize();
  if (!qbox.disabled) qbox.focus(); else setStatus($("uploadStatus"), "Import a repository first, then ask.", "err");
});

async function ask() {
  const q = qbox.value.trim();
  if (!state.repoId || !q || state.busy) return;
  state.busy = true; $("askBtn").disabled = true;
  qbox.value = ""; autosize();
  const item = { q, r: null, err: null, evHtml: null };
  state.history.push(item);
  showItem(item);
  if (state.view === "map") setView("ask");
  try {
    item.r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode }) });
    state.mapFor = null;
  } catch (e) { item.err = e.message; }
  finally {
    state.busy = false; $("askBtn").disabled = !state.repoId;
    if (state.current === item) showItem(item);
    qbox.focus({ preventScroll: true });
  }
}

/* ---------- retrieval map: only the code used for the last answer ---------- */
const MAP_FONT = { color: "#B8B8BD", size: 13, face: "Host Grotesk, system-ui, sans-serif" };
const MAP_COLOR = { seed: "#F5F5F5", caller: "#A9A9AE", callee: "#5A5A5F" };

function mapMsg(msg) {
  const box = $("mapBox");
  if (state.network) { state.network.destroy(); state.network = null; }
  box.classList.remove("live");
  box.textContent = msg;
  $("mapInfo").innerHTML = "&nbsp;";
}

async function renderMap() {
  if (!state.repoId) return mapMsg("Import a repository and ask a question to see which code was used.");
  if (!state.last) return mapMsg("Ask a question first. This view shows which code was used to answer it.");
  if (typeof vis === "undefined") return mapMsg("Could not load the graph library. Check your internet connection.");
  if (state.mapFor === state.last) return; // already drawn for this answer
  const last = state.last;
  try {
    if (!state.graphData) state.graphData = await api(`/api/repos/${state.repoId}/graph`);
    if (state.last !== last || state.view !== "map") return;
    const used = new Map(last.retrieved.map((x) => [x.id, x]));
    const nodes = new vis.DataSet(last.retrieved.map((x) => ({
      id: x.id, label: x.name.split(".").pop(), shape: "dot", size: x.reason === "seed" ? 20 : 14,
      color: { background: MAP_COLOR[x.reason] || MAP_COLOR.callee, border: MAP_COLOR[x.reason] || MAP_COLOR.callee }, font: MAP_FONT })));
    const edges = new vis.DataSet(state.graphData.edges.filter((e) => used.has(e.from) && used.has(e.to)).map((e) => ({
      from: e.from, to: e.to, arrows: { to: { scaleFactor: 0.6 } }, color: { color: "rgba(245,245,245,0.28)" }, width: 1.2, smooth: { type: "continuous" } })));
    const box = $("mapBox"); box.textContent = ""; box.classList.add("live");
    if (state.network) state.network.destroy();
    state.network = new vis.Network(box, { nodes, edges }, {
      physics: { solver: "forceAtlas2Based", forceAtlas2Based: { gravitationalConstant: -60, springLength: 110 }, stabilization: { iterations: 250 } },
      interaction: { hover: true }, nodes: { borderWidth: 0 } });
    state.network.once("stabilizationIterationsDone", () => state.network.fit({ animation: false, minZoomLevel: 0.2, maxZoomLevel: 1.4 }));
    state.network.on("click", (p) => {
      const x = p.nodes[0] && used.get(p.nodes[0]);
      $("mapInfo").innerHTML = x ? `<b>${esc(x.name)}</b> &middot; ${esc(x.file)}:${x.start}-${x.end} &middot; ${esc(x.reason)}` : "Click a dot to see which code it is.";
    });
    $("mapInfo").textContent = "Click a dot to see which code it is.";
    state.mapFor = last;
  } catch (e) { mapMsg(e.message); }
}
