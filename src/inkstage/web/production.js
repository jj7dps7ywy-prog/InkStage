// The preview is automatic. Only an explicit action may write a chapter or a pack.
export function productionDrawer(ui, { openDrawer, hasDrawerDraft, load }) {
  const { $, store, esc, apiPostJson, mediaPathUrl, toast } = ui;
  const source = store.drawerData?.source;
  const empty = !store.state.manuscripts.length && !store.state.chapters.length;
  $("drawer-body").innerHTML = `<div class="stack production">
    <form id="story-input">
      <details ${empty ? "open" : ""}><summary>粘贴故事或剧本</summary>
        <label class="field"><textarea name="story" aria-label="故事原文" rows="5" placeholder="写下想法，或粘贴一段剧本。停笔后自动预览。"></textarea></label>
      </details>
      <label class="field">人设与物品由谁准备？
        <select name="asset_mode"><option value="" disabled>请选择分工</option>
          <option value="author">我自己准备，只保留交图编号</option>
          <option value="agent">Agent 按原文补全外形提示词</option></select>
        <span class="muted-sm">选择随作品保存。人设只需正侧背全身图，动作放到分镜。两种方式都不会自动生图。</span>
      </label>
      <div class="between"><span class="muted-sm" id="story-source"></span>
        <button class="btn subtle" type="submit">重新预览</button></div>
    </form>
    <div id="production-result" class="stack" aria-live="polite"></div></div>`;
  const form = $("story-input"), input = form.elements.story, result = $("production-result");
  const mode = form.elements.asset_mode;
  mode.value = store.drawerData?.mode || store.state.project.asset_mode || "";
  mode.onchange = () => { schedule({}); clearTimeout(timer); check(); };
  const active = () => load === store.drawerLoad && form.isConnected;
  const origin = () => {
    $("story-source").textContent = input.value.trim() ? "预览粘贴内容 · 不会自动保存" :
      source || (!store.state.manuscripts.length ? "也可拖入原稿" : "本项目 · " + store.state.manuscripts.length + " 份原稿");
  };
  const args = () => ({...(input.value.trim() ? {text:input.value} : source ? {source} : {}), ...(mode.value ? {asset_mode:mode.value} : {})});
  let plan, previewBody, timer, serial = 0, saving = false;
  let reading = false, queued = false;
  function show(p) {
    plan = p;
    if (p.status === "needs_asset_mode") {
      result.textContent = "请先选择人设与物品的分工，再预览分镜。";
      return;
    }
    const total = p.chapters.reduce((n,c) => n+c.screens, 0);
    const draft = p.new_chapters && !p.applied;
    const url = p.handoff ? mediaPathUrl(p.handoff.export_dir + "/handoff.html") : "";
    const targets = new Set(store.state.assets.map(a => a.id));
    const saved = new Set(store.state.chapters.map(c => c.id));
    const chapters = new Map(p.chapters.map(c => [c.id, c.title]));
    const line = r => {
      const note = [p.chapters.length > 1 && chapters.get(r.chapter_id), r.screen_id,
        r.candidates?.length && r.candidates.length+" 张候选",
        r.requires && "等待 " + r.requires.join("、"),
        r.author_supplied && "作者自备",
        r.type === "parent" && "需指定母图", r.type === "missing_file" && "候选文件缺失"
      ].filter(Boolean).join(" · ");
      const go = targets.has(r.asset_id) ? 'data-go="'+esc(r.asset_id)+'"' :
        (r.screen_id && saved.has(r.chapter_id) ? 'data-chapter="'+esc(r.chapter_id)+'" data-screen="'+esc(r.screen_id)+'"' : "");
      const content = '<strong>'+esc(r.title)+'</strong>' + (note ? '<span class="muted-sm">'+esc(note)+'</span>' : "");
      return go ? '<button class="production-row" type="button" '+go+'>'+content+'</button>' :
        '<div class="production-row">'+content+'</div>';
    };
    const groups = [["outline","分镜"],["decisions","待决定"],["render",p.status==="supply"?"待作者提供":"待交接"],["waiting","等参考图"]]
      .filter(([key]) => p[key].length);
    const focus = draft ? "outline" : p.decisions.length ? "decisions" : p.render.length ? "render" : "waiting";
    const receipt = p.incoming ? "先核对回图 · "+p.incoming.files.length+" 份" : "";
    const save = !draft && p.chapters.length && mode.value && mode.value !== store.state.project.asset_mode ?
      '<button type="button" class="btn subtle" data-apply>保存分工</button>' : draft ? '<button type="button" class="btn '+(receipt||!p.render.length?"primary":"subtle")+'" data-apply>保存分镜</button>' : "";
    const supply = p.render.length && p.render.every(row => row.author_supplied);
    const pack = '<button type="button" class="btn primary" data-apply="pack">'+(draft?"保存并":"")+
      (supply?"生成收件清单 · ":"生成交接包 · ")+p.render.length+"</button>";
    const open = '<a class="btn primary" id="production-page" href="'+esc(url)+'" target="_blank" rel="noopener">打开交接包</a>';
    const inbox = '<button class="btn '+(receipt&&!draft?"primary":"subtle")+'" id="production-inbox">'+(receipt || "收件箱")+'</button>';
    const copyList = !receipt && p.render.length ? '<button type="button" class="btn subtle" id="copy-ready">复制本批清单</button>' : "";
    const counts = p.new_chapters ? (p.applied?"已保存 ":"预计新增 ")+p.new_chapters+" 章 · "+p.outline.length+" 幕 · "+p.new_assets+" 份资产" :
      p.chapters.length+" 章 · "+total+" 幕";
    const hint = supply && !receipt ? "按编号交图即可，无需人物动作图或物品提示词。" : p.status === "needs_story" || p.status === "review" ? p.next_action :
      p.incoming ? "先核对收件箱，当前交接单会保留。" :
      p.handoff?.reused ? "内容未变，沿用上次交接包。" :
      p.render.length && !url ? "只交接已可开画的任务。再次生成会更新同一份自动包。" : "";
    result.innerHTML = '<strong>'+esc(counts)+'</strong>' +
      (hint ? '<span class="muted-sm">'+esc(hint)+'</span>' : "") +
      '<div class="row">'+save+(receipt ? inbox : url ? open+inbox : p.render.length ? pack : "")+copyList+'</div>' +
      groups.map(([key,name]) => '<details data-group="'+key+'"><summary>'+name+' · '+p[key].length+
        '</summary><div></div></details>').join("");
    for (const details of result.querySelectorAll("[data-group]")) {
      const key = details.dataset.group;
      // Keep input responsive even on a full novel. Stop when the group is
      // collapsed, replaced by another preview or detached from the drawer.
      let from = 0, pending = false;
      const fill = () => {
        if (!details.open || pending || !details.isConnected || from >= p[key].length) return;
        const part = p[key].slice(from, from + 48);
        details.querySelector("div").insertAdjacentHTML("beforeend", part.map(r => key === "outline" ?
          line({...r, title:(r.speaker || "旁白")+"　"+r.text}) : line(r)).join(""));
        from += part.length;
        if (from < p[key].length) {
          pending = true;
          requestAnimationFrame(() => { pending = false; fill(); });
        }
      };
      details.ontoggle = fill;
      if (key === focus && (draft || !receipt)) { details.open = true; fill(); }
    }
  }
  async function check(apply=false, pack=false) {
    clearTimeout(timer);
    if (!active() || saving) return;
    if (reading) { queued = true; return; }
    const body = args();
    if (apply) {
      if (!plan || previewBody !== JSON.stringify(body)) return check();
      Object.assign(body, {apply, pack, expected_revision:plan.revision});
    }
    const request = ++serial;
    reading = !apply;
    saving = form.inert = apply;
    result.textContent = apply ? "正在整理分镜和资产…" : "正在预览…";
    try {
      const data = await apiPostJson("/api/prepare"+(apply?"":"?include_state=0"), body, {apply});
      if (!active() || request !== serial) return;
      if (apply && data.production.new_chapters) {
        input.value = "";
        form.querySelector("details").open = false;
        origin();
        toast("分镜已保存到故事板");
      }
      previewBody = JSON.stringify(args());
      show(data.production);
    } catch (err) {
      if (active() && request === serial) result.textContent = err.message;
    } finally {
      reading = saving = form.inert = false;
      if (queued && active()) { queued = false; check(); }
    }
  }
  const schedule = e => {
    if (saving || !active()) return;
    clearTimeout(timer);
    serial++;
    queued = false;
    plan = null;
    origin();
    result.replaceChildren();
    if (!e.isComposing) timer = setTimeout(check, 480);
  };
  input.oninput = input.oncompositionend = schedule;
  form.onsubmit = e => { e.preventDefault(); check(); };
  result.onclick = async e => {
    const btn = e.target.closest("button");
    if (!btn || !plan) return;
    if (btn.id === "copy-ready") {
      return ui.copyClipboard(plan.render.map(row => row.asset_id + "\t" + row.title).join("\n"), "本批编号与名称");
    }
    if (btn.hasAttribute("data-apply")) return check(true, btn.dataset.apply === "pack");
    if (hasDrawerDraft() && !await inkConfirm("尚未保存粘贴的正文。","离开自动编排？","放弃并离开","继续编辑",true)) return;
    if (!active()) return;
    if (btn.id === "production-inbox") {
      store.intakeManifestPath = (plan.handoff?.export_dir || "exports/production-ready")+"/intake.json";
      store.intakeReport = null;
      openDrawer("inbox");
      return;
    }
    const asset = store.state.assets.find(a => a.id === btn.dataset.go);
    if (!asset && !btn.dataset.chapter) return;
    if (asset) ui.showAsset(asset.id);
    else ui.showScreen(btn.dataset.chapter, btn.dataset.screen);
  };
  origin();
  check();
}
