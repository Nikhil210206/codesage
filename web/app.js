"use strict";
const $ = (id) => document.getElementById(id);
const state = { repoId: null, repoName: "", mode: "graph", busy: false, last: null, graphData: null, network: null, mapFor: null, view: "chat" };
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

function toBottom(smooth = true) {
  const t = $("thread");
  if (lenis) lenis.scrollTo(t.scrollHeight, { duration: smooth ? 0.8 : 0, immediate: !smooth });
  else t.scrollTo({ top: t.scrollHeight, behavior: smooth && !reduceMotion ? "smooth" : "auto" });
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
        lenis = new Lenis({ wrapper: $("thread"), content: $("threadInner"), lerp: 0.1 });
        const tick = (t) => lenis.raf(t * 1000);
        gsap.ticker.add(tick);
        gsap.ticker.lagSmoothing(0);
        return () => { gsap.ticker.remove(tick); lenis.destroy(); lenis = null; };
      }
    });
    gsap.from(".tabs", { clipPath: "inset(0 50% 0 50% round 999px)", duration: 0.8, ease: ease(), clearProps: "clipPath" });
    gsap.from(".side .block", { opacity: 0, y: 14, duration: 0.7, ease: ease(), stagger: 0.08, clearProps: "opacity,transform" });
    if (window.SplitText && !reduceMotion) {
      const split = SplitText.create("#headline", { type: "words" });
      gsap.from(split.words, { opacity: 0, y: 12, duration: 0.8, ease: ease(), stagger: 0.08 });
    }
    gsap.from("#empty .lead, #ideas button, #step", { opacity: 0, y: 12, duration: 0.7, ease: ease(), stagger: 0.06, delay: 0.25, clearProps: "opacity,transform" });
  } catch (_) { /* the page works without motion */ }
}

/* ---------- tabs: Chat / Map (and Repo on small screens) ---------- */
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
  $("chatView").hidden = v === "map";
  $("mapView").hidden = v !== "map";
  placeTab();
  if (v === "map") renderMap();
}
tabBtns.forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
window.addEventListener("resize", () => {
  placeTab();
  if (window.innerWidth > 860 && state.view === "repo") setView("chat"); // the repo panel is always visible on wide screens
});
if (document.fonts) document.fonts.ready.then(placeTab);
setView("chat");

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
  if (state.network) { state.network.destroy(); state.network = null; }
  $("threadInner").querySelectorAll(".turn").forEach((t) => t.remove());
  $("empty").hidden = false; $("empty").classList.add("ready");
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
  if (window.innerWidth <= 860) setView("chat");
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

/* ---------- answer rendering ---------- */
const shortCite = (c) => `${c.file.split("/").pop()}:${c.start}-${c.end}`;
const citeLabel = (c) => `${esc(shortCite(c))}${c.verified ? "" : ' <span class="w">not verified</span>'}`;

function inline(html) {
  // html is already escaped; add inline code, bold, italics, headings and bullets safely
  return html.replace(/`([^`\n]+)`/g, '<code class="inline">$1</code>')
             .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
             .replace(/^#{1,4}\s+(.+)$/gm, "<strong>$1</strong>")
             .replace(/^(\s*)[-*]\s+/gm, "$1• ");
}

function linkCites(html, cites) {
  // swap each cited label for a placeholder first, so shorter labels can't match inside longer ones
  [...cites.keys()].sort((a, b) => (cites[b].label || "").length - (cites[a].label || "").length).forEach((i) => {
    const label = cites[i].label;
    if (!label) return;
    const L = reEsc(esc(label));
    html = html.replace(new RegExp(`\\[${L}\\]|\`${L}\`|\\(${L}\\)|${L}`, "g"), `\uE000${i}\uE001`); // private-use markers never collide with digits in the text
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
    return `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}" title="${c.verified ? "Verified: inside a retrieved chunk" : "Not verified: not inside any retrieved chunk"}">${citeLabel(c)}</button>`;
  });
}

/* ---------- ask: a chat thread, one turn per question ---------- */
function addTurn(q) {
  const el = document.createElement("article");
  el.className = "turn";
  el.innerHTML = '<div class="q"></div><div class="a"><div class="abody busy"><span class="dots"><i></i><i></i><i></i></span><span>Reading the code</span></div></div>';
  el.querySelector(".q").textContent = q;
  $("empty").hidden = true;
  $("threadInner").append(el);
  lift(el, { stagger: 0 });
  toBottom();
  return el;
}

function failTurn(el, msg) {
  el.querySelector(".a").innerHTML = `<div class="abody err">${esc(msg)}</div>`;
  toBottom();
}

function fillTurn(el, r) {
  el._cites = r.citations;
  const ok = r.citations.filter((c) => c.verified).length, total = r.citations.length, bad = total - ok;
  const verdict = !total ? "" : bad
    ? `<span class="verdict bad">${bad} of ${total} not verified</span>`
    : `<span class="verdict ok">${ok}/${total} citations verified</span>`;
  const sources = r.citations.map((c, i) =>
    `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}">${esc(c.file)}:${c.start}-${c.end}${c.verified ? "" : ' <span class="w">not verified</span>'}</button>`).join("");
  const ctx = r.retrieved.map((x) =>
    `<li><span class="where"><b>${esc(x.name)}</b>${esc(x.file)}:${x.start}-${x.end}</span><span class="role ${esc(x.reason)}">${esc(x.reason)}</span></li>`).join("");
  el.querySelector(".a").innerHTML =
    `<div class="abody">${r.answer.trim() ? renderAnswer(r.answer, r.citations) : "The model returned an empty answer."}</div>` +
    `<div class="meta-row">${verdict}<span>${r.mode === "graph" ? "Graph" : "Baseline"} · ${r.retrieved.length} chunks</span></div>` +
    (total ? `<div class="chips" aria-label="Sources">${sources}</div>` : "") +
    '<div class="snippet" hidden></div>' +
    `<details><summary>Retrieved code (${r.retrieved.length})</summary><ul class="ctx plain">${ctx}</ul></details>`;
  lift(el.querySelectorAll(".abody, .meta-row, .chips"), { y: 10 });
  toBottom();
}

const composer = $("composer"), qbox = $("question");
function autosize() { qbox.style.height = "auto"; qbox.style.height = Math.min(qbox.scrollHeight, 140) + "px"; }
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
  const turn = addTurn(q);
  try {
    const r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode }) });
    fillTurn(turn, r);
    state.last = r; state.mapFor = null;
  } catch (e) { failTurn(turn, e.message); }
  finally { state.busy = false; $("askBtn").disabled = !state.repoId; qbox.focus({ preventScroll: true }); }
}

/* a citation opens the cited lines, with a little code around them */
document.addEventListener("click", (e) => {
  const b = e.target.closest(".cite");
  const turn = b && b.closest(".turn");
  if (turn && turn._cites && turn._cites[+b.dataset.i]) showSnippet(turn, turn._cites[+b.dataset.i]);
});

async function showSnippet(turn, c) {
  const box = turn.querySelector(".snippet");
  const from = Math.max(1, c.start - 2), to = Math.min(c.end + 2, c.start + 15); // long ranges show their first lines only
  const cut = c.end + 2 > to;
  try {
    const r = await api(`/api/repos/${state.repoId}/file?path=${encodeURIComponent(c.file)}&start=${from}&end=${to}`);
    box.innerHTML = `<div class="head">${esc(r.path)}:${c.start}-${c.end}</div><pre>` +
      r.lines.map((l) => `<span class="ln${l.n >= c.start && l.n <= c.end ? " on" : ""}"><span>${l.n}</span>${esc(l.text)}</span>`).join("") + `</pre>${cut ? `<div class="head more">Showing the first lines of ${c.end - c.start + 1}. The citation covers ${esc(r.path)}:${c.start}-${c.end}.</div>` : ""}`;
  } catch (err) { box.innerHTML = `<div class="head">Could not load this snippet: ${esc(err.message)}</div>`; }
  box.hidden = false;
  lift(box, { stagger: 0 });
  box.scrollIntoView({ behavior: "auto", block: "nearest" });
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
