"use strict";
/* Editing words and captions. The app keeps the project; the page sends one change at a
   time and gets back only the captions that look different. */
const Editor = (() => {
  const panel = $("editor"), text = $("editText"), add = $("addText");
  let item = null, queue = Promise.resolve(), focusWord = false;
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
  function send(op) {
    const id = current.id;
    queue = queue.then(async () => {
      if (current?.id !== id) return;
      say("editError", ""); $("saved").textContent = "Saving...";
      try {
        const result = await post(`files/${id}/edit?${query()}`, { version: project.version, op });
        if (current?.id !== id) return;
        current.has_edits = true;
        const newSound = (current.audio?.v ?? null) !== (result.audio?.v ?? null);
        current.audio = result.audio;
        if ($("speech").value === "spoken") spliceCaptions(result);
        else { project = result; state(); await showCaptions(); }
        if (newSound) {
          if (op.type === "cut") Timeline.goTo(op.start);
          Cut.clear(); showFacts(); await Timeline.open(current);
        }
        $("saved").textContent = "All changes saved";
        if (op.type === "undo" || op.type === "redo") showPlace(result);
      } catch (e) {
        $("saved").textContent = "Not saved";
        if (e.status === 409) await showCaptions();
        if (item) fill();
        say(op.type === "cut" ? "cutError" : item && !panel.hidden ? "editError" : "error", e.message);
      }
    });
    return queue;
  }
  function showPlace(result) {
    const row = rows[Math.min(result.at, rows.length - 1)];
    if (row && $("speech").value === "spoken" && (result.captions.length || result.removed)) Timeline.reveal(row.li);
  }

  /* ---- the panel sits under the caption of the selected word ---- */
  function park() { if (panel.parentNode !== $("editorHome")) $("editorHome").append(panel); }
  function attach(next) {
    item = next && $("speech").value === "spoken" ? next : null;
    panel.hidden = !item;
    if (!item) return park();
    const active = panel.contains(document.activeElement) ? document.activeElement : null;
    const range = active && active.type === "text" ? [active.selectionStart, active.selectionEnd] : null;
    const li = item.b.closest("li");
    if (panel.parentNode !== li) {
      li.append(panel);
      if (active && !focusWord) { active.focus({ preventScroll: true }); if (range) active.setSelectionRange(...range); }
    }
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
    $("putBack").hidden = !w.edited.some(e => e !== "added");
    const old = [];
    if (w.was) old.push(`recognised as "${w.was}"`);
    if (w.was_time && w.was_time[0] !== null) old.push(`first timed ${time(w.was_time[0])} to ${time(w.was_time[1])}`);
    if (w.added) old.push("added by you" + (w.timing === "estimate" ? ", and its time is only a guess" : ""));
    if (w.clipped) old.push("part of this word was cut from the audio, so listen and correct or delete it");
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
  text.onchange = () => { if (text.value !== known.text) send({ type: "text", text: text.value, ...forItem() }); };
  text.onfocus = () => $("player").pause();
  function timeField(id, type, side) {
    $(id).onchange = () => {
      const value = seconds($(id).value);
      if (value === null) { say("editError", "Write times like 0:12.50 or 1:02:03.250."); return; }
      const op = { type, ...forItem({ [side]: value }) };
      if (type === "time" && item.w.start === null) { // needs both before it means anything
        op.start = seconds($("wordStart").value); op.end = seconds($("wordEnd").value);
        if (op.start === null || op.end === null) return;
      }
      send(op);
    };
  }
  timeField("wordStart", "time", "start"); timeField("wordEnd", "time", "end");
  timeField("capStart", "bounds", "start"); timeField("capEnd", "bounds", "end");
  panel.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); const word = item.b; Timeline.select(null); word.focus({ preventScroll: true }); }
    if (e.key === "Enter" && e.target.tagName === "INPUT") {
      e.preventDefault();
      if (e.target === add) return insert("after");
      focusWord = e.target === text; e.target.blur();
      if (focusWord && text.value === known.text) { focusWord = false; item.b.focus({ preventScroll: true }); }
    }
  });

  /* ---- buttons ---- */
  const insert = where => { if (add.value.trim()) { send({ type: "insert", where, text: add.value, ...forItem() }); add.value = ""; } else add.focus(); };
  const click = (id, make) => { $(id).onclick = () => { if (item) make(); }; };
  click("addBefore", () => insert("before")); click("addAfter", () => insert("after"));
  click("deleteWord", () => send({ type: "delete", ...forItem() }));
  click("asIs", () => send({ type: "check", ...forItem() }));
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
  click("closeEditor", () => Timeline.select(null));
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
  return { attach, park, send, state, seconds };
})();
Timeline.onselect = Editor.attach;

/* ---- the personal words list ---- */
const Words = (() => {
  const KINDS = { name: "Name", place: "Place", brand: "Brand", misheard: "Often misheard", spelling: "Spelling" };
  let entries = [], timer;
  async function store(next) {
    say("wordsError", "");
    try { entries = (await post("vocabulary", next, "PUT")).entries; draw(); suggest(); return true; }
    catch (e) { say("wordsError", e.message); return false; }
  }
  function draw() {
    $("wordsCount").textContent = entries.length ? `(${entries.length})` : "";
    $("wordsList").replaceChildren(...entries.map(e => {
      const li = document.createElement("li"), what = document.createElement("span"), remove = document.createElement("button");
      const strong = document.createElement("strong"); strong.textContent = e.text;
      what.append(strong, ` ${KINDS[e.kind].toLowerCase()}${e.heard.length ? `, heard as ${e.heard.join(", ")}` : ""}`);
      remove.type = "button"; remove.textContent = "Remove"; remove.setAttribute("aria-label", "Remove " + e.text);
      remove.onclick = () => store(entries.filter(x => x !== e));
      li.append(what, remove); return li;
    }));
  }
  async function add(kind, text, heard) {
    const old = entries.find(e => e.text === text);
    const all = [...new Set([...(old?.heard || []), ...heard.filter(h => h && h !== text)])];
    return store([...entries.filter(e => e.text !== text), { kind: old?.kind || kind, text, heard: all }]);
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
          if (word) { Timeline.select(word); word.b.closest("li").scrollIntoView({ block: "center" }); Timeline.playOnly(word); }
        }),
        button(places.length > 1 ? "Change all" : "Change", () => Editor.send({ type: "replace", items: places.map(({ ids, text }) => ({ ids, text })) })),
        button("Ignore", async () => { await Editor.send({ type: "ignore", text: key }); suggest(); }));
      return li;
    }));
  }
  api("vocabulary").then(v => { entries = v.entries; draw(); suggest(); }).catch(() => {});
  return { add, suggest };
})();
