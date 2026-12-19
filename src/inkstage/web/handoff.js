// This file is embedded in the offline handoff. It needs neither a server nor external scripts.
const $ = id => document.getElementById(id);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);
const appearance=$("appearance");
appearance.value=inkTheme();
appearance.onchange=()=>inkTheme(appearance.value,true);
window.addEventListener("storage",e=>{
  if(e.key==="inkstage-theme")appearance.value=inkTheme(e.newValue);
});
const reducedMotion=matchMedia("(prefers-reduced-motion: reduce)");
const items = DATA.items;
const directive = DATA.global_directive || {};
const find = id => items.find(item => item.asset_id === id);
const isEdit = item => item.input_mode === "parent_diff";
const isWaiting = item => item.input_mode === "waiting_parent";
const labels = { scene: "母图", diff: "衍生图", portrait: "对白半身像", character: "人物", prop: "道具" };
const drafts = new Map();
// Scope reading position to this receipt. Never persist prompt edits or paths.
const positionKey = DATA.intake_sha256 && "inkstage-handoff:" + DATA.intake_sha256;
let lastId;
try { if (positionKey) lastId = localStorage.getItem(positionKey); } catch {}
let current = find(location.hash.slice(1)) || find(lastId) || items[0];
const keywords = new Map(items.map(i => [i, [i.title,i.asset_id,i.parent_id,
  i.first_use?.screen_id,i.first_use?.chapter_id,...i.references.flatMap(r=>[r.label,r.asset_id])].join(" ").toLowerCase()]));
let shown = items;
let readyOnly = false;
let standalone = false;
let refIndex = 0;
let timer;
function notice(text) {
  clearTimeout(timer);
  $("notice").textContent = text;
  $("notice").hidden = false;
  timer = setTimeout(() => { $("notice").hidden = true; }, 2400);
}
async function copy(value, desc) {
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    const box = document.createElement("textarea");
    box.value = value;
    box.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
    ($("info").open ? $("info") : document.body).append(box);
    box.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } finally { box.remove(); }
    if (!ok) {
      const area=$("manual").querySelector("textarea");
      area.value=value;
      $("manual").showModal();
      area.select();
      return;
    }
  }
  notice("已复制" + desc);
}

function refType(ref) {
  return ({ identity:"人设", parent_asset:"母图", blocking_whitebox:"机位草图", style_anchor:"画风",
    character_ref:ref.label.startsWith("道具") ? "道具" : "人物" })[ref.role] || "参考";
}
function refHelp(ref) {
  if (ref.role === "identity") return "只上传这一张人设。多视图里是同一人，这次只出一张竖幅半身像。";
  if (ref.role === "parent_asset") return "用这张图作为编辑底图。只上传这一张，保留原构图与笔触。";
  if (ref.role === "style_anchor") return "只借用笔触、色彩和明暗，忽略样张中的人物与场景。";
  if (ref.role === "blocking_whitebox") return current.short_brief ?
    "备用机位。先按短稿出图，构图跑偏时再附白模。不要照搬模型的表面、阴影和僵硬动作。" :
    "仅参考机位和空间关系。材质与光线以文字为准。";
  return "只认外貌、服饰或形制。忽略设定图的背景、排版和站姿。多角度对应同一个对象。";
}
function drawDirection() {
  const node = $("channel").value === "node";
  const fields = node ? [["全局正向", directive.positive], ["全局负向", directive.negative]] :
    [["全局指令", directive.flow_command || directive.instruction]];
  const values = fields.filter(([, value]) => value);
  $("direction").innerHTML = values.length ? `
    <div class="step"><div><h2>全局画风</h2>
    <p class="guide">${node ? "分节点时只粘贴一次，再用单镜参数。" : "新会话先发送一次。做衍生图时直接用母图和编辑指令。"}</p></div>
    <div class="row">${values.map(([name], i) => `<button data-global="${i}">复制${name}</button>`).join("")}</div></div>
    <details><summary>${esc(directive.title || "查看画风")}</summary>${values.map(([,value]) => `<p>${esc(value)}</p>`).join("")}</details>` : "";
  $("direction").querySelectorAll("[data-global]").forEach(b => {
    const [name, text] = values[Number(b.dataset.global)];
    b.onclick = () => copy(text, name);
  });
}
function thumb(item) {
  const ref = item.references.find(r => r.role === "blocking_whitebox") || item.references[0];
  return ref ? `<img alt="" src="${esc(ref.local_path)}" loading="lazy" decoding="async">` :
    isWaiting(item) ? "待母图" : item.input_mode === "author" ? "自备" : "文本";
}
function shortTitle(item) {
  return item.title.replace(/^(.+?｜)?(?:CG\d+\s*(?:微调)?\s*·\s*)?/, "") || item.title;
}
function drawList() {
  const terms = $("query").value.trim().toLowerCase().split(/\s+/);
  const section = $("group").value;
  shown = items.filter(item => (!readyOnly || isEdit(item)) &&
    (!section || item.section === section) &&
    terms.every(term => keywords.get(item).includes(term)));
  $("hits").textContent = shown.length + " / " + items.length + " 项";
  if (!shown.includes(current)) { current = shown[0]; refIndex = 0; }
  $("shots").innerHTML = shown.map(item => `<button data-id="${esc(item.asset_id)}" title="${esc(item.title)}"
      aria-current="${item === current}"><span class="thumb">${thumb(item)}</span>
      <span><strong>${esc(shortTitle(item))}</strong><small>${esc(item.asset_id)}</small>
      ${item.section === "diff" ? `<small class="${isWaiting(item) ? "warn" : "status"}">${isWaiting(item) ? "待母图" : item.trial_parent ? "可试作" : "可衍生"}</small>` : ""}</span></button>`).join("");
  $("ready").setAttribute("aria-pressed", String(readyOnly));
  drawTask();
  if (current) remember();
}
function remember() {
  try { history.replaceState(null, "", "#" + current.asset_id); } catch {}
  try { if (positionKey) localStorage.setItem(positionKey,current.asset_id); } catch {}
}
function select(item, reset = false) {
  if (!item) return;
  const previous = $("shots").querySelector('[aria-current="true"]');
  const bounds=previous?.getBoundingClientRect();
  if (reset) {
    $("group").value = ""; $("query").value = ""; readyOnly = false;
  }
  current = item;
  refIndex = 0;
  if (reset) drawList();
  else {
    $("shots").querySelectorAll("button").forEach(b => b.setAttribute("aria-current", String(b.dataset.id === item.asset_id)));
    drawTask();
  }
  const active = $("shots").querySelector('[aria-current="true"]');
  if(active && active!==previous && !reducedMotion.matches && appearance.value!=="studio"){
    const next=active.getBoundingClientRect();
    const dx=bounds?bounds.x-next.x:0, dy=bounds?bounds.y-next.y:0;
    if(bounds && Math.abs(dx)+Math.abs(dy)<Math.max(innerHeight,innerWidth)){
      const slider=document.createElement("span");
      slider.className="liquid-selection";
      const vertical=Math.abs(dy)>Math.abs(dx);
      active.prepend(slider);
      const travel=slider.animate([
        {transform:"translate("+dx+"px,"+dy+"px)",opacity:.64},
        {transform:"translate("+dx*.24+"px,"+dy*.24+"px) "+(vertical?"scale(.97,1.19)":"scale(1.09,.95)"),opacity:1,offset:.46},
        {transform:"translate(0,0)",opacity:1}
      ],{duration:325,easing:"cubic-bezier(.21,.77,.24,1)"});
      travel.onfinish=travel.oncancel=()=>slider.remove();
    }
    $("task").animate([{opacity:.65,transform:"translateY(5px)"},{opacity:1,transform:"none"}],
      {duration:215,easing:"cubic-bezier(.2,.7,.2,1)"});
  }
  active?.scrollIntoView({block:"nearest",inline:"nearest"});
  document.querySelector("main").scrollTop = 0;
  if (matchMedia("(max-width:740px)").matches) window.scrollTo(0,0);
  remember();
}
function drawReference() {
  const ref = current.references[refIndex];
  if (!ref) return;
  const local = location.protocol === "file:";
  $("source").innerHTML = `<a class="preview" href="${esc(ref.local_path)}" target="_blank" rel="noopener">
      <img src="${esc(ref.local_path)}" alt="${esc(ref.label)}"></a>
    <div class="step"><span class="ref-caption">${esc(ref.label)}</span>
    <a class="download" id="save-ref" href="${esc(ref.local_path)}" target="_blank" rel="noopener"
      ${local ? "" : `download="${esc(ref.download_name)}"`}>${local?"打开":"下载"}${refType(ref)}</a></div>
    ${current.references.length>1 ? '<div class="step ref-nav"><button id="ref-prev" aria-label="上一张参考图" title="上一张参考图 · [">‹</button><span class="meta">参考图 '+(refIndex+1)+' / '+current.references.length+'</span><button id="ref-next" aria-label="下一张参考图" title="下一张参考图 · ]">›</button></div>' : ""}
    <p class="guide">${refHelp(ref)}${local ? " 可拖入生图窗口，或打开原图另存。" : ""}</p>`;
  if ($("ref-prev")) {
    $("ref-prev").onclick = () => changeReference(-1);
    $("ref-next").onclick = () => changeReference(1);
  }
  document.querySelectorAll("[data-ref]").forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset.ref) === refIndex)));
}
function changeReference(delta) {
  if (!current || !$("source") || current.references.length<2) return;
  refIndex = (refIndex+delta+current.references.length)%current.references.length;
  drawReference();
}
function drawPrompt() {
  const item = current;
  if (item.input_mode === "author") {
    $("instructions").textContent = item.kind === "character" ?
      "请提供一张正面、侧面、背面的全身设定图。动作和状态放在分镜里，不必另画。" :
      "请提供物品参考图。";
    return;
  }
  const wait = isWaiting(item);
  const edit = isEdit(item) || wait;
  const node = $("channel").value === "node";
  const hasGlobal = node ? directive.positive || directive.negative : directive.instruction;
  const single = !edit && hasGlobal && !standalone;
  const text = node ? (single ? item.node_shot_positive : item.node_positive) :
    (single ? item.shot_only_prompt : item.conversational_prompt);
  const negative = single ? item.node_shot_negative : item.node_negative;
  const label = wait ? "编辑草稿" : edit ? "编辑指令" : single ? "单镜提示词" : "完整提示词";
  const key = [item.asset_id, node, !!single].join("/");
  $("instructions").innerHTML = `
    <div class="step"><h2>${label}</h2>
    ${!edit && hasGlobal ? `<select id="context" aria-label="提示词范围"><option value="shot">已有全局指令</option><option value="full">单独生成</option></select>` : ""}</div>
    ${wait ? '<p class="guide warn">先核对草稿。补齐母图后再交给画师或渲染工具。</p>' : node ? `<p class="guide">${esc(item.node_mode)} · ${item.canvas.join(" × ")} · 降噪参考 ${item.suggested_denoise}</p>` : ""}
    <textarea id="prompt" spellcheck="false" aria-label="${label}"></textarea>
    ${node ? '<label for="negative">负向</label><textarea id="negative" aria-label="负向提示词"></textarea>' : ""}
    <div class="leads"><button class="primary" id="copy-prompt">复制${node ? "正向" : label}</button>
    ${node ? '<button id="copy-neg">复制负向</button>' : ""}
    ${!edit && !node && item.reuse_style_prompt ? '<button id="reuse">复制续画版</button>' : ""}
    <button id="reset" hidden>还原本镜</button></div>
    <div class="guide" id="edit-note"></div>`;
  const slots = node ? [["prompt",text],["negative",negative]] : [["prompt",text]];
  function note() {
    const dirty = slots.some(([id]) => drafts.has(key+id));
    $("reset").hidden = !dirty;
    $("edit-note").textContent = dirty ? "已编辑，仅此页暂存。复制后再离开。" : "";
  }
  for (const [id,value] of slots) {
    $(id).value = drafts.get(key+id) ?? value;
    $(id).oninput = () => {
      if ($(id).value === value) drafts.delete(key+id);
      else drafts.set(key+id,$(id).value);
      note();
    };
  }
  note();
  $("reset").onclick = () => { slots.forEach(([id]) => drafts.delete(key+id)); drawPrompt(); };
  if ($("context")) {
    $("context").value = standalone ? "full" : "shot";
    $("context").onchange = () => { standalone = $("context").value === "full"; drawPrompt(); };
  }
  $("copy-prompt").onclick = () => copy($("prompt").value, node ? "正向" : label);
  if ($("copy-neg")) $("copy-neg").onclick = () => copy($("negative").value, "负向");
  if ($("reuse")) $("reuse").onclick = () => copy(item.reuse_style_prompt, "续画版");
}
const localWorkbench = /^https?:$/.test(location.protocol) && location.pathname.startsWith("/media/exports/");
for (const event of ["dragover", "drop"]) document.addEventListener(event, e => {
  if (Array.from(e.dataTransfer?.types || []).includes("Files")) e.preventDefault();
});
function bindReturns(item) {
  const zone = $("return-drop");
  if (!zone) return;
  let busy = false;
  const receive = async files => {
    if (busy || !files.length) return;
    busy = true;
    const feedback = zone.querySelector("[role=status]");
    const lines = [];
    for (const file of files) {
      feedback.textContent = "正在核对 " + file.name;
      try {
        if (!/\.(png|jpe?g|jpe|webp|bmp|tiff?|gif|avif|hei[cf])$/i.test(file.name)) throw Error("只接收静态图片");
        if (file.size > 256*1024*1024) throw Error("单张超过 256 MiB");
        const head = JSON.stringify({target:"handoff",batch:DATA.batch_id,intake_sha256:DATA.intake_sha256,
          asset_id:item.asset_id,filename:file.name});
        const res = await fetch("/api/drop?include_state=0",{method:"POST",
          headers:{"Content-Type":"application/octet-stream","X-Inkstage-Client":"inkstage"},
          body:new Blob([head,"\n",file])});
        const data = await res.json();
        if (!res.ok || !data.ok) throw Error(data.error || "无法写入收件箱");
        lines.push((data.file.copied ? "已复制 " : "已存在 ") + data.file.name);
      } catch (error) { lines.push(file.name + " · " + error.message); }
    }
    feedback.textContent = lines.join("、");
    if (!zone.isConnected) notice(feedback.textContent);
    busy = false;
  };
  zone.ondragover = e => { e.preventDefault(); e.dataTransfer.dropEffect="copy"; zone.classList.add("drag-over"); };
  zone.ondragleave = () => zone.classList.remove("drag-over");
  zone.ondrop = e => { e.preventDefault(); zone.classList.remove("drag-over"); receive([...e.dataTransfer.files]); };
  const input = zone.querySelector("input");
  zone.querySelector("button").onclick = () => input.click();
  input.onchange = () => { receive([...input.files]); input.value=""; };
}
function emptyFrame(item, wait) {
  if (item.input_mode === "author") return '<div class="preview blank-frame"><strong>等待作者提供参考图</strong></div>';
  const size = item.canvas || DATA.canvas;
  const caption = wait ? (item.kind === "portrait" ? "等待人设" : "等待母图") : "文字起稿";
  return `<div class="preview blank-frame" style="aspect-ratio:${size[0]} / ${size[1]}">
      <div><svg width="34" height="30" viewBox="0 0 34 30" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
        <rect x="2" y="3" width="30" height="24" rx="3"/><circle cx="11" cy="11" r="3"/>
        <path d="m3 23 8-6 4 3 8-9 9 10"/></svg>
        <strong>${caption}</strong><span>${esc(size.join(" × "))}</span></div></div>
    <p class="guide">${wait ? `<b>${esc(item.parent_id || "未绑定母图")}</b><br>` +
      (item.kind === "portrait" ? "采用人设后更新交接包，即可绘制半身像。" : "先在画廊采用母图，或选一张候选试作，再更新交接包。") :
      "这一张无需参考图，直接用本镜提示词起稿。"}</p>`;
}
function drawTask() {
  $("direction").hidden = !!current && (isEdit(current) || isWaiting(current) || current.input_mode === "author");
  if (!current) {
    $("task").innerHTML = '<div class="empty">没有匹配的镜头。<button id="clear">重置筛选</button></div>';
    $("clear").onclick = () => select(items[0],true);
    return;
  }
  const item = current;
  const index = shown.indexOf(item);
  const edit = isEdit(item);
  const wait = isWaiting(item);
  const parent = find(item.parent_id);
  const children = items.filter(i => i.section === "diff" && i.parent_id === item.asset_id);
  const refs = item.references;
  const nCast = refs.filter(r => r.role === "character_ref").length;
  const portrait = item.kind === "portrait";
  const artGuide = portrait ? "交付 4:5 竖幅单人像。发顶和双肩完整，缩小时看得清眼神与嘴形。" : item.short_brief && !edit && !wait && refs.length ?
    (nCast ? "先传" + nCast + " 张人物或道具参考，" : "") +
    (refs.some(r => r.role === "style_anchor") ? "附上画风样张，" : "") +
    (refs.some(r => r.role === "blocking_whitebox") ? "机位草图留作备用。" : "按图下说明分配用途。") : "";
  const source = wait ? emptyFrame(item, true) :
    refs.length ? `<div id="source" class="unit"></div>${refs.length>1 ? `<div class="refs">
      ${refs.map((r,i) => `<button title="${esc(r.label)}" aria-label="${esc(r.label)}" data-ref="${i}"><img src="${esc(r.local_path)}" alt="">${refType(r)} ${i+1}</button>`).join("")}</div>` : ""}` :
      emptyFrame(item, false);
  $("task").innerHTML = `
    <div class="step task-title"><div><h1>${esc(item.title)}</h1>
      <p class="meta">${item.first_use?.screen_id ? esc(item.first_use.screen_id)+" · " : ""}${esc(item.asset_id)} · ${esc(item.input_hint)}${item.trial_parent ? " · 未定稿" : ""}</p></div>
      <div class="nav-pair"><button id="prev" ${index===0?"disabled":""}>上一张</button>
      <button id="next" ${index===shown.length-1?"disabled":""}>下一张</button></div></div>
    <div class="stage">
      <section class="unit">
        <h2>${portrait ? "对白半身像 · 人设参考" : edit ? "上传这一张母图" : wait ? "等待母图" : "本镜参考"}</h2>
        ${artGuide ? `<p class="guide">${artGuide}</p>` : ""}
        ${source}
      </section>
      <section>
        <div id="instructions" class="unit"></div>
        <div class="return">
          <p class="guide">回图文件名 · ${portrait ? "优先透明 PNG，保留实际后缀" : "保留实际图片后缀"}</p>
          <div class="step"><code>${esc(item.asset_id)}.png</code><button id="copy-id">复制编号</button></div>
          ${wait ? "" : localWorkbench ? `<div id="return-drop">
            <button type="button">选择本镜回图</button><input type="file" accept="image/*" multiple hidden>
            <span>或拖入本镜图片。自动按编号复制到收件箱，保留原件。</span>
            <div role="status" aria-live="polite"></div></div>` :
            '<p class="guide">拖放回图请从工作台「导出与试玩」打开交接页。也可点「打开收件箱」在浏览器查看项目目录。</p>'}
          ${item.trial_parent ? '<p class="warn guide">这张母图还在试作。回图先收为候选，确认母图版本后再定稿。</p>' : ""}
        </div>
      </section>
    </div>
    <div class="foot">
      <div class="leads">${parent ? `<button data-related="${esc(parent.asset_id)}">查看母图 · ${esc(parent.asset_id)}</button>` : ""}
      ${children.map(child => `<button data-related="${esc(child.asset_id)}">${isWaiting(child)?"待母图":"做衍生"} · ${esc(shortTitle(child))}</button>`).join("")}</div>
      <span class="meta">${index+1} / ${shown.length}　${item.canvas.join(" × ")}</span>
    </div>`;
  drawPrompt();
  if (!wait) { drawReference(); bindReturns(item); }
  $("prev").onclick = () => select(shown[index-1]);
  $("next").onclick = () => select(shown[index+1]);
  $("copy-id").onclick = () => copy(item.asset_id,"回图编号");
  document.querySelectorAll("[data-related]").forEach(b => b.onclick = () => select(find(b.dataset.related),true));
  document.querySelectorAll("[data-ref]").forEach(b => b.onclick = () => { refIndex=Number(b.dataset.ref); drawReference(); });
}
$("project").textContent = DATA.project_title;
document.title = DATA.project_title+" · "+DATA.batch_id+" · Inkstage";
$("batch").textContent = "Inkstage "+DATA.version+"　/　"+DATA.batch_id;
$("channel").value = DATA.default_channel;
$("channel").onchange = () => { drawDirection(); drawTask(); };
$("group").innerHTML = '<option value="">全部</option>'+Object.entries(labels).filter(([s]) => items.some(i=>i.section===s))
  .map(([key, label])=>`<option value="${key}">${label}</option>`).join("");
$("group").onchange = () => { readyOnly=false;drawList(); };
$("query").oninput = drawList;
$("query").onkeydown = e => {
  if (e.isComposing) return;
  if (e.key === "Enter" && current) { e.preventDefault(); $("query").blur(); select(current); }
  if (e.key === "Escape") {
    e.preventDefault();
    $("query").value = "";
    drawList();
    $("query").blur();
  }
};
const readyCount = items.filter(isEdit).length;
$("ready").textContent = "可做衍生 "+readyCount;
$("ready").hidden = !items.some(i=>i.kind==="diff");
$("ready").disabled = !readyCount;
$("ready").onclick = () => { readyOnly=!readyOnly; $("group").value=""; $("query").value=""; drawList(); };
$("shots").onclick = e => { const b=e.target.closest("button[data-id]");if(b)select(find(b.dataset.id)); };
function openFolder(target) {
  if (!localWorkbench) {
    const relative = {inbox:"../../inbox/",batch:"./",whitebox:"./whitebox_all/"}[target];
    if (location.protocol === "file:") window.open(relative,"_blank","noopener");
    else $("paths-menu").click();
    return;
  }
  fetch("/api/open-folder?include_state=0", {
    method:"POST",headers:{"Content-Type":"application/json","X-Inkstage-Client":"inkstage"},
    body:JSON.stringify(target==="inbox"?{target}:{target,batch:DATA.batch_id})
  }).then(r=>r.json()).then(data=>{
    if (!data.opened) throw Error(data.error||"无法打开目录");
  }).catch(e=>{notice(e.message); if (!$("info").open) $("paths-menu").click();});
}
$("folders").onclick = () => openFolder("inbox");
$("paths-menu").onclick = () => {
  const rows = [["收件箱",DATA.inbox,"inbox"],["本交接包",DATA.batch_dir,"batch"],
    ["白模合集",DATA.whitebox_dir,"whitebox"]].filter(([,p])=>p);
  $("paths").innerHTML = rows.map(([name,path],i) => `<p>${name}<br><code>${esc(path)}</code></p><button data-open="${rows[i][2]}">打开目录</button> <button data-path="${i}">复制路径</button>`).join("")+
    '<p>离线查看请保留整个批次目录。<a href="intake.json" target="_blank" rel="noopener">打开收件单</a></p>';
  $("paths").querySelectorAll("[data-open]").forEach(b=>b.onclick=()=>openFolder(b.dataset.open));
  $("paths").querySelectorAll("[data-path]").forEach(b=>b.onclick=()=>copy(rows[Number(b.dataset.path)][1],"路径"));
  $("info").showModal();
};
document.addEventListener("keydown", e=>{
  if (document.querySelector("dialog[open]") || e.isComposing || e.altKey || e.metaKey || e.ctrlKey || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
  if (e.key === "/") {e.preventDefault();$("query").select();}
  if (e.key === "[") changeReference(-1);
  if (e.key === "]") changeReference(1);
  if (e.key === "ArrowLeft") $("prev")?.click();
  if (e.key === "ArrowRight") $("next")?.click();
});
window.inkstageDirty=()=>drafts.size>0;
window.addEventListener("beforeunload", e=>{if(window.inkstageDirty()){e.preventDefault();e.returnValue=true;}});
drawDirection();
drawList();
if (current && (lastId || current !== items[0])) select(current);
