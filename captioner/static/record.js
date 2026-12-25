"use strict";
/* Re-recording one part. The microphone is only used between Record and Stop, and the sound
   changes only when a take is kept. */
const Take = (() => {
  const box = $("takeBox"), player = $("takePlayer");
  let range = null, sound = null, file = null; // what will be replaced, in which version of the sound
  let takes = [], chosen = null, heard = "", timer = 0;
  let recorder = null, stream = null, context = null, meter = 0, starting = false, lost = false;
  let unsaved = null; // a recording the app could not store yet
  const full = t => Timeline.full(t), url = path => `files/${file}/takes${path}`;
  const status = text => { if ($("takeStatus").textContent !== text) $("takeStatus").textContent = text; };
  const recording = () => !!recorder && recorder.state !== "inactive";

  /* ---- opening ---- */
  async function open(start, end) {
    if (Timeline.original) return;
    await Editor.flush();
    file = current.id; range = [start, end]; sound = current.audio?.v ?? null; chosen = null; takes = [];
    $("player").pause();
    const inside = words.filter(w => w.start >= start - .001 && w.end <= end + .001 || Math.min(w.end, end) - Math.max(w.start, start) > .02);
    $("takeLine").textContent = inside.map(w => w.text).join(" ") || "No words here";
    $("takeTimes").textContent = `${full(start)} to ${full(end)}, ${(end - start).toFixed(2)} seconds`;
    say("takeError", ""); status(""); outline($("oldWave"), Timeline.outline(start, end));
    view(); box.showModal(); $("takeRecord").focus();
    await load();
  }
  function view() {
    $("takeRecord").hidden = recording() || !!chosen || !!unsaved; $("takeHelp").hidden = !!chosen; $("takeSave").hidden = !unsaved; $("takeStop").hidden = !recording();
    $("takeRecord").textContent = takes.length ? "Record another take" : "Record";
    $("takeRecord").disabled = starting;
    $("takeLevelBox").hidden = !recording(); $("takeOld").disabled = recording();
    $("takeCheck").hidden = !chosen || recording(); $("takeListBox").hidden = !takes.length || recording();
    $("takeClose").disabled = recording() || !!unsaved;
  }

  /* ---- the microphone ---- */
  const REASONS = {
    NotAllowedError: "The microphone is blocked. Click the icon at the left of the address bar, allow the microphone, and press Record again. On a Mac, also check System Settings, Privacy & Security, Microphone. On Windows, check Settings, Privacy & security, Microphone.",
    NotFoundError: "No microphone was found. Connect one, or switch it on, and press Record again.",
    NotReadableError: "The microphone could not be started. Another program may be using it. Close that program and press Record again.",
  };
  async function record() {
    if (starting || recording()) return;
    stopSound(); say("takeError", ""); starting = true; lost = false; view();
    try {
      if (!navigator.mediaDevices || !window.MediaRecorder) throw { name: "none" };
      status("Waiting for the microphone. If your browser asks, choose Allow.");
      // No echo, noise or volume processing: it would make the new line sound different.
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
      if (!box.open) { release(); return; }
      const parts = [], began = new Promise(done => {
        const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find(t => MediaRecorder.isTypeSupported(t));
        recorder = new MediaRecorder(stream, { ...(type && { mimeType: type }), audioBitsPerSecond: 256000 });
        recorder.onstart = done;
      });
      const mine = recorder;
      mine.ondataavailable = e => { if (e.data.size) parts.push(e.data); };
      mine.onerror = () => { lost = true; stop(); };
      mine.onstop = () => finish(new Blob(parts, { type: mine.mimeType }));
      stream.getAudioTracks()[0].onended = () => { lost = true; stop(); }; // unplugged, or access was taken away
      mine.start(500); await began;
      starting = false; view(); listen(); $("takeStop").focus();
      status("Recording. Speak now, then press Stop.");
    } catch (e) {
      release(); recorder = null; status("");
      say("takeError", e.name === "none" ? "This browser cannot record here. Open the app in Chrome, Edge, Firefox or Safari at the address shown in the black window."
        : REASONS[e.name] || `The microphone could not be used (${e.message || e.name}). Check it and press Record again.`);
    } finally { starting = false; view(); }
  }
  function listen() { // the level, so that a muted microphone is noticed at once
    context = new AudioContext();
    const reader = context.createAnalyser(), data = new Float32Array(1024), began = performance.now();
    reader.fftSize = 1024; context.createMediaStreamSource(stream).connect(reader);
    let loudest = 0;
    const step = () => {
      if (!recording()) return;
      reader.getFloatTimeDomainData(data);
      let top = 0; for (const x of data) top = Math.max(top, Math.abs(x));
      loudest = Math.max(loudest, top);
      const spent = (performance.now() - began) / 1000;
      $("takeLevel").value = Math.sqrt(top); $("takeTime").textContent = `${spent.toFixed(1)} seconds`;
      if (spent > 3) status(loudest < .003 ? "Recording, but no sound is coming in. Is the microphone muted?" : top >= .99 ? "Too loud. Move back a little." : "Recording. Press Stop when you are done.");
      if (spent > 120) { stop(); return; }
      meter = requestAnimationFrame(step);
    };
    step();
  }
  function stop() { if (recording()) recorder.stop(); }
  function release() { // the browser's recording sign goes off
    cancelAnimationFrame(meter);
    for (const t of stream?.getTracks() || []) { t.onended = null; t.stop(); }
    context?.close().catch(() => {}); stream = context = null;
  }
  async function finish(blob) {
    release(); recorder = null; unsaved = blob; view(); $("takeSave").hidden = true; say("takeError", ""); status("Saving your recording...");
    try {
      const answer = await api(url(`?language=${$("takeLanguage").value}`), { method: "POST", body: blob, headers: { "X-Replaces": encodeURIComponent($("takeLine").textContent.slice(0, 160)) } });
      unsaved = null; status(""); await load(answer.id);
      if (lost) say("takeError", "The microphone was disconnected. What was recorded until then is kept below as a take.");
      $("takePlay").focus();
    } catch (e) { // a refused recording is useless; one that did not arrive is kept for another try
      status(""); if ([413, 422].includes(e.status)) unsaved = null;
      view(); say("takeError", !unsaved ? e.message : `${e.status ? e.message : "The app is not running."} Your recording is still here, so do not close or reload this page. ${e.status ? "Press" : "Start the app again, then press"} Save it again.`); $(unsaved ? "takeSave" : "takeRecord").focus();
    }
  }

  /* ---- takes ---- */
  async function load(choose) {
    clearTimeout(timer);
    const id = file;
    try {
      const found = (await api(url(`?${query()}`))).takes;
      if (!box.open || file !== id) return;
      takes = found;
    } catch (e) { say("takeError", e.message); return; }
    if (choose) pick(takes.find(t => t.id === choose));
    else if (chosen) { chosen = takes.find(t => t.id === chosen.id); describe(); }
    list(); view();
    if (takes.some(t => ["waiting", "reading"].includes(t.status))) timer = setTimeout(load, 600);
  }
  function pick(take) {
    stopSound(); chosen = take; heard = null;
    $("takeFrom").value = full(take.from); $("takeTo").value = full(take.to);
    $("takeLanguage").value = take.language; describe(); view();
  }
  const LANGUAGES = { hi: "Hindi", en: "English" };
  function describe() {
    const t = chosen, busy = ["waiting", "reading"].includes(t.status);
    $("takeName").textContent = `Take ${t.number}`;
    $("takeFacts").textContent = `${t.duration.toFixed(1)} seconds recorded`;
    say("takeLoud", t.too_loud && "Parts of this recording are too loud and may sound distorted. Try again a little further from the microphone.");
    outline($("newWave"), t.outline, t.from / t.duration, t.to / t.duration); mark();
    $("takeText").disabled = busy; $("takeKeep").disabled = busy || t.silent; $("takeKeep").textContent = busy ? "Recognising the words..." : "Keep this take";
    $("takeLanguage").disabled = busy || t.silent; $("takeHear").disabled = $("takePlay").disabled = false;
    if (busy) { $("takeNote").textContent = "The app is working out the words. You can already listen."; if (heard === null) $("takeText").value = ""; return; }
    if (heard === null || heard === $("takeText").value) $("takeText").value = heard = t.text; // never over your own typing
    const spoken = t.languages.map(l => LANGUAGES[l] || l).join(" and ");
    $("takeNote").textContent = t.error || (t.unsure.length ? `Recognised as ${spoken}. Not sure of: ${t.unsure.join(", ")}. Correct the text if it is wrong.` : `Recognised as ${spoken}. Check the text, and correct it if it is wrong.`);
  }
  const STATES = { used: "In use", rejected: "Rejected", undone: "Taken back with Undo", open: "Not decided" };
  function list() {
    $("takeList").replaceChildren(...[...takes].reverse().map(t => {
      const li = document.createElement("li"), what = document.createElement("span"), state = document.createElement("strong");
      state.textContent = STATES[t.state]; state.className = "state " + t.state;
      what.append(`Take ${t.number} `, state, ` ${t.text || t.replaces || ""}`);
      const choose = document.createElement("button"); choose.type = "button"; choose.dataset.take = t.id;
      choose.textContent = chosen?.id === t.id ? "Chosen" : "Choose"; choose.setAttribute("aria-pressed", chosen?.id === t.id); choose.setAttribute("aria-label", `Choose take ${t.number}`);
      choose.onclick = () => { pick(t); list(); $("takeList").querySelector(`[data-take="${t.id}"]`)?.focus(); };
      li.append(what, choose); return li;
    }));
  }

  /* ---- listening ---- */
  function outline(canvas, values, from = 0, to = 1) {
    const wide = canvas.width = canvas.clientWidth || 560, high = canvas.height = 48, draw = canvas.getContext("2d");
    const css = getComputedStyle(document.documentElement), top = Math.max(40, ...values);
    for (let x = 0; x < wide; x += 3) {
      const at = x / wide, tall = Math.max(1, values[Math.floor(at * values.length)] / top * high);
      draw.fillStyle = css.getPropertyValue(at >= from && at <= to ? "--accent" : "--line"); draw.fillRect(x, (high - tall) / 2, 2, tall);
    }
  }
  function mark() {
    const part = used();
    if (!part) return;
    outline($("newWave"), chosen.outline, part[0] / chosen.duration, part[1] / chosen.duration);
    const lasts = part[1] - part[0], by = lasts - (range[1] - range[0]);
    $("takeLength").textContent = `The new part lasts ${lasts.toFixed(2)} seconds, so everything after it moves ${Math.abs(by).toFixed(2)} seconds ${by < 0 ? "earlier" : "later"}.`;
  }
  function used() {
    const [a, b] = ["takeFrom", "takeTo"].map(id => Editor.seconds($(id).value));
    const fine = a !== null && b !== null && b - a >= .1 && b <= chosen.duration + .001;
    for (const id of ["takeFrom", "takeTo"]) $(id).toggleAttribute("aria-invalid", !fine);
    if (!fine) say("takeError", `Use times between 0 and ${full(chosen.duration)}, at least 0.1 seconds apart.`); else if ($("takeError").textContent.startsWith("Use times")) say("takeError", "");
    return fine && [a, b];
  }
  function stopSound() { player.pause(); $("player").pause(); }
  function play(path) { stopSound(); player.src = path; player.play().catch(e => { if (e.name !== "AbortError") say("takeError", "This could not be played. Check that the app is still running."); }); }
  const choices = () => ({ fade: Number($("takeFade").value), match: $("takeMatch").checked });
  $("takeOld").onclick = () => { stopSound(); Timeline.playParts([range]); };
  $("takePlay").onclick = () => play(`/api/files/${file}/takes/${chosen.id}/audio`);
  $("takeHear").onclick = () => {
    const part = used();
    if (part) play(`/api/files/${file}/takes/${chosen.id}/preview?` + new URLSearchParams({ start: range[0], end: range[1], use_start: part[0], use_end: part[1], ...choices() }));
  };
  for (const id of ["takeFrom", "takeTo"]) $(id).onchange = mark;

  /* ---- deciding ---- */
  $("takeRecord").onclick = record; $("takeStop").onclick = stop; $("takeSave").onclick = () => finish(unsaved);
  $("takeAgain").onclick = async () => {
    stopSound();
    try { await post(url("/" + chosen.id), { rejected: true }); } catch (e) { return say("takeError", e.message); }
    chosen = null; say("takeError", ""); status(""); await load(); $("takeRecord").focus();
  };
  $("takeLanguage").onchange = async () => {
    if (!chosen) return;
    heard = null;
    try { await post(url("/" + chosen.id), { language: $("takeLanguage").value }); await load(); } catch (e) { say("takeError", e.message); }
  };
  $("takeKeep").onclick = async () => {
    const part = used(), take = chosen, text = $("takeText").value.trim();
    if (!part) return;
    stopSound(); say("takeError", "");
    if ((current.audio?.v ?? null) !== sound || current.id !== file) return say("takeError", "The audio was changed in another window. Close this and select the line again. Your takes are kept.");
    if (!text && !confirm("No words are filled in, so this part will have no captions. Keep the take anyway?")) return $("takeText").focus();
    $("takeKeep").disabled = true;
    try {
      if (text && text !== heard) { // your words, timed against the new sound first
        await post(url(`/${take.id}?${query()}`), { text }); heard = null;
        do { await new Promise(r => setTimeout(r, 300)); await load(); if (!box.open) return; } while (["waiting", "reading"].includes(chosen.status));
      }
    } catch (e) { $("takeKeep").disabled = false; return say("takeError", e.message); }
    $("takeKeep").disabled = true;
    const done = await Editor.send({ type: "take", take: take.id, start: range[0], end: range[1], use_start: part[0], use_end: part[1], ...choices() });
    $("takeKeep").disabled = false;
    if (!done) return load();
    box.close();
    const fresh = words.find(w => w.w.take === take.id && w.start >= range[0] - .001);
    if (fresh) { Timeline.select(fresh); Timeline.reveal(fresh.b, true); fresh.b.focus({ preventScroll: true }); }
  };

  /* ---- closing ---- */
  $("takeClose").onclick = () => box.close();
  box.addEventListener("cancel", e => { if (recording() || starting || unsaved) { e.preventDefault(); stop(); } }); // Escape stops first
  box.addEventListener("close", () => { clearTimeout(timer); stopSound(); release(); });
  for (const type of ["keydown", "keyup"]) box.addEventListener(type, e => e.stopPropagation()); // not the page's own keys
  addEventListener("beforeunload", e => { if (recording() || unsaved) e.preventDefault(); });
  $("cutRecord").onclick = () => { const part = Cut.range; if (part) open(...part); };
  return { open };
})();
