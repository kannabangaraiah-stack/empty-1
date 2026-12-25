"use strict";
const $ = id => document.getElementById(id);
const BUSY = ["importing", "queued", "downloading", "loading", "transcribing", "matching"];
let current = null, models = [], shown = "";
let rows = [], words = [], project = {}; // captions on the page, their words, and the state of the edits

async function api(path, options) {
  let response;
  try { response = await fetch("/api/" + path, options); }
  catch { throw new Error("The app is not running. Start it again, then reload this page."); }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw Object.assign(new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again."), { status: response.status });
  }
  return response.json();
}
const clock = s => {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s % 60).padStart(2, "0");
};
const post = (path, body, method = "POST") => api(path, {
  method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
const size = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : b >= 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
function say(id, text) { $(id).textContent = text || ""; $(id).hidden = !text; }

/* ---- importing ---- */
async function upload(file) {
  if (!file) return;
  await Editor.flush();
  say("uploadError", "");
  const request = new XMLHttpRequest();
  request.open("POST", "/api/files");
  request.setRequestHeader("X-Filename", encodeURIComponent(file.name));
  current = { id: null, name: file.name, size: file.size, status: "importing", duration: null, warnings: [] };
  shown = ""; render();
  request.upload.onprogress = e => { $("bar").value = e.loaded / e.total; };
  request.onload = () => {
    let body = {};
    try { body = JSON.parse(request.responseText); } catch {}
    if (request.status !== 200) return failed(body.detail);
    current = body; render(); recent(); poll();
  };
  request.onerror = () => failed();
  const failed = text => { current = null; render(); say("uploadError", text || "The file could not be added. Check that the app is still running."); };
  request.send(file);
}
$("file").onchange = e => { upload(e.target.files[0]); e.target.value = ""; };
for (const type of ["dragover", "dragleave", "drop"]) addEventListener(type, e => {
  e.preventDefault();
  $("drop").classList.toggle("over", type === "dragover");
  if (type === "drop") upload(e.dataTransfer.files[0]);
});

/* ---- models ---- */
async function loadModels() {
  const selected = $("model").value;
  models = (await api("models")).models;
  $("model").replaceChildren(...models.map(m => new Option(
    m.label + (m.recommended ? " (recommended)" : ""), m.id)));
  $("model").value = selected || models.find(m => m.recommended).id;
  modelNote();
}
function modelNote() {
  const m = models.find(m => m.id === $("model").value);
  if (!m) return;
  $("modelNote").textContent = m.note + (m.downloaded ? " Already downloaded." :
    ` Needs a one-time ${size(m.size)} download, then works offline.`) +
    (m.fits ? "" : ` This computer may not have enough memory (${m.ram} GB advised).`);
  const again = current?.status === "done" ? "Transcribe again" : "Transcribe";
  $("start").textContent = m.downloaded ? again : `Download ${size(m.size)} and ${again.toLowerCase()}`;
  $("againNote").hidden = current?.status !== "done";
}
$("model").onchange = modelNote;

/* ---- transcribing ---- */
$("setup").onsubmit = async e => {
  e.preventDefault();
  $("start").disabled = true;
  await Editor.flush();
  try {
    current = await api(`files/${current.id}/transcribe`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        language: document.querySelector("[name=language]:checked").value,
        model: $("model").value, vocabulary: $("vocabulary").value.trim(),
        allow_download: true, // the button states the download size
      }),
    });
    shown = ""; render(); poll(); showStatus();
  } catch (error) { say("error", error.message); $("start").disabled = false; }
};
let cancelling = null, matching = null; // ids of files
$("cancel").onclick = async () => {
  cancelling = current.id; matching = null; $("cancel").disabled = true;
  try { await api(`files/${current.id}/cancel`, { method: "POST" }); }
  catch (e) { cancelling = null; $("cancel").disabled = false; say("error", e.message); }
};
function showStatus() { // the button that started it can be far down the page
  $("status").scrollIntoView({ block: "center" });
  if (document.activeElement === document.body && !$("cancel").hidden) $("cancel").focus({ preventScroll: true });
}
let timer;
function poll() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (!current?.id || !BUSY.includes(current.status)) return;
    const id = current.id;
    try {
      const job = await api("files/" + id);
      if (current?.id !== id) return;
      const done = !BUSY.includes(job.status);
      if (done && matching === id) { if (!job.error) dropDraft(id); matching = null; }
      const focused = document.activeElement === $("cancel");
      current = job; render();
      if (done && job.error) $("error").scrollIntoView({ block: "center" });
      if (done && focused) $("play").focus({ preventScroll: true });
      if (!BUSY.includes(job.status)) { recent(); loadModels(); }
    } catch (e) { say("error", e.message); }
    poll();
  }, 700);
}

function showFacts() {
  const job = current;
  $("facts").textContent = [job.duration !== null && (job.audio ? `${clock(job.audio.length)} (${clock(job.duration)} before cuts)` : clock(job.duration)),
    size(job.size), job.status === "done" && job.seconds_taken && `transcribed in ${clock(job.seconds_taken)}`].filter(Boolean).join("  ·  ");
}
let announced = "";
function announce(job) { // stages for screen readers, without every percentage
  const key = job ? job.id + job.status : "";
  if (key === announced) return;
  const before = announced; announced = key;
  if (job && (BUSY.includes(job.status) || before.startsWith(job.id))) $("announce").textContent = {
    importing: "Reading the file", queued: "Waiting", downloading: "Downloading the speech model", loading: "Loading the speech model",
    transcribing: "Transcribing", matching: "Matching your text to the audio", ready: "Ready to transcribe", done: job.error ? "Stopped" : "Finished" }[job.status] || "";
}
function showWarnings() {
  $("warnings").replaceChildren(...(BUSY.includes(current.status) ? [] : current.warnings).map(text => {
    const p = document.createElement("p"); p.className = "warning"; p.textContent = text; return p;
  }));
}
function render() {
  const job = current;
  announce(job);
  $("empty").hidden = !!job; $("current").hidden = !job;
  $("setup").hidden = !job?.id || job.duration === null;
  if (!job) { Timeline.open(null); return; }
  const busy = BUSY.includes(job.status);
  $("start").disabled = busy; modelNote();
  $("name").textContent = job.name;
  showFacts();
  $("status").hidden = !busy;
  if (busy) {
    const percent = Math.floor(job.progress * 100) + "%";
    let left = "";
    if (BUSY.indexOf(job.status) > 3 && job.progress > .05) {
      const spent = Date.now() / 1000 - job.started;
      left = `, about ${clock(spent / job.progress - spent)} left`;
    }
    $("statusText").textContent = {
      importing: "Reading the file", queued: "Waiting for another file to finish",
      downloading: `Downloading the speech model, ${percent}`, loading: "Loading the speech model",
      transcribing: `Transcribing, ${percent}${left}`, matching: `Matching your text to the audio, ${percent}` }[job.status];
    if (["downloading", "transcribing", "matching"].includes(job.status)) $("bar").value = job.progress;
    else $("bar").removeAttribute("value");
    $("cancel").hidden = job.status === "importing" || job.status === "loading";
  } else if (cancelling === job.id) cancelling = null;
  $("cancel").disabled = cancelling === job.id;
  say("error", job.error);
  showWarnings();
  Timeline.open(job.duration === null ? null : job).catch(e => say("error", e.message));
  $("result").hidden = $("download").hidden = $("exportOpen").hidden = job.status !== "done";
  Cut.allow(job.status === "done");
  if (busy) shown = "";
  $("removeScript").hidden = !job.has_script && !job.has_edits;
  if (job.status === "done" && shown !== job.id) {
    shown = job.id;
    project = {}; Editor.state(); $("saved").textContent = "";
    $("scriptBox").open = !!job.error && draft(job.id) !== null; // a refused text is still there to correct
    $("keyForm").hidden = $("replyForm").hidden = true;
    $("reply").value = ""; say("englishError", "");
    showCaptions(); fillScript();
  }
}

/* ---- captions ---- */
const query = () => {
  const values = new URLSearchParams({ mode: $("mode").value, english: $("english").checked, speech: $("speech").value });
  for (const id of ["line_chars", "lines", "max_seconds", "pause"])
    if ($(id).value !== "" && $(id).checkValidity()) values.set(id, $(id).value);
  return values;
};
/* The sound that belongs to these captions, also when it was changed in another window. */
async function syncSound(audio, at) {
  if ((current.audio?.v ?? null) === (audio?.v ?? null)) return;
  current.audio = audio;
  if (at !== undefined) Timeline.goTo(at);
  Cut.clear(); showFacts();
  await Timeline.open(current);
}
let viewTicket = 0;
async function showCaptions(view = query()) {
  const id = current.id, english = view.get("speech") === "english", mine = ++viewTicket;
  const none = english && !current.has_english; // then only the state of the edits is needed
  if (none) view.set("speech", "spoken");
  $("modeBox").hidden = $("spokenOnly").hidden = $("scriptBox").hidden = english;
  $("englishBox").hidden = english || $("mode").value === "original";
  $("englishPanel").hidden = !english || !none;
  $("download").disabled = $("exportOpen").disabled = none;
  Editor.park(); rows = []; $("captions").replaceChildren(); relink();
  let data;
  try { data = await api(`files/${id}/captions?${view}`); }
  catch (e) { return say("error", e.message); }
  if (current?.id !== id || mine !== viewTicket) return;
  current.warnings = data.warnings; showWarnings();
  if (none) { project = data; Editor.state(); return syncSound(data.audio).catch(e => say("error", e.message)); }
  say("outdated", data.outdated && "You changed the words after making these English captions. Remake them to include the changes.");
  $("remake").hidden = !data.outdated;
  if (english) { project = data; Editor.state(); }
  spliceCaptions({ ...data, at: 0, removed: rows.length });
  Words.suggest();
  await syncSound(data.audio).catch(e => say("error", e.message));
}
/* Replaces some captions and leaves the rest of the page alone, so hours of text stay quick. */
function spliceCaptions({ at, removed, captions, ...state }) {
  const fresh = captions.map(captionRow), list = $("captions"), focus = Editor.focused();
  Editor.park();
  const before = rows[at + removed]?.li || null;
  for (const row of rows.splice(at, removed, ...fresh)) row.li.remove();
  for (let i = 0; i < fresh.length; i += 500) {
    const part = document.createDocumentFragment();
    part.append(...fresh.slice(i, i + 500).map(r => r.li)); list.insertBefore(part, before);
  }
  if (state.version && $("speech").value === "spoken") { project = state; Editor.state(); Words.suggest(); }
  relink(); Editor.refocus(focus);
  if ($("scriptBox").open) fillScript();
}
function relink() {
  words = rows.flatMap(r => r.items);
  Timeline.show(words, rows.map(r => r.line));
  const check = words.filter(w => w.check).length, mine = words.filter(w => w.w.edited.length).length;
  $("reviewText").textContent = !words.length ? "" : (check ? `${check} of ${words.length} words are worth checking` : "No uncertain words")
    + (mine ? `. ${mine} corrected by you.` : "");
  $("next").hidden = !check; $("download").disabled = $("exportOpen").disabled = !rows.length;
}
function captionRow(c) {
  const li = document.createElement("li"), time = document.createElement("button"), p = document.createElement("p");
  const line = { b: li, start: c.start, end: c.end }, items = [];
  time.type = "button"; time.className = "time";
  time.textContent = `${clock(c.start)}.${Math.floor(c.start * 10 % 10)} - ${clock(c.end)}.${Math.floor(c.end * 10 % 10)}`;
  if (c.long) { const note = document.createElement("span"); note.className = "long"; note.textContent = "Long"; note.title = "Longer than the caption size you chose"; time.append(" ", note); }
  time.title = "Play this caption"; time.onclick = () => Timeline.playFrom(c.start);
  if (!c.words.length) c.lines.forEach((text, i) => p.append(...(i ? [document.createElement("br")] : []), text));
  let left = c.lines[0].split(" ").length, row = 0;
  c.words.forEach(w => {
    if (left <= 0 && row + 1 < c.lines.length) { p.append(document.createElement("br")); left = c.lines[++row].split(" ").length; }
    left -= w.display.split(" ").length;
    const item = wordButton(w, line); items.push(item); p.append(item.b, " ");
  });
  li.append(time, p);
  return { li, line, items };
}
function wordButton(w, line) {
  const b = document.createElement("button"), notes = [];
  b.type = "button"; b.className = "word"; b.textContent = w.display;
  if (/[\u0900-\u097F]/.test(w.display)) b.lang = "hi";
  if (w.change === "sound") { b.classList.add("sound"); notes.push("Spelled by sound"); }
  const timed = w.timing === "word" || w.timing === "manual";
  if (!timed) { b.classList.add("timing"); notes.push({ missing: "No timing for this word, only for its sentence", estimate: "Its time is a guess, because you added it" }[w.timing] || "Timing may be wrong"); }
  if (w.edited.length) { b.classList.add("edited"); notes.push(w.edited.includes("added") ? "Added by you" : `Corrected by you (${w.edited.join(" and ")})`); }
  if (w.was) notes.push("Recognised as: " + w.was);
  if (w.unsure && w.take) { b.classList.add("unsure"); notes.push("From your new recording, so please check it"); }
  else if (w.unsure && w.source) { b.classList.add("unsure"); notes.push("In your text, but hard to hear in the audio"); }
  else if (w.unsure) { b.classList.add("unsure"); notes.push(`Only ${Math.round(w.confidence * 100)}% sure of this word`); }
  if (w.change) notes.push("Original spelling: " + w.text);
  b.title = notes.join(". ");
  if (b.title) b.setAttribute("aria-label", `${w.display}. ${b.title}`);
  // timed: false means only the sentence has real times, so the word itself is never lit up.
  const item = { b, w, id: w.id, caption: line, text: w.display, timed: w.start !== null, start: w.start ?? line.start,
    end: w.end ?? line.end, doubtful: !timed, check: w.unsure || !timed || !!w.clipped };
  if (w.clipped) { b.classList.add("clipped"); notes.push("Part of this word was cut from the audio"); b.title = notes.join(". "); b.setAttribute("aria-label", `${w.display}. ${b.title}`); }
  b.onclick = e => { if (Cut.pick(item, e.shiftKey)) return; Timeline.playFrom(item.start); Timeline.select(item); };
  b.ondblclick = () => { if (Cut.choosing) return; $("editText").focus(); $("editText").select(); };
  return item;
}
$("next").onclick = () => {
  const from = words.indexOf(Timeline.selected);
  const item = words.find((w, i) => i > from && w.check) || words.find(w => w.check);
  Timeline.select(item);
  Timeline.reveal(item.b, true);
  item.b.focus({ preventScroll: true });
  Timeline.playOnly(item);
};
for (const id of ["speech", "mode", "english", "line_chars", "lines", "max_seconds", "pause"]) $(id).onchange = () => {
  remember();
  if (current?.status !== "done") return;
  const view = query(), job = current.id; // after the changes that are still being saved
  Editor.next(() => { if (current?.id === job) return showCaptions(view); });
  if (id === "mode" || id === "english") fillScript();
};
$("download").onclick = () => { location.href = `/api/files/${current.id}/srt?${query()}`; };

/* ---- your own text ---- */
// What was typed or pasted is kept per file until it has been matched.
const draft = id => sessionStorage.getItem("draft:" + id), dropDraft = id => sessionStorage.removeItem("draft:" + id);
$("scriptText").oninput = () => { try { sessionStorage.setItem("draft:" + current.id, $("scriptText").value); } catch { /* too long to keep */ } };
async function fillScript() {
  const id = current.id;
  if (draft(id) !== null) { if ($("scriptText").value !== draft(id)) $("scriptText").value = draft(id); return; }
  try {
    const { text } = await api(`files/${id}/text?${query()}`);
    if (current?.id === id && draft(id) === null) $("scriptText").value = text;
  } catch (e) { say("error", e.message); }
}
$("scriptBox").ontoggle = () => { if ($("scriptBox").open && current?.status === "done") fillScript(); };
$("matchScript").onclick = async () => {
  await Editor.flush();
  try {
    current = await post(`files/${current.id}/script`, { text: $("scriptText").value });
    matching = current.id; $("scriptText").oninput(); render(); poll(); showStatus();
  } catch (e) { say("error", e.message); }
};
$("removeScript").onclick = async () => {
  await Editor.flush();
  try { current = await api(`files/${current.id}/script`, { method: "DELETE" }); } catch (e) { return say("error", e.message); }
  dropDraft(current.id); shown = ""; render();
};

/* ---- English ---- */
$("remake").onclick = () => { $("englishPanel").hidden = false; $("remake").hidden = true; };
async function english(work) {
  const buttons = [...$("englishPanel").querySelectorAll("button")], id = current.id, pressed = document.activeElement;
  say("englishError", ""); buttons.forEach(b => b.disabled = true);
  try {
    const job = await work(id);
    if (job && current?.id === id) { current = job; showCaptions(); }
  } catch (e) { say("englishError", e.message); }
  buttons.forEach(b => b.disabled = false); $("gemini").textContent = "Translate with Gemini";
  if (document.activeElement === document.body && pressed?.offsetParent) pressed.focus({ preventScroll: true });
}
const askGemini = id => { $("gemini").textContent = "Translating..."; return post(`files/${id}/english`); };
$("gemini").onclick = () => english(async id => {
  if ((await api("gemini-key")).saved) {
    try { return await askGemini(id); }
    catch (e) { if (/key/.test(e.message)) $("keyForm").hidden = false; throw e; }
  }
  $("keyForm").hidden = false; $("key").focus();
});
$("keyForm").onsubmit = e => { e.preventDefault(); english(async id => {
  await post("gemini-key", { text: $("key").value }, "PUT"); $("key").value = "";
  const job = await askGemini(id); $("keyForm").hidden = true; return job;
}); };
$("copyMessage").onclick = () => english(async id => {
  const text = api(`files/${id}/translation-message`).then(answer => answer.text);
  let copied = true;
  // Started before waiting for the text, because Safari only allows copying right after a click.
  try { await navigator.clipboard.write([new ClipboardItem({ "text/plain": text.then(t => new Blob([t], { type: "text/plain" })) })]); }
  catch { const t = await text; await navigator.clipboard.writeText(t).catch(() => { copied = false; }); }
  $("message").value = await text; $("messageBox").hidden = copied; $("replyForm").hidden = false;
  $("replyLabel").textContent = (copied ? "Message copied. Paste it into ChatGPT" : "Paste the message into ChatGPT") + ", then paste the whole reply here";
  if (copied) $("reply").focus(); else { $("message").focus(); $("message").select(); }
});
$("replyForm").onsubmit = e => { e.preventDefault(); english(id => post(`files/${id}/english`, { text: $("reply").value })); };

/* ---- remembered choices ---- */
const CHOICES = ["mode", "line_chars", "lines", "max_seconds", "pause"];
function remember() { for (const id of CHOICES) if ($(id).checkValidity()) localStorage.setItem(id, $(id).value); }
for (const id of CHOICES) if (localStorage.getItem(id)) $(id).value = localStorage.getItem(id);

/* ---- earlier files ---- */
let opening = 0;
async function openFile(id) {
  const mine = ++opening;
  await Editor.flush(); // changes of the file that is open are saved first
  let job;
  try { job = await api("files/" + id); } catch (e) { return say(current ? "error" : "uploadError", e.message); }
  if (mine !== opening) return;
  say("uploadError", ""); current = job; shown = ""; render(); recent(); poll();
  if ($("current").getBoundingClientRect().top > innerHeight * .6) $("current").scrollIntoView(); // one column
}
async function recent() {
  const files = await api("files").catch(e => { say("uploadError", e.message); return null; });
  if (!files) return;
  const focused = $("recent").contains(document.activeElement);
  $("recentBox").hidden = !files.length;
  $("recent").replaceChildren(...files.map(job => {
    const li = document.createElement("li"), open = document.createElement("button"), remove = document.createElement("button");
    open.className = "open"; open.textContent = open.title = job.name;
    open.setAttribute("aria-current", job.id === current?.id);
    open.onclick = () => openFile(job.id);
    remove.textContent = "Delete"; remove.setAttribute("aria-label", "Delete " + job.name);
    remove.onclick = async () => {
      if (!confirm(`Delete "${job.name}" and its transcript from this app? Your original file is not affected.`)) return;
      try { await api("files/" + job.id, { method: "DELETE" }); } catch (e) { return say("uploadError", e.message); }
      if (current?.id === job.id) { current = null; render(); }
      recent();
    };
    li.append(open, remove); return li;
  }));
  if (focused) ($("recent").querySelector("[aria-current=true]") || $("file")).focus({ preventScroll: true });
}
addEventListener("load", () => loadModels().then(recent).catch(e => say("uploadError", e.message)));
