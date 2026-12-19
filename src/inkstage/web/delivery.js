import { syncSegmentedLiquidPills } from "/web/liquid_motion.js";

/* =========================================================
 * TAB 4: 导出与试玩（液态分段聚拢：视觉小说 / 批量交接 / 时间线）
 * ========================================================= */
export function createDelivery(ui) {
  const {
    store, $, esc, fmtBytes, mediaPathUrl, toast, apiGet,
    apiPostJson, ensureGroupOpenForTab, setContextTopbar, renderAll, openDrawer,
  } = ui;

  function renderHandoff() {
    const panel = $("local-handoff");
    if (!panel) return;
    const handoff = store.handoff;
    const job = handoff?.job;
    const status = !handoff ? "正在读取交接配置…" : !handoff.attached ? "已卸下" :
      !job ? "已挂接" : handoff.running ? handoff.actions[job.action] + "进行中" :
      handoff.actions[job.action] + (job.exit_code === 0 ? "已完成" : "失败，请查看日志");
    panel.innerHTML = '<h3>本地交接</h3><p class="muted-sm" role="status">' +
      (handoff ? esc(handoff.label) + " · " : "") + esc(status) + '</p>' +
      (handoff ? '<div class="row">' +
        (handoff.attached ? Object.entries(handoff.actions).map(([id, label]) =>
          '<button type="button" class="btn subtle" data-handoff="' + esc(id) + '"' +
          (handoff.running ? " disabled" : "") + '>' + esc(label) + '</button>').join("") : "") +
        '<button type="button" class="btn subtle" data-handoff="' + (handoff.attached ? "detach" : "attach") + '"' +
        (handoff.running ? " disabled" : "") + '>' + (handoff.attached ? "卸下" : "重新挂接") + '</button>' +
        (job ? '<a class="btn subtle" href="' + esc(mediaPathUrl(job.log)) + '" target="_blank" rel="noopener">查看日志</a>' : '') + '</div>' : "");
    panel.querySelectorAll("[data-handoff]").forEach(button => {
      button.onclick = async () => {
        panel.querySelectorAll("button").forEach(control => { control.disabled = true; });
        store.handoffPolling = true;
        try {
          const response = await apiPostJson("/api/handoff?include_state=0", { action: button.dataset.handoff });
          store.handoff = response.handoff;
        } catch (err) { toast(err.message, "error"); }
        finally { store.handoffPolling = false; renderHandoff(); }
      };
    });
  }

  async function pollHandoff() {
    if (!$("local-handoff") || store.handoffPolling || document.hidden) return;
    store.handoffPolling = true;
    try {
      const response = await apiGet("/api/handoff");
      if (JSON.stringify(response.handoff) !== JSON.stringify(store.handoff)) {
        store.handoff = response.handoff;
        renderHandoff();
      }
    } catch {}
    finally { store.handoffPolling = false; }
  }

  function storyboardProgress(chapters) {
    const rows = chapters.flatMap(ch => ch.screens.map(screen => ({
      chapter: ch, screen, missing: screen.missing_layers,
    })));
    const drafts = rows.filter(r => !r.screen.visual_ready);
    const total = rows.length;
    const count = type => rows.filter(r => r.screen.visual_stage === type).length;
    const metrics = [["成图", count("selected")], ["构图白模", count("base_ref")], ["待配图", count("empty")], ["过场", count("interlude")]];
    const layerCount = rows.filter(r => r.missing.length).length;
    const markup = '<section class="delivery-check">' +
      '<div class="between"><strong>画面检查 · ' + (total - drafts.length) + ' / ' + total + ' 幕就绪</strong>' +
      (drafts.length ? '<button class="btn subtle" id="first-draft" type="button">查看首个待补画面</button>' : '') + '</div>' +
      '<div class="film-progress" aria-hidden="true">' + rows.map(({ screen, missing }) =>
        '<i class="' + (missing.length ? "empty" : screen.visual_stage) + '"></i>').join("") + '</div>' +
      '<div class="row">' + metrics.map(([name, n]) => '<span>' + name + ' <b>' + n + '</b></span>').join("") +
      (layerCount ? '<span>' + layerCount + ' 幕有小像或叠加图待补</span>' : '') + '</div></section>';
    return { markup, first: drafts[0], total };
  }

  function renderExports() {
    const st = store.state;
    const root = $("tab-root");
    const renpyExports = st.exports.filter(e => e.kind === "renpy");
    const nleExports = st.exports.filter(e => e.kind === "nle");
    const handoffExports = st.exports.filter(e => e.kind === "handoff");

    setContextTopbar(
      "交付",
      "导出与试玩",
      renpyExports[0]?.preview_url
        ? '<a class="btn primary" href="' + esc(renpyExports[0].preview_url) + '" target="_blank" rel="noopener">打开最新离线试玩</a>'
        : '<button type="button" class="btn primary" id="top-btn-handoff-exp">+ 新建生图交接包</button>'
    );
    $("top-btn-handoff-exp")?.addEventListener("click", () => openDrawer("handoff-builder"));

    const progress = storyboardProgress(st.chapters);
    const sec = store.exportSection;
    let bodyHtml = "";

    if (sec === "handoff") {
      const total = handoffExports.reduce((sum, item) => sum + (item.size_bytes ?? 0), 0);
      const rows = handoffExports.map(item =>
        '<div class="export-item">' +
        '<div class="between"><strong>' + esc(item.name) + '</strong>' +
        '<button type="button" class="btn subtle" data-folder="' + esc(item.name) + '">文件位置</button>' +
        '<span class="pill">' + (item.asset_count || 0) + ' 项 · ' + (item.channel === "node" ? "节点参数" : "对话式") +
        (item.size_bytes != null ? ' · ' + fmtBytes(item.size_bytes) : '') + '</span></div>' +
        '<div class="row">' +
        (item.page_url ? '<a class="btn primary subtle" href="' + esc(item.page_url) + '" target="_blank" rel="noopener">打开交接页</a>' : '') +
        (item.intake_rel ? '<button type="button" class="btn subtle" data-open-intake="' + esc(item.intake_rel) + '">按单收件</button>' : '') +
        (item.intake_url ? '<a class="btn subtle" href="' + esc(item.intake_url) + '" target="_blank">intake.json</a>' : '') +
        (item.handoff_revision ?
          (item.production_key ? '<button type="button" class="btn subtle" data-auto-handoff>去自动编排</button>' :
            '<button type="button" class="btn subtle" data-update-handoff="' + esc(item.name) + '">更新本包</button>') +
          '<button type="button" class="btn subtle danger" data-delete-handoff="' + esc(item.name) + '">删除</button>' : '') +
        '</div>' + (item.manage_error ? '<p class="muted-sm">仅可查看 · ' + esc(item.manage_error) + '</p>' : '') +
        '</div>'
      ).join("");

      bodyHtml =
        '<section class="card stack">' +
        '<div class="between">' +
        '<div><h2>批量生图交接包</h2><p class="muted-sm">' + handoffExports.length + ' 个批次 · ' +
        (handoffExports.some(item => item.size_bytes == null) ? '已统计 ' : '共占用 ') + fmtBytes(total) + '</p></div>' +
        '<button type="button" class="btn primary" id="btn-export-new-handoff">+ 生成交接包</button>' +
        '</div>' +
        '<p class="muted-sm">更新本包会沿用原链接，替换提示词、参考图和收件单。仍在等旧图回传时，请另取批次名。</p>' +
        '<div class="export-list">' + (rows || '<p class="muted-sm">尚无批量生图交接包。</p>') + '</div>' +
        '</section>';
    } else if (sec === "nle") {
      const nleListHtml = nleExports.map(item => {
        const expanded = store.expandedExports.has(item.name);
        return '<div class="export-item">' +
          '<div class="between"><strong>' + esc(item.name) + '</strong>' +
        '<button type="button" class="btn subtle" data-folder="' + esc(item.name) + '">文件位置</button>' +
          '<span class="pill selected">' + item.clip_count + ' 片段 · ' + item.seconds + 's</span></div>' +
          '<div class="row">' +
          (item.fcpxml_url ? '<a class="btn primary subtle" href="' + esc(item.fcpxml_url) + '" download>FCPXML</a>' : '') +
          (item.edl_url ? '<a class="btn subtle" href="' + esc(item.edl_url) + '" download>EDL</a>' : '') +
          (item.roughcut_url ? '<button type="button" class="btn subtle" data-toggle-rc="' + esc(item.name) + '">' + (expanded ? "收起粗剪" : "试看粗剪") + '</button>' : '') +
          (item.roughcut_url ? '<a class="btn subtle" href="' + esc(item.roughcut_url) + '" download>下载 MP4</a>' : '') +
          '</div>' +
          (item.roughcut_url && expanded ? '<video controls playsinline preload="metadata" poster="' + esc(item.poster_url || "") + '" src="' + esc(item.roughcut_url) + '"></video>' : '') +
          '</div>';
      }).join("");

      bodyHtml =
        '<section class="card stack">' +
        '<div><h2>导出剪辑时间线 (NLE)</h2><p class="muted-sm">生成 Final Cut Pro XML、EDL 与可选粗剪 MP4，方便导入剪映 / 达芬奇 / Premiere。</p></div>' +
        '<form id="form-export-nle" class="stack" style="gap:.62rem">' +
        '<div class="form-2col">' +
        '<label class="field">长视频筹备单<select name="video_id">' +
        (st.videos.map(v => '<option value="' + esc(v.id) + '">' + esc(v.title) + '</option>').join("") || '<option value="">（尚无筹备单）</option>') +
        '</select></label>' +
        '<label class="field">导出包名（选填）<input name="name" pattern="[a-z0-9][a-z0-9_\\-]{0,63}" placeholder="pv-cut01"></label>' +
        '</div>' +
        '<div class="between">' +
        '<label class="check-chip"><input type="checkbox" name="build_roughcut" checked>同时合成粗剪 MP4</label>' +
        '<button type="submit" class="btn primary"' + (st.videos.length === 0 ? " disabled" : "") + '>导出时间线包</button>' +
        '</div></form>' +
        '<div class="export-list">' + (nleListHtml || '<p class="muted-sm">尚无 NLE 导出记录。</p>') + '</div>' +
        '</section>';
    } else {
      const renpyListHtml = renpyExports.map(item =>
        '<div class="export-item">' +
        '<div class="between"><strong>' + esc(item.name) + '</strong>' +
        '<button type="button" class="btn subtle" data-folder="' + esc(item.name) + '">文件位置</button>' +
        '<span class="pill selected">' + item.screen_count + ' 幕 · ' + (item.chapters?.length || 1) + ' 章' + (item.managed_game_dir ? ' · 托管模式' : '') + '</span></div>' +
        (item.fallback_screens?.length ? '<span class="muted-sm" style="color:var(--warn)">含 ' + item.fallback_screens.length + ' 幕待配图占位</span>' : '<span class="muted-sm">全部正式定稿画面</span>') +
        '<div class="row">' +
        (item.preview_url ? '<a class="btn primary subtle" href="' + esc(item.preview_url) + '" target="_blank" rel="noopener">新窗口离线试玩</a>' : '') +
        (item.archive_url ? '<a class="btn subtle" href="' + esc(item.archive_url) + '" download>下载 Ren’Py 工程 (.zip)</a>' : '') +
        (item.scene_url ? '<a class="btn subtle" href="' + esc(item.scene_url) + '" target="_blank">scene.json</a>' : '') +
        '</div></div>'
      ).join("");

      bodyHtml =
        '<section class="card stack">' +
        '<div><h2>视觉小说与 Ren’Py 导出</h2><p class="muted-sm">一次生成支持黑/柔白慢节奏转场的离线 <code>preview.html</code> 与可直接合入引擎的 <code>renpy-kit.zip</code>。</p></div>' +
        progress.markup +
        '<form id="form-export-renpy" class="stack" style="gap:.65rem">' +
        '<label class="field">导出包名（留空自动按时间戳命名）<input name="name" pattern="[a-z0-9][a-z0-9_\\-]{0,63}" placeholder="例如：ch01-alpha"></label>' +
        '<div class="row">' +
        '<label class="check-chip"><input type="checkbox" name="allow_fallback" checked>允许待配图分屏先用白模/占位图试玩</label>' +
        '<label class="check-chip"><input type="checkbox" name="managed">托管目录模式 (<code>game/inkstage_generated/</code>)</label>' +
        '</div>' +
        '<div><button type="submit" class="btn primary"' + (!progress.total ? " disabled" : "") + '>生成 Ren’Py 包与浏览器试玩</button></div>' +
        '</form>' +
        (st.has_handoff ? '<div id="local-handoff" class="stack"></div>' : '') +
        '<div class="export-list">' + (renpyListHtml || '<p class="muted-sm">尚无视觉小说导出包。</p>') + '</div>' +
        '</section>';
    }

    root.innerHTML =
      '<div class="stack" style="max-width:920px">' +
      '<div><div class="segmented" data-liquid-id="export-sec" role="group" aria-label="交付类型切换">' +
      '<button type="button" class="seg-btn" data-exp-sec="vn" aria-pressed="' + (sec === "vn") + '">视觉小说<span class="tab-extra">与试玩</span> (' + renpyExports.length + ')</button>' +
      '<button type="button" class="seg-btn" data-exp-sec="handoff" aria-pressed="' + (sec === "handoff") + '"><span class="tab-extra">批量生图</span>交接包 (' + handoffExports.length + ')</button>' +
      '<button type="button" class="seg-btn" data-exp-sec="nle" aria-pressed="' + (sec === "nle") + '"><span class="tab-extra">剪辑</span>时间线 (' + nleExports.length + ')</button>' +
      '</div></div>' +
      bodyHtml +
      '</div>';

    root.querySelectorAll("[data-folder]").forEach(btn => {
      btn.onclick = () => apiPostJson("/api/open-folder?include_state=0",
        {target:"batch",batch:btn.dataset.folder},{apply:false}).catch(err => toast(err.message,"error"));
    });
    root.querySelectorAll("[data-exp-sec]").forEach(btn => {
      btn.onclick = () => {
        store.exportSection = btn.dataset.expSec;
        renderExports();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
      };
    });

    renderHandoff();
    void pollHandoff();
    $("btn-export-new-handoff")?.addEventListener("click", () => openDrawer("handoff-builder"));
    root.querySelectorAll("[data-auto-handoff]").forEach(btn => {
      btn.onclick = () => openDrawer("production");
    });
    root.querySelectorAll("[data-update-handoff]").forEach(btn => {
      btn.onclick = () => openDrawer("handoff-builder", { batchName: btn.dataset.updateHandoff });
    });
    root.querySelectorAll("[data-delete-handoff]").forEach(btn => {
      btn.onclick = async () => {
        const item = handoffExports.find(e => e.name === btn.dataset.deleteHandoff);
        if (store.busy || !item?.handoff_revision) return;
        if (!await inkConfirm("永久删除交接包「" + item.name + "」（" + fmtBytes(item.size_bytes) + "）？\n\n" +
          "旧链接和收件单将失效，包内提示词与参考图副本将被删除。作品资产、收件箱和试玩包会保留。","删除交接包？","永久删除","取消",true)) return;
        store.busy = true;
        btn.disabled = true;
        try {
          const result = await apiPostJson("/api/export/handoff/delete", {
            name: item.name, expected_revision: item.handoff_revision,
          });
          toast("已删除「" + item.name + "」，清理了 " + fmtBytes(result.removed_bytes));
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; btn.disabled = false; }
      };
    });
    root.querySelectorAll("[data-open-intake]").forEach(btn => {
      btn.onclick = () => {
        store.intakeManifestPath = btn.dataset.openIntake;
        store.intakeReport = null;
        openDrawer("inbox");
      };
    });
    $("first-draft")?.addEventListener("click", () => {
      store.chapterId = progress.first.chapter.id;
      store.screenId = progress.first.screen.id;
      store.tab = "storyboard";
      ensureGroupOpenForTab(store.tab);
      renderAll();
      window.scrollTo(0, 0);
    });
    $("form-export-renpy")?.addEventListener("submit", async e => {
      e.preventDefault();
      const fd = new FormData(e.currentTarget);
      if (store.busy) return;
      if (progress.first && !fd.has("allow_fallback")) {
        toast("画面尚未就绪，请先补图或允许占位试玩。", "error");
        $("first-draft")?.focus();
        return;
      }
      if (e.submitter) e.submitter.disabled = true;
      store.busy = true;
      toast("正在生成 Ren’Py 工程包与慢节奏浏览器试玩…", "info");
      try {
        await apiPostJson("/api/export/renpy", {
          name: (fd.get("name") || "").toString().trim() || null,
          allow_fallback: fd.get("allow_fallback") === "on",
          managed: fd.get("managed") === "on",
        });
        toast("Ren’Py 工程包与浏览器试玩已导出。");
      } catch (err) { toast(err.message, "error"); }
      finally { store.busy = false; if (e.submitter) e.submitter.disabled = false; }
    });
    $("form-export-nle")?.addEventListener("submit", async e => {
      e.preventDefault();
      const fd = new FormData(e.currentTarget);
      const vid = (fd.get("video_id") || "").toString();
      if (!vid || store.busy) return;
      store.busy = true;
      toast("正在导出剪辑时间线…", "info");
      try {
        await apiPostJson("/api/export/nle", {
          video_id: vid,
          name: (fd.get("name") || "").toString().trim() || null,
          build_roughcut: fd.get("build_roughcut") === "on",
        });
        toast("剪辑时间线包已导出。");
      } catch (err) { toast(err.message, "error"); }
      finally { store.busy = false; }
    });
    root.querySelectorAll("[data-toggle-rc]").forEach(btn => {
      btn.onclick = () => {
        const n = btn.dataset.toggleRc;
        if (store.expandedExports.has(n)) store.expandedExports.delete(n);
        else store.expandedExports.add(n);
        renderExports();
      };
    });
  }

  return { renderExports, pollHandoff };
}
