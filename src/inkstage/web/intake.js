// Filename matches guide the UI only. The server verifies each file and the
// exact manifest again when the user elects to import or adopt.
export function mountIntake(ui, host, images, batches, load, openDrawer) {
  const {store, esc, apiPostJson, toast} = ui;
  const byFile = new Map(images.map(i => [i.name, i]));
  const stems = new Set(images.map(item => item.name.replace(/\.[^.]+$/, "")
    .replace(/(?:（[^（）]+）|\([^()]+\))(?:（版本\d+）)?$/, "").toLowerCase()));
  const relevant = batches.filter(b => b.asset_ids?.some(id => stems.has(id)));
  const pinned = batches.find(b => b.intake_rel === store.intakeManifestPath);
  let batch = pinned || (relevant.length === 1 ? relevant[0] : batches.length === 1 ? batches[0] : null);
  const active = () => store.drawerLoad === load && host.isConnected;
  host.innerHTML = `<div class="between"><strong>按交接单收图</strong>
    <button type="button" class="btn subtle" id="btn-inbox-new-handoff">新建交接包</button></div>
    ${batches.length ? `<select id="intake-manifest-select" aria-label="选择交接批次">
      <option value="">${relevant.length > 1 ? "多份交接单命中，请选择批次" : "请选择交接批次"}</option>
      ${batches.map(b => '<option value="'+esc(b.intake_rel)+'">'+esc(b.name)+" · "+b.asset_count+" 张</option>").join("")}
    </select><div class="intake-report" role="status"></div>
    <div class="row">
      <button type="button" class="btn primary" id="btn-intake-candidates">仅收匹配项为候选</button>
      <button type="button" class="btn subtle" id="btn-intake-check">重新核对</button>
      <button type="button" class="btn subtle" id="btn-intake-apply">整批采用</button>
    </div>` : '<p class="muted-sm">暂无交接单，可手动归位。</p>'}`;
  host.querySelector("#btn-inbox-new-handoff").onclick = () => openDrawer("handoff-builder");
  if (!batches.length) return;
  const pick = host.querySelector("select");
  const check = host.querySelector("#btn-intake-check");
  const accept = host.querySelector("#btn-intake-candidates");
  const adopt = host.querySelector("#btn-intake-apply");
  const output = host.querySelector(".intake-report");
  let version = 0, report;
  function renderMatches(r) {
    // The server has already verified the bytes. A filename or c001 alone is
    // insufficient to identify the same return across assets and revisions.
    const assets = new Map(store.state.assets.map(a => [a.id,a]));
    const queue = new Map();
    const rows = r.matched.map(m => {
      const a = assets.get(m.asset_id);
      const c = a?.candidates.find(c => c.original_sha256 === m.sha256 && c.url);
      const key = c && a.id + "/" + c.id;
      if (c && !c.archived) queue.set(key, {assetId:a.id, candidateId:c.id});
      return {m,a,c,key};
    });
    const review = {path:batch.intake_rel, revision:batch.handoff_revision, entries:[...queue.values()]};
    const pending = new Set(rows.filter(row => !row.c).map(row => row.m.asset_id+"/"+row.m.sha256)).size;
    const selected = rows.filter(row => row.c?.is_selected).length;
    const received = rows.filter(row => row.c).length;
    if (!pending) accept.disabled = true;
    if (selected === rows.length || rows.some(row => row.c?.archived)) adopt.hidden = adopt.disabled = true;
    accept.textContent = pending ? "仅收候选 · " + pending + " 份新图" : "已全部收过";
    const summary = [pending && pending+" 份新图", received && "已收 "+received+" 份",
      selected && "已采用 "+selected+" 份", r.missing.length && "缺 "+r.missing.length+" 项"].filter(Boolean);
    const cards = rows.map(({m,a,c,key}) => {
      const url = c?.thumb_url || byFile.get(m.filename)?.url;
      const badge = !c ? "待收" : c.is_selected ? "已采用" : c.archived ? "已折叠" : "候选 " + c.id;
      return '<div class="match-row">' +
        (url ? '<a href="'+esc(c?.original_url || byFile.get(m.filename)?.url || url)+'" target="_blank" rel="noopener" title="打开原图"><img loading="lazy" decoding="async" alt="'+esc(m.filename)+'" src="'+esc(url)+'"></a>' : '<span></span>') +
        '<div><strong>'+esc(a?.title || m.asset_id)+'</strong><div class="muted-sm">'+esc(m.filename)+'</div></div>' +
        (queue.has(key) ? '<button class="btn subtle" type="button" data-review="'+esc(key)+'" aria-label="查看 '+esc(m.asset_id+" "+c.id)+'">'+esc(badge)+' ↗</button>' :
          '<span class="muted-sm">'+badge+'</span>') + '</div>';
    });
    const box = document.createElement("section");
    box.className = "match-list";
    box.innerHTML = '<div class="between"><strong>'+summary.join(" · ")+'</strong>' +
      (queue.size > 1 ? '<button type="button" class="btn subtle" data-review="'+esc(queue.keys().next().value)+'">逐张查看</button>' : "") +
      '</div><div class="match-scroll">'+cards.join("")+'</div>';
    box.onclick = async e => {
      const item = queue.get(e.target.closest("[data-review]")?.dataset.review);
      if (!item || !active() || store.busy) return;
      if (document.querySelector("#inbox-batch-form input:checked") &&
          !await inkConfirm("离开后手动勾选会清空，文件不会移动。","去画廊查看？","去查看","留在这里")) return;
      if (!active() || !box.isConnected) return;
      store.intakeManifestPath = review.path;
      ui.showAsset(item.assetId, item.candidateId, review);
    };
    output.prepend(box);
  }
  function update() {
    check.disabled = !batch;
    accept.textContent = "仅收匹配项为候选";
    accept.disabled = !report?.matched.length || !!report.candidates.length || !!report.adopted.length;
    adopt.disabled = !report?.ready || !!report?.adopted.length;
    adopt.hidden = !report?.ready || !!report.adopted.length;
    if (!report) {
      output.textContent = !batch ? "选定后自动核对，原图保留在收件箱。" :
        !images.length ? "等待回图，拖入后自动核对。" : "当前批次没有同编号回图。";
      return;
    }
    const r = report;
    const summary = r.matched.length ? "" : "本批暂无匹配的新图";
    const groups = [
      ["需要处理", r.invalid.map(x => x.file+" · "+x.error)
        .concat(r.duplicates.map(x => "重名 · "+x.files.join("、")), r.misnamed.map(x => x.file+" → "+x.expected))],
      ["限收候选 · 多版本或母图待确认",r.candidate_only_ids],
      ["缺图",r.missing],
      ["旧图",r.unchanged.map(x => x.file)],
    ];
    output.innerHTML = (summary ? "<strong>"+summary+"</strong>" : "")+groups.map(([title,items],i) => items.length ?
      "<details"+(!i?" open":"")+"><summary>"+title+" · "+items.length+"</summary><div>"+
      items.map(esc).join("<br>")+"</div></details>" : "").join("");
    if (r.matched.length) renderMatches(r);
    if (r.missing.length) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn subtle";
      button.textContent = "复制缺图文件名 · "+r.missing.length;
      button.onclick = () => ui.copyClipboard(r.missing.join("\n"), "缺图文件名");
      output.append(button);
    }
  }
  async function run(apply=false, candidatesOnly=false) {
    const write = apply || candidatesOnly;
    if (!active() || !batch || (write && (store.busy || !report))) return;
    const token = ++version;
    const target = batch;
    const expected = report?.matched.map(m => [m.asset_id, m.filename, m.sha256]);
    check.disabled = accept.disabled = adopt.disabled = true;
    if (write) { pick.disabled = store.busy = true; }
    output.textContent = write ? "正在核对原件并归位…" : "正在核对编号和文件内容…";
    try {
      const response = await apiPostJson("/api/intake/numbered"+(write?"":"?include_state=0"), {
        manifest_path:target.intake_rel, expected_revision:target.handoff_revision,
        apply, candidates_only:candidatesOnly, expected_matches:write ? expected : undefined,
      }, {apply:write});
      if (!active() || token !== version) return;
      report = store.intakeReport = response.report;
      update();
      if (write) toast(report.adopted.length ? "已采用 "+report.adopted.length+" 张" :
        report.candidates.length ? "候选已就绪，未切换采用" : "本次没有导入，请重新核对。");
    } catch (err) {
      if (!active() || token !== version) return;
      report = store.intakeReport = null;
      update();
      output.textContent = err.message;
    } finally {
      if (write) { store.busy = pick.disabled = false; }
    }
  }
  function select(target, explicit = false) {
    batch = target;
    pick.value = batch?.intake_rel || "";
    ++version;
    report = store.intakeReport = null;
    update();
    if (batch && (explicit || relevant.includes(batch) || pinned === batch || batches.length === 1)) run();
  }
  pick.onchange = () => {
    store.intakeManifestPath = pick.value;
    select(batches.find(b => b.intake_rel === pick.value), true);
  };
  check.onclick = () => run();
  accept.onclick = () => run(false, true);
  adopt.onclick = async () => {
    const checked = report;
    if (!checked?.ready || !await inkConfirm("将更新本批 "+checked.matched.length+" 项采用图。已有候选和收件原件都会保留。","整批采用？","确认采用","取消")) return;
    if (active() && report === checked && !adopt.disabled) run(true);
  };
  select(batch);
}
