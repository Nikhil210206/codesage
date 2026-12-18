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

/* ---------- tabs: Ask / Impact (and Repo on small screens) ---------- */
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
  $("askView").hidden = v === "impact";
  $("impactView").hidden = v !== "impact";
  placeTab();
  if (v === "impact" && state.repoId && !imQ.disabled) imQ.focus({ preventScroll: true });
}
tabBtns.forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
window.addEventListener("resize", () => {
  if (window.innerWidth > 860 && state.view === "repo") setView("ask"); // the repo panel is always visible on wide screens
  placeTab();
});
if (document.fonts) document.fonts.ready.then(placeTab);
setView("ask");

/* ---------- header: is the local model ready? ---------- */
function checkHealth() {
  const p = $("keyStatus");
  return api("/api/health").then(({ llm }) => {
    p.className = "keypill " + (llm.ready ? "ok" : "bad");
    p.lastElementChild.textContent = llm.ready ? `Ollama · ${llm.model}` : llm.running ? "Model not installed" : "Ollama not running";
    p.title = llm.message || "The answer model runs on this computer through Ollama.";
  }).catch(() => { p.className = "keypill bad"; p.lastElementChild.textContent = "Server offline"; });
}
checkHealth();
window.addEventListener("focus", checkHealth);  // pick up Ollama being started or a model being pulled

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
  $("langs").textContent = Object.entries(r.languages || {}).map(([k, v]) => `${k} ${v}`).join(" · ");
  $("repoCard").hidden = false;
  $("skippedBox").hidden = !r.skipped.length;
  $("skipped").innerHTML = r.skipped.map((s) => `<li>${esc(s)}</li>`).join("");
  const q = $("question");
  q.disabled = false; q.placeholder = `Ask anything about ${name}`;
  $("askBtn").disabled = false;
  resetImpact();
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
// One light-weight colouring for every language: comments, strings, common keywords, numbers.
const KEYWORDS = "def|class|return|if|elif|else|for|while|in|not|and|or|is|import|from|as|try|except|finally|raise|with|lambda|yield|None|True|False|pass|break|continue|async|await|global|assert|" +
  "function|const|let|var|new|this|self|super|static|public|private|protected|void|int|char|long|bool|boolean|string|struct|enum|union|trait|impl|fn|func|package|type|interface|extends|implements|namespace|using|use|mod|pub|mut|match|switch|case|default|do|throw|throws|catch|null|nil|true|false|export|require|include|typeof|instanceof|end|module|begin|unless|foreach|echo|abstract|final|override|virtual|template|typedef|defer|go|chan|range|select|where|ref|out|readonly|get|set";
const TOKEN = new RegExp("(#.*$|//.*$|/\\*.*?\\*/)|(\"\"\"[\\s\\S]*?\"\"\"|\"(?:\\\\.|[^\"\\\\])*\"|'(?:\\\\.|[^'\\\\])*'|`(?:\\\\.|[^`\\\\])*`)|\\b(" + KEYWORDS + ")\\b|\\b(\\d+(?:\\.\\d+)?)\\b", "g");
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
/** Fill `box` with the code at file:start-end (first SNIP_MAX lines). Returns false if it could not load. */
async function codeInto(box, file, start, end) {
  const to = Math.min(end, start + SNIP_MAX - 1);
  try {
    const r = await api(`/api/repos/${state.repoId}/file?path=${encodeURIComponent(file)}&start=${start}&end=${to}`);
    box.innerHTML = `<div class="head">${esc(r.path)} &middot; lines ${start}-${end}</div><pre>` +
      r.lines.map((l) => `<span class="ln on"><i>${l.n}</i>${highlight(l.text)}</span>`).join("") + "</pre>" +
      (end > to ? `<div class="head more">Showing the first ${SNIP_MAX} of ${end - start + 1} lines.</div>` : "");
    return true;
  } catch (_) { return false; }
}

async function showSnippet(item, i) {
  const c = item.r.citations[i], box = $("snippet");
  document.querySelectorAll("#sources .cite").forEach((b) => b.classList.toggle("on", +b.dataset.i === i));
  const ok = await codeInto(box, c.file, c.start, c.end);
  if (state.current !== item) return;
  if (!ok) box.innerHTML = `<div class="head">${c.verified ? "Could not load this code." : "This file or line range is not in the retrieved code."}</div>`;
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
  $("qNote").hidden = true;
  renderHistory();
  toTop();
  if (!item.r && !item.err) {
    $("aBody").className = "abody busy";
    $("aBody").innerHTML = '<span class="dots"><i></i><i></i><i></i></span><span>Reading the code on this computer. It can take a few seconds.</span>';
    $("aMeta").innerHTML = ""; $("aWarn").innerHTML = ""; $("sources").innerHTML = "";
    return;
  }
  if (item.err) {
    $("aBody").className = "abody err"; $("aBody").textContent = item.err;
    $("aMeta").innerHTML = ""; $("aWarn").innerHTML = ""; $("sources").innerHTML = "";
    return;
  }
  const r = item.r;
  $("aWarn").innerHTML = (r.warnings || []).map((w) => `<li>${esc(w)}</li>`).join("");
  if (r.blocked) {  // a guardrail refused the question: show why, in place of an answer
    $("aBody").className = "abody blocked"; $("aBody").textContent = r.answer;
    $("aMeta").innerHTML = `<span class="guard">Guardrail · ${r.blocked === "injection" ? "request ignored" : "not about this code"}</span>`;
    $("sources").innerHTML = "";
    return;
  }
  const ok = r.citations.filter((c) => c.verified).length, total = r.citations.length, bad = total - ok;
  if (r.rewritten) { $("qNote").innerHTML = "<b>Searched for:</b> "; $("qNote").append(r.rewritten); $("qNote").hidden = false; }
  $("aBody").className = "abody";
  $("aBody").innerHTML = r.answer.trim() ? renderAnswer(r.answer, r.citations) : "The model returned an empty answer.";
  $("aMeta").innerHTML = (!total ? "<span>No references in this answer</span>" : bad
    ? `<span class="verdict bad">${bad} of ${total} not verified</span>`
    : `<span class="verdict ok">${ok}/${total} references verified</span>`) +
    `<span>${r.mode === "graph" ? "Hybrid search + graph" : "Hybrid search"} · ${r.retrieved.length} chunks</span>`;
  $("sources").innerHTML = r.citations.map((c, i) =>
    `<button type="button" class="cite${c.verified ? "" : " bad"}" data-i="${i}" title="Show the cited code">${esc(c.file.split("/").pop())}:${c.start}-${c.end}${c.verified ? "" : ' <span class="w">not verified</span>'}</button>`).join("");
  qbox.placeholder = "Ask a follow-up, or something new";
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
  // the last few finished exchanges, so a follow-up like "who calls that?" knows what "that" is
  const history = state.history.filter((h) => h.r).slice(-3).map((h) => ({ q: h.r.rewritten || h.q, a: h.r.answer }));
  const item = { q, r: null, err: null };
  state.history.push(item);
  showItem(item);
  try {
    item.r = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: state.repoId, question: q, mode: state.mode, history }) });
  } catch (e) { item.err = e.message; checkHealth(); }
  finally {
    state.busy = false; $("askBtn").disabled = !state.repoId;
    if (state.current === item) showItem(item);
    qbox.focus({ preventScroll: true });
  }
}

/* ---------- impact: what depends on a function ---------- */
const imQ = $("impactQ"), symList = $("symList");
let symTimer = 0, symSeq = 0, symItems = [], symActive = -1;

function resetImpact() {
  symSeq++; symItems = []; symActive = -1;
  symList.hidden = true; imQ.value = "";
  imQ.disabled = !state.repoId;
  imQ.placeholder = state.repoId ? "Search a function or class, for example verify_citations" : "Import a repository to search its functions";
  $("impactResult").hidden = true; $("impactResult").innerHTML = "";
  $("impactEmpty").hidden = false; $("impactIdeas").hidden = true;
  $("impactStep").hidden = !!state.repoId;
  if (!state.repoId) return;
  const rid = state.repoId;
  api(`/api/repos/${rid}/symbols`).then((r) => {  // the most depended-on functions, as a place to start
    if (state.repoId !== rid || !r.symbols.length) return;
    $("impactIdeas").innerHTML = r.symbols.map((x, i) => `<button type="button" data-i="${i}">${esc(x.name)}</button>`).join("");
    $("impactIdeas")._items = r.symbols;
    $("impactIdeas").hidden = false;
  }).catch(() => {});
}

function renderSymbols(list) {
  symItems = list; symActive = -1;
  symList.innerHTML = list.length
    ? list.map((x, i) => `<li role="option"><button type="button" data-i="${i}"><b>${esc(x.name)}</b><em>${esc(x.kind)}</em><span class="loc">${esc(x.file)}:${x.start}</span></button></li>`).join("")
    : '<li class="none">No function or class has that name.</li>';
  symList.hidden = false;
  imQ.setAttribute("aria-expanded", "true");
}

function closeSymbols() { symList.hidden = true; imQ.setAttribute("aria-expanded", "false"); }

async function searchSymbols() {
  const q = imQ.value.trim();
  if (!state.repoId || !q) return closeSymbols();
  const seq = ++symSeq;
  try {
    const r = await api(`/api/repos/${state.repoId}/symbols?q=${encodeURIComponent(q)}`);
    if (seq === symSeq) renderSymbols(r.symbols);
  } catch (_) { closeSymbols(); }
}

imQ.addEventListener("input", () => { clearTimeout(symTimer); symTimer = setTimeout(searchSymbols, 150); });
imQ.addEventListener("focus", () => { if (imQ.value.trim() && symItems.length) renderSymbols(symItems); });
imQ.addEventListener("keydown", (e) => {
  const btns = [...symList.querySelectorAll("button")];
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (!btns.length) return;
    e.preventDefault();
    symActive = (symActive + (e.key === "ArrowDown" ? 1 : -1) + btns.length) % btns.length;
    btns.forEach((b, i) => b.classList.toggle("on", i === symActive));
    btns[symActive].scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter") {
    e.preventDefault();
    const pick = symItems[symActive >= 0 ? symActive : 0];
    if (pick && !symList.hidden) runImpact(pick);
    else searchSymbols();
  } else if (e.key === "Escape") closeSymbols();
});
symList.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && symItems[+b.dataset.i]) runImpact(symItems[+b.dataset.i]); });
$("impactIdeas").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) runImpact($("impactIdeas")._items[+b.dataset.i]); });
document.addEventListener("click", (e) => { if (!e.target.closest(".searchbar")) closeSymbols(); });

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const impactRow = (a) => {
  const mod = a.kind === "module";  // top-level code in a file: it can call things, but it is not a function to analyze
  return `<li><div class="row"><button type="button" class="open" data-file="${esc(a.file)}" data-start="${a.start}" data-end="${a.end}">` +
    `<b>${mod ? "Top-level code" : esc(a.name)}</b><span class="loc">${esc(a.file)}:${a.start}-${a.end}</span>${a.via ? `<span class="via">through ${esc(a.via)}</span>` : ""}</button>` +
    (mod ? "" : `<button type="button" class="go" data-id="${esc(a.id)}" data-name="${esc(a.name)}" aria-label="See what depends on ${esc(a.name)}">Analyze</button>`) +
    `</div><div class="snippet" hidden></div></li>`;
};
const impactSection = (title, list) => list.length
  ? `<h3 class="sec">${title}<span class="n">${list.length}</span></h3><ul class="rows plain">${list.map(impactRow).join("")}</ul>` : "";

function renderImpact(r) {
  const t = r.target, st = r.stats;
  const prod = r.callers.filter((a) => !a.is_test), tests = r.callers.filter((a) => a.is_test);
  const direct = prod.filter((a) => a.depth === 1), indirect = prod.filter((a) => a.depth > 1);
  const notes = [];
  if (st.total && !st.tests) notes.push("No test calls it directly, so a change may go unnoticed.");
  if (st.truncated) notes.push("The list is cut short because very many functions depend on it.");
  $("impactResult").innerHTML =
    `<h2 class="qtitle">${esc(t.name)}<span class="kind">${esc(t.kind)}</span></h2>` +
    `<p class="where">${esc(t.file)} &middot; lines ${t.start}-${t.end}</p>` +
    `<div class="risk ${esc(r.risk.level)}"><span class="lvl">${{ low: "Low", medium: "Medium", high: "High" }[r.risk.level]} risk</span><span>${esc(r.risk.reason)}</span></div>` +
    `<dl class="kpis"><div><dt>Call it directly</dt><dd>${st.direct}</dd></div><div><dt>Affected in total</dt><dd>${st.total}</dd></div>` +
    `<div><dt>${st.files === 1 ? "File" : "Files"} affected</dt><dd>${st.files}</dd></div><div><dt>${st.tests === 1 ? "Test calls" : "Tests call"} it</dt><dd>${st.tests}</dd></div></dl>` +
    `<div class="actions"><button type="button" class="btn secondary" id="explainBtn">Explain the risk</button>` +
    `<button type="button" class="btn secondary open" data-file="${esc(t.file)}" data-start="${t.start}" data-end="${t.end}" id="showCode">Show the code</button></div>` +
    `<div class="snippet" id="targetCode" hidden></div><div id="impactSummary" class="sumtext" hidden></div>` +
    (notes.length ? `<p class="fine">${esc(notes.join(" "))}</p>` : "") +
    impactSection("Call it directly", direct) +
    impactSection(`Affected through them <span class="fine" style="display:inline;margin:0">(up to ${st.max_depth} calls away)</span>`, indirect) +
    impactSection("Tests that call it", tests) +
    (r.depends_on.length ? `<h3 class="sec">It depends on<span class="n">${r.depends_on.length}</span></h3><ul class="rows plain">${r.depends_on.map(impactRow).join("")}</ul>` : "");
  $("impactEmpty").hidden = true;
  $("impactResult").hidden = false;
  $("impactWork").scrollTop = 0;
  lift("#impactResult > *", { y: 10, stagger: 0.04 });
}

let impactSeq = 0;
async function runImpact(sym) {
  if (!state.repoId || !sym) return;
  closeSymbols(); imQ.value = sym.name;
  const seq = ++impactSeq;
  $("impactEmpty").hidden = true; $("impactResult").hidden = false;
  $("impactResult").innerHTML = '<p class="abody busy"><span class="dots"><i></i><i></i><i></i></span><span>Tracing what calls it</span></p>';
  try {
    const r = await api(`/api/repos/${state.repoId}/impact?id=${encodeURIComponent(sym.id)}`);
    if (seq !== impactSeq) return;
    state.impact = r;
    renderImpact(r);
  } catch (e) {
    if (seq === impactSeq) $("impactResult").innerHTML = `<p class="abody err">${esc(e.message)}</p>`;
  }
}

$("impactResult").addEventListener("click", async (e) => {
  const open = e.target.closest(".open"), go = e.target.closest(".go");
  if (go) return runImpact({ id: go.dataset.id, name: go.dataset.name });
  if (open) {  // show or hide the code under the row
    const box = open.id === "showCode" ? $("targetCode") : open.closest("li").querySelector(".snippet");
    if (!box.hidden) { box.hidden = true; return; }
    if (!box.innerHTML) {
      const ok = await codeInto(box, open.dataset.file, +open.dataset.start, +open.dataset.end);
      if (!ok) box.innerHTML = '<div class="head">Could not load this code.</div>';
    }
    box.hidden = false;
    return;
  }
  if (e.target.closest("#explainBtn")) {
    const r = state.impact, out = $("impactSummary"), btn = $("explainBtn");
    if (!r) return;
    if (r.summary) { out.hidden = !out.hidden; return; }
    btn.disabled = true;
    out.className = "sumtext busy"; out.textContent = "Reading the code on this computer. It can take a few seconds."; out.hidden = false;
    try {
      const res = await api(`/api/repos/${state.repoId}/impact?id=${encodeURIComponent(r.target.id)}&summary=true`);
      r.summary = res.summary;
      if (state.impact === r) {
        out.className = "sumtext"; out.textContent = res.summary;
        (res.warnings || []).forEach((w) => { const n = document.createElement("p"); n.className = "fine"; n.textContent = w; out.append(n); });
      }
    } catch (err) {
      if (state.impact === r) { out.className = "sumtext err"; out.textContent = err.message; }
    } finally { btn.disabled = false; }
  }
});
