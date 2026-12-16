import { syncSegmentedLiquidPills } from "/web/liquid_motion.js";

/* =========================================================
 * TAB 3: 长视频 / PV 筹备（保留严谨关键帧与任务包链路）
 * ========================================================= */
import { bindDrop } from "/web/file_drop.js";

export function createVideos(ui) {
  const {
    store, $, esc, fmtBytes, toast, copyClipboard,
    apiPostJson, apiPostBinary, assetCategoryOf, applyState, ensureGroupOpenForTab, setContextTopbar,
    renderAll, openDrawer,
  } = ui;

  function renderKeyframeSlot(clip, role, visualAssets, reviewKey) {
    const slot = clip.keyframes[role];
    const label = role === "start" ? "首帧" : "尾帧";
    const asset = visualAssets.find(a => a.id === slot.asset_id);
    const candidates = (asset?.candidates || []).filter(c => c.url && (!c.archived || c.id === slot.approved?.candidate_id));
    const review = candidates.find(c => c.id === store.keyframeReviews.get(reviewKey))
      ?? candidates.at(-1);
    const preview = review?.url || asset?.base_ref_url;
    const attrs = ' data-kf-clip="' + esc(clip.id) + '" data-kf-role="' + esc(role) + '"';
    const chosen = slot.approved?.candidate_id;
    const stateText = chosen ? "已采用 " + chosen : slot.required ? "待采用" : "可选";
    return '<div class="kf-slot">' +
      '<div class="between"><strong>' + label + '</strong><span class="muted-sm">' + esc(stateText) + '</span></div>' +
      '<select data-kf-bind' + attrs + ' aria-label="' + label + '资产">' +
      '<option value="">' + (role === "start" ? "选择首帧资产" : "不使用尾帧") + '</option>' +
      visualAssets.map(a => '<option value="' + esc(a.id) + '"' + (a.id === slot.asset_id ? " selected" : "") + '>' +
        esc(a.title) + '</option>').join("") + '</select>' +
      (asset ? '<button type="button" class="btn subtle" data-kf-gallery="' + esc(asset.id) + '">打开画廊</button>' :
        '<button type="button" class="btn subtle" data-kf-create' + attrs + '>新建' + label + '资产</button>') +
      (candidates.length ? '<select data-kf-review' + attrs + ' aria-label="审阅' + label + '候选">' +
        candidates.map(c => '<option value="' + esc(c.id) + '"' + (c.id === review?.id ? " selected" : "") + '>' +
          esc(c.id + (c.id === chosen ? " · 已采用" : "")) + '</option>').join("") + '</select>' : '') +
      (preview ? '<a href="' + esc(preview) + '" target="_blank" rel="noopener"><img loading="lazy" src="' + esc(preview) +
        '" alt="' + esc(label + (review ? "候选 " + review.id : "构图白模")) + '"></a>' :
        '<div class="kf-empty">' + (asset ? "待回收候选图" : role === "start" ? "待指定首帧" : "只用首帧也可") + '</div>') +
      (review && review.id !== chosen ? '<button type="button" class="btn primary" data-kf-adopt="' + esc(review.id) +
        '" data-kf-asset="' + esc(asset.id) + '"' + attrs + '>采用 ' + esc(review.id) + '</button>' : '') +
      '</div>';
  }

  function renderVideos() {
    const st = store.state;
    const root = $("tab-root");
    const videos = st.videos;
    const plan = videos.find(v => v.id === store.videoId) ?? videos[0] ?? null;

    setContextTopbar(
      "制作",
      plan ? ("长视频 · " + plan.title) : "长视频 / PV 筹备",
      '<button type="button" class="btn primary" id="top-btn-new-video">+ 新建筹备单</button>'
    );
    $("top-btn-new-video").onclick = () => openDrawer("video-form", { plan: null });

    if (!plan) {
      root.innerHTML =
        '<section class="card" style="max-width:680px;margin:1.5rem auto;text-align:center;padding:2.2rem">' +
        '<div class="kicker">LONG-FORM VIDEO / PV</div>' +
        '<h2 style="margin:.4rem 0">尚未建立长视频 / PV 筹备单</h2>' +
        '<p class="muted-sm" style="margin:.4rem auto 1.2rem;max-width:50ch">先回收并采用关键帧，再为镜头导出视频任务包。手头已有视频时也可直接导入剪辑。</p>' +
        '<button type="button" class="btn primary" id="btn-first-video">+ 新建长视频筹备单</button></section>';
      $("btn-first-video").onclick = () => openDrawer("video-form", { plan: null });
      return;
    }

    const readyClips = plan.clips.filter(c => Boolean(c.selected_video_url)).length;
    const visualAssets = st.assets.filter(a => a.kind !== "style_anchor");
    const videoInbox = st.inbox.filter(i => i.kind === "video");
    const readyForBatch = plan.clips.some(c => c.task_ready && c.tasks[0]?.signature !== c.task_signature);
    const clipPath = cid => "/api/videos/" + encodeURIComponent(plan.id) + "/clips/" + encodeURIComponent(cid);
    const clipKey = cid => plan.id + "/" + cid;
    const reviewKey = (cid, role) => clipKey(cid) + "/" + role;

    const clipsHtml = plan.clips.map((clip, idx) => {
      const vp = clip.tasks.find(t => t.id === store.videoTaskViews.get(clipKey(clip.id))) ?? clip.tasks[0];
      const isNode = store.videoPromptChannel === "node";
      const promptText = isNode ? vp?.channels.local_video_nodes.positive : vp?.agent_brief;
      const taskOpts = (selected, affectsPrompt) => clip.tasks.map(task =>
        '<option value="' + esc(task.id) + '"' + (task.id === selected ? " selected" : "") + '>' +
        esc(task.id + (affectsPrompt && task.signature === clip.task_signature ? " · 当前关键帧" : "")) + '</option>'
      ).join("");

      const candChips = clip.candidates.map(c =>
        '<button type="button" class="btn subtle' + (c.is_selected ? " ok" : "") + '" data-vsel-clip="' + esc(clip.id) + '" data-vsel-cand="' + esc(c.id) + '">' +
        (c.is_selected ? "★ " : "") + esc(c.id + (c.task_id ? " / " + c.task_id : "") + " · " + c.seconds + "s") +
        '</button>'
      ).join("");

      return '<article class="video-clip-card">' +
        '<div class="between">' +
        '<div class="row"><span class="pill">#' + (idx + 1) + '</span><h3>' + esc(clip.title) + '</h3>' +
        '<span class="pill">' + clip.seconds + ' 秒</span>' +
        (clip.selected_video_url ? '<span class="pill selected">已选 ' + esc(clip.selected_candidate_id) + '</span>' : '<span class="pill empty">待导入视频</span>') +
        '</div>' +
        (st.bridges.blender.available && clip.blender
          ? '<button type="button" class="btn render subtle" data-vblend="' + esc(clip.id) + '">Blender 预演</button>'
          : '') +
        '</div>' +

        '<div class="clip-grid">' +
        '<div class="stack" style="gap:.58rem">' +
        '<strong>关键帧回收与采用</strong>' +
        '<div class="clip-keyframes">' +
        ["start", "end"].map(role => renderKeyframeSlot(clip, role, visualAssets, reviewKey(clip.id, role))).join("") +
        '</div></div>' +

        '<div class="stack" style="gap:.72rem">' +
        '<div class="prompt-box">' +
        '<div class="between"><strong>视频任务</strong><button type="button" class="btn primary subtle" data-vtask-create="' + esc(clip.id) +
        '"' + (clip.task_ready ? "" : " disabled") + '>' + (clip.tasks.length ? "生成新版任务" : "生成视频任务") + '</button></div>' +
        (!clip.task_ready ? '<p class="muted-sm">采用首帧和已绑定的尾帧后即可生成。</p>' : '') +
        (vp
          ? '<div class="row"><select data-vtask-view="' + esc(clip.id) + '" aria-label="查看交接任务版本">' +
            taskOpts(vp.id, true) + '</select>' +
            (vp.archive_url ? '<a class="btn subtle" href="' + esc(vp.archive_url) + '" download="' +
              esc(clip.id + "--" + vp.id + ".zip") + '">下载任务包</a>' : '') +
            '<button type="button" class="btn subtle" data-copy-vprompt="' + esc(clip.id) + '">复制提示词</button></div>' +
            '<textarea readonly id="vprompt-' + esc(clip.id) + '" aria-label="视频任务提示词" style="min-height:4.2rem;font-size:.86rem">' +
            esc(promptText) + '</textarea><span class="muted-sm">成片建议保存为 ' + esc(vp.return_filename) + '</span>'
          : '') +
        '</div>' +

        (clip.selected_video_url
          ? '<video class="clip-video-player" controls playsinline preload="metadata" src="' + esc(clip.selected_video_url) + '"></video>'
          : '') +
        (candChips ? '<div class="row"><span class="muted-sm">候选版本：</span>' + candChips + '</div>' : '') +

        '<div class="drop-banner" style="padding:.62rem .8rem">' +
        (clip.tasks.length ? '<label class="field">成片归属<select id="vimport-task-' + esc(clip.id) + '">' +
          '<option value="">已有视频 · 直接入库剪辑</option>' + taskOpts(store.videoResultTasks.get(clipKey(clip.id)), false) + '</select></label>' : '') +
        '<div class="row">' +
        '<button type="button" class="btn subtle primary" data-pick-video="' + esc(clip.id) + '">导入成片</button><span class="muted-sm">或拖入一个视频作候选</span>' +
        '<input type="file" id="vpick-' + esc(clip.id) + '" data-vupload="' + esc(clip.id) + '" accept="video/*" hidden>' +
        (videoInbox.length > 0
          ? '<select id="vinbox-' + esc(clip.id) + '" style="font-size:.8rem">' + videoInbox.map(vi => '<option value="' + esc(vi.name) + '">' + esc(vi.name + " (" + fmtBytes(vi.bytes) + ")") + '</option>').join("") + '</select>' +
            '<button type="button" class="btn subtle" data-vinbox-btn="' + esc(clip.id) + '">从收件箱直收</button>'
          : '') +
        '</div>' +
        '<div class="row" style="gap:.32rem">' +
        '<span class="muted-sm" style="font-size:.76rem">入点(秒):</span>' +
        '<input type="number" id="vtrim-' + esc(clip.id) + '" min="0" step="any" placeholder="原长" style="width:72px;padding:.22rem .4rem;font-size:.8rem">' +
        '<button type="button" class="chip-btn" data-vtrim-set="' + esc(clip.id) + '" data-val="">原长</button>' +
        '<button type="button" class="chip-btn" data-vtrim-set="' + esc(clip.id) + '" data-val="0">0s</button>' +
        '<button type="button" class="chip-btn" data-vtrim-set="' + esc(clip.id) + '" data-val="0.5">0.5s</button>' +
        '</div></div>' +
        '</div></div></article>';
    }).join("");

    root.innerHTML =
      '<div class="stack">' +
      '<div class="card between">' +
      '<div class="row">' +
      '<select id="video-select" aria-label="选择长视频筹备单">' +
      videos.map(v => '<option value="' + esc(v.id) + '"' + (v.id === plan.id ? " selected" : "") + '>' + esc(v.title) + '</option>').join("") +
      '</select>' +
      '<span class="pill ' + (readyClips === plan.clips.length && readyClips > 0 ? "selected" : "base_ref") + '">就绪 ' + readyClips + ' / ' + plan.clips.length + '</span>' +
      '<div class="segmented" data-liquid-id="video-pchan" role="group" aria-label="视频提示词模式">' +
      '<button type="button" class="seg-btn" data-vpchan="conversational" aria-pressed="' + (store.videoPromptChannel === "conversational") + '">对话式</button>' +
      '<button type="button" class="seg-btn" data-vpchan="node" aria-pressed="' + (store.videoPromptChannel === "node") + '">ComfyUI 视频</button>' +
      '</div></div>' +
      '<div class="row">' +
      '<button type="button" class="btn subtle" id="btn-edit-video">编辑片段</button>' +
      '<button type="button" class="btn subtle" id="btn-ready-tasks"' + (readyForBatch ? "" : " disabled") + '>生成就绪任务</button>' +
      '<button type="button" class="btn primary" id="btn-quick-nle"' + (readyClips === 0 ? " disabled" : "") + '>导出时间线</button>' +
      '</div></div>' +
      clipsHtml +
      '</div>';

    $("video-select").onchange = e => { store.videoId = e.target.value; renderVideos(); };
    $("btn-edit-video").onclick = () => openDrawer("video-form", { plan });
    $("btn-ready-tasks").onclick = async () => {
      const button = $("btn-ready-tasks");
      button.disabled = true;
      try {
        const response = await apiPostJson("/api/videos/" + encodeURIComponent(plan.id) + "/tasks", {}, { apply: false });
        response.created.forEach(task => {
          store.videoTaskViews.delete(clipKey(task.clip_id));
          store.videoResultTasks.set(clipKey(task.clip_id), task.id);
        });
        applyState(response.state);
        toast("已生成 " + response.created.length + " 个任务");
      } catch (err) { toast(err.message, "error"); button.disabled = false; }
    };
    $("btn-quick-nle").onclick = async () => {
      store.busy = true;
      toast("正在生成剪辑时间线包…", "info");
      try {
        await apiPostJson("/api/export/nle", { video_id: plan.id, build_roughcut: true });
        store.tab = "exports";
        store.exportSection = "nle";
        ensureGroupOpenForTab("exports");
        renderAll({ animateNav: true });
        toast("剪辑时间线包已导出。");
      } catch (err) { toast(err.message, "error"); }
      finally { store.busy = false; }
    };

    root.querySelectorAll("[data-vpchan]").forEach(btn => {
      btn.onclick = () => {
        store.videoPromptChannel = btn.dataset.vpchan;
        renderVideos();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
      };
    });
    root.querySelectorAll("[data-copy-vprompt]").forEach(btn => {
      btn.onclick = () => copyClipboard($("vprompt-" + btn.dataset.copyVprompt).value, "视频片段提示词");
    });
    root.querySelectorAll("[data-vtrim-set]").forEach(btn => {
      btn.onclick = () => { $("vtrim-" + btn.dataset.vtrimSet).value = btn.dataset.val; };
    });
    const updateKeyframe = async (control, payload) => {
      const { kfClip, kfRole } = control.dataset;
      const prevText = control.tagName === "BUTTON" ? control.textContent : null;
      control.disabled = true;
      if (prevText && payload.candidate_id) control.textContent = "采用中…";
      try {
        await apiPostJson(clipPath(kfClip) + "/keyframes/" + kfRole, payload);
        toast(payload.candidate_id ? "该镜关键帧已采用" : "关键帧资产已更新");
      } catch (err) { toast(err.message, "error"); renderVideos(); }
    };
    root.querySelectorAll("[data-kf-bind]").forEach(sel => {
      sel.onchange = () => updateKeyframe(sel, { asset_id: sel.value || null });
    });
    root.querySelectorAll("[data-kf-review]").forEach(sel => {
      sel.onchange = () => {
        store.keyframeReviews.set(reviewKey(sel.dataset.kfClip, sel.dataset.kfRole), sel.value);
        renderVideos();
      };
    });
    root.querySelectorAll("[data-kf-create]").forEach(btn => {
      btn.onclick = () => updateKeyframe(btn, { create: true });
    });
    root.querySelectorAll("[data-kf-adopt]").forEach(btn => {
      btn.onclick = () => updateKeyframe(btn, { asset_id: btn.dataset.kfAsset, candidate_id: btn.dataset.kfAdopt });
    });
    root.querySelectorAll("[data-kf-gallery]").forEach(btn => {
      btn.onclick = () => {
        const target = st.assets.find(a => a.id === btn.dataset.kfGallery);
        store.assetId = btn.dataset.kfGallery;
        store.assetCategory = target ? assetCategoryOf(target.kind) : "all";
        store.sceneSubFilter = "all";
        store.focusedCandId = null;
        store.tab = "gallery";
        ensureGroupOpenForTab("gallery");
        renderAll({ animateNav: true });
      };
    });
    root.querySelectorAll("[data-vtask-view]").forEach(sel => {
      sel.onchange = () => { store.videoTaskViews.set(clipKey(sel.dataset.vtaskView), sel.value); renderVideos(); };
    });
    root.querySelectorAll("[id^='vimport-task-']").forEach(sel => {
      sel.onchange = () => store.videoResultTasks.set(clipKey(sel.id.slice("vimport-task-".length)), sel.value);
    });
    root.querySelectorAll("[data-vtask-create]").forEach(btn => {
      btn.onclick = async () => {
        const cid = btn.dataset.vtaskCreate;
        btn.disabled = true;
        try {
          const response = await apiPostJson(clipPath(cid) + "/tasks", {}, { apply: false });
          store.videoTaskViews.set(clipKey(cid), response.task.id);
          store.videoResultTasks.set(clipKey(cid), response.task.id);
          applyState(response.state);
          toast("视频任务 " + response.task.id + " 已生成，成片归属已自动指向该版本");
        } catch (err) { toast(err.message, "error"); btn.disabled = false; }
      };
    });
    root.querySelectorAll("[data-vsel-clip]").forEach(btn => {
      btn.onclick = async () => {
        try {
          await apiPostJson("/api/videos/" + encodeURIComponent(plan.id) + "/clips/" + encodeURIComponent(btn.dataset.vselClip) + "/select", { candidate_id: btn.dataset.vselCand });
          toast("已切换采用视频为 " + btn.dataset.vselCand);
        } catch (err) { toast(err.message, "error"); }
      };
    });
    root.querySelectorAll("[data-vupload]").forEach(inp => {
      const upload = async (f, select) => {
        if (!f || store.busy) return;
        if (!/\.(mp4|mov|mkv|webm)$/i.test(f.name)) return toast("请提供 MP4、MOV、MKV 或 WebM 视频", "error");
        const cid = inp.dataset.vupload;
        const trimVal = $("vtrim-" + cid).value.trim();
        store.busy = true;
        toast("正在导入视频片段 " + f.name + "…", "info");
        try {
          await apiPostBinary("/api/videos/" + encodeURIComponent(plan.id) + "/clips/" + encodeURIComponent(cid) + "/candidates", {
            trim_in: trimVal === "" ? null : trimVal,
            source: "工作台上传",
            select,
            task_id: $("vimport-task-" + cid)?.value || null,
          }, f);
          toast(select ? "片段视频已导入并设为采用" : "已复制为视频候选");
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; }
      };
      inp.onchange = () => upload(inp.files?.[0], true);
      bindDrop(inp.closest(".drop-banner"), files => {
        if (files.length !== 1) return toast("请一次拖入一个视频", "error");
        upload(files[0], false);
      });
    });
    root.querySelectorAll("[data-pick-video]").forEach(btn => {
      btn.onclick = () => $("vpick-" + btn.dataset.pickVideo).click();
    });
    root.querySelectorAll("[data-vinbox-btn]").forEach(btn => {
      btn.onclick = async () => {
        const cid = btn.dataset.vinboxBtn;
        const fname = $("vinbox-" + cid).value;
        const trimVal = $("vtrim-" + cid).value.trim();
        store.busy = true;
        try {
          await apiPostJson("/api/videos/" + encodeURIComponent(plan.id) + "/clips/" + encodeURIComponent(cid) + "/candidates", {
            inbox_file: fname,
            trim_in: trimVal === "" ? null : trimVal,
            select: true,
            task_id: $("vimport-task-" + cid)?.value || null,
          });
          toast("已从收件箱直收视频片段");
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; }
      };
    });
    root.querySelectorAll("[data-vblend]").forEach(btn => {
      btn.onclick = async () => {
        store.busy = true;
        toast("正在调用 Blender 渲染三维预演…", "info");
        try {
          await apiPostJson("/api/videos/" + encodeURIComponent(plan.id) + "/clips/" + encodeURIComponent(btn.dataset.vblend) + "/render-blender", {});
          toast("Blender 预演已渲染");
        } catch (err) { toast(err.message, "error"); }
        finally { store.busy = false; }
      };
    });
  }

  return { renderVideos };
}
