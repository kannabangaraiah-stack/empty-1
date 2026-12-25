"use strict";
/* The export window: choose, make, check, save. The page never works out times itself; every
   file comes ready and checked from the app. */
const Export = (() => {
  const box = $("exportBox"), player = $("exportPlayer");
  let file = null, made = null, timer = 0, asked = "";
  const url = path => `files/${file}/export${path}`;
  const exact = s => { const ms = Math.round(s * 1000); return `${clock(ms / 1000)}.${String(ms % 1000).padStart(3, "0")}`; };
  const bytes = n => n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`;

  async function open() {
    await Editor.flush();
    if (current?.status !== "done") return;
    file = current.id; made = null; asked = query().toString(); $("player").pause(); say("exportError", "");
    const english = $("speech").value === "english", writing = { devanagari: "Hindi in Devanagari", roman: "Hindi in Roman letters", original: "Hindi as recognised" }[$("mode").value];
    $("exportText").textContent = `Captions: ${english ? "English" : writing}, ${$("lines").value} ${$("lines").value === "1" ? "line" : "lines"} of up to ${$("line_chars").value} letters. Change this on the page before exporting.`;
    show({ status: "none" }); box.showModal(); $("exportMake").focus();
    await look();
  }
  async function look() {
    clearTimeout(timer);
    const id = file;
    let state;
    try { state = await api(url("")); } catch (e) { return say("exportError", e.message); }
    if (!box.open || file !== id) return;
    show(state);
    if (state.status === "making") timer = setTimeout(look, 400);
  }
  function show(state) {
    const making = state.status === "making", was = !$("exportBusy").hidden;
    $("exportBusy").hidden = !making; $("exportChoices").disabled = making; $("exportMake").hidden = making;
    $("exportDone").hidden = state.status !== "done";
    if (making) { if ($("exportStage").textContent !== state.stage) $("exportStage").textContent = state.stage; $("exportBar").value = state.progress; }
    if (state.status === "error") say("exportError", state.error);
    $("exportMake").textContent = state.status === "done" ? "Make the files again" : "Make the files";
    $("exportMake").classList.toggle("primary", state.status !== "done");
    if (state.status === "done") result(state);
    if (was && !making) (state.status === "done" ? $("exportFolder").hidden ? $("exportFiles").querySelector("a") : $("exportFolder") : $("exportMake")).focus();
  }
  function result(state) {
    const fresh = made?.id !== state.id; made = state;
    const bad = state.checks.filter(c => !c.ok), old = !state.current || state.view !== asked;
    say("exportOld", old && "You changed the project or the caption settings after making these files. Make them again to include that.");
    $("exportVerdict").textContent = bad.length ? `${bad.length} of ${state.checks.length} checks found a problem. Do not use these files yet.` : `All ${state.checks.length} checks passed.`;
    $("exportVerdict").className = bad.length ? "error" : "good";
    $("exportLength").textContent = exact(state.length); $("exportLast").textContent = `${exact(state.last_caption)} (${state.captions} ${state.captions === 1 ? "caption" : "captions"})`;
    $("exportNotes").replaceChildren(...state.notes.map(text => Object.assign(document.createElement("p"), { className: "warning", textContent: text })));
    $("exportChecks").replaceChildren(...[...bad, ...state.checks.filter(c => c.ok)].map(c => {
      const li = document.createElement("li"), mark = document.createElement("strong");
      mark.textContent = c.ok ? "Passed" : "Problem"; mark.className = "state " + (c.ok ? "" : "rejected");
      li.append(mark, ` ${c.name}. ${c.text}`); return li;
    }));
    if (bad.length) $("exportChecksBox").open = true;
    if (!fresh) return;
    $("exportFiles").replaceChildren(...state.files.map(f => {
      const li = document.createElement("li"), name = document.createElement("span"), link = document.createElement("a");
      name.textContent = `${f.name}, ${bytes(f.size)}`;
      link.href = address(f); link.download = f.name; link.className = "button"; link.textContent = "Download"; link.setAttribute("aria-label", `Download ${f.name}`);
      li.append(name, link); return li;
    }));
    const sound = state.files.find(f => f.kind === "m4a") || state.files.find(f => f.kind === "mp3");
    $("exportListen").hidden = !sound; if (sound) { player.src = address(sound); $("exportListenName").textContent = `Listen to the finished ${sound.kind.toUpperCase()}`; } else player.removeAttribute("src");
    $("exportFolder").hidden = !window.showDirectoryPicker; $("exportWhere").hidden = !!window.showDirectoryPicker; say("exportSaved", "");
  }
  const address = f => `/api/files/${file}/export/${made.id}/${f.kind}`;

  $("exportMake").onclick = async () => {
    say("exportError", ""); player.pause();
    const audio = [...document.querySelectorAll("[name=exportAudio]:checked")].map(b => b.value);
    asked = query().toString(); $("exportMake").disabled = true;
    try {
      show(await api(url("?" + asked), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ version: project.version, audio, kbps: Number($("exportQuality").value), json_data: $("exportJson").checked }) }));
      $("exportStop").focus(); timer = setTimeout(look, 300);
    } catch (e) { say("exportError", e.message); }
    $("exportMake").disabled = false;
  };
  $("exportStop").onclick = async () => { try { await api(url(""), { method: "DELETE" }); await look(); } catch (e) { say("exportError", e.message); } };
  $("exportFolder").onclick = async () => { // Chrome and Edge: all files to one folder of your choice
    say("exportError", ""); say("exportSaved", "");
    const files = made.files, addresses = files.map(address); // the ones on screen, whatever happens meanwhile
    try {
      const folder = await showDirectoryPicker({ id: "exports", mode: "readwrite" }), there = [];
      for (const f of files) { try { await folder.getFileHandle(f.name); there.push(f.name); } catch (e) { if (e.name !== "NotFoundError") throw e; } }
      if (there.length && !confirm(`This folder already has ${there.join(", ")}. Replace ${there.length === 1 ? "it" : "them"}?`)) return;
      for (const [n, f] of files.entries()) {
        const answer = await fetch(addresses[n]);
        if (!answer.ok) throw new Error("These files were replaced by a newer export. Close this window and open it again.");
        const handle = await folder.getFileHandle(f.name, { create: true });
        await answer.body.pipeTo(await handle.createWritable()); // a half-written file never replaces a whole one
        if ((await handle.getFile()).size !== f.size) throw new Error(`${f.name} was not saved completely. Check the free space there.`);
      }
      say("exportSaved", `Saved ${files.length} ${files.length === 1 ? "file" : "files"} in the folder "${folder.name}".`);
    } catch (e) {
      if (e.name !== "AbortError") say("exportError", e.name === "NotAllowedError" ? "Your browser may not write to that folder. Choose another one, or use Download." : e.message);
    }
  };
  $("exportOpen").onclick = open; $("exportClose").onclick = () => box.close();
  box.addEventListener("close", () => { clearTimeout(timer); player.pause(); $("exportOpen").focus({ preventScroll: true }); });
  for (const type of ["keydown", "keyup"]) box.addEventListener(type, e => e.stopPropagation()); // not the page's own keys
  return { open };
})();
