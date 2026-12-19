// Only Files from the operating system. Normal text dragging stays native.
export function bindDrop(element, receive) {
  element.dataset.fileDrop = "true";
  const accepts = e => Array.from(e.dataTransfer?.types || []).includes("Files");
  element.addEventListener("dragover", e => {
    if (!accepts(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    element.classList.add("drag-over");
  });
  element.addEventListener("dragleave", e => {
    if (!element.contains(e.relatedTarget)) element.classList.remove("drag-over");
  });
  element.addEventListener("drop", e => {
    element.classList.remove("drag-over");
    if (!accepts(e)) return;
    e.preventDefault();
    e.stopPropagation();
    receive(Array.from(e.dataTransfer.files));
  });
}

export function guardDrops() {
  for (const event of ["dragover", "drop"]) document.addEventListener(event, e => {
    if (!Array.from(e.dataTransfer?.types || []).includes("Files") || e.defaultPrevented) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "none";
  });
}

export async function copyFiles(ui, target, files, done, status) {
  const { store, apiPostBinary, apiGet, applyState, toast } = ui;
  if (!store.state || store.busy) return toast("正在处理文件，请稍后再拖入。", "info");
  if (!files.length) return toast("请拖入文件，暂不支持文件夹。", "error");
  const start = store.drawerLoad;
  const results = [], errors = [];
  store.busy = true;
  try {
    for (const [i, f] of files.entries()) {
      if (status) status.textContent = "正在检查 " + (i+1) + "/" + files.length;
      try {
        const ok = target === "manuscript" ? /\.(md|txt)$/i : /\.(png|jpe?g|jpe|webp|bmp|tiff?|gif|avif|hei[cf]|mp4|mov|webm|mkv|wav|mp3|ogg|flac|m4a|aac)$/i;
        if (!ok.test(f.name)) throw new Error(target === "manuscript" ? "只收 TXT 或 Markdown" : "只收图片、视频或音频");
        const r = await apiPostBinary("/api/drop", {target}, f, {includeState:false});
        results.push(r.file);
      } catch (err) { errors.push(f.name + " · " + err.message); }
    }
    if (results.length) {
      applyState((await apiGet("/api/state")).state);
      if (target === "inbox") {
        store.intakeReport = null;
        if (!store.drawer) store.intakeManifestPath = "";
      }
    }
    const copied = results.filter(r => r.copied).length;
    const label = "已复制 " + copied + " 份" + (results.length > copied ? " · 相同文件跳过 " + (results.length-copied) + " 份" : "") +
      (errors.length ? " · 未接收 " + errors.length + " 份，" + errors[0] : "");
    if (status) status.textContent = label;
    toast(label, errors.length ? "error" : "ok");
    if (results.length && start === store.drawerLoad) done(results.map(r => r.name));
  } catch (err) { toast(err.message, "error"); }
  finally { store.busy = false; }
}

export function mountFileDrop(ui, host, target, done, help="") {
  const text = target === "manuscript";
  const folder = ui.store.state.workspace_dir;
  const dest = folder + (folder.includes("\\") ? "\\" : "/") + target;
  const zone = document.createElement("div");
  zone.className = "drop-banner file-drop";
  zone.innerHTML = `<div><strong>${text ? "拖入 TXT 或 Markdown 原稿" : "拖入回图、视频或音频"}</strong>
    <div class="muted-sm">只复制到 ${target}/，原件保留。${ui.esc(help)}</div></div>
    <div class="row"><button type="button" class="btn subtle" data-pick>选择文件</button>
      <button type="button" class="btn subtle" data-open-folder>打开目录</button>
      <button type="button" class="btn subtle" data-path title="${ui.esc(dest)}">复制目录</button></div>
    <input type="file" multiple hidden accept="${text?".txt,.md":"image/*,video/*,audio/*"}">
    <div class="muted-sm" role="status"></div>`;
  const picker = zone.querySelector("input");
  const send = files => copyFiles(ui,target,files,done,zone.querySelector('[role="status"]'));
  zone.querySelector("[data-open-folder]").onclick = () =>
    ui.apiPostJson("/api/open-folder?include_state=0", {target}, {apply:false}).catch(e => ui.toast(e.message,"error"));
  zone.querySelector("[data-path]").onclick = () => ui.copyClipboard(dest, "目录路径");
  zone.querySelector("[data-pick]").onclick = () => picker.click();
  picker.onchange = () => { send([...picker.files]); picker.value = ""; };
  bindDrop(zone,send);
  host.prepend(zone);
}
