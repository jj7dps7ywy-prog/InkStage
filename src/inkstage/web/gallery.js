import { syncSegmentedLiquidPills } from "/web/liquid_motion.js";
import { mountEditor } from "/web/editor_rail.js";
import { collectCompareTargets, buildAbStageMarkup, bindAbCompareEvents } from "/web/cg_inspector.js";

/* =========================================================
 * TAB 2: 视觉资产画廊（侧边分类联动：人物 / 场景 / 物品 / 画风）
 * ========================================================= */
import { bindDrop } from "/web/file_drop.js";

export function createGallery(ui) {
  const {
    KIND_LABELS, ASSET_CATEGORY_LABELS, STAGE_LABELS, SCENE_KINDS, store, $,
    esc, mediaPathUrl, toast, downloadJson, copyClipboard, apiGet,
    apiPostJson, apiPostBinary, filterAssetsByCategory, applyState, updateSyncPill, setContextTopbar,
    openDrawer,
  } = ui;

  // Screen IDs can recur across chapters. Keep the full binding and prefer
  // the caller's exact line over the first line that happens to share a CG.
  let indexedChapters, uses;
  function usesOf(id) {
    if (indexedChapters !== store.state.chapters) {
      indexedChapters = store.state.chapters;
      uses = new Map();
      for (const ch of indexedChapters) for (const s of ch.screens) {
        for (const key of new Set([s.asset_id, s.speaker_portrait_id, ...s.overlay_ids])) {
          if (!key) continue;
          if (!uses.has(key)) uses.set(key, []);
          uses.get(key).push({chapter:ch, screen:s});
        }
      }
    }
    return uses.get(id) || [];
  }

  function renderGallery() {
    const st = store.state;
    const root = $("tab-root");
    const allAssets = st.assets;
    const filtered = filterAssetsByCategory(allAssets);
    const assetNames = new Map(allAssets.map(a => [a.id,a.title]));

    const asset = filtered.find(a => a.id === store.assetId) ?? filtered[0] ?? null;
    if (asset && asset.id !== store.assetId) {
      store.assetId = asset.id;
      store.focusedCandId = null;
    }
    const links = asset ? usesOf(asset.id) : [];
    const currentUse = links.findIndex(u => u.chapter.id === store.chapterId && u.screen.id === store.screenId);
    const index = Math.max(0, currentUse);
    const review = store.reviewBatch;
    const at = review?.entries.findIndex(item => item.assetId === asset?.id && item.candidateId === store.focusedCandId) ?? -1;

    const catLabel = ASSET_CATEGORY_LABELS[store.assetCategory] || "全部资产";
    setContextTopbar(
      "资产",
      catLabel + " (" + filtered.length + ")",
      '<button type="button" class="btn subtle" id="top-btn-handoff">批量交接包</button>' +
      '<button type="button" class="btn primary" id="top-btn-new-asset">+ 新建资产</button>'
    );

    const sceneSubBar = store.assetCategory === "scene"
      ? '<div class="segmented" data-liquid-id="scene-sub" role="group" aria-label="场景细分">' +
        [["all", "全部"], ["cg", "事件 CG"], ["bg", "背景"], ["diff", "差分"]].map(([k, lbl]) =>
          '<button type="button" class="seg-btn" data-scene-sub="' + k + '" aria-pressed="' + (store.sceneSubFilter === k) + '">' + lbl + '</button>'
        ).join("") + '</div>'
      : "";

    const buildAssets = () => filtered.map(a => {
      const image = a.active_thumb_url || a.candidates.filter(c => !c.archived && c.url).at(-1)?.thumb_url;
      const thumb = image
        ? '<img loading="lazy" decoding="async" src="' + esc(image) + '" alt="">'
        : '<span>待图</span>';
      const visCount = a.candidates.filter(c => !c.archived).length;
      return '<button type="button" class="screen-card" data-asset="' + esc(a.id) + '" data-keywords="' + esc([a.id, ...(a.tags || []), a.parent_asset_id, ...usesOf(a.id).map(u => u.screen.id),
          ...a.character_ids.map(id => assetNames.get(id)), assetNames.get(a.parent_asset_id)].join(" ")) + '" data-pending="' + (a.active_stage !== "selected") + '" aria-pressed="' + (asset?.id === a.id) + '">' +
        '<div class="thumb-mini">' + thumb + '</div>' +
        '<div class="screen-card-body">' +
        '<div class="screen-card-top"><span class="pill ' + esc(a.kind) + '">' + esc(KIND_LABELS[a.kind] || a.kind) + '</span>' +
        '<span class="pill ' + esc(a.active_stage) + '">' + esc(STAGE_LABELS[a.active_stage]) + '</span></div>' +
        '<div class="screen-card-text" style="font-weight:620">' + esc(a.title) + '</div>' +
        '<div class="muted-sm" style="font-size:.73rem">' + esc(a.id) + ' · ' + visCount + ' 候选</div>' +
        '</div></button>';
    }).join("");

    let mainHtml = "";
    if (!asset) {
      mainHtml =
        '<div class="card" style="text-align:center;padding:2.2rem">' +
        '<h3>当前分类下暂无资产</h3>' +
        '<p class="muted-sm" style="margin:.4rem 0 1rem">你可以在「' + esc(catLabel) + '」下新建一项人物、场景、物品或画风资产。</p>' +
        '<button type="button" class="btn primary" id="btn-first-asset">+ 新建资产</button></div>';
    } else {
      const visibleCands = asset.candidates.filter(c => store.showArchivedCands || !c.archived || c.is_selected);
      const archivedCount = asset.candidates.filter(c => c.archived && !c.is_selected).length;
      const focused = visibleCands.find(c => c.id === store.focusedCandId)
        ?? visibleCands.find(c => c.is_selected)
        ?? visibleCands[visibleCands.length - 1]
        ?? null;
      if (focused) store.focusedCandId = focused.id;

      const previewUrl = focused?.url || asset.base_ref_url || null;
      const hasBaseRef = Boolean(asset.base_ref_url);
      const canCompare = Boolean(hasBaseRef && focused?.url);
      const abTargets = focused?.url ? collectCompareTargets(asset, focused, st.assets) : [];
      const canAb = Boolean(focused?.url && abTargets.length > 0);
      let gView = store.galleryView;
      if (!canCompare && (gView === "split" || gView === "onion")) gView = "dialogue";
      if (!canAb && gView === "ab") gView = "dialogue";
      const boxRatioPct = Math.round((st.project.dialogue_box_ratio ?? 0.25) * 100);
      const sampleLine = links[index]?.screen || {speaker:"实景预览",text:"检查关键表情和道具是否被对白遮挡。"};
      const batches = st.exports.filter(b => b.kind === "handoff" && b.page_url && Array.isArray(b.asset_ids) && b.asset_ids.includes(asset.id));
      const batch = batches.find(b => b.intake_rel === review?.path) || batches[0];
      const navigation = links.length ? '<div class="row">' +
        (links.length > 1 ? '<select id="use-screen" class="use-select" aria-label="选择使用这张图的分镜">' +
          links.map(({chapter,screen},i) => '<option value="'+i+'"'+(i===index?' selected':'')+'>' +
            esc((st.chapters.length>1 ? chapter.title+" · " : "")+screen.id+"　"+(screen.speaker?screen.speaker+"　":"")+
            (screen.text || "过场").slice(0,32))+'</option>').join("") + '</select>' : "") +
        '<button type="button" class="btn subtle" id="go-to-screen">'+(currentUse===index?"回到":"查看")+
          '分镜 '+esc(links[index].screen.id)+'</button></div>' : "";
      const canBlender = Boolean(st.bridges.blender.available && asset.blender);

      let stageBody = "";
      let stageControls = "";
      const identity = asset.kind === "portrait" && asset.composed_prompt.references.find(r => r.role === "identity");
      if (!previewUrl && identity) {
        stageBody = '<img src="' + esc(mediaPathUrl(identity.path)) + '" alt="人设参考">' +
          '<div class="vn-hud-top"><span class="hud-chip">人设参考 · 对白半身像待画</span></div>';
      } else if (!previewUrl) {
        stageBody = '<div class="empty-stage"><div><strong>当前资产尚无图片</strong><p class="muted-sm" style="color:#a59cb5;margin-top:.3rem">将图片拖入下方候选区，或从收件箱按编号归位。</p></div></div>';
      } else if (gView === "ab" && canAb) {
        ({ stageBody, stageControls } = buildAbStageMarkup({
          focused, targets: abTargets, selectedKey: store.abTargetKey, splitPos: store.splitPos, esc,
        }));
      } else if (gView === "split" && canCompare) {
        stageBody =
          '<img src="' + esc(asset.base_ref_url) + '" alt="构图白模底图">' +
          '<img class="split-top-layer" id="g-split-top" src="' + esc(focused.url) + '" alt="当前候选图" style="clip-path:inset(0 0 0 ' + store.splitPos + '%)">' +
          '<div class="split-bar" id="g-split-bar" style="left:' + store.splitPos + '%"></div>' +
          '<div class="vn-hud-top"><span class="hud-chip">左：构图白模</span><span class="hud-chip">右：候选 ' + esc(focused.id) + '</span></div>';
        stageControls =
          '<div class="stage-slider-row"><span>卷帘刮擦对位</span>' +
          '<input type="range" id="g-split-range" min="0" max="100" value="' + store.splitPos + '" aria-label="卷帘对比位置">' +
          '<span id="g-split-val">' + store.splitPos + '%</span></div>';
      } else if (gView === "onion" && canCompare) {
        stageBody =
          '<img src="' + esc(asset.base_ref_url) + '" alt="构图白模底图">' +
          '<img id="g-onion-top" src="' + esc(focused.url) + '" alt="叠影候选图" style="opacity:' + (store.onionDiff ? 1 : store.onionOpacity / 100) + ';mix-blend-mode:' + (store.onionDiff ? "difference" : "normal") + '">' +
          '<div class="vn-hud-top"><span class="hud-chip">' + (store.onionDiff ? "差值高亮（完全对齐处纯黑）" : "洋葱皮透明度叠影") + '</span></div>';
        stageControls =
          '<div class="stage-slider-row">' +
          '<label class="check-chip"><input type="checkbox" id="g-onion-diff"' + (store.onionDiff ? " checked" : "") + '>差值高亮模式</label>' +
          '<input type="range" id="g-onion-range" min="0" max="100" value="' + store.onionOpacity + '"' + (store.onionDiff ? " disabled" : "") + ' aria-label="叠影透明度">' +
          '<span id="g-onion-val">' + (store.onionDiff ? "差值" : store.onionOpacity + "%") + '</span></div>';
      } else {
        const dlgOverlay = gView === "dialogue" && SCENE_KINDS.has(asset.kind)
          ? '<div class="vn-dialogue-overlay" style="min-height:' + boxRatioPct + '%">' +
            (sampleLine.speaker ? '<div class="vn-speaker-tag">' + esc(sampleLine.speaker) + '</div>' : '') +
            '<div class="vn-line-text">' + esc(sampleLine.text) + '</div></div>'
          : "";
        stageBody =
          '<img src="' + esc(previewUrl) + '" alt="' + esc(asset.title) + '">' +
          '<div class="vn-hud-top">' +
          '<span class="hud-chip">' + (focused ? ("候选 " + esc(focused.id) + (focused.is_selected ? " · ★ 采用中" : "")) : "构图白模") + '</span>' +
          (focused?.input_size ? '<span class="hud-chip">' + esc(focused.input_size.join("×")) + '</span>' : '') +
          '</div>' + dlgOverlay;
      }

      const galleryTiles = visibleCands.slice().reverse().map(c => {
        const cls = ["cand-tile", c.id === focused?.id ? "focused" : "", c.is_selected ? "adopted" : ""].filter(Boolean).join(" ");
        return '<div class="' + cls + '">' +
          '<div class="cand-thumb-wrap" data-focus-cand="' + esc(c.id) + '">' +
          '<img src="' + esc(c.thumb_url) + '" alt="候选 ' + esc(c.id) + '" loading="lazy" decoding="async">' +
          '<div class="cand-top-badges">' +
          '<span class="cand-id-tag">' + esc(c.id) + '</span>' +
          (c.is_selected ? '<span class="cand-adopted-tag">采用中</span>' : '') +
          '</div></div>' +
          '<div class="cand-body">' +
          '<div class="cand-meta">' + esc(c.source + (c.model ? " · " + c.model : "")) + '</div>' +
          '<div class="cand-note">' + esc(c.note || c.original_name) + '</div>' +
          '<div class="cand-actions">' +
          (c.is_selected
            ? '<span class="pill selected">✓ 采用中</span>'
            : '<button type="button" class="btn subtle primary" data-adopt-cand="' + esc(c.id) + '">设为采用</button>') +
          '<div class="row" style="gap:.26rem">' +
          '<button type="button" class="icon-star' + (c.starred ? " starred" : "") + '" data-star-cand="' + esc(c.id) + '" data-starred="' + (c.starred ? "1" : "0") + '" aria-label="收藏候选 ' + esc(c.id) + '" aria-pressed="' + Boolean(c.starred) + '" title="收藏">★</button>' +
          '<button type="button" class="btn subtle" data-note-cand="' + esc(c.id) + '">备注</button>' +
          (!c.is_selected
            ? '<button type="button" class="btn subtle" data-archive-cand="' + esc(c.id) + '" data-archived="' + (c.archived ? "1" : "0") + '">' + (c.archived ? "恢复" : "折叠") + '</button>'
            : '') +
          '</div></div></div></div>';
      }).join("");

      const cp = asset.composed_prompt;
      const promptValue = (id, original) => store.promptDrafts.get(asset.id + ":" + id) ?? original;
      const convCh = cp.channels?.conversational;
      const nodeCh = cp.channels?.node_or_webui;
      const hasStyle = Boolean(cp.global_directive?.instruction);
      const editOnly = asset.kind === "diff";
      const scope = editOnly ? "edit" : (store.promptScope === "shot" && !hasStyle ? "full" : store.promptScope);
      const textVal = scope === "reuse" ? convCh.reuse_style_prompt :
        scope === "shot" ? convCh.shot_only_prompt : convCh.prompt;
      const quickCopyText = store.promptChannel === "node" && nodeCh
        ? promptValue("prompt-pos", nodeCh.positive)
        : promptValue("prompt-conv-" + scope, textVal);

      const refsHtml = (cp.references ?? []).map(ref => {
        const rUrl = mediaPathUrl(ref.path);
        return '<div class="ref-chip-card">' +
          '<img src="' + esc(rUrl) + '" alt="" loading="lazy" decoding="async">' +
          '<div class="ref-chip-info"><strong>' + esc(ref.label) + '</strong>' +
          '<a class="muted-sm" href="' + esc(rUrl) + '" download>下载参考图</a></div></div>';
      }).join("");

      let promptPanelBody = "";
      if (store.promptChannel === "node" && nodeCh) {
        promptPanelBody =
          '<div class="row"><span class="pill">模式: ' + esc(nodeCh.mode) + '</span>' +
          '<span class="pill">' + nodeCh.width + ' × ' + nodeCh.height + '</span>' +
          '<span class="pill">Denoise: ' + nodeCh.suggested_denoise + '</span></div>' +
          '<label class="field">正向提示词（ComfyUI / SD / Flux / Midjourney）' +
          '<textarea id="prompt-pos" class="prompt-textarea">' + esc(promptValue("prompt-pos", nodeCh.positive)) + '</textarea></label>' +
          '<label class="field">负向提示词' +
          '<textarea id="prompt-neg" style="min-height:3rem">' + esc(promptValue("prompt-neg", nodeCh.negative)) + '</textarea></label>' +
          '<div class="row">' +
          '<button type="button" class="btn primary" id="btn-copy-pos">复制正向提示词</button>' +
          '<button type="button" class="btn subtle" id="btn-copy-neg">复制负向</button>' +
          '<button type="button" class="btn subtle" id="btn-copy-node-json">复制参数 JSON</button>' +
          '</div>' +
          '<details class="stack"><summary class="muted-sm" style="cursor:pointer">导出 ComfyUI API 工作流 JSON</summary>' +
          '<form id="comfy-graph-form" class="stack" style="margin-top:.6rem">' +
          '<div class="form-2col"><label class="field">模型文件名<input name="checkpoint" placeholder="model.safetensors" required></label>' +
          '<label class="field">参考图文件名（选填）<input name="input_image" placeholder="先在 ComfyUI 加载参考图"></label></div>' +
          '<div class="row"><button class="btn subtle" type="submit">下载工作流 JSON</button></div></form></details>';
      } else {
        promptPanelBody =
          '<textarea id="prompt-conv" data-scope="' + scope + '" class="prompt-textarea" aria-label="对话式多模态生图提示词">' +
          esc(promptValue("prompt-conv-" + scope, textVal)) + '</textarea>' +
          '<div class="between">' +
          '<div class="row">' +
          '<button type="button" class="btn primary" id="btn-copy-conv">复制提示词（支持任意生图工具）</button>' +
          (editOnly ? '<span class="muted-sm">编辑时只附母图。</span>' :
            '<select id="prompt-scope" aria-label="提示词范围">' +
            (hasStyle ? '<option value="shot"' + (scope === "shot" ? " selected" : "") + '>单镜 · 已有全局指令</option>' : '') +
            '<option value="full"' + (scope === "full" ? " selected" : "") + '>完整 · 单独生成</option>' +
            '<option value="reuse"' + (scope === "reuse" ? " selected" : "") + '>沿用画风样张</option></select>') +
          '</div>' +
          '<span class="muted-sm">支持 Flow / Gemini / 即梦 / ChatGPT 等任意工具</span>' +
          '</div>';
      }

      mainHtml =
        (at < 0 ? "" : '<div class="between review-nav"><div class="row">' +
          '<button type="button" class="btn subtle" id="review-inbox">返回收件箱</button>' +
          '<span class="muted-sm">本批 '+(at+1)+' / '+review.entries.length+'</span></div>' +
          (review.entries.length>1 ? '<div class="row"><button type="button" class="btn subtle" id="review-prev" title="方向键 ←"'+
          (at===0?" disabled":"")+'>上一张</button><button type="button" class="btn subtle" id="review-next" title="方向键 →"'+
          (at===review.entries.length-1?" disabled":"")+'>下一张</button></div>' : "")+'</div>') +
        // 1. 聚焦大画布卡
        '<div class="card stack">' +
        '<div class="between">' +
        '<div>' +
        '<div class="row"><span class="pill ' + esc(asset.kind) + '">' + esc(KIND_LABELS[asset.kind] || asset.kind) + '</span>' +
        '<h2>' + esc(asset.title) + '</h2>' +
        '<span class="muted-sm"><code>' + esc(asset.id) + '</code></span></div>' +
        (asset.appearance ? '<p class="muted-sm" style="margin-top:.22rem">' + esc(asset.appearance) + '</p>' : '') +
        '</div>' +
        '<div class="row">' +
        (batch ? '<a class="btn subtle" href="'+esc(batch.page_url+"#"+asset.id)+'" title="'+esc(batch.name)+'" target="_blank" rel="noopener">本张交接页 ↗</a>' : '') +
        (canBlender ? '<button type="button" class="btn render subtle" id="btn-blender-asset">Blender 渲染白模</button>' : '') +
        (cp.waiting_for ? '<span class="pill base_ref">待采用母图 ' + esc(cp.waiting_for) + '</span>' : '') +
        (asset.kind === "portrait" ? '<button type="button" class="btn subtle" id="btn-send-portrait">交接这张半身像</button>' : '') +
        (asset.kind === "character" ? '<button type="button" class="btn subtle" id="btn-new-portrait">制作对白半身像</button>' : '') +
        '<button type="button" class="btn subtle" id="btn-edit-asset">编辑设定</button>' +
        '</div></div>' +

        '<div class="between">' +
        '<div class="segmented" data-liquid-id="gallery-view" role="group" aria-label="画布审看模式">' +
        '<button type="button" class="seg-btn" data-gview="dialogue" aria-pressed="' + (gView === "dialogue") + '">实景试看</button>' +
        '<button type="button" class="seg-btn" data-gview="clean" aria-pressed="' + (gView === "clean") + '">纯图</button>' +
        '<button type="button" class="seg-btn" data-gview="ab" aria-pressed="' + (gView === "ab") + '"' + (canAb ? "" : " disabled") + '>A/B 对比</button>' +
        '<button type="button" class="seg-btn" data-gview="split" aria-pressed="' + (gView === "split") + '"' + (canCompare ? "" : " disabled") + '>白模卷帘</button>' +
        '<button type="button" class="seg-btn" data-gview="onion" aria-pressed="' + (gView === "onion") + '"' + (canCompare ? "" : " disabled") + '>洋葱皮</button>' +
        '</div>' +
        (focused ? '<div class="row">' +
          (focused.url && !focused.archived && allAssets.some(a => a.kind === "diff" && a.parent_asset_id === asset.id)
            ? '<button type="button" class="btn subtle" id="btn-derive">用这张做衍生</button>' : '') +
          (!focused.is_selected ? '<button type="button" class="btn ok" id="btn-adopt-focused">设为采用 (' + esc(focused.id) + ')</button>' : '<span class="pill selected">✓ 采用中 (' + esc(focused.id) + ')</span>') +
          '<a class="btn subtle" href="' + esc(focused.original_url) + '" download>下载原图</a>' +
          '</div>' : '') +
        '</div>' +

        navigation +
        '<div class="vn-stage">' + stageBody + '</div>' +
        (asset.kind === "portrait" && previewUrl ? '<div class="row">' +
          '<div class="vn-side-portrait"><img src="' + esc(previewUrl) + '" alt="对白框缩略预览"></div>' +
          '<span class="muted-sm">对白显示尺寸 · 检查眉眼、嘴形和发顶是否清楚。</span></div>' : '') +
        stageControls +
        '</div>' +

        // 2. 候选灯箱墙
        '<div class="card">' +
        '<div class="between" style="margin-bottom:.65rem">' +
        '<strong>候选图灯箱（' + visibleCands.length + ' 张，旧版自动保留）</strong>' +
        '<div class="row">' +
        (archivedCount > 0 ? '<label class="check-chip"><input type="checkbox" id="chk-show-archived"' + (store.showArchivedCands ? " checked" : "") + '>显示已折叠 (' + archivedCount + ')</label>' : '') +
        '<button class="btn subtle" type="button" id="btn-pick-base-ref">构图白模</button><input type="file" id="input-base-ref" accept="image/*" hidden>' +
        '</div></div>' +

        '<div class="drop-banner" id="gallery-dropzone">' +
        '<span class="muted-sm">将生成的 PNG / JPG / WebP 直接拖到此处，先作为候选导入，选好后点「设为采用」</span>' +
        '<div class="row">' +
        '<button class="btn primary subtle" type="button" id="btn-pick-candidates">+ 导入候选图</button><input type="file" id="input-cand-files" accept="image/*" multiple hidden>' +
        (st.inbox.filter(i => i.kind === "image").length > 0
          ? '<button type="button" class="btn subtle" id="btn-gallery-inbox">收件箱 (' + st.inbox.filter(i => i.kind === "image").length + ')</button>'
          : '') +
        '</div></div>' +

        (galleryTiles
          ? '<div class="gallery-grid">' + galleryTiles + '</div>'
          : '<p class="muted-sm" style="margin-top:.75rem">还没有候选图。</p>') +
        '</div>' +

        // 3. 折叠式提示词工作匣（默认简约收拢，一行直复制，点开全编辑）
        (cp.author_supplied ? '<p class="muted-sm">作者自备 · ' + (asset.kind === "character" ? "一张正侧背全身设定图即可，动作和状态留给分镜。" : "请导入物品参考图。") + '</p>' :
        '<details class="disclosure-card" id="prompt-workbox"' + (store.promptDrawerOpen ? " open" : "") + '>' +
        '<summary class="disclosure-head">' +
        '<div class="row">' +
        '<strong>生图提示词与参考底图</strong>' +
        '<span class="muted-sm">' + ((cp.references?.length || 0) ? (cp.references.length + " 张关联参考图 · ") : "") + '点击展开完整编辑</span>' +
        '</div>' +
        '<div class="row">' +
        '<button type="button" class="btn primary subtle" id="btn-quick-copy-prompt">' +
        (store.promptChannel === "node" ? "复制正向" : editOnly ? "复制编辑指令" : scope === "shot" ? "复制单镜提示词" : "复制提示词") + '</button>' +
        '<span class="disclosure-chevron" aria-hidden="true">›</span>' +
        '</div>' +
        '</summary>' +
        '<div class="disclosure-body stack">' +
        '<div class="between">' +
        '<span class="muted-sm">任意生图工具通用</span>' +
        '<div class="segmented" data-liquid-id="prompt-chan" role="group" aria-label="切换提示词格式">' +
        '<button type="button" class="seg-btn" data-pchan="conversational" aria-pressed="' + (store.promptChannel === "conversational") + '">对话式</button>' +
        '<button type="button" class="seg-btn" data-pchan="node" aria-pressed="' + (store.promptChannel === "node") + '">ComfyUI / 节点</button>' +
        '</div></div>' +
        '<div class="prompt-box">' + promptPanelBody + '</div>' +
        (refsHtml ? '<div><p class="muted-sm" style="margin-bottom:.42rem">关联参考底图：</p><div class="ref-strip">' + refsHtml + '</div></div>' : '') +
        '</div></details>');

      // Stash quick copy string on element after mount
      mainHtml += '<input type="hidden" id="quick-copy-buf" value="' + esc(quickCopyText) + '">';
    }

    mountEditor(root, {
      snapshot: st, scope: "gallery:" + store.assetCategory + ":" + store.sceneSubFilter,
      header: '<div class="between"><strong>' + esc(catLabel) + '</strong><span class="muted-sm">' + filtered.length + ' 项</span></div>' + sceneSubBar,
      rows: buildAssets, detail: mainHtml, selected: asset?.id,
      onSelect: id => {
        store.assetId = id;
        store.focusedCandId = null;
        store.reviewBatch = null;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
      },
    });

    $("top-btn-new-asset").onclick = () => openDrawer("asset-form", { asset: null });
    $("top-btn-handoff").onclick = () => openDrawer("handoff-builder");
    $("btn-first-asset")?.addEventListener("click", () => openDrawer("asset-form", { asset: null }));

    root.querySelectorAll("[data-scene-sub]").forEach(btn => {
      btn.onclick = () => {
        store.sceneSubFilter = btn.dataset.sceneSub;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
      };
    });
    if (!asset) return;

    const visit = i => {
      const link = links[i];
      if (link) ui.showScreen(link.chapter.id, link.screen.id);
    };
    $("use-screen")?.addEventListener("change", e => visit(Number(e.target.value)));
    $("go-to-screen")?.addEventListener("click", () => visit(index));
    $("review-inbox")?.addEventListener("click", () => {
      store.intakeManifestPath = review.path;
      openDrawer("inbox");
    });
    const step = delta => {
      const next = review.entries[at + delta];
      if (next) ui.showAsset(next.assetId, next.candidateId, review);
    };
    $("review-prev")?.addEventListener("click", () => step(-1));
    $("review-next")?.addEventListener("click", () => step(1));

    $("btn-quick-copy-prompt")?.addEventListener("click", e => {
      e.preventDefault();
      e.stopPropagation();
      copyClipboard($("quick-copy-buf").value, "生图提示词");
    });
    $("prompt-workbox")?.addEventListener("toggle", e => {
      store.promptDrawerOpen = e.currentTarget.open;
      if (e.currentTarget.open) {
        const panel = e.currentTarget;
        requestAnimationFrame(() => syncSegmentedLiquidPills(panel, { animate: false }));
      }
    });

    $("btn-derive")?.addEventListener("click", () => {
      openDrawer("handoff-builder", { parentId: asset.id, candidateId: store.focusedCandId });
    });
    $("btn-send-portrait")?.addEventListener("click", () => openDrawer("handoff-builder", { singleId: asset.id }));
    $("btn-new-portrait")?.addEventListener("click", () => openDrawer("asset-form", { portraitParent: asset }));
    $("btn-edit-asset").onclick = () => openDrawer("asset-form", { asset });
    $("btn-blender-asset")?.addEventListener("click", async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      store.busy = true;
      toast("正在后台调用 Blender 渲染构图白模底图…", "info");
      try {
        await apiPostJson("/api/assets/" + encodeURIComponent(asset.id) + "/render-blender", {});
        toast("Blender 白模构图底图已刷新！");
      } catch (err) { toast(err.message, "error"); }
      finally { store.busy = false; }
    });

    root.querySelectorAll("[data-gview]").forEach(btn => {
      btn.onclick = () => {
        store.galleryView = btn.dataset.gview;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
      };
    });
    $("g-split-range")?.addEventListener("input", e => {
      store.splitPos = Number(e.target.value);
      $("g-split-top").style.clipPath = "inset(0 0 0 " + store.splitPos + "%)";
      $("g-split-bar").style.left = store.splitPos + "%";
      $("g-split-val").textContent = store.splitPos + "%";
    });
    $("g-onion-range")?.addEventListener("input", e => {
      store.onionOpacity = Number(e.target.value);
      $("g-onion-top").style.opacity = String(store.onionOpacity / 100);
      $("g-onion-val").textContent = store.onionOpacity + "%";
    });
    $("g-onion-diff")?.addEventListener("change", e => {
      store.onionDiff = e.target.checked;
      renderGallery();
      requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
    });
    bindAbCompareEvents(root, {
      onSplitChange: val => { store.splitPos = val; },
      onTargetChange: key => {
        store.abTargetKey = key;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
      },
    });

    const adoptCandidate = async cid => {
      try {
        const result = await apiPostJson("/api/assets/" + encodeURIComponent(asset.id) + "/select",
          { candidate_id: cid, expected_revision: asset.edit_revision }, {apply:false});
        if (store.tab === "gallery" && store.assetId === asset.id) store.focusedCandId = cid;
        applyState(result.state);
        toast("已将 " + cid + " 设为当前采用图，故事板已同步更新");
      } catch (err) { toast(err.message, "error"); }
    };
    $("btn-adopt-focused")?.addEventListener("click", () => adoptCandidate(store.focusedCandId));

    root.querySelectorAll("[data-focus-cand]").forEach(el => {
      el.onclick = () => {
        store.focusedCandId = el.dataset.focusCand;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
      };
    });
    root.querySelectorAll("[data-adopt-cand]").forEach(btn => {
      btn.onclick = () => adoptCandidate(btn.dataset.adoptCand);
    });
    root.querySelectorAll("[data-star-cand]").forEach(btn => {
      btn.onclick = async () => {
        const next = btn.dataset.starred !== "1";
        try {
          await apiPostJson("/api/assets/" + encodeURIComponent(asset.id) + "/candidates/" + encodeURIComponent(btn.dataset.starCand), { starred: next });
        } catch (err) { toast(err.message, "error"); }
      };
    });
    root.querySelectorAll("[data-note-cand]").forEach(btn => {
      const candidate = asset.candidates.find(c => c.id === btn.dataset.noteCand);
      btn.onclick = () => openDrawer("candidate-note", { assetId: asset.id, candidate });
    });
    root.querySelectorAll("[data-archive-cand]").forEach(btn => {
      btn.onclick = async () => {
        const next = btn.dataset.archived !== "1";
        try {
          await apiPostJson("/api/assets/" + encodeURIComponent(asset.id) + "/candidates/" + encodeURIComponent(btn.dataset.archiveCand), { archived: next });
          toast(next ? "已折叠旧候选（原图永久保留在磁盘）" : "已恢复显示该候选");
        } catch (err) { toast(err.message, "error"); }
      };
    });
    $("chk-show-archived")?.addEventListener("change", e => {
      store.showArchivedCands = e.target.checked;
      renderGallery();
      requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
    });

    const uploadBatchImages = async fileList => {
      if (store.busy) return;
      const files = Array.from(fileList || []);
      if (!files.length) { toast("请选择可解码的静态图片文件", "error"); return; }
      store.busy = true;
      const failures = [];
      let lastId = null;
      let imported = 0;
      try {
        for (let i = 0; i < files.length; i++) {
          updateSyncPill("syncing", "导入 " + (i + 1) + "/" + files.length);
          try {
            if (!/\.(png|jpe?g|jpe|webp|bmp|tiff?|gif|avif|hei[cf])$/i.test(files[i].name)) throw new Error("只收静态图片");
            const res = await apiPostBinary("/api/assets/" + encodeURIComponent(asset.id) + "/candidates",
              { source: "工作台批量拖入", select: false }, files[i], { includeState: false });
            lastId = res.candidate?.id || lastId;
            imported++;
          } catch (err) {
            failures.push(files[i].name + "：" + err.message);
          }
        }
        if (imported) {
          const fresh = await apiGet("/api/state");
          if (store.assetId === asset.id && lastId) store.focusedCandId = lastId;
          applyState(fresh.state);
        }
        if (failures.length) toast("已导入 " + imported + " 张，" + failures.length + " 张失败。 " + failures[0], "error");
        else toast("已导入 " + imported + " 张候选图");
      } catch (err) { toast(err.message, "error"); }
      finally {
        store.busy = false;
        if (!store.pendingSync) updateSyncPill("ok", "已同步");
      }
    };

    $("btn-pick-candidates").onclick = () => $("input-cand-files").click();
    $("btn-pick-base-ref").onclick = () => $("input-base-ref").click();
    $("input-cand-files").onchange = e => uploadBatchImages(e.target.files);
    $("input-base-ref").onchange = async e => {
      const f = e.target.files?.[0];
      if (!f) return;
      store.busy = true;
      try {
        await apiPostBinary("/api/assets/" + encodeURIComponent(asset.id) + "/base-ref", {}, f);
        toast("构图参考底图已更新");
      } catch (err) { toast(err.message, "error"); }
      finally { store.busy = false; }
    };
    $("btn-gallery-inbox")?.addEventListener("click", () => openDrawer("inbox", { targetAssetId: asset.id }));

    const dz = $("gallery-dropzone");
    bindDrop(dz, uploadBatchImages);

    root.querySelectorAll("[data-pchan]").forEach(btn => {
      btn.onclick = () => {
        store.promptChannel = btn.dataset.pchan;
        renderGallery();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
      };
    });
    for (const id of ["prompt-pos", "prompt-neg", "prompt-conv"]) {
      $(id)?.addEventListener("input", event => {
        const slot = id === "prompt-conv" ? id + "-" + event.target.dataset.scope : id;
        store.promptDrafts.set(asset.id + ":" + slot, event.target.value);
        if (id !== "prompt-neg") $("quick-copy-buf").value = event.target.value;
      });
    }
    $("prompt-scope")?.addEventListener("change", e => {
      store.promptScope = e.target.value;
      renderGallery();
      requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
    });
    $("btn-copy-conv")?.addEventListener("click", () => copyClipboard($("prompt-conv").value, "对话式生图提示词"));
    $("btn-copy-pos")?.addEventListener("click", () => copyClipboard($("prompt-pos").value, "正向提示词"));
    $("btn-copy-neg")?.addEventListener("click", () => copyClipboard($("prompt-neg").value, "负向提示词"));
    $("btn-copy-node-json")?.addEventListener("click", () => {
      const payload = {
        ...asset.composed_prompt.channels.node_or_webui,
        positive: $("prompt-pos").value,
        negative: $("prompt-neg").value,
        references: asset.composed_prompt.references,
      };
      copyClipboard(JSON.stringify(payload, null, 2), "节点参数 JSON");
    });
    $("comfy-graph-form")?.addEventListener("submit", async e => {
      e.preventDefault();
      const fields = new FormData(e.currentTarget);
      const button = e.submitter;
      if (button) button.disabled = true;
      try {
        const { graph } = await apiPostJson("/api/assets/" + encodeURIComponent(asset.id) + "/comfyui-graph?include_state=0", {
          checkpoint: fields.get("checkpoint"),
          input_image: fields.get("input_image"),
          positive: $("prompt-pos").value === asset.composed_prompt.channels.node_or_webui.positive ? null : $("prompt-pos").value,
          negative: $("prompt-neg").value === asset.composed_prompt.channels.node_or_webui.negative ? null : $("prompt-neg").value,
        });
        downloadJson(graph, asset.id + "-comfyui-api.json");
        toast("ComfyUI 工作流已导出");
      } catch (err) { toast(err.message, "error"); }
      finally { if (button) button.disabled = false; }
    });
  }

  return { renderGallery };
}
