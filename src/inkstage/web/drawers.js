import { syncSegmentedLiquidPills } from "/web/liquid_motion.js";

/* =========================================================
 * 右侧多功能抽屉（收件箱 / 原文 / 外观与设置 / 表单）
 * ========================================================= */
import { mountFileDrop } from "/web/file_drop.js";
import { productionDrawer } from "/web/production.js";
import { clipEditor } from "/web/clip_editor.js";

export function createDrawers(ui) {
  const {
    applyThemePreference, KIND_LABELS, store, $, esc, mediaPathUrl,
    fmtBytes, toast, copyClipboard, apiGet, apiPostJson, assetCategoryOf,
    setMobileMenu, ensureGroupOpenForTab, renderAll,
  } = ui;

  function openDrawer(kind, data = null) {
    if (!store.state) {
      toast("正在加载工作区状态，请稍候…", "info");
      return;
    }
    setMobileMenu(false);
    if (!store.drawer) store.drawerOpener = document.activeElement;
    store.drawer = kind;
    store.drawerData = data;
    $("drawer-backdrop").hidden = false;
    $("drawer").hidden = false;
    $("app-shell").inert = true;
    $("drawer-close").focus();
    $("drawer-body").textContent = "正在加载…";
    renderDrawerContent();
  }

  function closeDrawer() {
    const opener = store.drawerOpener;
    store.drawer = null;
    store.drawerData = null;
    store.drawerOpener = null;
    store.drawerLoad++;
    $("drawer-backdrop").hidden = true;
    $("drawer").hidden = true;
    $("drawer-body").replaceChildren();
    $("app-shell").inert = false;
    const nextFocus = opener?.isConnected ? opener : document.querySelector('.nav-tab[aria-current="page"]');
    nextFocus?.focus({ preventScroll: true });
  }

  // Compare on exit only, so pasting a long chapter needn't serialize it on every key.
  const initialFields = new WeakMap();
  const formValues = form => JSON.stringify([...new FormData(form)]);
  function hasDrawerDraft() {
    const form = $("drawer-body").querySelector("form");
    return !!form && initialFields.has(form) && formValues(form) !== initialFields.get(form);
  }

  async function dismissDrawer() {
    if (hasDrawerDraft() && !await inkConfirm("关闭面板将丢失当前草稿。","还有未保存的修改","放弃并关闭","继续编辑",true)) return;
    closeDrawer();
  }

  async function renderDrawerContent() {
    const load = ++store.drawerLoad;
    await fillDrawer(load);
    if (load !== store.drawerLoad) return;
    const kind = store.drawer;
    const story = ["manuscript", "production"].includes(kind);
    if (story || ["inbox", "handoff-builder"].includes(kind)) {
      mountFileDrop(ui, $("drawer-body"), story ? "manuscript" : "inbox", names => {
        if (kind === "handoff-builder" || hasDrawerDraft()) return;
        if (story) store.selectedManuscript = names[0];
        if (kind === "production") store.drawerData = names.length === 1 ? {source:names[0]} : null;
        renderDrawerContent();
      }, kind === "handoff-builder" ? "核验编号请到收件箱。" : "");
    }
    const form = $("drawer-body").querySelector("form");
    if (form && !["inbox-batch-form", "handoff-build-form"].includes(form.id)) {
      initialFields.set(form, formValues(form));
    }
  }

  async function fillDrawer(load) {
    const st = store.state;
    const titleEl = $("drawer-title");
    const subEl = $("drawer-subtitle");
    const body = $("drawer-body");

    if (store.drawer === "production") {
      titleEl.textContent = "自动编排";
      subEl.textContent = "按故事顺序拆分镜头，已有分镜和采用图保持不变。";
      productionDrawer(ui, { openDrawer, closeDrawer, hasDrawerDraft, load });
      return;
    }

    if (store.drawer === "directive") {
      const gd = st.global_directive || {};
      titleEl.textContent = "全片全局指令";
      subEl.textContent = "自动置顶于批量交接包最前方，并作为 ComfyUI 独立全局正/负向节点串联每镜";
      body.innerHTML =
        '<div class="stack">' +
        (gd.enabled
          ? '<div class="prompt-box">' +
            '<div class="between"><strong>一键快捷复制（直接发给渲染渠道）</strong><span class="pill selected">已生效</span></div>' +
            '<div class="row">' +
            '<button type="button" class="btn primary" id="dir-copy-flow">复制 Flow / 智能体全局指令</button>' +
            '<button type="button" class="btn" id="dir-copy-pos">复制 ComfyUI 全局正向</button>' +
            '<button type="button" class="btn" id="dir-copy-neg">复制 ComfyUI 全局负向</button>' +
            '</div></div>'
          : '<div class="prompt-box"><span class="muted-sm">当前项目尚未启用全局指令，可在下方填写保存，或由接入的 AI Agent 根据原文与你的画风偏好自动补全。</span></div>') +
        '<form id="directive-form" class="stack">' +
        '<label class="field">指令标题<input name="title" value="' + esc(gd.title || "全片全局画风与光影指令") + '"></label>' +
        '<label class="field">对话式注入前缀模板（支持 {instruction} 占位）<input name="flow_prefix" value="' + esc(gd.flow_prefix || "添加全局指令为——（{instruction}）") + '"></label>' +
        '<label class="field">对话式全局指令正文（Google Flow / Gemini / 即梦等）<textarea name="instruction" rows="8">' + esc(gd.instruction || "") + '</textarea></label>' +
        '<label class="field">ComfyUI / SD 全局正向画风节点（Global Style Positive）<textarea name="positive" rows="5">' + esc(gd.positive || "") + '</textarea></label>' +
        '<label class="field">ComfyUI / SD 全局负向约束节点（Global Style Negative）<textarea name="negative" rows="3">' + esc(gd.negative || "") + '</textarea></label>' +
        '<label class="field">创作者原始画风偏好备忘（可选）<textarea name="user_preference" rows="3">' + esc(gd.user_preference || "") + '</textarea></label>' +
        '<div class="row">' +
        '<button type="submit" class="btn primary">保存全局指令</button>' +
        '<button type="button" class="btn subtle" id="dir-open-handoff">生成交接包</button>' +
        '<button type="button" class="btn subtle danger" id="dir-clear"' + (st.project.global_directive ? "" : " hidden") + '>清空</button>' +
        '<span class="muted-sm" id="directive-status" role="status"></span>' +
        '</div></form></div>';

      $("dir-copy-flow")?.addEventListener("click", () => copyClipboard(gd.flow_command || gd.instruction || "", "全局指令"));
      $("dir-copy-pos")?.addEventListener("click", () => copyClipboard(gd.positive || "", "ComfyUI 全局正向"));
      $("dir-copy-neg")?.addEventListener("click", () => copyClipboard(gd.negative || "", "ComfyUI 全局负向"));
      const form = $("directive-form");
      const fields = () => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, v.trim()]));
      const initial = fields();
      const feedback = $("directive-status");
      const submit = form.querySelector('[type="submit"]');
      const proceed = $("dir-open-handoff");
      const clear = $("dir-clear");
      const changes = () => Object.fromEntries(Object.entries(fields()).filter(([k, v]) => v !== initial[k]));
      const dirty = () => Object.keys(changes()).length > 0;
      form.oninput = () => {
        feedback.textContent = dirty() ? "尚未保存" : "";
        submit.disabled = !dirty();
        proceed.textContent = dirty() ? "保存并去交接" : "生成交接包";
      };
      form.oninput();
      const save = async (reset, next) => {
        if (store.busy) return;
        const patch = reset ? { clear: true } : changes();
        if (!reset && !dirty()) {
          if (next) openDrawer("handoff-builder");
          return;
        }
        const keys = Object.keys(reset ? initial : patch);
        const expected_fields = Object.fromEntries(keys.map(k => [k, st.project.global_directive?.[k] ?? null]));
        feedback.textContent = "正在保存…";
        store.busy = true;
        for (const el of form.elements) el.disabled = true;
        try {
          const result = await apiPostJson("/api/directive", { ...patch, expected_fields });
          if (!result.project) throw new Error("服务未确认保存，请重启本地工作台后重试。");
          if (store.drawerLoad !== load) return;
          if (next) openDrawer("handoff-builder");
          else renderDrawerContent();
          toast(reset ? "已清空全局指令" : "全局指令已保存，新生成的交接包将使用此版本");
        } catch (err) {
          feedback.textContent = err.message;
          for (const el of form.elements) el.disabled = false;
          toast(err.message, "error");
        } finally { store.busy = false; }
      };
      form.onsubmit = e => { e.preventDefault(); save(false, false); };
      proceed.onclick = () => save(false, true);
      clear.onclick = async () => {
        if (await inkConfirm("将移除本项目的画风指令和偏好备忘。已导出的交接包保持原样。","清空全局指令？","清空","取消",true)) save(true, false);
      };
      return;
    }

    if (store.drawer === "candidate-note") {
      const { assetId, candidate } = store.drawerData;
      titleEl.textContent = "候选图备注";
      subEl.textContent = candidate.id + " · " + candidate.original_name;
      body.innerHTML = '<form id="candidate-note-form" class="stack">' +
        '<label class="field">备注<textarea name="note" rows="5" maxlength="2000">' + esc(candidate.note || "") + '</textarea></label>' +
        '<button class="btn primary" type="submit">保存备注</button></form>';
      $("candidate-note-form").onsubmit = async e => {
        e.preventDefault();
        const note = e.currentTarget.elements.note.value;
        const button = e.submitter;
        if (button) button.disabled = true;
        try {
          await apiPostJson("/api/assets/" + encodeURIComponent(assetId) + "/candidates/" + encodeURIComponent(candidate.id), { note });
          closeDrawer();
          toast("候选图备注已保存");
        } catch (err) { toast(err.message, "error"); }
        finally { if (button) button.disabled = false; }
      };
      return;
    }

    if (store.drawer === "handoff-builder") {
      titleEl.textContent = "生成批量生图交接包";
      subEl.textContent = "输出渠道中立的离线交接页 (handoff.html) 与编号收件清单 (intake.json)";
      const availableBatches = () => store.state.exports.filter(e => e.kind === "handoff" && e.handoff_revision);
      let batches = availableBatches();
      const original = batches.find(e => e.name === store.drawerData?.batchName);
      const originalIds = new Set(original?.asset_ids);
      const pool = st.assets.filter(a => a.kind !== "style_anchor" || originalIds.has(a.id));
      const pendingSet = new Set(pool.filter(a => !a.selected_candidate_id &&
        !a.candidates.some(c => c.url && !c.archived) &&
        (["portrait","diff"].includes(a.kind) || (a.character_ids || []).every(id => pool.some(p => p.id === id && p.selected_url)))
      ).map(a => a.id));
      const waiting = new Set(pool.filter(a => a.composed_prompt?.waiting_for).map(a => a.id));
      const defaultChecked = new Set([...pendingSet].filter(id => !waiting.has(id)));
      const parentId = store.drawerData?.parentId;
      const diffs = pool.filter(a => a.kind === "diff");
      const parents = new Map(pool.map(a => [a.id, a]));
      const choices = new Map();
      for (const diff of diffs) {
        const parent = parents.get(diff.parent_asset_id);
        const usable = parent?.candidates.filter(c => c.url && !c.archived);
        if (usable?.length) choices.set(parent.id, usable);
      }
      const available = diffs.filter(a => !a.selected_candidate_id && choices.has(a.parent_asset_id));
      const initialChecked = store.drawerData?.singleId ? new Set([store.drawerData.singleId])
        : parentId ? new Set(diffs.filter(a => a.parent_asset_id === parentId).map(a => a.id))
        : original ? originalIds : defaultChecked;
      const versionRows = Array.from(choices, ([id, versions]) => {
        const parent = parents.get(id);
        const picked = (parentId === id ? store.drawerData.candidateId : original?.trial_parents?.[id]) || parent.selected_candidate_id;
        return '<div class="version-row" data-parent="' + esc(id) + '" hidden><img alt="">' +
          '<label class="field">' + esc(parent.title) + '<select aria-label="母图版本 ' + esc(id) + '">' +
          (!parent.selected_url ? '<option value="">等待定稿</option>' : '') +
          versions.map(c => '<option value="' + esc(c.id) + '"' + (picked === c.id ? " selected" : "") + '>' +
            esc(c.id + (c.is_selected ? " · 已采用" : " · 候选试作")) + '</option>').join("") +
          '</select></label></div>';
      }).join("");

      body.innerHTML =
        '<form id="handoff-build-form" class="stack">' +
        '<div class="form-2col">' +
        '<label class="field">批次名称（选填）<input name="name" pattern="[a-z0-9][a-z0-9_\\-]{0,63}" placeholder="例如：ch01-batch-01"></label>' +
        '<label class="field">默认提示词格式<select name="channel">' +
        '<option value="conversational">对话式（Flow / Gemini / 即梦等）</option>' +
        '<option value="node">参数与节点（ComfyUI / SD / Flux）</option>' +
        '</select></label></div>' +
        '<div class="batch-actions"><div class="between"><strong id="selection-count" role="status"></strong>' +
        '<button type="submit" class="btn primary">生成交接包</button></div>' +
        '<p class="muted-sm" id="batch-destination" aria-live="polite"></p>' +
        (available.length ? '<button type="button" class="btn subtle" id="ho-pick-trial">做衍生图 · ' +
          available.length + ' 项有母图或候选</button>' : '') +
        '<p class="muted-sm" id="variant-summary" hidden></p>' +
        '<div class="between">' +
        '<div class="row" style="gap:.3rem">' +
        '<button type="button" class="btn subtle" id="ho-pick-char">仅人物</button>' +
        (pool.some(a => a.kind === "portrait") ? '<button type="button" class="btn subtle" id="ho-pick-portrait">对白半身像</button>' : '') +
        '<button type="button" class="btn subtle" id="ho-pick-prop">仅物品</button>' +
        '<button type="button" class="btn subtle" id="ho-pick-scene">仅母图 CG</button>' +
        '<button type="button" class="btn subtle" id="ho-pick-diff">定稿衍生</button>' +
        '<button type="button" class="btn subtle" id="ho-pick-pending">可开画 (' + defaultChecked.size + ')</button>' +
        '<button type="button" class="btn subtle" id="ho-pick-all">全选</button>' +
        '<button type="button" class="btn subtle" id="ho-pick-none">清除</button>' +
        '</div></div><div id="handoff-build-result"></div></div>' +
        '<div id="version-rows">' + versionRows + '</div>' +
        '<div class="stack" style="gap:.42rem">' +
        (pool.length
          ? [
              { sec: "style", title: "画风参考", items: pool.filter(a => a.kind === "style_anchor") },
              { sec: "character", title: "人物设定区", items: pool.filter(a => a.kind === "character") },
              { sec: "portrait", title: "对白半身像 · 4:5 单人", items: pool.filter(a => a.kind === "portrait") },
              { sec: "prop", title: "物品 / 道具区", items: pool.filter(a => a.kind === "prop") },
              { sec: "scene", title: "剧情母图 CG / 场景区", items: pool.filter(a => a.kind === "cg" || a.kind === "bg") },
              { sec: "diff", title: "局部差分区", items: pool.filter(a => a.kind === "diff") },
            ].filter(g => g.items.length).map(g =>
              '<div class="scene-divider">' + g.title + ' (' + g.items.length + ')</div>' +
              g.items.map(a =>
                '<label class="inbox-card"><div class="thumb-mini">' +
                (a.active_thumb_url ? '<img loading="lazy" decoding="async" src="' + esc(a.active_thumb_url) + '" alt="">' : '<span>待图</span>') +
                '</div><div><div class="row"><input type="checkbox" name="asset_ids" data-sec="' + g.sec + '" value="' + esc(a.id) + '"' + (initialChecked.has(a.id) ? " checked" : "") + '>' +
                '<strong>' + esc(a.title) + '</strong></div>' +
                '<span class="muted-sm"><code>' + esc(a.id) + '</code> · ' + (a.kind === "diff" && choices.has(a.parent_asset_id) && waiting.has(a.id) ? '可用候选试作' : waiting.has(a.id) ? '待采用 ' + esc(a.composed_prompt.waiting_for) : (a.selected_candidate_id ? '已采用' : '待画')) + '</span></div></label>'
              ).join("")
            ).join("")
          : '<p class="muted-sm">暂无可交接资产。</p>') +
        '</div>' +
        '</form>';

      const batchForm = $("handoff-build-form");
      const boxes = [...batchForm.querySelectorAll('input[name="asset_ids"]')];
      const nameInput = batchForm.elements.namedItem("name");
      const channelInput = batchForm.elements.namedItem("channel");
      if (original) {
        nameInput.value = original.name;
        channelInput.value = original.channel;
      }
      const destination = ids => {
        const name = nameInput.value.trim();
        if (name) return batches.find(b => b.name === name);
        // Reuse the newest equivalent batch, regardless of checkbox order.
        return batches.find(b => b.channel === channelInput.value && b.asset_count === ids.size &&
          b.asset_ids.every(id => ids.has(id)));
      };
      const rows = [...batchForm.querySelectorAll("[data-parent]")];
      const pickedVersions = () => Object.fromEntries(rows.filter(row =>
          !row.hidden && row.querySelector("select").value &&
          row.querySelector("select").value !== parents.get(row.dataset.parent)?.selected_candidate_id)
        .map(row => [row.dataset.parent, row.querySelector("select").value]));
      const summarize = () => {
        const ids = new Set(boxes.filter(cb => cb.checked).map(cb => cb.value));
        const selectedDiffs = diffs.filter(a => ids.has(a.id));
        for (const row of rows) {
          const pid = row.dataset.parent;
          row.hidden = !selectedDiffs.some(a => a.parent_asset_id === pid);
          if (row.hidden) continue;
          const version = choices.get(pid).find(c => c.id === row.querySelector("select").value);
          const img = row.querySelector("img");
          img.hidden = !version;
          if (version) img.src = version.thumb_url || version.url;
        }
        const versions = pickedVersions();
        const active = selectedDiffs.filter(a => versions[a.parent_asset_id] || parents.get(a.parent_asset_id)?.selected_url);
        const trials = active.filter(a => versions[a.parent_asset_id]);
        const hint = $("variant-summary");
        hint.hidden = !selectedDiffs.length;
        hint.textContent = "衍生 " + selectedDiffs.length + " 项 · 试作 " + trials.length + " · 定稿母图 " +
          (active.length - trials.length) + " · 待母图 " + (selectedDiffs.length - active.length) +
          "。下方可更换版本，试作不会切换采用。";
        const target = destination(ids);
        $("selection-count").textContent = "已选 " + ids.size + " / " + pool.length + " 项";
        const submit = batchForm.querySelector('[type="submit"]');
        submit.disabled = !ids.size;
        submit.textContent = target ? "更新交接包" : "生成交接包";
        $("batch-destination").textContent = target
          ? "将替换「" + target.name + "」的 " + target.asset_count + " 项。要保留旧版，请填写新批次名。"
          : "新建批次。名称留空时，相同资产和格式将优先更新最近一包。";
      };
      const pick = test => {
        for (const cb of boxes) cb.checked = test(cb);
        summarize();
      };
      for (const [id, sec] of Object.entries({ char: "character", prop: "prop", scene: "scene", diff: "diff" })) {
        $("ho-pick-" + id).onclick = () => pick(cb => cb.dataset.sec === sec && defaultChecked.has(cb.value));
        $("ho-pick-" + id).title = "仅勾选该分区中可开画的项目";
      }
      $("ho-pick-portrait")?.addEventListener("click", () => pick(cb => cb.dataset.sec === "portrait" && defaultChecked.has(cb.value)));
      $("ho-pick-trial")?.addEventListener("click", () => {
        for (const row of rows) {
          const select = row.querySelector("select");
          if (!select.value) select.value = choices.get(row.dataset.parent).at(-1).id;
        }
        pick(cb => available.some(a => a.id === cb.value));
      });
      $("ho-pick-diff").disabled = !diffs.some(a => defaultChecked.has(a.id));
      $("ho-pick-pending").onclick = () => pick(cb => defaultChecked.has(cb.value));
      $("ho-pick-all").onclick = () => pick(() => true);
      $("ho-pick-none").onclick = () => pick(() => false);
      batchForm.oninput = summarize;
      summarize();
      batchForm.onsubmit = async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const ids = fd.getAll("asset_ids").map(v => v.toString());
        if (!ids.length) { toast("请至少勾选一项资产", "error"); return; }
        const target = destination(new Set(ids));
        if (target && !await inkConfirm("更新「" + target.name + "」？原包 " + target.asset_count + " 项将替换为 " + ids.length +
          " 项。\n\n旧提示词、参考图副本和收件单会被替换。仍要按旧单收件时，请取消并填写新批次名。","替换原交接包？","更新交接包","取消")) return;
        const btn = e.submitter;
        if (btn) btn.disabled = true;
        batchForm.inert = true;
        try {
          const res = await apiPostJson("/api/export/handoff", {
            asset_ids: ids,
            trial_parents: pickedVersions(),
            name: target?.name || nameInput.value.trim() || null,
            replace: Boolean(target),
            expected_revision: target?.handoff_revision,
            channel: (fd.get("channel") || "conversational").toString(),
          });
          const exp = res.export;
          const pageUrl = mediaPathUrl(exp.export_dir + "/" + exp.page);
          store.intakeManifestPath = exp.export_dir + "/" + exp.intake;
          store.intakeReport = null;
          if (load !== store.drawerLoad) return;
          $("handoff-build-result").innerHTML =
            '<div class="intake-box"><strong>已生成批次：' + esc(exp.name) + '（' + exp.asset_count + ' 项）</strong>' +
            '<div class="row">' +
            '<a class="btn primary" href="' + esc(pageUrl) + '" target="_blank" rel="noopener">立即打开离线交接页</a>' +
            '<button type="button" class="btn subtle" id="ho-go-inbox">去收件箱按单核验</button>' +
            '</div></div>';
          $("ho-go-inbox")?.addEventListener("click", () => openDrawer("inbox"));
          toast(target ? "已更新原交接包，请重新打开交接页。" : "批量生图交接包已生成");
          // Refresh the matching version for subsequent submissions in this drawer.
          batches = availableBatches();
          summarize();
        } catch (err) { toast(err.message, "error"); }
        finally { batchForm.inert = false; if (btn) btn.disabled = false; }
      };
      return;
    }

    if (store.drawer === "inbox") {
      titleEl.textContent = "收件箱";
      subEl.textContent = "按交接单编号一键校验归位，或手动批量导入候选图";
      const images = st.inbox.filter(i => i.kind === "image");
      const others = st.inbox.filter(i => i.kind !== "image");
      const targetId = store.drawerData?.targetAssetId || store.assetId || st.assets[0]?.id || "";
      const handoffExports = st.exports.filter(e => e.kind === "handoff" && e.intake_rel);
      if (!store.intakeManifestPath && handoffExports.length) {
        store.intakeManifestPath = handoffExports[0].intake_rel;
      }

      const rep = store.intakeReport;
      const reportHtml = rep
        ? '<div class="intake-report">' +
          '<div><strong>校验结果：</strong>' + (rep.ready ? '<span class="pill selected">✓ 全部就绪（' + rep.matched.length + ' 张）</span>' : '<span class="pill base_ref">尚有待处理项</span>') + '</div>' +
          (rep.matched.length ? '<div class="muted-sm">已匹配：' + rep.matched.map(m => esc(m.asset_id + " ← " + m.filename)).join("、") + '</div>' : '') +
          (rep.misnamed?.length ? '<div>文件名待改：' + rep.misnamed.map(m => esc(m.file + " → " + m.expected)).join("、") + '</div>' : '') +
          (rep.missing.length ? '<div style="color:var(--danger)">缺图：' + rep.missing.map(esc).join("、") + '</div>' : '') +
          (rep.duplicates.length ? '<div style="color:var(--danger)">重名冲突：' + rep.duplicates.map(d => esc(d.asset_id + "(" + d.files.join("/") + ")")).join("；") + '</div>' : '') +
          (rep.unchanged.length ? '<div style="color:var(--warn)">仍是上一轮旧图：' + rep.unchanged.map(u => esc(u.file)).join("、") + '</div>' : '') +
          (rep.invalid.length ? '<div style="color:var(--danger)">待处理：' + rep.invalid.map(i => esc(i.file + ": " + i.error)).join("；") + '</div>' : '') +
          (rep.candidate_only_ids?.length ? '<div class="muted-sm">多版本或母图待核对，仅可收为候选 · ' + rep.candidate_only_ids.map(esc).join("、") + '</div>' : '') +
          (rep.candidates?.length ? '<div style="color:var(--ok)">已归入候选，未切换采用。' + rep.candidates.map(a => esc(a.asset_id + "/" + a.candidate_id)).join("、") + '</div>' : '') +
          (rep.adopted?.length ? '<div style="color:var(--ok)">已整批导入并采用：' + rep.adopted.map(a => esc(a.asset_id + "/" + a.candidate_id)).join("、") + '</div>' : '') +
          '</div>'
        : '';

      const intakeSectionHtml = handoffExports.length
        ? '<div class="intake-box">' +
          '<div class="between"><strong>按交接清单（编号）校验收件</strong><button type="button" class="btn subtle" id="btn-inbox-new-handoff">+ 新建交接包</button></div>' +
          '<label class="field">选择交接批次<select id="intake-manifest-select">' +
          handoffExports.map(e => '<option value="' + esc(e.intake_rel) + '"' + (e.intake_rel === store.intakeManifestPath ? " selected" : "") + '>' + esc(e.name + " (" + (e.asset_count || 0) + " 张)") + '</option>').join("") +
          '</select></label>' +
          '<div class="row">' +
          '<button type="button" class="btn subtle" id="btn-intake-check">先校验收件箱</button>' +
          '<button type="button" class="btn primary" id="btn-intake-candidates">仅收匹配项为候选</button>' +
          '<button type="button" class="btn subtle" id="btn-intake-apply">全部到齐后采用</button>' +
          '</div><p class="muted-sm">分批回图可先收候选。缺图、重名和已过期项跳过，已有相同图片自动复用。</p>' + reportHtml + '</div>'
        : '<div class="intake-box"><div class="between"><span class="muted-sm">需要按资产编号自动核验多张成图？</span>' +
          '<button type="button" class="btn subtle" id="btn-inbox-new-handoff">+ 生成批量交接包</button></div></div>';

      body.innerHTML =
        intakeSectionHtml +
        (images.length
          ? '<form id="inbox-batch-form" class="stack">' +
            '<label class="field">手动归位到指定资产<select name="asset_id">' +
            st.assets.map(a => '<option value="' + esc(a.id) + '"' + (a.id === targetId ? " selected" : "") + '>' + esc("[" + (KIND_LABELS[a.kind] || a.kind) + "] " + a.title) + '</option>').join("") +
            '</select></label>' +
            '<div class="stack" style="gap:.45rem">' +
            images.map(item =>
              '<label class="inbox-card"><div class="thumb-mini"><img loading="lazy" decoding="async" src="' + esc(item.url) + '" alt=""></div>' +
              '<div><div class="row"><input type="checkbox" name="files" value="' + esc(item.name) + '"><strong>' + esc(item.name) + '</strong></div>' +
              '<span class="muted-sm">' + fmtBytes(item.bytes) + '</span></div></label>'
            ).join("") +
            '</div>' +
            '<div class="row">' +
            '<label class="check-chip"><input type="checkbox" name="select_latest">采用最后一张所选图</label>' +
            '<label class="check-chip"><input type="checkbox" name="move">归位后移出 inbox</label>' +
            '</div>' +
            '<button type="submit" class="btn primary">批量归位所选图片</button></form>'
          : '<p class="muted-sm">收件箱中暂无待归位图片。可将生成的图片或视频放入项目 <code>inbox/</code> 目录。</p>') +
        (others.length
          ? '<div class="stack" style="margin-top:.6rem"><strong>视频 / 音频文件</strong>' +
            others.map(o => '<div class="pill">' + esc(o.kind.toUpperCase() + " · " + o.name + " · " + fmtBytes(o.bytes)) + '</div>').join("") +
            '</div>'
          : '');

      $("btn-inbox-new-handoff")?.addEventListener("click", () => openDrawer("handoff-builder"));
      $("intake-manifest-select")?.addEventListener("change", e => {
        store.intakeManifestPath = e.target.value;
        store.intakeReport = null;
        renderDrawerContent();
      });
      const runIntake = async (apply, candidatesOnly = false) => {
        const mpath = $("intake-manifest-select")?.value || store.intakeManifestPath;
        if (!mpath || store.busy) return;
        const controls = [$("btn-intake-candidates"), $("btn-intake-check"), $("btn-intake-apply"), $("intake-manifest-select")];
        controls.forEach(el => { el.disabled = true; });
        store.busy = true;
        try {
          const batch = handoffExports.find(item => item.intake_rel === mpath);
          const res = await apiPostJson("/api/intake/numbered", {
            manifest_path: mpath, apply, candidates_only: candidatesOnly, expected_revision: batch?.handoff_revision,
          });
          if (store.drawerLoad !== load) return;
          store.intakeReport = res.report;
          if (candidatesOnly) toast("已归入候选 " + res.report.candidates.length + " 张，未切换采用。");
          else if (apply && res.report.ready) toast("整批 " + res.report.adopted.length + " 张成图已校验归位并采用！");
          else if (apply) toast("还有未通过的项目，请核对报告。未切换采用。", "error");
          else toast(res.report.ready ? "收件箱校验通过，可一键导入采用" : "校验完成，请查看清单", res.report.ready ? "ok" : "info");
          renderDrawerContent();
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; controls.forEach(el => { el.disabled = false; }); }
      };
      $("btn-intake-check")?.addEventListener("click", () => runIntake(false));
      $("btn-intake-candidates")?.addEventListener("click", () => runIntake(false, true));
      $("btn-intake-apply")?.addEventListener("click", () => runIntake(true));

      $("inbox-batch-form")?.addEventListener("submit", async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const aid = (fd.get("asset_id") || "").toString();
        const files = fd.getAll("files").map(v => v.toString());
        if (!aid || !files.length) { toast("请至少勾选一张图片", "error"); return; }
        store.busy = true;
        try {
          await apiPostJson("/api/assets/" + encodeURIComponent(aid) + "/candidates", {
            inbox_files: files,
            select_latest: fd.get("select_latest") === "on",
            move: fd.get("move") === "on",
          });
          toast("已批量归位 " + files.length + " 张候选图！");
          closeDrawer();
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; }
      });
      return;
    }

    if (store.drawer === "manuscript") {
      titleEl.textContent = "小说原文 (manuscript/)";
      subEl.textContent = "保存原文后，可在「自动编排」里生成分镜和待渲染清单";
      const list = st.manuscripts;
      const chosen = store.selectedManuscript && list.some(m => m.name === store.selectedManuscript)
        ? store.selectedManuscript : list[0]?.name || null;
      store.selectedManuscript = chosen;

      let contentText = "";
      if (chosen) {
        if (store.manuscriptCache.has(chosen)) {
          contentText = store.manuscriptCache.get(chosen);
        } else {
          try {
            const r = await apiGet("/api/manuscripts/" + encodeURIComponent(chosen));
            contentText = r.content;
            store.manuscriptCache.set(chosen, contentText);
          } catch { contentText = "（读取失败）"; }
        }
      }
      if (load !== store.drawerLoad) return;

      body.innerHTML =
        (list.length
          ? '<div class="row"><button type="button" class="btn primary" id="ms-prepare">编排本篇</button><select id="ms-select" style="flex:1">' +
            list.map(m => '<option value="' + esc(m.name) + '"' + (m.name === chosen ? " selected" : "") + '>' + esc(m.name + " (" + m.chars + " 字)") + '</option>').join("") +
            '</select></div><div class="manuscript-viewer">' + esc(contentText) + '</div>'
          : '<p class="muted-sm">还没有放入小说原文文件。</p>') +
        '<form id="ms-add-form" class="stack" style="border-top:1px solid var(--line);padding-top:.85rem">' +
        '<strong>粘贴 / 新建一篇原文</strong>' +
        '<label class="field">文件名（.md 或 .txt）<input name="name" required placeholder="例如：02_chapter_two.md"></label>' +
        '<label class="field">正文内容<textarea name="content" rows="6" required placeholder="粘贴小说原文片段…"></textarea></label>' +
        '<button type="submit" class="btn primary">保存至 manuscript/</button></form>';

      $("ms-prepare")?.addEventListener("click", async () => {
        if (!hasDrawerDraft() || await inkConfirm("下方的原文尚未保存。","离开原稿？","放弃并离开","继续编辑",true)) openDrawer("production", { source: chosen });
      });
      $("ms-select")?.addEventListener("change", async e => {
        if (hasDrawerDraft() && !await inkConfirm("切换会放弃下方尚未保存的内容。","切换原稿？","放弃并切换","继续编辑",true)) {
          e.target.value = chosen;
          return;
        }
        store.selectedManuscript = e.target.value;
        renderDrawerContent();
      });
      $("ms-add-form").onsubmit = async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const name = (fd.get("name") || "").toString().trim();
        const content = (fd.get("content") || "").toString();
        try {
          await apiPostJson("/api/manuscripts", { name, content });
          store.manuscriptCache.set(name, content);
          store.selectedManuscript = name;
          toast("原文已保存至 manuscript/" + name);
          renderDrawerContent();
        } catch (err) { toast(err.message, "error"); }
      };
      return;
    }

    if (store.drawer === "settings") {
      titleEl.textContent = "外观与项目设置";
      subEl.textContent = st.workspace_dir;
      const p = st.project;
      const br = st.bridges;
      const styleAnchors = st.assets.filter(a => a.kind === "style_anchor");
      body.innerHTML =
        '<div class="intake-box">' +
        '<div class="between"><strong>外观主题（Apple Liquid Glass × Material 3）</strong></div>' +
        '<div class="segmented" data-liquid-id="theme-picker" role="group" aria-label="界面风格">' +
        '<button type="button" class="seg-btn" data-theme-pick="ios" aria-pressed="' + (store.theme === "ios") + '">清透玻璃 · 浅色</button>' +
        '<button type="button" class="seg-btn" data-theme-pick="ios-dark" aria-pressed="' + (store.theme === "ios-dark") + '">液态暗室 · 深色</button>' +
        '<button type="button" class="seg-btn" data-theme-pick="studio" aria-pressed="' + (store.theme === "studio") + '">经典画室</button>' +
        '</div>' +
          '<span class="muted-sm">按 / 搜索当前列表，← 和 → 切幕，H 隐藏对白，Ctrl + S 保存本幕。</span>' +
        '</div>' +
        '<div class="stack" style="gap:.45rem">' +
        '<strong>本机可选工具桥探测</strong>' +
        '<div class="row">' +
        '<span class="pill ' + (br.ffmpeg ? "selected" : "base_ref") + '">FFmpeg: ' + (br.ffmpeg ? "已就绪" : "未检测到") + '</span>' +
        '<span class="pill ' + (br.blender.available ? "selected" : "empty") + '">Blender: ' + (br.blender.available ? "已连接" : "可选未安装") + '</span>' +
        '<span class="pill ' + (br.comfyui.available ? "selected" : "empty") + '">ComfyUI: ' + (br.comfyui.available ? ("已探测 (" + br.comfyui.mode + ")") : "未启动/未配置") + '</span>' +
        '</div></div>' +
        '<form id="settings-form" class="stack">' +
        '<label class="field">作品标题<input name="title" value="' + esc(p.title) + '" required></label>' +
        '<div class="form-2col">' +
        '<label class="field">画幅宽度 (px)<input name="w" type="number" step="2" min="64" value="' + p.canvas[0] + '"></label>' +
        '<label class="field">画幅高度 (px)<input name="h" type="number" step="2" min="64" value="' + p.canvas[1] + '"></label>' +
        '</div>' +
        '<div class="form-2col">' +
        '<label class="field">基准帧率 (fps)<input name="fps" type="number" min="1" max="120" value="' + p.fps + '"></label>' +
        '<label class="field">底部对话框占比 (0.1–0.5)<input name="ratio" type="number" step="0.01" min="0.05" max="0.55" value="' + p.dialogue_box_ratio + '"></label>' +
        '</div>' +
        '<label class="field">全作默认画风锚点<select name="default_style_anchor">' +
        '<option value="">（仅使用下方文字画风）</option>' +
        styleAnchors.map(a => '<option value="' + esc(a.id) + '"' + (a.id === p.default_style_anchor ? " selected" : "") + '>' + esc(a.title) + '</option>').join("") +
        '</select></label>' +
        '<label class="field">默认全作画风文字描述<textarea name="default_style_prompt" rows="3">' + esc(p.default_style_prompt) + '</textarea></label>' +
        '<button type="submit" class="btn primary">保存项目配置</button></form>' +
        '<div class="stack" style="border-top:1px solid var(--line);padding-top:.8rem">' +
        '<strong>项目自检 (Doctor)</strong>' +
        (st.doctor.issues.length ? st.doctor.issues.map(x => '<div class="pill base_ref">问题: ' + esc(x) + '</div>').join("") : '<span class="pill selected">✓ 无阻断性配置错误</span>') +
        st.doctor.warnings.map(x => '<div class="muted-sm">• ' + esc(x) + '</div>').join("") +
        '</div>';

      requestAnimationFrame(() => syncSegmentedLiquidPills(body, { animate: false }));

      body.querySelectorAll("[data-theme-pick]").forEach(btn => {
        btn.onclick = () => {
          store.theme = applyThemePreference(btn.dataset.themePick);
          body.querySelectorAll("[data-theme-pick]").forEach(b => b.setAttribute("aria-pressed", String(b === btn)));
          requestAnimationFrame(() => syncSegmentedLiquidPills(body, { animate: true }));
          const names = { ios: "清透玻璃 · 浅色", "ios-dark": "液态暗室 · 深色", studio: "经典画室" };
          toast("已切换为 " + (names[store.theme] || store.theme));
        };
      });
      $("settings-form").onsubmit = async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        try {
          const values = {
            title: (fd.get("title") || "").toString().trim(),
            canvas: [Number(fd.get("w")), Number(fd.get("h"))],
            fps: Number(fd.get("fps")),
            dialogue_box_ratio: Number(fd.get("ratio")),
            default_style_anchor: (fd.get("default_style_anchor") || "").toString() || null,
            default_style_prompt: (fd.get("default_style_prompt") || "").toString(),
          };
          const changes = Object.fromEntries(Object.entries(values).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(p[k])));
          const expected_fields = Object.fromEntries(Object.keys(changes).map(k => [k, p[k]]));
          await apiPostJson("/api/project/config", { ...changes, expected_fields });
          toast("项目配置已更新");
          closeDrawer();
        } catch (err) { toast(err.message, "error"); }
      };
      return;
    }

    if (store.drawer === "md-editor") {
      const cid = store.drawerData?.chapterId;
      titleEl.textContent = cid ? ("Markdown 分屏编辑 · " + cid) : "导入 Markdown 分屏剧本";
      subEl.textContent = "支持 ## s001 | asset: cg-xxx | kind: cg | transition: fade_black 语法";
      let mdInit = "# 新章节标题\n\n## s001 | transition: fade_black\n地节四年，秋。\n\n## s002 | asset: bg-new-scene | kind: bg | transition: slow_dissolve\n> 构图张力：写下这幕的环境与情绪氛围\n旁白文字。\n";
      let revision = null;
      if (cid) {
        try {
          const res = await apiGet("/api/chapters/" + encodeURIComponent(cid) + "/markdown");
          mdInit = res.markdown;
          revision = res.revision;
        } catch (err) {
          if (load === store.drawerLoad) body.textContent = err.message;
          return;
        }
      }
      if (load !== store.drawerLoad) return;
      const chapterIds = new Set(st.chapters.map(ch => ch.id));
      let chapterNumber = chapterIds.size + 1;
      const nextChapterId = () => "chapter-" + String(chapterNumber).padStart(2, "0");
      while (chapterIds.has(nextChapterId())) chapterNumber++;
      body.innerHTML =
        '<form id="md-import-form" class="stack">' +
        '<label class="field">章节 ID（小写英文与连字符）<input name="id" value="' + esc(cid || nextChapterId()) + '" required pattern="[a-z0-9][a-z0-9_\\-]{0,63}"></label>' +
        '<label class="field">Markdown 分屏剧本<textarea name="markdown" rows="16" style="font-family:Consolas,monospace;font-size:.84rem">' + esc(mdInit) + '</textarea></label>' +
        '<label class="check-chip"><input type="checkbox" name="auto_create_assets" checked>自动为剧本中出现的新 asset ID 创建待画资产槽位</label>' +
        '<button type="submit" class="btn primary">保存并同步故事板</button></form>';

      $("md-import-form").onsubmit = async e => {
        e.preventDefault();
        if (store.busy) return;
        const fd = new FormData(e.currentTarget);
        const nextId = (fd.get("id") || "").toString().trim();
        if (cid === nextId && [...store.screenDrafts.keys()].some(k => k.startsWith(cid + ":"))) {
          toast("本章还有未保存的分幕草稿，请先保存或放弃草稿。", "error");
          return;
        }
        try {
          const res = await apiPostJson("/api/chapters", {
            id: nextId,
            markdown: (fd.get("markdown") || "").toString(),
            auto_create_assets: fd.get("auto_create_assets") === "on",
            expected_revision: nextId === cid ? revision : null,
            require_new: nextId !== cid,
          });
          store.chapterId = res.chapter.id;
          store.screenId = res.chapter.screens[0]?.id || null;
          renderAll({ animateNav: false });
          toast("章节已同步（自动新建资产 " + (res.created_assets?.length || 0) + " 项）");
          closeDrawer();
        } catch (err) { toast(err.message, "error"); }
      };
      return;
    }

    if (store.drawer === "asset-form") {
      const a = store.drawerData?.asset || null;
      const source = store.drawerData?.portraitParent;
      const defaultKind = a?.kind || (source ? "portrait" : KIND_LABELS[store.assetCategory] ? store.assetCategory : "cg");
      titleEl.textContent = a ? ("编辑资产 · " + a.id) : source ? "从人设制作对白半身像" : "新建视觉资产";
      subEl.textContent = defaultKind === "portrait" ? "4:5 单人半身，单独出图并审阅。人设只用来确认长相和服饰。" : "人物、对白半身像、背景、CG、道具、画风与差分";
      const chars = st.assets.filter(x => ["character", "prop"].includes(x.kind) && x.id !== a?.id);
      const styles = st.assets.filter(x => x.kind === "style_anchor");
      const parents = st.assets.filter(x => ["cg", "bg", "prop", "character"].includes(x.kind) && x.id !== a?.id);
      const chosenChars = new Set(a?.character_ids || []);

      body.innerHTML =
        '<form id="asset-upsert-form" class="stack">' +
        '<div class="form-2col">' +
        '<label class="field">资产 ID（小写英文）<input name="id" value="' + esc(a?.id || (source ? ("portrait-" + source.id).slice(0,64) : "")) + '"' + (a ? " readonly" : " required") + ' pattern="[a-z0-9][a-z0-9_\\-]{0,63}" placeholder="例如：prop-old-sword"></label>' +
        '<label class="field">类别<select name="kind">' +
        Object.entries(KIND_LABELS).map(([k, lbl]) => '<option value="' + k + '"' + (defaultKind === k ? " selected" : "") + '>' + lbl + '</option>').join("") +
        '</select></label></div>' +
        '<label class="field">显示名称<input name="title" value="' + esc(a?.title || (source ? "对白半身像 · " + source.title : "")) + '" required placeholder="例如：汉式故剑 · 青年版"></label>' +
        '<label class="field">出图短稿 / 衍生编辑指令<textarea name="render_brief" rows="4" placeholder="只写本镜看得到的内容。衍生图只写改哪里。">' + esc(a?.render_brief || "") + '</textarea>' +
        '<span class="muted-sm">填写后优先使用这段，不再拼接下方长设定、机位、角色外貌和对白留白。参考图仍可用。</span></label>' +
        '<label class="field">核心画面张力 / 设定描述<textarea name="prompt_brief" rows="3">' + esc(a?.prompt_brief || "") + '</textarea></label>' +
        '<label class="field">本项负向提示词<textarea name="negative_brief" rows="2">' + esc(a?.negative_brief || "") + '</textarea></label>' +
        '<label class="field">构图机位与空间说明<input name="composition_note" value="' + esc(a?.composition_note || "") + '"></label>' +
        '<label class="field">角色外貌 / 物品材质 / 画风特征<textarea name="appearance" rows="2">' + esc(a?.appearance || "") + '</textarea></label>' +
        (chars.length
          ? '<div class="field"><span>关联人物与道具（含不同造型）</span><div class="row">' +
            chars.map(c => '<label class="check-chip"><input type="checkbox" name="character_ids" value="' + esc(c.id) + '"' + (chosenChars.has(c.id) ? " checked" : "") + '>' + esc(c.title) + '</label>').join("") +
            '</div></div>'
          : '') +
        '<div class="form-2col">' +
        '<label class="field">覆盖画风锚点（可选）<select name="style_anchor_id"><option value="">沿用项目默认</option>' +
        styles.map(s => '<option value="' + esc(s.id) + '"' + (a?.style_anchor_id === s.id ? " selected" : "") + '>' + esc(s.title) + '</option>').join("") +
        '</select></label>' +
        '<label class="field">母图 / 对白半身像对应的人设<select name="parent_asset_id"><option value="">无</option>' +
        parents.map(p => '<option value="' + esc(p.id) + '"' + ((a?.parent_asset_id || source?.id) === p.id ? " selected" : "") + '>' + esc(p.title) + '</option>').join("") +
        '</select></label></div>' +
        '<label class="check-chip"><input type="checkbox" name="leave_dialogue_space"' + (a?.leave_dialogue_space ? " checked" : "") + '>在提示词中声明底部对白安全区</label>' +
        '<div class="form-2col">' +
        '<label class="field">可选 Blender .blend 路径<input name="b_scene" value="' + esc(a?.blender?.scene || "") + '" placeholder="blender/stage.blend"></label>' +
        '<label class="field">Blender 相机 / 帧号<div class="row"><input name="b_cam" value="' + esc(a?.blender?.camera || "") + '" placeholder="Wide" style="flex:1"><input name="b_frame" type="number" value="' + esc(a?.blender?.frame ?? 1) + '" style="width:74px"></div></label>' +
        '</div>' +
        '<button type="submit" class="btn primary">保存视觉资产</button></form>';

      $("asset-upsert-form").onsubmit = async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const bScene = (fd.get("b_scene") || "").toString().trim();
        const payload = {
          id: (fd.get("id") || "").toString().trim(),
          kind: (fd.get("kind") || "cg").toString(),
          title: (fd.get("title") || "").toString().trim(),
          expected_revision: a?.edit_revision, require_new: !a,
          render_brief: (fd.get("render_brief") || "").toString(),
          prompt_brief: (fd.get("prompt_brief") || "").toString(),
          negative_brief: (fd.get("negative_brief") || "").toString(),
          composition_note: (fd.get("composition_note") || "").toString(),
          appearance: (fd.get("appearance") || "").toString(),
          character_ids: fd.getAll("character_ids").map(v => v.toString()),
          style_anchor_id: (fd.get("style_anchor_id") || "").toString() || null,
          parent_asset_id: (fd.get("parent_asset_id") || "").toString() || null,
          leave_dialogue_space: fd.get("leave_dialogue_space") === "on",
          blender: bScene ? {
            ...(a?.blender || {}),
            scene: bScene,
            camera: (fd.get("b_cam") || "").toString().trim() || null,
            frame: Number(fd.get("b_frame") || 1),
          } : null,
        };
        try {
          const res = await apiPostJson("/api/assets", payload);
          store.assetId = res.asset.id;
          store.assetCategory = assetCategoryOf(res.asset.kind);
          store.tab = "gallery";
          ensureGroupOpenForTab("gallery");
          renderAll({ animateNav: true });
          toast("资产 " + res.asset.title + " 已保存");
          closeDrawer();
        } catch (err) { toast(err.message, "error"); }
      };
      return;
    }

    if (store.drawer === "video-form") {
      const p = store.drawerData?.plan || null;
      titleEl.textContent = p ? ("编辑长视频筹备 · " + p.id) : "新建长视频 / PV 筹备单";
      subEl.textContent = "按播放顺序安排镜头。已有镜头的编号固定，调整顺序会保留关键帧和候选片段。";
      body.innerHTML =
        '<form id="video-upsert-form" class="stack">' +
        '<label class="field">视频筹备 ID<input name="id" value="' + esc(p?.id || "pv-main") + '"' + (p ? " readonly" : " required") + ' pattern="[a-z0-9][a-z0-9_\\-]{0,63}"></label>' +
        '<label class="field">标题<input name="title" value="' + esc(p?.title || "先导预告 PV") + '" required></label>' +
        '<label class="field">整体说明<input name="description" value="' + esc(p?.description || "") + '"></label>' +
        '<div data-clip-list class="stack"></div>' +
        '<button type="button" class="btn" data-add-clip>添加镜头</button>' +
        '<details><summary>批量粘贴镜头</summary><div class="stack">' +
        '<label class="field">每行填写编号 | 标题 | 秒数 | 动作描述<textarea name="clips_text" rows="4" placeholder="shot-02 | 片尾 | 4 | 镜头缓慢拉远"></textarea></label>' +
        '<button type="button" class="btn subtle" data-paste-clips>添加到末尾</button></div></details>' +
        '<button type="submit" class="btn primary">保存筹备单</button></form>';

      const readClips = clipEditor({ form: $("video-upsert-form"), plan: p, esc, toast });
      $("video-upsert-form").onsubmit = async e => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        try {
          const clips = readClips();
          const res = await apiPostJson("/api/videos", {
            id: (fd.get("id") || "").toString().trim(),
            title: (fd.get("title") || "").toString().trim(),
            description: (fd.get("description") || "").toString().trim(),
            clips,
            expected_revision: p?.edit_revision, require_new: !p,
          });
          store.videoId = res.video.id;
          renderAll({ animateNav: false });
          toast("长视频筹备单已保存");
          closeDrawer();
        } catch (err) { toast(err.message, "error"); }
      };
    }
  }

  return { openDrawer, dismissDrawer, hasDrawerDraft };
}
