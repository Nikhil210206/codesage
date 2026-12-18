"use strict";
const $ = (id) => document.getElementById(id);
const state = { repoId: null, repoName: "", mode: "graph", busy: false, history: [], current: null, view: "ask" };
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

/* ---------- tabs: Repo / Ask, shown on small screens only ---------- */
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
  placeTab();
}
tabBtns.forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
window.addEventListener("resize", placeTab);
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
  state.repoId = r.repo_id; state.repoName = name;
  state.history = []; state.current = null;
  renderHistory();
  $("result").hidden = true; $("empty").hidden = false; $("empty").classList.add("ready");
  $("repoName").textContent = name;
  $("stats").innerHTML = [["Files", r.files], ["Functions", r.chunks], ["Skipped", r.skipped.length]]
    .map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
  $("repoCard").hidden = false;
  $("skippedBox").hidden = !r.skipped.length;
  $("skipped").innerHTML = r.skipped.map((s) => `<li>${esc(s)}</li>`).join("");
  const q = $("question");
  q.disabled = false; q.placeholder = `Ask anything about ${name}`;
  $("askBtn").disabled = false;
  lift("#repoCard");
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

function stripCites(html, cites) {
  // the references are shown as chips below, so remove the raw "[file.py:1-2]" labels from the sentence
  cites.forEach((c) => {
    if (!c.label) return;
    const L = reEsc(esc(c.label));
    html = html.replace(new RegExp(`\\s*(?:\\[${L}\\]|\`${L}\`|\\(${L}\\)|${L})`, "g"), "");
  });
  return html.replace(/\s+([.,;:])/g, "$1");
}

function renderAnswer(text, cites) {
  const parts = esc(text).split(/```[\w+-]*\n?/);
  return parts.map((p, i) => (i % 2
    ? `<pre><code>${p.replace(/\n+$/, "")}</code></pre>`
    : inline(stripCites(p.replace(/^\s+|\s+$/g, ""), cites)))).join("");
}

/* ---------- references: file and line chips; a click shows the cited code ---------- */
const TOKEN = /(#.*$)|("""[\s\S]*?"""|'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(def|class|return|if|elif|else|for|while|in|not|and|or|is|import|from|as|try|except|finally|raise|with|lambda|yield|None|True|False|pass|break|continue|async|await|global|assert)\b|\b(\d+(?:\.\d+)?)\b/g;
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

const SNIP_MAX = 30; // lines shown
async function showSnippet(item, i) {
  const c = item.r.citations[i], box = $("snippet");
  document.querySelectorAll("#sources .cite").forEach((b) => b.classList.toggle("on", +b.dataset.i === i));
  const to = Math.min(c.end, c.start + SNIP_MAX - 1);
  try {
    const r = await api(`/api/repos/${state.repoId}/file?path=${encodeURIComponent(c.file)}&start=${c.start}&end=${to}`);
    if (state.current !== item) return;
    box.innerHTML = `<div class="head">${esc(r.path)} &middot; lines ${c.start}-${c.end}</div><pre>` +
      r.lines.map((l) => `<span class="ln on"><i>${l.n}</i>${highlight(l.text)}</span>`).join("") + "</pre>" +
      (c.end > to ? `<div class="head more">Showing the first ${SNIP_MAX} of ${c.end - c.start + 1} lines.</div>` : "");
  } catch (err) {
    box.innerHTML = `<div class="head">${c.verified ? "Could not load this code." : "This file or line range is not in the retrieved code."}</div>`;
  }
  box.hidden = false;
  lift(box, { y: 8 });
}
$("sources").addEventListener("click", (e) => {
  const b = e.target.closest(".cite");
  if (b && state.current && state.current.r) showSnippet(state.current, +b.dataset.i);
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

/* ---------- showing one question with its answer ---------- */
function showItem(item) {
  state.current = item;
  $("empty").hidden = true; $("result").hidden = false;
  $("qTitle").textContent = item.q;
  $("snippet").hidden = true;
  renderHistory();
  toTop();
  if (!item.r && !item.err) {
    $("aBody").className = "abody busy";
    $("aBody").innerHTML = '<span class="dots"><i></i><i></i><i></i></span><span>Reading the code</span>';
    $("aMeta").innerHTML = ""; $("sources").innerHTML = "";
    return;
  }
  if (item.err) {
    $("aBody").className = "abody err"; $("aBody").textContent = item.err;
    $("aMeta").innerHTML = ""; $("sources").innerHTML = "";
    return;
  }
  const r = item.r;
  const ok = r.citations.filter((c) => c.verified).length, total = r.citations.length, bad = total - ok;
  $("aBody").className = "abody";
  $("aBody").innerHTML = r.answer.trim() ? renderAnswer(r.answer, r.citations) : "The model returned an empty answer.";
  $("aMeta").innerHTML = (!total ? "<span>No references in this answer</span>" : bad
    ? `<span class="verdict bad">${bad} of ${total} not verified</span>`
    : `<span class="verdict ok">${ok}/${total} references verified</span>`) +
    `<span>${r.mode === "graph" ? "Graph" : "Baseline"} retrieval · ${r.retrieved.length} chunks</span>`;
  $("sources").innerHTML = r.citations.map((c, i) =>
    `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}" title="Show the cited code">${esc(c.file.split("/").pop())}:${c.start}-${c.end}${c.verified ? "" : ' <span class="w">not verified</span>'}</button>`).join("");
  lift("#aBody, #aMeta, #sources .cite", { y: 10 });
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
  try {
    item.r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode }) });
  } catch (e) { item.err = e.message; }
  finally {
    state.busy = false; $("askBtn").disabled = !state.repoId;
    if (state.current === item) showItem(item);
    qbox.focus({ preventScroll: true });
  }
}
