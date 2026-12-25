"use strict";
/* Editing words and captions. The app keeps the project; the page sends one change at a
   time and gets back only the captions that look different. */
const Editor = (() => {
  const panel = $("editor"), text = $("editText"), add = $("addText");
  let item = null, queue = Promise.resolve(), waiting = 0, focusWord = false, moving = false, held = null;
  const known = { text: "", wordStart: "", wordEnd: "", capStart: "", capEnd: "" };

  const seconds = value => {
    const m = /^\s*(?:(\d+):)?(?:(\d+):)?(\d+(?:[.,]\d+)?)\s*$/.exec(value);
    if (!m) return null;
    const [h, min] = m[2] === undefined ? [0, m[1] || 0] : [m[1], m[2]];
    return h * 3600 + min * 60 + Number(m[3].replace(",", "."));
  };
  const put = (id, value) => { // never over something being typed
    const field = id === "text" ? text : $(id);
    if (document.activeElement === field && field.value !== known[id] && field.dataset.word === String(item.w.id)) return;
    field.value = known[id] = value; field.dataset.word = item.w.id;
  };

  /* ---- sending changes, strictly one after another ---- */
  const TIMED = ["cut", "take", "time", "bounds"]; // these mean a moment in the sound that is open now
  function next(work) {
    waiting++;
    queue = queue.then(work).catch(e => say("error", e.message)).finally(() => { waiting--; });
    return queue;
  }
  /* Saves what is being typed and waits for everything before it. */
  async function flush() {
    if (panel.contains(document.activeElement)) document.activeElement.blur();
    await queue;
  }
  addEventListener("beforeunload", e => { flush(); if (waiting) e.preventDefault(); });
  function send(op) {
    const id = current.id, view = query(), sound = current.audio?.v ?? null;
    return next(async () => {
      if (current?.id !== id) return;
      say("editError", ""); $("saved").textContent = "Saving...";
      try {
        if (TIMED.includes(op.type) && sound !== (current.audio?.v ?? null))
          throw Object.assign(new Error("The audio changed in the meantime, so this was not done. Please select it again."), { status: 409 });
        const result = await post(`files/${id}/edit?${view}`, { version: project.version, op });
        if (current?.id !== id) return;
        current.has_edits = true;
        current.warnings = result.warnings; showWarnings();
        if (view.get("speech") === "spoken") spliceCaptions(result);
        await syncSound(result.audio, op.type === "cut" || op.type === "take" ? op.start : undefined);
        if (view.get("speech") !== "spoken") await showCaptions(view);
        $("saved").textContent = "All changes saved";
        if (op.type === "undo" || op.type === "redo") showPlace(result);
        return true;
      } catch (e) {
        $("saved").textContent = "Not saved";
        if (e.status === 409) await showCaptions();
        if (item && e.status) fill();
        else if (item) known.text = item.w.display; // not reached: keep what was typed, to try again
        say(op.type === "take" ? "takeError" : op.type === "cut" ? "cutError" : item && !panel.hidden ? "editError" : "error", e.message);
      }
    });
  }
  function showPlace(result) {
    const row = rows[Math.min(result.at, rows.length - 1)];
    if (row && $("speech").value === "spoken" && (result.captions.length || result.removed)) Timeline.reveal(row.li);
  }

  /* ---- the panel sits under the caption of the selected word ---- */
  function park() {
    if (panel.parentNode === $("editorHome")) return;
    const active = panel.contains(document.activeElement) ? document.activeElement : null;
    held = active && { active, range: active.type === "text" ? [active.selectionStart, active.selectionEnd] : null };
    moving = true; $("editorHome").append(panel); moving = false; // moving it takes the focus away
  }
  /* Where the keyboard was, and the nearest sensible place when that is gone after a change. */
  function focused() {
    const active = document.activeElement, word = words.find(w => w.b === active), row = rows.find(r => r.li.contains(active));
    return active === document.body ? null : { active, word: word?.id ?? (panel.contains(active) ? item?.id : row?.items[0]?.id) };
  }
  function refocus(was) {
    const usable = b => b?.isConnected && !b.disabled && b.offsetParent;
    // A button that was just switched off still counts as focused, until the browser drops it.
    if (!was || usable(document.activeElement)) return;
    [was.active, words.find(w => w.id === was.word)?.b, item?.b, $("undo"), $("redo"), $("play")].find(usable)?.focus({ preventScroll: true });
  }
  function attach(next) {
    item = next && $("speech").value === "spoken" ? next : null;
    panel.hidden = !item;
    if (!item) { park(); held = null; return; }
    const li = item.b.closest("li");
    if (panel.parentNode !== li) {
      park(); li.append(panel);
      if (held && !focusWord && !held.active.disabled) {
        held.active.focus({ preventScroll: true }); if (held.range) held.active.setSelectionRange(...held.range);
      }
    }
    held = null;
    fill();
    if (focusWord) { focusWord = false; item.b.focus({ preventScroll: true }); }
  }
  function fill() {
    const w = item.w, c = item.caption, time = Timeline.full;
    put("text", w.display);
    put("wordStart", w.start === null ? "" : time(w.start)); put("wordEnd", w.end === null ? "" : time(w.end));
    put("capStart", time(c.start)); put("capEnd", time(c.end));
    $("earlier").disabled = $("later").disabled = w.start === null;
    $("asIs").hidden = !w.unsure && !w.clipped;
    $("allRight").hidden = !w.take || !words.some(x => x.caption === c && x.w.take && x.w.unsure);
    $("putBack").hidden = !w.edited.some(e => e !== "added");
    const old = [];
    if (w.was) old.push(`recognised as "${w.was}"`);
    if (w.was_time && w.was_time[0] !== null) old.push(`first timed ${time(w.was_time[0])} to ${time(w.was_time[1])}`);
    if (w.added) old.push("added by you" + (w.timing === "estimate" ? ", and its time is only a guess" : ""));
    if (w.clipped) old.push("part of this word was cut from the audio, so listen and correct or delete it");
    if (w.take) old.push("from your new recording");
    if (w.spell) old.push(`your Roman spelling of "${w.text}"`);
    $("editNote").textContent = old.length ? old.join("; ").replace(/^./, x => x.toUpperCase()) + "." : "";
    $("remember").hidden = !w.was || w.was === w.text;
    const row = rows.findIndex(r => r.items.includes(item)), at = rows[row]?.items.indexOf(item);
    $("split").disabled = !at;
    $("moveUp").disabled = $("joinUp").disabled = row <= 0;
    $("moveDown").disabled = $("joinDown").disabled = row >= rows.length - 1;
  }

  /* ---- fields save when you leave them or press Enter ---- */
  const forItem = extra => ({ id: item.w.id, ...extra });
  function saves(field, name, save) { // on leaving, but not when the panel itself moves
    field.addEventListener("blur", () => {
      if (moving || !item || field.value === known[name] || field.dataset.word !== String(item.w.id)) return;
      known[name] = field.value; save();
    });
  }
  saves(text, "text", () => send({ type: "text", text: text.value, ...forItem() }));
  text.onfocus = () => $("player").pause();
  function timeField(id, type, side) {
    saves($(id), id, () => {
      const value = seconds($(id).value);
      $(id).toggleAttribute("aria-invalid", value === null);
      if (value === null) { say("editError", "Write times like 0:12.50 or 1:02:03.250."); return; }
      const op = { type, ...forItem({ [side]: value }) };
      if (type === "time" && item.w.start === null) { // needs both before it means anything
        op.start = seconds($("wordStart").value); op.end = seconds($("wordEnd").value);
        if (op.start === null || op.end === null) return;
      }
      send(op);
    });
  }
  timeField("wordStart", "time", "start"); timeField("wordEnd", "time", "end");
  timeField("capStart", "bounds", "start"); timeField("capEnd", "bounds", "end");
  panel.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); if (e.target === text) text.value = known.text; else if (known[e.target.id] !== undefined) e.target.value = known[e.target.id]; const word = item.b; Timeline.select(null); word.focus({ preventScroll: true }); }
    if (e.key === "Enter" && e.target.tagName === "INPUT") {
      e.preventDefault();
      if (e.target === add) return insert("after");
      const same = text.value === known.text;
      focusWord = e.target === text && !same; e.target.blur();
      if (e.target === text && same) item.b.focus({ preventScroll: true });
      else if (e.target !== text) e.target.focus({ preventScroll: true });
    }
  });

  /* ---- buttons ---- */
  const insert = where => { if (add.value.trim()) { send({ type: "insert", where, text: add.value, ...forItem() }); add.value = ""; } else add.focus(); };
  const click = (id, make) => { $(id).onclick = () => { if (item) make(); }; };
  click("addBefore", () => insert("before")); click("addAfter", () => insert("after"));
  click("deleteWord", () => send({ type: "delete", ...forItem() }));
  click("asIs", () => send({ type: "check", ...forItem() }));
  click("allRight", () => send({ type: "approve", ...forItem() }));
  click("again", () => { // the whole caption, from its first to its last word
    const line = words.filter(x => x.caption === item.caption), a = Math.min(...line.map(x => x.start)), b = Math.max(...line.map(x => x.end));
    if (b - a >= .01) Take.open(a, b); else say("editError", "This caption has no length yet. Set its times first.");
  });
  click("putBack", () => send({ type: "restore", ...forItem() }));
  click("earlier", () => send({ type: "shift", by: -.05, ...forItem() }));
  click("later", () => send({ type: "shift", by: .05, ...forItem() }));
  click("cutWord", () => Cut.words(item, item));
  click("hear", () => Timeline.playOnly(item));
  click("split", () => send({ type: "split", ...forItem() }));
  click("moveUp", () => send({ type: "move", to: "previous", ...forItem() }));
  click("moveDown", () => send({ type: "move", to: "next", ...forItem() }));
  click("joinUp", () => send({ type: "merge", to: "previous", ...forItem() }));
  click("joinDown", () => send({ type: "merge", to: "next", ...forItem() }));
  click("closeEditor", () => { const word = item.b; Timeline.select(null); word.focus({ preventScroll: true }); });
  click("remember", async () => {
    const strip = t => t.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{M}\p{N}]+$/gu, "");
    if (await Words.add("misheard", strip(item.w.text), [strip(item.w.was)])) $("remember").hidden = true;
  });
  $("undo").onclick = () => send({ type: "undo" });
  $("redo").onclick = () => send({ type: "redo" });
  $("regroup").onclick = () => send({ type: "regroup" });
  addEventListener("keydown", e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || !current?.id || $("result").hidden) return;
    const key = e.key.toLowerCase(), redo = key === "y" || (key === "z" && e.shiftKey);
    if (key !== "z" && key !== "y") return;
    if (e.target.closest("input:not([type=range]):not([type=checkbox]), textarea")) return; // undo typing instead
    e.preventDefault();
    if (!$(redo ? "redo" : "undo").disabled) send({ type: redo ? "redo" : "undo" });
  });

  function state() {
    for (const id of ["undo", "redo"]) {
      $(id).disabled = !project[id];
      $(id).title = project[id] ? `${id === "undo" ? "Undo" : "Redo"}: ${project[id]}` : "";
    }
    $("fixed").hidden = !project.manual || $("speech").value !== "spoken";
    $("cutNote").hidden = !project.audio;
    const steps = project.history || [];
    $("historyBox").hidden = !steps.length; $("historyCount").textContent = `(${steps.length})`;
    $("history").replaceChildren(...steps.slice(-100).reverse().map(step => {
      const li = document.createElement("li"), what = document.createElement("span"), when = document.createElement("time");
      what.textContent = step.label; if (step.audio) li.className = "audio";
      when.textContent = step.when ? new Date(step.when * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
      li.append(what, when); return li;
    }));
  }
  return { attach, park, send, next, flush, focused, refocus, state, seconds };
})();
Timeline.onselect = Editor.attach;

/* ---- the personal words list ---- */
const Words = (() => {
  const KINDS = { name: "Name", place: "Place", brand: "Brand", misheard: "Often misheard", spelling: "Spelling" };
  let entries = [], timer;
  async function store(path, change) { // one word at a time: another window may have added some
    say("wordsError", "");
    try { entries = (await post(path, change)).entries; draw(); suggest(); return true; }
    catch (e) { say("wordsError", e.message); return false; }
  }
  function draw() {
    $("wordsCount").textContent = entries.length ? `(${entries.length})` : "";
    $("wordsList").replaceChildren(...entries.map(e => {
      const li = document.createElement("li"), what = document.createElement("span"), remove = document.createElement("button");
      const strong = document.createElement("strong"); strong.textContent = e.text;
      what.append(strong, ` ${KINDS[e.kind].toLowerCase()}${e.heard.length ? `, heard as ${e.heard.join(", ")}` : ""}`);
      remove.type = "button"; remove.textContent = "Remove"; remove.setAttribute("aria-label", "Remove " + e.text);
      remove.onclick = async () => { if (await store("vocabulary/remove", { text: e.text })) $("newWord").focus(); };
      li.append(what, remove); return li;
    }));
  }
  async function add(kind, text, heard) {
    const old = entries.find(e => e.text === text);
    const all = [...new Set([...(old?.heard || []), ...heard.filter(h => h && h !== text)])];
    return store("vocabulary", { kind: old?.kind || kind, text, heard: all });
  }
  $("wordsForm").onsubmit = async e => {
    e.preventDefault();
    const text = $("newWord").value.trim();
    if (text && await add($("newKind").value, text, $("newHeard").value.split(",").map(h => h.trim()))) {
      $("newWord").value = $("newHeard").value = ""; $("newWord").focus();
    }
  };

  /* Only ever offered. Nothing changes until a button is pressed. */
  function suggest() { clearTimeout(timer); timer = setTimeout(load, 300); }
  async function load() {
    const id = current?.id;
    if (!entries.length || !id || current.status !== "done" || $("speech").value !== "spoken") { $("suggestions").hidden = true; return; }
    let found;
    try { found = (await api(`files/${id}/suggestions?${query()}`)).suggestions; } catch { return; }
    if (current?.id !== id) return;
    const pairs = new Map();
    for (const s of found) { const key = `${s.now} > ${s.to}`; pairs.set(key, [...(pairs.get(key) || []), s]); }
    $("suggestions").hidden = !pairs.size;
    $("suggestionList").replaceChildren(...[...pairs].slice(0, 30).map(([key, places]) => {
      const li = document.createElement("li"), what = document.createElement("span");
      const button = (label, run) => { const b = document.createElement("button"); b.type = "button"; b.textContent = label; b.onclick = run; return b; };
      what.textContent = `${places[0].now} → ${places[0].to}` + (places.length > 1 ? ` (${places.length} places)` : "");
      let turn = 0;
      li.append(what,
        button("Show", () => {
          const word = words.find(w => w.id === places[turn % places.length].ids[0]); turn++;
          if (word) { Timeline.select(word); Timeline.reveal(word.b, true); Timeline.playOnly(word); }
        }),
        button(places.length > 1 ? "Change all" : "Change", () => Editor.send({ type: "replace", items: places.map(({ ids, text }) => ({ ids, text })) })),
        button("Ignore", async () => { await Editor.send({ type: "ignore", text: key }); suggest(); }));
      return li;
    }));
  }
  api("vocabulary").then(v => { entries = v.entries; draw(); suggest(); }).catch(() => {});
  return { add, suggest };
})();
