"use strict";
/* The one timeline. The <audio> element's own clock is the only source of the position:
   the waveform, the clock, and the word and caption highlights all read it. */
const Timeline = (() => {
  const $ = id => document.getElementById(id);
  const audio = $("player");
  const MAX_ZOOM = 400; // pixels per second
  let wave = null, openId = null, openSound = "", duration = 0, nextPosition = null;
  const hooks = {};
  let words = [], lines = [], timed = [];
  let selected = null, litWord = null, litLine = null, stopAt = null, playlist = [], mark = null, frame = 0;
  let scrolledAt = 0, staying = false; // staying: a word was clicked, so its editor stays in view

  const full = s => {
    const ms = Math.round(s * 1000), h = Math.floor(ms / 3600000), two = n => String(n).padStart(2, "0");
    return `${h ? h + ":" + two(Math.floor(ms / 60000) % 60) : Math.floor(ms / 60000)}:${two(Math.floor(ms / 1000) % 60)}.${String(ms % 1000).padStart(3, "0")}`;
  };
  const colours = () => {
    const css = getComputedStyle($("wave")), root = getComputedStyle(document.documentElement);
    return { waveColor: css.getPropertyValue("--wave").trim(),
      progressColor: root.getPropertyValue("--accent").trim(), cursorColor: root.getPropertyValue("--bad").trim() };
  };

  /* ---- edited and original sound ----
     Words are timed in the edited sound. While the original plays, times are translated. */
  let outline = []; // a hundred values a second
  let clips = null, original = false; // clips: kept parts of the original, in seconds
  function toAudio(time) {
    if (!original || !clips) return time;
    let at = 0, last = 0; // last: where the original goes on; a new recording is not in it
    for (const [s, e, take] of clips) { if (time < at + e - s) return take ? last : s + time - at; at += e - s; if (!take) last = e; }
    return last;
  }
  function fromAudio(time) { // null: this part was cut
    if (!original || !clips) return time;
    let at = 0;
    for (const [s, e, take] of clips) {
      if (!take) { if (time < s) return null; if (time < e) return at + time - s; }
      at += e - s;
    }
    return null;
  }

  /* ---- opening a recording ---- */
  let ticket = 0;
  async function open(job) {
    const id = job?.id ?? null, sound = !job?.audio ? "whole" : original ? "original" : job.audio.v;
    if (id === openId && sound === openSound) return;
    const same = id === openId && id !== null, mine = ++ticket;
    let position = 0;
    if (same) position = nextPosition ?? fromAudio(audio.currentTime) ?? 0;
    nextPosition = null; openId = id; openSound = sound;
    audio.pause(); stopAt = null; playlist = [];
    if (!same) { select(null); words = lines = timed = []; litWord = litLine = null; original = false; $("listen").value = "edited"; }
    $("stage").hidden = !job; $("listenBox").hidden = !job?.audio;
    if (!job) { wave?.destroy(); wave = mark = null; audio.removeAttribute("src"); audio.load(); return; }
    const which = sound === "original" ? "?original=1" : `?v=${sound}`;
    let bytes;
    try {
      const response = await fetch(`/api/files/${job.id}/peaks${which}`);
      if (!response.ok) throw 0;
      bytes = new Uint8Array(await response.arrayBuffer());
    } catch {
      if (mine !== ticket) return;
      openId = null; wave?.destroy(); wave = mark = null; audio.removeAttribute("src"); audio.load(); // so that it is tried again
      throw new Error("The sound could not be loaded. Check that the app is running, then open the file again.");
    }
    if (mine !== ticket) return;
    clips = job.audio?.clips || null;
    duration = sound === "original" || !job.audio ? job.duration : job.audio.length;
    let loudest = 1;
    for (const b of bytes) if (b > loudest) loudest = b;
    const peaks = Float32Array.from(bytes, b => b / loudest); outline = bytes;
    wave?.destroy(); mark = null;
    audio.src = `/api/files/${job.id}/audio${which}`;
    audio.playbackRate = Number($("speed").value);
    audio.currentTime = Math.min(toAudio(position), duration);
    wave = WaveSurfer.create({
      container: $("wave"), media: audio, peaks: [peaks], duration, url: audio.src, height: 96,
      barWidth: 2, barGap: 1, barRadius: 1, cursorWidth: 2, dragToSeek: true, autoCenter: false, ...colours(),
    });
    wave.on("interaction", () => { staying = false; stopAt = null; playlist = []; tick(); });
    wave.on("ready", () => { addMark(); showRemoved(); setZoom(); tick(); hooks.onwave?.(); });
    wave.on("error", () => { $("picked").textContent = "The sound could not be played. Reload the page to try again."; });
    $("wave").setAttribute("aria-valuemax", Math.round(duration));
    tick();
  }
  function shade(from, to, look) { // a band on the waveform, in the times of the sound that is open
    const band = document.createElement("div");
    Object.assign(band.style, { position: "absolute", top: 0, bottom: 0, zIndex: 2, pointerEvents: "none", boxSizing: "border-box", ...look });
    place(band, from, to); wave.getWrapper().append(band); return band;
  }
  function place(band, from, to) { band.style.left = from / duration * 100 + "%"; band.style.width = (to - from) / duration * 100 + "%"; }
  function showRemoved() {
    if (!clips) return;
    let at = 0;
    if (!original) { // new recordings in blue
      for (const [s, e, take] of clips) { if (take) shade(at, at + e - s, { background: "rgba(31,111,214,.2)" }); at += e - s; }
      return;
    }
    for (const [s, e] of [...clips.filter(c => !c[2]), [duration, duration]]) { if (s > at + .001) shade(at, s, { background: "rgba(200,40,30,.3)" }); at = e; }
  }
  $("listen").onchange = () => {
    nextPosition = fromAudio(audio.currentTime); // read before switching
    original = $("listen").value === "original";
    hooks.onlisten?.(original);
    open(current).catch(e => say("error", e.message));
  };

  /* ---- zoom: 0 shows the whole recording, 100 shows about two seconds ---- */
  const fit = () => $("wave").clientWidth / duration;
  function setZoom() {
    if (!wave?.getDecodedData()) return;
    const low = fit(), high = Math.max(MAX_ZOOM, low * 4), value = Number($("zoom").value);
    wave.zoom(value ? low * (high / low) ** (value / 100) : 0);
    if (value) wave.setScrollTime(Math.max(0, audio.currentTime - $("wave").clientWidth / wave.options.minPxPerSec / 2));
  }
  let zoomFrame = 0;
  $("zoom").oninput = () => { cancelAnimationFrame(zoomFrame); zoomFrame = requestAnimationFrame(setZoom); };
  const step = by => { $("zoom").value = Number($("zoom").value) + by; setZoom(); };
  $("zoomIn").onclick = () => step(10);
  $("zoomOut").onclick = () => step(-10);

  /* ---- the selected word, drawn on the waveform ---- */
  function addMark() {
    mark = document.createElement("div");
    Object.assign(mark.style, { position: "absolute", top: 0, bottom: 0, zIndex: 3, pointerEvents: "none",
      minWidth: "3px", boxSizing: "border-box", background: "rgba(240,150,30,.35)", border: "solid #d98200", borderWidth: "0 1px" });
    wave.getWrapper().append(mark); drawMark();
  }
  function drawMark() {
    if (!mark) return;
    mark.style.display = selected ? "" : "none";
    if (selected) { place(mark, toAudio(selected.start), Math.max(toAudio(selected.start), toAudio(selected.end - .001))); }
  }
  function select(item) {
    selected?.b.classList.remove("selected"); selected?.b.removeAttribute("aria-current");
    selected = item; staying = !!item;
    drawMark();
    $("picked").replaceChildren();
    api.onselect?.(item);
    if (!item) return;
    item.b.classList.add("selected"); item.b.setAttribute("aria-current", "true");
    const name = document.createElement("strong"); name.textContent = item.text;
    $("picked").append(name, item.timed
      ? `  starts ${full(item.start)}, ends ${full(item.end)}${item.doubtful ? " (this timing may be wrong)" : ""}`
      : `  has no timing of its own. Its sentence runs from ${full(item.start)} to ${full(item.end)}`);
  }

  /* ---- playing ---- */
  const start = () => audio.play().catch(() => {});
  function playFrom(time) { staying = false; stopAt = null; playlist = []; audio.currentTime = toAudio(time); tick(); start(); }
  function playParts(parts) { // [from, to] pairs in the open sound, one after another
    const [[from, to], ...rest] = parts;
    audio.currentTime = from; stopAt = to; playlist = rest; tick(); start();
  }
  function playOnly(item) {
    const from = toAudio(item.start);
    playParts([[Math.max(0, from - .15), Math.max(from + item.end - item.start, from + .4) + .15]]);
  }
  function toggle() { staying = false; stopAt = null; playlist = []; if (audio.paused) start(); else audio.pause(); }
  $("play").onclick = toggle;
  $("stop").onclick = () => { stopAt = null; playlist = []; audio.pause(); audio.currentTime = 0; tick(); wave?.setScrollTime(0); };
  $("speed").onchange = () => { audio.playbackRate = Number($("speed").value); };

  /* ---- following the sound ---- */
  function at(list, time) { // last item that starts at or before this time
    let low = 0, high = list.length;
    while (low < high) { const mid = (low + high) >> 1; if (list[mid].start <= time) low = mid + 1; else high = mid; }
    const item = list[low - 1];
    return item && time < (item.until ?? item.end) ? item : null;
  }
  function tick() {
    // A seek lands on whole samples, so allow for a start that is a hair later.
    const now = audio.currentTime, inEdit = fromAudio(now + .002), time = inEdit ?? -1;
    if (stopAt !== null && now >= stopAt && !audio.paused) {
      stopAt = null;
      if (playlist.length) { [[audio.currentTime, stopAt], ...playlist] = playlist; } else audio.pause();
    }
    const position = `${full(now).slice(0, -2)} / ${full(duration).slice(0, -2)}`;
    if ($("clock").textContent !== position) {
      $("clock").textContent = position;
      $("wave").setAttribute("aria-valuenow", Math.round(now)); $("wave").setAttribute("aria-valuetext", position);
    }
    const word = at(timed, time), line = at(lines, time);
    if (word !== litWord) { litWord?.b.classList.remove("playing"); word?.b.classList.add("playing"); litWord = word; }
    if (line !== litLine) {
      litLine?.b.classList.remove("now"); line?.b.classList.add("now"); litLine = line;
      if (line && !audio.paused && $("follow").checked && !staying && performance.now() - scrolledAt > 3000) reveal(line.b);
    }
  }
  function reveal(target, now) { // below the player, which covers the top of the page
    const calm = now || matchMedia("(prefers-reduced-motion: reduce)").matches;
    const go = () => {
      const box = target.getBoundingClientRect(), stage = $("stage"), top = stage.getBoundingClientRect().bottom;
      if (box.top < top + 8 || box.bottom > innerHeight - (now ? 240 : 20))
        scrollTo({ top: scrollY + box.top - stage.offsetHeight - (now ? 40 : 90), behavior: calm ? "auto" : "smooth" });
    };
    go(); if (now) requestAnimationFrame(go); // captions that were never drawn get their real height
  }
  addEventListener("focusin", e => { // with the keyboard, never stop behind the player
    if (!e.target.closest?.("#result") || !e.target.matches(":focus-visible")) return;
    const under = $("stage").getBoundingClientRect().bottom + 8 - e.target.getBoundingClientRect().top;
    if (under > 0) scrollBy(0, -under - 20);
  });
  // Let the reader look around without being pulled back at once.
  for (const type of ["wheel", "touchmove"]) addEventListener(type, () => { scrolledAt = performance.now(); }, { passive: true });
  function loop() { tick(); frame = requestAnimationFrame(loop); }
  audio.addEventListener("play", () => { cancelAnimationFrame(frame); loop(); $("play").textContent = "Pause"; });
  audio.addEventListener("pause", () => { cancelAnimationFrame(frame); tick(); $("play").textContent = "Play"; });
  audio.addEventListener("seeked", tick);
  audio.addEventListener("timeupdate", tick); // keeps going when the tab is in the background

  /* ---- keyboard ---- */
  const typing = e => e.target.closest("input:not([type=range]):not([type=checkbox]):not([type=radio]), textarea, select, summary, a");
  const mine = e => e.code === "Space" && openId && !typing(e) && !(e.target.closest("button") && !e.target.closest(".word, .time, #play"));
  addEventListener("keydown", e => {
    if (mine(e)) { e.preventDefault(); if (!e.repeat) toggle(); }
    else if (e.target === $("wave") && ["Home", "End"].includes(e.key)) {
      e.preventDefault(); stopAt = null; playlist = []; audio.currentTime = e.key === "Home" ? 0 : duration;
    } else if (e.target === $("wave") && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
      e.preventDefault(); stopAt = null; playlist = [];
      audio.currentTime = Math.min(duration, Math.max(0, audio.currentTime + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 10 : 1)));
    }
  });
  addEventListener("keyup", e => { if (mine(e)) e.preventDefault(); }); // or a focused word would be clicked

  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => wave?.setOptions(colours()));

  const api = {
    open, select, playFrom, playOnly, playParts, full, reveal, onselect: null, hooks, shade, place,
    outline: (from, to) => [...outline.slice(Math.floor(from * 100), Math.max(Math.ceil(to * 100), Math.floor(from * 100) + 1))],
    goTo(time) { nextPosition = time; }, // where the next sound starts
    timeAt(x) { const box = wave.getWrapper().getBoundingClientRect(); return Math.min(duration, Math.max(0, (x - box.left) / box.width * duration)); },
    nudgeScroll(x) { const box = $("wave").getBoundingClientRect(); const by = x < box.left + 24 ? -12 : x > box.right - 24 ? 12 : 0; if (by) wave.setScroll(wave.getScroll() + by); },
    get ready() { return !!wave?.getDecodedData(); }, get length() { return duration; }, get original() { return original && !!clips; },
    get selected() { return selected; },
    show(newWords, newLines) {
      const keep = selected?.id;
      litWord?.b.classList.remove("playing"); litLine?.b.classList.remove("now"); litWord = litLine = null;
      words = newWords; lines = [...newLines].sort((a, b) => a.start - b.start);
      timed = words.filter(w => w.timed).sort((a, b) => a.start - b.start);
      // Very short words stay lit long enough to be seen, but never into the next word.
      timed.forEach((w, i) => { w.until = Math.max(w.end, Math.min(w.start + .12, timed[i + 1]?.start ?? duration)); });
      select(keep === undefined ? null : words.find(w => w.id === keep) || null); // still the same word after an edit
      tick(); hooks.onshow?.();
    },
  };
  return api;
})();
