"use strict";
const $ = id => document.getElementById(id);
const BUSY = ["importing", "queued", "downloading", "loading", "transcribing", "matching"];
let current = null, models = [], shown = "", words = [], target = -1, stopAt = null, playingWord = null;

async function api(path, options) {
  let response;
  try { response = await fetch("/api/" + path, options); }
  catch { throw new Error("The app is not running. Start it again, then reload this page."); }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.");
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
function upload(file) {
  if (!file) return;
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
    `${m.label} (${m.id})` + (m.recommended ? " - best for this computer" : ""), m.id)));
  $("model").value = selected || models.find(m => m.recommended).id;
  modelNote();
}
function modelNote() {
  const m = models.find(m => m.id === $("model").value);
  if (!m) return;
  $("modelNote").textContent = m.note + (m.downloaded ? " Already downloaded." :
    ` Needs a one-time ${size(m.size)} download, then works offline.`) +
    (m.fits ? "" : ` This computer may not have enough memory (${m.ram} GB advised).`);
  $("start").textContent = m.downloaded ? "Transcribe" : `Download ${size(m.size)} and transcribe`;
}
$("model").onchange = modelNote;

/* ---- transcribing ---- */
$("setup").onsubmit = async e => {
  e.preventDefault();
  $("start").disabled = true;
  try {
    current = await api(`files/${current.id}/transcribe`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        language: document.querySelector("[name=language]:checked").value,
        model: $("model").value, vocabulary: $("vocabulary").value.trim(),
        allow_download: true, // the button states the download size
      }),
    });
    shown = ""; render(); poll();
  } catch (error) { say("error", error.message); $("start").disabled = false; }
};
$("cancel").onclick = async () => {
  $("cancel").disabled = true;
  await api(`files/${current.id}/cancel`, { method: "POST" }).catch(e => say("error", e.message));
};
let timer;
function poll() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (!current?.id || !BUSY.includes(current.status)) return;
    const id = current.id;
    try {
      const job = await api("files/" + id);
      if (current?.id !== id) return;
      current = job; render();
      if (!BUSY.includes(job.status)) { recent(); loadModels(); }
    } catch (e) { say("error", e.message); }
    poll();
  }, 700);
}

function render() {
  const job = current;
  $("empty").hidden = !!job; $("current").hidden = !job;
  $("setup").hidden = !job?.id || job.duration === null;
  if (!job) return;
  const busy = BUSY.includes(job.status);
  $("start").disabled = busy;
  $("name").textContent = job.name;
  $("facts").textContent = [job.duration !== null && clock(job.duration), size(job.size),
    job.status === "done" && job.seconds_taken && `transcribed in ${clock(job.seconds_taken)}`].filter(Boolean).join("  ·  ");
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
  } else $("cancel").disabled = false;
  say("error", job.error);
  $("warnings").replaceChildren(...(busy ? [] : job.warnings).map(text => {
    const p = document.createElement("p"); p.className = "warning"; p.textContent = text; return p;
  }));
  const audio = job.duration !== null ? `/api/files/${job.id}/audio` : "";
  $("player").hidden = !audio;
  if (audio && $("player").getAttribute("src") !== audio) $("player").src = audio;
  if (!audio) { $("player").removeAttribute("src"); $("player").load(); }
  $("result").hidden = $("download").hidden = job.status !== "done";
  if (busy) shown = "";
  $("removeScript").hidden = !job.has_script;
  if (job.status === "done" && shown !== job.id) {
    shown = job.id;
    $("scriptBox").open = false; $("keyForm").hidden = $("replyForm").hidden = true;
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
async function showCaptions() {
  const id = current.id, english = $("speech").value === "english";
  $("modeBox").hidden = $("spokenOnly").hidden = $("scriptBox").hidden = english;
  $("englishBox").hidden = english || $("mode").value === "original";
  $("englishPanel").hidden = !english || !!current.has_english;
  $("download").disabled = english && !current.has_english;
  $("captions").replaceChildren();
  if (english && !current.has_english) return;
  let data;
  try { data = await api(`files/${id}/captions?${query()}`); }
  catch (e) { return say("error", e.message); }
  if (current?.id !== id) return;
  words = []; target = -1; playingWord = null;
  $("captions").replaceChildren(...data.captions.map(c => {
    const li = document.createElement("li"), time = document.createElement("time"), p = document.createElement("p");
    time.textContent = `${clock(c.start)}.${Math.floor(c.start * 10 % 10)} - ${clock(c.end)}.${Math.floor(c.end * 10 % 10)}`;
    if (!c.words.length) c.lines.forEach((line, i) => p.append(...(i ? [document.createElement("br")] : []), line));
    let left = c.lines[0].split(" ").length, line = 0;
    c.words.forEach(w => {
      if (left <= 0 && line + 1 < c.lines.length) { p.append(document.createElement("br")); left = c.lines[++line].split(" ").length; }
      left -= w.display.split(" ").length;
      p.append(wordButton(w, c), " ");
    });
    li.append(time, p); return li;
  }));
  const check = words.filter(w => w.check).length;
  $("reviewText").textContent = !words.length ? "" : check ? `${check} of ${words.length} words are worth checking` : "No uncertain words";
  $("next").hidden = !check; $("download").disabled = !data.captions.length;
}
function wordButton(w, caption) {
  const b = document.createElement("button"), notes = [];
  b.type = "button"; b.className = "word"; b.textContent = w.display;
  if (w.change === "sound") { b.classList.add("sound"); notes.push("Spelled by sound"); }
  if (w.timing !== "word") { b.classList.add("timing"); notes.push(w.timing === "missing" ? "No timing for this word, only for its sentence" : "Timing may be wrong"); }
  if (w.unsure && w.source) { b.classList.add("unsure"); notes.push("In your text, but hard to hear in the audio"); }
  else if (w.unsure) { b.classList.add("unsure"); notes.push(`Only ${Math.round(w.confidence * 100)}% sure of this word`); }
  if (w.change) notes.push("Original spelling: " + w.text);
  b.title = notes.join(". ");
  if (b.title) b.setAttribute("aria-label", `${w.display}. ${b.title}`);
  const item = { b, start: w.start ?? caption.start, end: w.end ?? caption.end, check: w.unsure || w.timing !== "word" };
  words.push(item);
  b.onclick = () => play(item);
  return b;
}
function play(item) {
  const player = $("player");
  player.currentTime = Math.max(0, item.start - .15);
  stopAt = Math.max(item.end, item.start + .4) + .15;
  player.play().catch(() => {});
}
$("player").ontimeupdate = () => {
  const t = $("player").currentTime;
  if (stopAt !== null && t >= stopAt) { stopAt = null; $("player").pause(); }
  const now = words.find(w => t >= w.start && t < w.end);
  if (now === playingWord) return;
  playingWord?.b.classList.remove("playing"); now?.b.classList.add("playing"); playingWord = now;
};
$("next").onclick = () => {
  words[target]?.b.classList.remove("target");
  let next = words.findIndex((w, i) => i > target && w.check);
  if (next < 0) next = words.findIndex(w => w.check);
  target = next;
  words[target].b.classList.add("target");
  words[target].b.scrollIntoView({ block: "center" });
  words[target].b.focus({ preventScroll: true });
  play(words[target]);
};
for (const id of ["speech", "mode", "english", "line_chars", "lines", "max_seconds", "pause"]) $(id).onchange = () => {
  remember();
  if (current?.status === "done") { showCaptions(); if (id === "mode" || id === "english") fillScript(); }
};
$("download").onclick = () => { location.href = `/api/files/${current.id}/srt?${query()}`; };

/* ---- your own text ---- */
let filled = "";
async function fillScript() {
  if ($("scriptText").value !== filled && $("scriptText").dataset.file === current.id) return; // keep typing
  const id = current.id;
  try {
    const { text } = await api(`files/${id}/text?${query()}`);
    if (current?.id !== id) return;
    $("scriptText").value = filled = text; $("scriptText").dataset.file = id;
  } catch (e) { say("error", e.message); }
}
$("matchScript").onclick = async () => {
  try {
    current = await post(`files/${current.id}/script`, { text: $("scriptText").value });
    filled = $("scriptText").value; render(); poll();
  } catch (e) { say("error", e.message); }
};
$("removeScript").onclick = async () => {
  try { current = await api(`files/${current.id}/script`, { method: "DELETE" }); } catch (e) { return say("error", e.message); }
  filled = $("scriptText").value; shown = ""; render();
};

/* ---- English ---- */
async function english(work) {
  const buttons = [...$("englishPanel").querySelectorAll("button")], id = current.id;
  say("englishError", ""); buttons.forEach(b => b.disabled = true);
  try {
    const job = await work(id);
    if (job && current?.id === id) { current = job; showCaptions(); }
  } catch (e) { say("englishError", e.message); }
  buttons.forEach(b => b.disabled = false); $("gemini").textContent = "Translate with Gemini";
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
  const { text } = await api(`files/${id}/translation-message`);
  await navigator.clipboard.writeText(text); $("replyForm").hidden = false; $("reply").focus();
});
$("replyForm").onsubmit = e => { e.preventDefault(); english(id => post(`files/${id}/english`, { text: $("reply").value })); };

/* ---- remembered choices ---- */
const CHOICES = ["mode", "line_chars", "lines", "max_seconds", "pause"];
function remember() { for (const id of CHOICES) if ($(id).checkValidity()) localStorage.setItem(id, $(id).value); }
for (const id of CHOICES) if (localStorage.getItem(id)) $(id).value = localStorage.getItem(id);

/* ---- earlier files ---- */
async function recent() {
  const files = await api("files");
  $("recentBox").hidden = !files.length;
  $("recent").replaceChildren(...files.map(job => {
    const li = document.createElement("li"), open = document.createElement("button"), remove = document.createElement("button");
    open.className = "open"; open.textContent = open.title = job.name;
    open.setAttribute("aria-current", job.id === current?.id);
    open.onclick = () => { current = job; shown = ""; render(); recent(); poll(); };
    remove.textContent = "Delete"; remove.setAttribute("aria-label", "Delete " + job.name);
    remove.onclick = async () => {
      if (!confirm(`Delete "${job.name}" and its transcript from this app? Your original file is not affected.`)) return;
      try { await api("files/" + job.id, { method: "DELETE" }); } catch (e) { return say("uploadError", e.message); }
      if (current?.id === job.id) { current = null; render(); }
      recent();
    };
    li.append(open, remove); return li;
  }));
}
loadModels().then(recent).catch(e => say("uploadError", e.message));
