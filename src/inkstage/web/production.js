// Uses the same read-only preview and revision guard as external hosts.
export function productionDrawer(ui, { openDrawer, closeDrawer, hasDrawerDraft, load }) {
  const { $, store, esc, apiPostJson, mediaPathUrl, ensureGroupOpenForTab, assetCategoryOf, renderAll, toast } = ui;
  const source = store.drawerData?.source;
  const st = store.state;
  const empty = !st.manuscripts.length && !st.chapters.length;
  $("drawer-body").innerHTML = `<div class="stack production">
    <form id="story-input" class="stack">
      <details ${empty ? "open" : ""}><summary>粘贴故事或剧本</summary>
        <label class="field">故事原文<textarea name="story" rows="6" placeholder="可以只写一句想法。对白可用「姓名：台词」，换景可用「场景：地点」。"></textarea></label>
      </details>
      <div class="between"><span class="muted-sm" id="story-source"></span>
        <button class="btn subtle" type="submit">预览编排</button></div>
    </form>
    <div id="production-result" class="stack" aria-live="polite"></div></div>`;
  const form = $("story-input");
  const input = form.elements.story;
  const result = $("production-result");
  const label = $("story-source");
  const origin = () => label.textContent = input.value.trim() ? "仅编排粘贴的正文" :
    source || (empty ? "也可将 .md 或 .txt 放入 manuscript" : "本项目 · " + store.state.manuscripts.length + " 份原稿");
  let plan;
  const row = r => {
    const note = [r.screen_id, r.candidates?.length ? r.candidates.length+" 张候选" : "",
      r.requires ? "等待 " + r.requires.join("、") : "",
      r.type === "parent" ? "需指定母图" : r.type === "missing_file" ? "候选文件缺失" : ""].filter(Boolean).join(" · ");
    const content = `<strong>${esc(r.title)}</strong>${note ? '<span class="muted-sm">'+esc(note)+'</span>' : ""}`;
    return store.state.assets.some(a => a.id === r.asset_id) ?
      `<button class="production-row" type="button" data-go="${esc(r.asset_id)}">${content}</button>` :
      `<div class="production-row">${content}</div>`;
  };
  function show(p) {
    plan = p;
    const shots = p.chapters.reduce((n,c) => n+c.screens, 0);
    const url = p.handoff ? mediaPathUrl(p.handoff.export_dir + "/handoff.html") : "";
    const outline = p.outline.map(r => '<div class="production-row"><span class="muted-sm">'+
      esc(r.screen_id + " · " + (r.speaker || "旁白"))+'</span><span>'+esc(r.text)+'</span></div>').join("");
    result.innerHTML = `<div class="stack">
      <strong>${p.chapters.length} 章 · ${shots} 幕${p.new_assets ? " · "+(p.applied?"已新增":"将新增")+"资产 "+p.new_assets+" 项" : ""}</strong>
      ${p.status === "needs_story" || p.status === "review" ? '<p class="muted-sm">'+esc(p.next_action)+'</p>' : ""}
      <div class="row">
        ${p.new_chapters && !p.applied ? '<button type="button" class="btn subtle" data-apply>保存分镜</button>' : ""}
        ${p.incoming ? '<button class="btn primary" id="production-inbox">核对回图 · '+p.incoming.files.length+'</button>' :
          url ? '<a class="btn primary" id="production-page" href="'+esc(url)+'" target="_blank" rel="noopener">打开交接包</a><button class="btn subtle" id="production-inbox">收件箱</button>' :
          p.render.length ? '<button type="button" class="btn primary" data-apply="pack">'+(p.new_chapters&&!p.applied?"保存并":"")+"生成待渲染包 · "+p.render.length+"</button>" : ""}
      </div>
      ${p.render.length && !url && !p.incoming ? '<small class="muted-sm">只打包可开画的任务。再次生成会更新 production-ready，其他包保留。</small>' : ""}
      ${outline ? '<details><summary>分镜预览 · '+p.outline.length+' 幕</summary>'+outline+'</details>' : ""}
      ${[["render","待渲染"],["decisions","待决定"],["waiting","等参考图"]].map(([key,name]) =>
        '<details '+(p[key].length && key!=="waiting"?"open":"")+'><summary>'+name+' · '+p[key].length+'</summary>'+
        (p[key].map(row).join("") || '<p class="muted-sm">暂无任务</p>')+'</details>').join("")}
      </div>`;
    if (p.handoff || p.incoming) {
      store.intakeManifestPath = (p.handoff?.export_dir || "exports/production-ready")+"/intake.json";
      store.intakeReport = null;
      $("production-inbox").onclick = () => openDrawer("inbox");
    }
  }
  async function check(apply=false, pack=false) {
    const args = input.value.trim() ? {text:input.value} : source ? {source} : {};
    if (apply) Object.assign(args, {apply, pack, expected_revision:plan.revision});
    result.textContent = apply ? "正在整理分镜和资产…" : "正在读取原稿…";
    form.inert = true;
    try {
      const data = await apiPostJson("/api/prepare"+(apply?"":"?include_state=0"), args, {apply});
      if (load !== store.drawerLoad) return;
      if (apply && data.production.new_chapters) {
        input.value = "";
        form.querySelector("details").open = false;
        origin();
        toast("分镜已保存到故事板");
      }
      show(data.production);
    } catch (err) {
      if (load === store.drawerLoad) result.textContent = err.message;
    } finally { form.inert = false; }
  }
  input.oninput = () => { origin(); result.replaceChildren(); };
  form.onsubmit = e => { e.preventDefault(); check(); };
  result.addEventListener("click", async e => {
    const btn = e.target.closest("button");
    if (btn?.hasAttribute("data-apply")) return check(true, btn.dataset.apply === "pack");
    if (!btn?.dataset.go || (hasDrawerDraft() && !await inkConfirm("尚未保存粘贴的正文。","打开画廊？","放弃并离开","继续编辑",true))) return;
    const asset = store.state.assets.find(a => a.id === btn.dataset.go);
    if (!asset) return;
    closeDrawer();
    store.tab = "gallery";
    store.assetCategory = assetCategoryOf(asset.kind);
    store.sceneSubFilter = "all";
    store.focusedCandId = null;
    store.assetId = asset.id;
    ensureGroupOpenForTab(store.tab);
    renderAll();
  });
  origin();
  check();
}
