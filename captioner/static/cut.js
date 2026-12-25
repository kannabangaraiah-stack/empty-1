"use strict";
/* Selecting a part of the sound, on the waveform or by words, and removing it.
   Nothing is removed before Apply, and Undo brings it back. */
const Cut = (() => {
  const LEAST = .02; // the same limit the app uses for "part of this word is left"
  let choosing = false, allowed = false, range = null, first = null, plan = null;
  let band = null, doomed = null, marked = [];
  const full = t => Timeline.full(t), round = t => Math.round(t * 1000) / 1000;

  /* ---- what is selected ---- */
  function set(start, end) {
    start = round(Math.max(0, Math.min(start, end))); end = round(Math.min(Timeline.length, Math.max(start, end)));
    range = end - start >= .01 ? [start, end] : null; plan = null;
    draw();
  }
  function fate(word, [a, b]) { // what removing a to b does to a word: "", "all" or "part"
    if (word.end <= a || word.start >= b) return "";
    const lost = Math.min(word.end, b) - Math.max(word.start, a);
    return word.end - word.start - lost < LEAST ? "all" : lost > LEAST ? "part" : "";
  }
  function paint() {
    for (const b of marked) { b.classList.remove("chosen", "partly"); b.removeAttribute("aria-pressed"); }
    marked = [];
    const area = plan ? [plan.start, plan.end] : range;
    if (!area && first) { first.b.classList.add("chosen"); marked.push(first.b); }
    if (area) for (const w of words) {
      const what = fate(w, area);
      if (what) { w.b.classList.add(what === "all" ? "chosen" : "partly"); w.b.setAttribute("aria-pressed", "true"); marked.push(w.b); }
    }
    band?.remove(); doomed?.remove(); band = doomed = null;
    if (!Timeline.ready || Timeline.original) return;
    if (range) {
      band = Timeline.shade(...range, { background: "rgba(200,40,30,.22)", border: "solid #c8281e", borderWidth: "0 2px" });
      for (const side of ["left", "right"]) {
        const grip = document.createElement("div");
        Object.assign(grip.style, { position: "absolute", top: 0, bottom: 0, width: "18px", [side]: "-9px", cursor: "ew-resize", pointerEvents: "auto", touchAction: "none" });
        grip.dataset.side = side; band.append(grip);
      }
    }
    if (plan) doomed = Timeline.shade(plan.start, plan.end, { background: "rgba(200,40,30,.4)" });
  }
  function draw() {
    $("cutBar").hidden = !allowed || (!choosing && !range);
    $("choose").setAttribute("aria-pressed", choosing); $("wave").classList.toggle("choosing", choosing);
    $("cutHelp").hidden = !!range; $("cutTools").hidden = !range; $("cutAsk").hidden = !plan; $("cutActions").hidden = !!plan;
    const help = first && !range ? `Starts at "${first.text}". Now choose the last word.` : "Drag over the waveform, or choose the first and then the last word.";
    if ($("cutHelp").textContent !== help) $("cutHelp").textContent = help;
    say("cutError", "");
    paint();
    if (!range) return;
    const inside = words.filter(w => fate(w, range)).length;
    if (document.activeElement !== $("cutStart")) $("cutStart").value = full(range[0]);
    if (document.activeElement !== $("cutEnd")) $("cutEnd").value = full(range[1]);
    $("cutSize").textContent = `${(range[1] - range[0]).toFixed(3)} seconds, ${inside} ${inside === 1 ? "word" : "words"}`;
    $("cutBefore").disabled = range[0] < .01; $("cutAfter").disabled = range[1] > Timeline.length - .01;
  }
  function clear() { range = first = plan = null; choosing = false; draw(); }

  /* ---- by words ---- */
  function pick(item, shift) {
    if (!allowed || Timeline.original || !(choosing || shift)) return false;
    if (shift && !choosing && !first) first = Timeline.selected;
    if (!first || !words.includes(first)) { first = item; range = plan = null; Timeline.select(null); draw(); if (choosing) return true; }
    span(first, item); first = null;
    return true;
  }
  function span(a, b) { set(Math.min(a.start, b.start), Math.max(a.end, b.end)); if (!range) say("cutError", "This word has no length yet. Set its start and end first, or drag over the waveform."); }

  /* ---- on the waveform ---- */
  let drag = null;
  const box = $("wave");
  box.addEventListener("pointerdown", e => {
    const grip = e.composedPath().find(n => n.dataset?.side);
    if (!allowed || Timeline.original || !Timeline.ready || e.button || !(grip || choosing || e.shiftKey)) return;
    e.stopPropagation(); e.preventDefault();
    const at = Timeline.timeAt(e.clientX);
    drag = { from: grip ? range[grip.dataset.side === "left" ? 1 : 0] : at, moved: !!grip, x: e.clientX };
    first = null; box.setPointerCapture(e.pointerId);
  }, true);
  box.addEventListener("pointermove", e => {
    if (!drag) return;
    e.stopPropagation();
    if (!drag.moved && Math.abs(e.clientX - drag.x) < 4) return;
    drag.moved = true; Timeline.nudgeScroll(e.clientX);
    const at = Timeline.timeAt(e.clientX);
    set(Math.min(drag.from, at), Math.max(drag.from, at));
  }, true);
  for (const type of ["pointerup", "pointercancel"]) box.addEventListener(type, () => { if (drag) { quiet = drag.moved; drag = null; setTimeout(() => { quiet = false; }); } }, true);
  let quiet = false; // the click that ends a drag must not move the playhead
  for (const type of ["click", "dblclick"]) box.addEventListener(type, e => { if (quiet) { e.stopPropagation(); e.preventDefault(); } }, true);

  /* ---- exact times ---- */
  for (const [id, side] of [["cutStart", 0], ["cutEnd", 1]]) {
    $(id).onchange = () => {
      const value = Editor.seconds($(id).value), next = [...range];
      if (value !== null) next[side] = value;
      const wrong = value === null || next[0] >= next[1] || next[1] > Timeline.length + .001;
      $(id).toggleAttribute("aria-invalid", wrong);
      if (value === null || next[0] >= next[1] || next[1] > Timeline.length + .001) {
        $(id).value = full(range[side]);
        return say("cutError", value === null ? "Write times like 0:12.50 or 1:02:03.250." : "The selection has to start before it ends, inside the recording.");
      }
      set(...next); $(id).value = full(range[side]);
    };
    $(id).onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $(id).blur(); } };
  }

  /* ---- removing, in two steps ---- */
  function ask(how) {
    const [a, b] = how === "before" ? [0, range[0]] : how === "after" ? [range[1], Timeline.length] : range;
    plan = { how, start: a, end: b };
    const gone = words.filter(w => fate(w, [a, b]) === "all"), part = words.filter(w => fate(w, [a, b]) === "part");
    const text = gone.map(w => w.text), quote = text.length > 12 ? [...text.slice(0, 6), "...", ...text.slice(-4)] : text;
    $("cutText").textContent = `Remove ${full(a)} to ${full(b)}, ${(b - a).toFixed(2)} seconds`
      + (gone.length ? ` and ${gone.length} ${gone.length === 1 ? "word" : "words"}: "${quote.join(" ")}"` : ", without any whole word") + "."
      + (part.length ? ` Only partly cut, so marked for you to check: ${part.map(w => `"${w.text}"`).join(", ")}.` : "");
    draw(); $("cutApply").focus({ preventScroll: true });
  }
  $("cutDelete").onclick = () => ask("delete");
  $("cutBefore").onclick = () => ask("before");
  $("cutAfter").onclick = () => ask("after");
  $("cutCancel").onclick = () => { plan = null; draw(); $("cutDelete").focus({ preventScroll: true }); };
  $("cutApply").onclick = async () => {
    const { how, start, end } = plan;
    $("cutApply").disabled = true; $("player").pause();
    await Editor.send({ type: "cut", how, start, end });
    $("cutApply").disabled = false;
    if (document.activeElement === document.body) ($("cutAsk").hidden || $("cutBar").hidden ? $("choose") : $("cutApply")).focus({ preventScroll: true });
  };
  $("cutPlay").onclick = () => Timeline.playParts([range]);
  $("cutHear").onclick = () => {
    const before = [Math.max(0, plan.start - 1.5), plan.start], after = [plan.end, Math.min(Timeline.length, plan.end + 1.5)];
    Timeline.playParts([before, after].filter(([a, b]) => b - a > .02));
  };
  $("cutClear").onclick = () => { clear(); $("choose").focus({ preventScroll: true }); };
  $("choose").onclick = () => { if (choosing) clear(); else { choosing = true; first = null; draw(); } };
  addEventListener("keydown", e => {
    const inTimes = e.key === "Escape" && e.target.closest("#cutTools");
    if (!allowed || (!inTimes && e.target.closest("input, textarea, select, #editor"))) return;
    if (e.key === "Escape" && (plan || range || choosing)) {
      e.preventDefault(); const inside = $("cutBar").contains(e.target);
      if (plan) { plan = null; draw(); } else clear();
      if (inside) (range ? $("cutDelete") : $("choose")).focus({ preventScroll: true });
    }
    if ((e.key === "Delete" || e.key === "Backspace") && range && !plan) { e.preventDefault(); ask("delete"); }
  });

  Timeline.hooks.onwave = paint;
  Timeline.hooks.onshow = () => { if (first && !words.includes(first)) first = null; draw(); };
  Timeline.hooks.onlisten = original => { clear(); $("choose").disabled = original || !allowed; };
  return { pick, clear, words: (a, b) => { first = null; span(a, b); },
    allow(yes) { if (yes !== allowed) { allowed = yes; clear(); } $("choose").hidden = !yes; $("choose").disabled = !yes || Timeline.original; },
    get range() { return range && [...range]; }, get choosing() { return choosing; } };
})();
