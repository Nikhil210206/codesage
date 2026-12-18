"use strict";
const $ = (id) => document.getElementById(id);
const state = { repoId: null, mode: "graph", used: new Set(), network: null, nodes: null, cites: [], graphFor: null };
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const EMPTY_ANSWER = '<p>Import a repo, then ask a question. The answer appears here with line-level citations like</p>' +
  '<p><code class="inline">[codesage/answer.py:88-90]</code></p>';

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
function ease() { return window.CustomEase ? "settle" : "power3.out"; }

function lift(targets) {
  if (!window.gsap || reduceMotion) return;
  gsap.from(targets, { opacity: 0, y: 18, duration: 0.8, ease: ease(), stagger: 0.08, clearProps: "opacity,transform" });
}

function intro() {
  gsap.from("#navpill", { clipPath: "inset(0 50% 0 50% round 999px)", duration: 0.8, ease: ease(), clearProps: "clipPath" });
  let items = gsap.utils.toArray(".reveal");
  if (window.SplitText) {
    try {
      const split = SplitText.create("#headline", { type: "words" });
      gsap.from(split.words, { opacity: 0, y: 14, duration: 0.9, ease: ease(), stagger: 0.08 });
    } catch (_) { /* fall back to showing the headline as is */ }
  }
  gsap.from(items, { opacity: 0, y: 24, duration: 0.8, ease: ease(), stagger: 0.1, delay: 0.2, clearProps: "opacity,transform" });
  if (window.ScrollTrigger) {
    gsap.utils.toArray(".head h2").forEach((el) =>
      gsap.from(el, { opacity: 0, y: 60, duration: 0.9, ease: ease(), clearProps: "opacity,transform", scrollTrigger: { trigger: el, start: "top 88%" } }));
  }
}

if (window.gsap) {
  try {
    gsap.registerPlugin(...[window.ScrollTrigger, window.CustomEase, window.SplitText].filter(Boolean));
    if (window.CustomEase) {
      CustomEase.create("settle", ".2,.8,.2,1");
      CustomEase.create("spring", ".3,1.35,.4,1");
      CustomEase.create("portal", ".75,0,.15,1");
    }
    gsap.matchMedia().add("(prefers-reduced-motion: no-preference)", () => {
      if (window.Lenis) {
        lenis = new Lenis({ lerp: 0.1 });
        if (window.ScrollTrigger) lenis.on("scroll", ScrollTrigger.update);
        const tick = (t) => lenis.raf(t * 1000);
        gsap.ticker.add(tick);
        gsap.ticker.lagSmoothing(0);
        intro();
        return () => { gsap.ticker.remove(tick); lenis.destroy(); lenis = null; };
      }
      intro();
    });
  } catch (_) { /* the page works without motion */ }
}

/* ---------- header: nav pill with a sliding indicator ---------- */
const nav = $("navpill"), ind = nav.querySelector(".ind"), links = [...nav.querySelectorAll("[data-nav]")];
let activeLink = links[0];

function litLink(link) {
  links.forEach((l) => l.classList.toggle("lit", l === link));
  ind.style.width = link.offsetWidth + "px";
  ind.style.transform = `translateX(${link.offsetLeft}px)`;
}
links.forEach((l) => {
  l.addEventListener("mouseenter", () => litLink(l));
  l.addEventListener("focus", () => litLink(l));
  l.addEventListener("click", (e) => {
    e.preventDefault();
    const target = document.querySelector(l.getAttribute("href"));
    if (lenis) lenis.scrollTo(target, { offset: 0, duration: 1.2 });
    else target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
  });
});
nav.addEventListener("mouseleave", () => litLink(activeLink));
window.addEventListener("resize", () => litLink(activeLink));
if (document.fonts) document.fonts.ready.then(() => litLink(activeLink));
litLink(activeLink);

/* which section is under the header decides the active link and whether the header sits on the dark field */
const header = $("siteHeader"), sections = links.map((l) => document.querySelector(l.getAttribute("href")));
let ticking = false;
function onScroll() {
  ticking = false;
  const probe = header.offsetHeight + 8;
  header.classList.toggle("on-dark", [...[]].some((el) => { const r = el.getBoundingClientRect(); return r.top <= probe && r.bottom > probe; }));
  const mid = window.innerHeight * 0.45;
  let idx = 0;
  sections.forEach((sec, i) => { if (sec && sec.getBoundingClientRect().top <= mid) idx = i; });
  if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) idx = sections.length - 1; // at the very bottom the last section is active
  if (links[idx] !== activeLink) { activeLink = links[idx]; if (!nav.matches(":hover")) litLink(activeLink); }
}
window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
onScroll();

/* ---------- header: live detail + key status ---------- */
function tick() {
  $("clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}
tick(); setInterval(tick, 30000);

api("/api/health").then((h) => {
  const p = $("keyStatus");
  p.className = "keypill " + (h.api_key ? "ok" : "bad");
  p.lastElementChild.textContent = h.api_key ? "Groq connected" : "Add GROQ_API_KEY to .env";
}).catch(() => { $("keyStatus").className = "keypill bad"; $("keyStatus").lastElementChild.textContent = "Server offline"; });

/* ---------- upload ---------- */
const drop = $("drop"), zip = $("zip");
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zip.click(); } });
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
zip.addEventListener("change", () => { if (zip.files[0]) upload(zip.files[0]); });

function resetResults() {
  state.repoId = null; state.used = new Set(); state.cites = []; state.graphFor = null; state.nodes = null;
  if (state.network) { state.network.destroy(); state.network = null; }
  $("question").disabled = true; $("askBtn").disabled = true;
  $("answer").className = "answer empty"; $("answer").innerHTML = EMPTY_ANSWER;
  $("cites").innerHTML = ""; $("sourcesBox").hidden = true; $("snippet").hidden = true; $("ctxBox").hidden = true;
  $("verdict").textContent = ""; $("verdict").className = "verdict"; $("winMeta").textContent = "No question yet";
  setStatus($("answerStatus"), "");
  setGraphMsg("Import a repo to see how its functions call each other.");
  $("graphMeta").textContent = "Import a repo to see it";
}

async function indexRepo(busyMsg, call, label) {
  const st = $("uploadStatus");
  setStatus(st, busyMsg, "busy");
  $("importBtn").disabled = true;
  try {
    const r = await call();
    $("stats").hidden = true; $("skippedBox").hidden = true;
    resetResults(); // only once the new repo is in, so a failed import keeps the current one
    state.repoId = r.repo_id;
    setStatus(st, `${r.source || label} is indexed.`);
    $("stats").innerHTML = [["Files", r.files], ["Chunks", r.chunks], ["Links", r.edges], ["Skipped", r.skipped.length]]
      .map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
    $("stats").hidden = false;
    if (r.skipped.length) { $("skipped").innerHTML = r.skipped.map((s) => `<li>${esc(s)}</li>`).join(""); $("skippedBox").hidden = false; }
    $("question").disabled = false; $("askBtn").disabled = false;
    lift("#stats div");
    loadGraph();
  } catch (e) { setStatus(st, e.message, "err"); }
  finally { $("importBtn").disabled = false; }
}

function upload(file) {
  if (!file.name.toLowerCase().endsWith(".zip")) { return setStatus($("uploadStatus"), "Choose a .zip file, or paste a GitHub link above.", "err"); }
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
$("repoUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") importUrl($("repoUrl").value); });

/* ---------- mode toggle ---------- */
const seg = $("seg");
seg.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  state.mode = b.dataset.mode;
  seg.dataset.mode = state.mode;
  seg.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-checked", x === b); });
  $("modeHint").textContent = state.mode === "graph"
    ? "Graph adds the callers and callees of the top matches."
    : "Baseline uses only the 5 most similar chunks.";
}));

/* ---------- ask ---------- */
$("askBtn").addEventListener("click", ask);
$("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) ask(); });

const shortCite = (c) => `${c.file.split("/").pop()}:${c.start}-${c.end}`;
const citeLabel = (c) => `${esc(shortCite(c))}${c.verified ? "" : ' <span class="w">not verified</span>'}`;

function inline(html) {
  // html is already escaped; add inline code, bold, italics, headings and bullets safely
  return html.replace(/`([^`\n]+)`/g, '<code class="inline">$1</code>')
             .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
             .replace(/(^|[\s(])\*([^*\s][^*\n]*?)\*(?=[\s).,;:]|$)/gm, "$1<em>$2</em>")
             .replace(/^#{1,4}\s+(.+)$/gm, "<strong>$1</strong>")
             .replace(/^(\s*)[-*]\s+/gm, "$1• ");
}

function linkCites(html, cites) {
  // swap each cited label for a placeholder first, so shorter labels can't match inside longer ones
  [...cites.keys()].sort((a, b) => (cites[b].label || "").length - (cites[a].label || "").length).forEach((i) => {
    const label = cites[i].label;
    if (!label) return;
    const L = reEsc(esc(label));
    html = html.replace(new RegExp(`\\[${L}\\]|\`${L}\`|\\(${L}\\)|${L}`, "g"), `${i}`);
  });
  return html;
}

function renderAnswer(text, cites) {
  const parts = esc(text.replace(/[\u200b-\u200d\u2060\ufeff]/g, "").replace(/[\u3010\uff3b]/g, "[").replace(/[\u3011\uff3d]/g, "]")).split(/```[\w+-]*\n?/); // the model sometimes emits zero-width characters and full-width brackets
  const html = parts.map((p, i) => (i % 2
    ? `<pre><code>${p.replace(/\n+$/, "")}</code></pre>`
    : inline(linkCites(p.replace(/^\n+|\n+$/g, ""), cites)))).join("");
  return html.replace(/(\d+)/g, (_, i) => {
    const c = cites[+i];
    return `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}" title="${c.verified ? "Verified: inside a retrieved chunk" : "Not verified: not inside any retrieved chunk"}">${citeLabel(c)}</button>`;
  });
}

async function ask() {
  const q = $("question").value.trim();
  const st = $("answerStatus");
  if (!state.repoId) return setStatus(st, "Import a repo first.", "err");
  if (!q) return setStatus(st, "Type a question first.", "err");
  $("askBtn").disabled = true;
  setStatus(st, "Retrieving and asking Groq. The first question embeds the repo locally, which can take a moment.", "busy");
  $("snippet").hidden = true;
  const dest = $("answerFrame");
  if (lenis) lenis.scrollTo(dest, { offset: 0, duration: 1.1 }); else dest.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
  try {
    const r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode }) });
    setStatus(st, "");
    state.cites = r.citations;
    const ok = r.citations.filter((c) => c.verified).length, total = r.citations.length, bad = total - ok;
    $("winMeta").textContent = `${r.mode === "graph" ? "Graph" : "Baseline"}, ${r.retrieved.length} chunks`;
    const v = $("verdict");
    v.className = "verdict" + (total ? (bad ? " bad" : " ok") : "");
    v.textContent = !total ? "no citations" : bad ? `${bad} of ${total} not verified` : `${ok}/${total} citations verified`;

    const a = $("answer"); a.className = "answer";
    a.innerHTML = r.answer.trim() ? renderAnswer(r.answer, r.citations) : "The model returned an empty answer.";
    $("cites").innerHTML = r.citations.map((c, i) =>
      `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}">${esc(c.file)}:${c.start}-${c.end}${c.verified ? "" : ' <span class="w">not verified</span>'}</button>`).join("");
    $("sourcesBox").hidden = !total;
    $("ctx").innerHTML = r.retrieved.map((x) =>
      `<li><span class="where"><b>${esc(x.name)}</b>${esc(x.file)}:${x.start}-${x.end}</span>` +
      `<span class="role ${esc(x.reason)}">${esc(x.reason)}</span><span class="score">${x.score}</span></li>`).join("");
    $("ctxCount").textContent = r.retrieved.length; $("ctxBox").hidden = false;
    lift(["#answer", "#cites .cite"]);
    state.used = new Set(r.retrieved.map((x) => x.id));
    highlight();
  } catch (e) { setStatus(st, e.message, "err"); }
  finally { $("askBtn").disabled = false; }
}

document.addEventListener("click", (e) => {
  const b = e.target.closest(".cite");
  if (b && b.dataset.i !== undefined && state.cites[+b.dataset.i]) showSnippet(state.cites[+b.dataset.i]);
});

async function showSnippet(c) {
  const box = $("snippet");
  const from = Math.max(1, c.start - 3), to = c.end + 3; // a little context around the cited lines
  try {
    const r = await api(`/api/repos/${state.repoId}/file?path=${encodeURIComponent(c.file)}&start=${from}&end=${to}`);
    box.innerHTML = `<div class="head">${esc(r.path)}:${c.start}-${c.end}</div><pre>` +
      r.lines.map((l) => `<span class="ln${l.n >= c.start && l.n <= c.end ? " on" : ""}"><span>${l.n}</span>${esc(l.text)}</span>`).join("") + "</pre>";
  } catch (e) { box.innerHTML = `<div class="head">Could not load this snippet: ${esc(e.message)}</div>`; }
  box.hidden = false;
  lift(box);
  box.scrollIntoView({ behavior: "auto", block: "nearest" });
}

/* ---------- graph ---------- */
function setGraphMsg(msg) {
  const box = $("graphBox");
  box.classList.remove("live");
  box.innerHTML = `<div>${esc(msg)}</div>`;
}

async function loadGraph() {
  if (!state.repoId) return;
  if (typeof vis === "undefined") return setGraphMsg("Could not load the graph library. Check your internet connection.");
  const id = state.repoId;
  setGraphMsg("Loading graph");
  try {
    const g = await api(`/api/repos/${id}/graph`);
    if (id !== state.repoId) return; // a newer upload replaced this one
    const shown = g.nodes.filter((n) => n.kind !== "module");
    const nodes = new vis.DataSet(shown.map((n) => ({
      id: n.id, label: n.name, title: n.id, shape: "dot", size: n.kind === "class" ? 14 : 11,
      color: { background: "#3A3A3D", border: "#3A3A3D" }, font: { color: "#8E8E93", size: 13, face: "Host Grotesk, system-ui, sans-serif" } })));
    const edges = new vis.DataSet(g.edges.filter((e) => nodes.get(e.from) && nodes.get(e.to)).map((e) => ({
      from: e.from, to: e.to, arrows: { to: { scaleFactor: 0.5 } }, color: { color: "rgba(245,245,245,0.14)" }, width: 1 })));
    const box = $("graphBox"); box.innerHTML = ""; box.classList.add("live");
    state.network = new vis.Network(box, { nodes, edges }, {
      physics: { stabilization: { iterations: 150 } }, interaction: { hover: true }, nodes: { borderWidth: 1 } });
    state.network.once("stabilizationIterationsDone", () => state.network.fit({ animation: false }));
    state.nodes = nodes; state.graphFor = id;
    $("graphMeta").textContent = `${nodes.length} chunks, ${edges.length} links`;
    highlight();
  } catch (e) { setGraphMsg(e.message); }
}

function highlight() {
  if (!state.nodes) return;
  state.nodes.update(state.nodes.getIds().map((id) => {
    const on = state.used.has(id);
    return { id, size: on ? 19 : 11, color: { background: on ? "#F5F5F5" : "#3A3A3D", border: on ? "#F5F5F5" : "#3A3A3D" },
             font: { color: on ? "#F5F5F5" : "#8E8E93", size: 13, face: "Host Grotesk, system-ui, sans-serif" } };
  }));
}
