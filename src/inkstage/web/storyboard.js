import { syncSegmentedLiquidPills } from "/web/liquid_motion.js";
import { mountFileDrop } from "/web/file_drop.js";
import { mountEditor } from "/web/editor_rail.js";
import { openRehearsal } from "/web/rehearsal.js";

/* =========================================================
 * TAB 1: 剧本与故事板（慢节奏实景舞台 + 渐进折叠编辑）
 * ========================================================= */
export function createStoryboard(ui) {
  const {
    KIND_LABELS, STAGE_LABELS, TRANSITION_LABELS, store, $, esc,
    toast, apiPostJson, assetCategoryOf, applyState, ensureGroupOpenForTab, setContextTopbar,
    renderAll, openDrawer,
  } = ui;

  const screenFields = ["asset_id", "speaker", "speaker_portrait_id", "text", "transition", "tension_note", "sfx", "voice", "bgm"];

  // Construct a view for this page only. Readiness, exports and adoption always
  // use the saved records, including when a missing diff borrows its parent.
  const previews = new WeakMap();
  function previewChapter(ch) {
    if (!ch) return ch;
    if (!previews.has(ch)) {
      const byId = new Map(store.state.assets.map(a => [a.id, a]));
      const latest = a => a?.candidates.filter(c => !c.archived && c.url).at(-1);
      const screens = ch.screens.map(record => {
        const portrait = byId.get(record.speaker_portrait_id);
        const trialPortrait = !record.speaker_portrait_url && portrait?.kind === "portrait" && latest(portrait);
        const s = trialPortrait ? { ...record, speaker_portrait_url: trialPortrait.url, trialPortrait: trialPortrait.id } : record;
        if (s.visual_stage === "selected" || s.is_interlude) return s;
        const asset = byId.get(s.asset_id);
        const own = latest(asset);
        const parent = asset?.kind === "diff" && byId.get(asset.parent_asset_id);
        const borrowed = parent && (parent.candidates.find(c => c.is_selected && c.url) || latest(parent));
        const image = own || borrowed;
        if (!image) return s;
        return { ...s, image_url: image.url, thumb_url: image.thumb_url,
          trialLabel: (own ? "试放候选 " : "借用母图 ") + image.id, borrowed: !own };
      });
      previews.set(ch, { ...ch, screens });
    }
    return previews.get(ch);
  }

  const saving = new Set();
  const sfxPlayer = new Audio();
  const voicePlayer = new Audio();
  const musicPlayer = new Audio();
  musicPlayer.loop = true;
  let stageTransToken = 0;
  function stopStage() {
    clearStageTimers();
    stageTransToken++;
    sfxPlayer.pause();
    voicePlayer.pause();
    musicPlayer.pause();
    store.pendingStageTransition = null;
  }
  let stageTimers = [];
  function clearStageTimers() {
    stageTimers.forEach(t => clearTimeout(t));
    stageTimers = [];
  }

  function readScreenFields(form) {
    const fields = new FormData(form);
    return Object.fromEntries(screenFields.map(field => {
      const value = (fields.get(field) || "").toString();
      return [field, ["asset_id", "speaker_portrait_id", "sfx", "bgm", "voice", "transition"].includes(field) ? value || null : value];
    }));
  }

  function navigateScreen(nextScreenId, { triggerTransition = false, playSfx = false } = {}) {
    clearStageTimers();
    const token = ++stageTransToken;
    const saved = store.state?.chapters.find(c => c.id === store.chapterId);
    const ch = store.trial ? previewChapter(saved) : saved;
    const prevScr = ch?.screens.find(s => s.id === store.screenId);
    const nextScr = ch?.screens.find(s => s.id === nextScreenId);
    if (!nextScr) return;

    const reduced = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    const t = triggerTransition && !reduced ? (nextScr.transition || "") : "";
    const isCurtain = ["fade_black", "long_fade_black", "fade_white"].includes(t);
    const isDissolve = ["dissolve", "slow_dissolve"].includes(t) && (nextScr.asset_id !== prevScr?.asset_id);

    const finishCommit = stageReveal => {
      if (token !== stageTransToken || store.tab !== "storyboard" || store.chapterId !== ch.id) return;
      store.pendingStageTransition = stageReveal;
      store.screenId = nextScr.id;
      renderStoryboard();
      requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
      if (playSfx && nextScr.sfx_url) {
        sfxPlayer.src = nextScr.sfx_url;
        sfxPlayer.play().catch(() => {});
      }
    };

    // 严格三段式“先视觉变化，再出字幕”：阶段 1 先在当前旧舞台淡出旧字并拉下黑/柔白幕帘
    const oldCurtain = $("stage-curtain");
    const oldDlg = $("stage-dialogue");
    const oldInterludeText = $("stage-interlude-text");
    if (isCurtain && oldCurtain) {
      const inMs = t === "long_fade_black" ? 600 : 420;
      oldDlg?.classList.add("text-hidden");
      oldInterludeText?.classList.add("text-hidden");
      oldCurtain.classList.toggle("white", t === "fade_white");
      oldCurtain.style.transition = "opacity " + inMs + "ms cubic-bezier(.4,0,.2,1)";
      oldCurtain.classList.add("is-covered");
      stageTimers.push(setTimeout(() => {
        finishCommit({ kind: "curtain", mode: t, prevImageUrl: prevScr?.image_url || null });
      }, inMs));
      return;
    }

    if (isDissolve) {
      oldDlg?.classList.add("text-hidden");
      finishCommit({ kind: "dissolve", mode: t, prevImageUrl: prevScr?.image_url || null });
      return;
    }

    finishCommit(null);
  }

  function renderStoryboard() {
    const stageReveal = store.pendingStageTransition;
    stopStage();
    const st = store.state;
    const root = $("tab-root");
    const chapters = st.chapters;
    const savedChapter = chapters.find(c => c.id === store.chapterId) ?? chapters[0];
    const preview = previewChapter(savedChapter);
    const ch = store.trial ? preview : savedChapter;

    if (!ch) {
      setContextTopbar("创作", "剧本故事板",
        '<button type="button" class="btn primary" id="top-btn-import-md">导入 Markdown 剧本</button>');
      $("top-btn-import-md").onclick = () => openDrawer("md-editor", { chapterId: null });
      root.innerHTML =
        '<section class="card" style="max-width:680px;margin:1.5rem auto;text-align:center;padding:2.2rem">' +

        '<h2 style="margin:.4rem 0">还没有剧本章节</h2>' +
        '<p class="muted-sm" style="margin:.4rem auto 1.2rem;max-width:48ch">从一句想法或一份剧本开始。自动编排会拆分场景与对白，整理需要绘制的画面。</p>' +
        '<div id="empty-story-drop"></div>' +
        '<div class="row" style="justify-content:center">' +
        '<button type="button" class="btn primary" id="btn-empty-prepare">自动编排</button>' +
        '<button type="button" class="btn" id="btn-empty-md">导入 Markdown 分屏剧本</button>' +
        '<button type="button" class="btn" id="btn-empty-ms">查阅 / 粘贴小说原文</button>' +
        '</div></section>';
      mountFileDrop(ui, $("empty-story-drop"), "manuscript", names =>
        openDrawer("production", names.length === 1 ? {source:names[0]} : null));
      $("btn-empty-prepare").onclick = () => openDrawer("production");
      $("btn-empty-md").onclick = () => openDrawer("md-editor", { chapterId: null });
      $("btn-empty-ms").onclick = () => openDrawer("manuscript");
      return;
    }

    const screens = ch.screens;
    let scrIdx = screens.findIndex(s => s.id === store.screenId);
    if (scrIdx < 0) scrIdx = 0;
    const scr = screens[scrIdx] ?? null;
    store.screenId = scr?.id ?? null;
    const draftKey = scr && (ch.id + ":" + scr.id);
    const draft = store.screenDrafts.get(draftKey);
    const edit = draft ? { ...scr, ...draft.changes } : scr;
    const readyScreens = screens.filter(s => s.visual_ready).length;
    const trialCount = new Set(preview.screens.filter(s => s.trialLabel && !s.borrowed).map(s => s.asset_id)).size;
    const hasTrial = preview.screens.some(s => s.trialLabel || s.trialPortrait);
    const boxRatioPct = Math.round((st.project.dialogue_box_ratio ?? 0.25) * 100);

    setContextTopbar(
      "创作",
      ch.title,
      '<button type="button" class="btn subtle" id="top-btn-edit-md">编剧本</button>' +
      '<button type="button" class="btn primary" id="top-btn-add-screen">+ 新幕</button>'
    );

    const buildScreens = () => {
      const railParts = [];
    screens.forEach((item, idx) => {
      const tr = item.transition;
      if (tr && ["fade_black", "long_fade_black", "fade_white"].includes(tr)) {
        railParts.push('<div class="scene-divider">' + esc(TRANSITION_LABELS[tr] || tr) + '</div>');
      }
      let thumb;
      if (item.is_interlude) {
        thumb = '<div class="thumb-mini interlude-mini' + (tr === "fade_white" ? " white" : "") + '"><span>' + (tr === "fade_white" ? "柔白" : "黑场") + '</span></div>';
      } else {
        thumb = '<div class="thumb-mini">' +
          (item.thumb_url ? '<img src="' + esc(item.thumb_url) + '" alt="" loading="lazy" decoding="async">' : '<span>待配图</span>') +
          '</div>';
      }
      const previewText = (item.speaker ? "【" + item.speaker + "】" : "") + (item.text || "（空白台词）");
      railParts.push(
        '<button type="button" class="screen-card" data-screen="' + esc(item.id) + '" data-keywords="' + esc([item.asset_id, item.asset_title, item.speaker_portrait_id, item.speaker_portrait_title, ...item.overlay_ids, item.tension_note].join(" ")) + '" data-pending="' + !item.visual_ready + '" aria-pressed="' + (scr?.id === item.id) + '">' +
        thumb +
        '<div class="screen-card-body">' +
        '<div class="screen-card-top"><span class="screen-card-id"><span class="draft-marker"' +
          (store.screenDrafts.has(ch.id + ":" + item.id) ? "" : " hidden") + '>未存 </span>#' + (idx + 1) + ' · ' + esc(item.id) + '</span>' +
        '<span class="pill ' + esc(item.visual_stage) + '">' + esc(item.trialLabel ? (item.borrowed ? "借母图" : "试放") : item.missing_layers.length ? "待补图层" : STAGE_LABELS[item.visual_stage] ?? item.visual_stage) + '</span></div>' +
        '<div class="screen-card-text">' + esc(previewText) + '</div>' +
        '</div></button>'
      );
    });

      return railParts.join("");
    };

    const deferText = Boolean(stageReveal);

    let stageHtml = "";
    if (!scr) {
      stageHtml = '<div class="card"><p class="muted-sm">此章节暂时还没有分屏。点击右上角「+ 新幕」开始编排。</p></div>';
    } else {
      let overlayHtml = "";
      if (!scr.is_interlude) {
        if (store.dialogueStyle === "guide") {
          overlayHtml = '<div class="vn-dialogue-overlay guide-only" style="height:' + boxRatioPct + '%">底部 ' + boxRatioPct + '% 视觉小说对话框安全区</div>';
        } else if (store.dialogueStyle !== "hidden") {
          const cls = (store.dialogueStyle === "classic" ? "vn-dialogue-overlay classic" : "vn-dialogue-overlay") + (deferText ? " text-hidden" : "");
          const choicesHtml = (scr.choices ?? []).length
            ? '<div class="vn-choices-overlay">' + scr.choices.map((c, i) =>
                '<button type="button" class="vn-choice-pill" data-jump="' + esc(c.jump || "") + '" data-choice-idx="' + i + '">' + esc(c.text) + '</button>'
              ).join("") + '</div>'
            : "";
          let portraitHtml = "";
          if (scr.speaker_portrait_url) {
            portraitHtml = '<div class="vn-side-portrait" title="对白半身像 · ' + esc(scr.speaker_portrait_title || scr.speaker_portrait_id) + '">' +
              '<img src="' + esc(scr.speaker_portrait_url) + '" alt="' + esc(scr.speaker || scr.speaker_portrait_id) + '"></div>';
          }
          overlayHtml =
            '<div id="stage-dialogue" class="' + cls + '" style="min-height:' + boxRatioPct + '%">' +
            portraitHtml +
            '<div class="vn-dialogue-content">' +
            (scr.speaker ? '<div class="vn-speaker-tag">' + esc(scr.speaker) + '</div>' : '') +
            '<div class="vn-line-text">' + esc(scr.text || "……") + '</div>' +
            choicesHtml +
            '</div></div>';
        }
      }

      const assetOptions = ['<option value="">（无绑定画面 / 纯黑或柔白过场）</option>'].concat(
        st.assets.filter(a => ["cg", "bg", "diff"].includes(a.kind)).map(a =>
          '<option value="' + esc(a.id) + '"' + (a.id === edit.asset_id ? " selected" : "") + '>' +
          esc("[" + (KIND_LABELS[a.kind] || a.kind) + "] " + a.title + " (" + (STAGE_LABELS[a.active_stage] || "") + ")") +
          '</option>'
        )
      ).join("");

      const portraitOptions = ['<option value="">（画内人物清晰 · 不显示侧边小像）</option>'].concat(
        st.assets.filter(a => a.kind === "portrait" || (a.kind === "character" && a.id === edit.speaker_portrait_id)).map(a =>
          '<option value="' + esc(a.id) + '"' + (a.id === edit.speaker_portrait_id ? " selected" : "") + '>' +
          esc(a.title + " (" + a.id + ")") +
          '</option>'
        )
      ).join("");

      const transOptions = Object.entries(TRANSITION_LABELS).map(([k, lbl]) =>
        '<option value="' + esc(k) + '"' + ((edit.transition || "") === k ? " selected" : "") + '>' + esc(lbl) + '</option>'
      ).join("");

      const imgAnimClass = stageReveal?.kind === "dissolve"
        ? (stageReveal.mode === "slow_dissolve" ? "stage-main-img stage-slow-dissolve" : "stage-main-img stage-dissolve")
        : "stage-main-img";
      const missingOverlays = scr.missing_layers.filter(id => id !== scr.speaker_portrait_id);
      const startCovered = stageReveal?.kind === "curtain";
      const curtainWhite = stageReveal?.mode === "fade_white";
      const curtainClass = "stage-curtain" + (curtainWhite ? " white" : "") + (startCovered ? " is-covered" : "");
      const prevImgHtml = stageReveal?.kind === "dissolve" && stageReveal.prevImageUrl
        ? '<img class="stage-prev-img" src="' + esc(stageReveal.prevImageUrl) + '" alt="" style="opacity:1" aria-hidden="true">'
        : '';

      const stageMediaHtml = scr.is_interlude
        ? '<div class="stage-interlude' + (scr.transition === "fade_white" ? " white" : "") + '"><div id="stage-interlude-text" class="stage-interlude-text' + (deferText ? " text-hidden" : "") + '">' + esc(scr.text || "……") + '</div></div>'
        : scr.image_url
          ? prevImgHtml + '<img class="' + imgAnimClass + '" src="' + esc(scr.image_url) + '" alt="' + esc(scr.asset_title) + '">'
          : '<div class="empty-stage"><div><strong>此幕尚未配图</strong><p class="muted-sm" style="color:#a59cb5;margin-top:.3rem">进入左侧「资产」对应分类生成并拖入候选图即可实时同步到此舞台</p></div></div>';

      const advDirty = draft && ["asset_id", "speaker_portrait_id", "transition", "tension_note", "sfx", "bgm", "voice"].some(k => Object.hasOwn(draft.changes, k));
      const advOpen = store.screenAdvancedOpen || advDirty;

      stageHtml =
        '<div class="card stack">' +
        '<div class="between">' +
        '<div class="row">' +
        '<span class="pill">第 ' + (scrIdx + 1) + ' / ' + screens.length + ' 幕 · ' + esc(scr.id) + '</span>' +
        '<span class="pill ' + esc(scr.visual_stage) + '">' + esc(scr.trialLabel || STAGE_LABELS[scr.visual_stage]) + '</span>' +
        (missingOverlays.length ? '<span class="pill empty">待补图层 · ' + esc(missingOverlays.join("、")) + '</span>' : '') +
        (scr.transition && scr.transition !== "cut" ? '<span class="pill interlude">' + esc(TRANSITION_LABELS[scr.transition] || scr.transition) + '</span>' : '') +
        (scr.speaker_portrait_id ? '<button type="button" id="btn-jump-portrait" class="pill character" title="在画廊查看对白小像">' + (scr.trialPortrait ? '小像试放 · ' : scr.speaker_portrait_url ? '对白半身像 · ' : '小像待画 · ') + esc(scr.speaker_portrait_title || scr.speaker_portrait_id) + ' ↗</button>' : '') +
        (scr.sfx ? '<span class="pill">音效</span>' : '') +
        '</div>' +
        '<div class="row">' +
        (!scr.is_interlude
          ? '<div class="segmented" data-liquid-id="dlg-style" role="group" aria-label="对话框预览样式">' +
            [['gradient', '通栏'], ['classic', '浮框'], ['guide', '安全线'], ['hidden', '纯图']].map(([k, lbl]) =>
              '<button type="button" class="seg-btn" data-dlg-style="' + k + '" aria-pressed="' + (store.dialogueStyle === k) + '">' + lbl + '</button>'
            ).join("") +
            '</div>'
          : '') +
        '<button type="button" class="btn primary" id="btn-rehearse" title="只读排演本章，试换一幕并连看前后">从这句排演</button>' +
        (scr.asset_id ? '<button type="button" class="btn subtle" id="btn-jump-asset">关联资产</button>' : '') +
        '</div></div>' +

        '<div class="vn-stage' + (store.trial && scr.image_url && ["gradient","classic"].includes(store.dialogueStyle) ? ' trial-stage' : '') + '">' +
        stageMediaHtml +
        (scr.overlay_urls || []).map(url => '<img class="stage-layer" src="' + esc(url) + '" alt="">').join("") +
        '<div class="vn-hud-top"' + (store.dialogueStyle === "hidden" ? " hidden" : "") + '>' +
        '<span class="hud-chip">' + esc(scr.asset_title) + '</span>' +
        '<span class="hud-chip">' + esc(st.project.canvas.join(" × ")) + '</span>' +
        '</div>' +
        overlayHtml +
        '<div id="stage-curtain" class="' + curtainClass + '" aria-hidden="true"></div>' +
        '</div>' +

        '<div class="between">' +
        '<div class="row">' +
        '<button type="button" class="btn" id="btn-scr-prev"' + (scrIdx <= 0 ? " disabled" : "") + '>← 上一幕</button>' +
        '<button type="button" class="btn primary" id="btn-scr-next"' + (scrIdx >= screens.length - 1 ? " disabled" : "") + '>下一幕 →</button>' +
        (scr.sfx_url ? '<button type="button" class="btn subtle" id="btn-play-sfx">试听音效</button>' : '') +
        '</div>' +
        '<span class="muted-sm" style="max-width:46ch;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="' + esc(scr.tension_note || "") + '">' +
        (scr.tension_note ? esc(scr.tension_note) : '键盘 ← / → 切换分屏') + '</span>' +
        '</div>' +
        '</div>' +

        // 极简台词编辑 + 折叠式高级选项
        '<form id="screen-edit-form" class="stack">' +
        '<div class="card stack" style="gap:.65rem">' +
        '<div class="between">' +
        '<strong>台词编辑</strong>' +
        '<div class="row">' +
        '<span class="muted-sm" id="screen-draft-note"' + (draft ? "" : " hidden") + '>有未保存改动</span>' +
        '<button type="button" class="btn subtle" id="btn-discard-screen-draft"' + (draft ? "" : " hidden") + '>放弃</button>' +
        '<button type="submit" class="btn primary" title="Ctrl + S"' + (draft ? "" : " disabled") + '>保存本幕</button>' +
        '</div></div>' +
        '<div class="form-2col form-dialogue-row">' +
        '<label class="field">说话人（留空为旁白）<input name="speaker" value="' + esc(edit.speaker) + '" placeholder="旁白"></label>' +
        '<label class="field">本幕台词 / 过场文字<textarea name="text" rows="2">' + esc(edit.text) + '</textarea></label>' +
        '</div>' +
        '</div>' +

        '<details class="disclosure-card" id="screen-advanced-box"' + (advOpen ? " open" : "") + '>' +
        '<summary class="disclosure-head">' +
        '<div class="row"><strong>画面镜头、侧边小像与换场节奏</strong>' +
        '<span class="muted-sm">' + esc((edit.asset_id || "黑/白过场") + " · " + (TRANSITION_LABELS[edit.transition || ""] || edit.transition) + (edit.speaker_portrait_id ? (" · 小像:" + edit.speaker_portrait_id) : "")) + '</span></div>' +
        '<span class="disclosure-chevron" aria-hidden="true">›</span>' +
        '</summary>' +
        '<div class="disclosure-body stack" style="gap:.65rem">' +
        '<div class="form-2col">' +
        '<label class="field">绑定全屏镜头（CG / 衍生差分 / 背景）<select name="asset_id">' + assetOptions + '</select></label>' +
        '<label class="field">段落换场节奏（严格先视觉后字幕）<select name="transition">' + transOptions + '</select></label>' +
        '</div>' +
        '<div class="form-2col">' +
        '<label class="field">对话侧边小像（画内人物清晰时留空）<select name="speaker_portrait_id">' + portraitOptions + '</select></label>' +
        '<label class="field">音效相对路径（可选）<input name="sfx" value="' + esc(edit.sfx || "") + '" placeholder="audio/rain.wav"></label>' +
        '</div>' +
        '<div class="form-2col">' +
        '<label class="field">配乐路径（留空延续，stop 停止）<input name="bgm" value="' + esc(edit.bgm) + '" placeholder="audio/theme.wav"></label>' +
        '<label class="field">台词语音路径<input name="voice" value="' + esc(edit.voice) + '" placeholder="audio/voice.wav"></label></div>' +
        '<div class="row">' +
        (scr.bgm_url ? '<button class="btn subtle" type="button" id="play-music">试听配乐</button>' : '') +
        (scr.voice_url ? '<button class="btn subtle" type="button" id="play-voice">试听语音</button>' : '') +
        '</div>' +
        '<label class="field">电影机位与情绪张力备注<textarea name="tension_note" rows="2">' + esc(edit.tension_note) + '</textarea></label>' +
        '<div class="between" style="padding-top:.3rem;border-top:1px solid var(--line)">' +
        '<span class="muted-sm">移除分屏不会删除已生成的视觉资产。</span>' +
        '<button type="button" class="btn subtle danger" id="btn-del-screen">删除此幕</button>' +
        '</div>' +
        '</div></details></form>';
    }

    const header =
      '<div class="between">' +
      '<select id="chapter-select" aria-label="选择章节" style="flex:1">' +
      chapters.map(c => '<option value="' + esc(c.id) + '"' + (c.id === ch.id ? " selected" : "") + '>' + esc(c.title) + '</option>').join("") +
      '</select>' +
      '<button type="button" class="btn subtle" id="btn-import-md" title="导入新章节">+ 章</button>' +
      '</div>' +
      (hasTrial ? '<button id="trial-toggle" type="button" class="btn subtle" aria-pressed="' + store.trial +
        '" title="只预览未定稿分镜的最新候选。缺衍生图时借用母图，不会更改采用或导出。">' +
        (store.trial ? '退出试放 · 未改定稿' : '试放候选' + (trialCount ? ' · ' + trialCount + ' 张' : '')) + '</button>' : '') +
      '<div class="story-count"><strong>' + readyScreens + ' / ' + screens.length + ' 幕就绪</strong>' +
      (store.trial ? '<span>' + screens.filter(s => s.trialLabel && !s.borrowed).length + ' 幕试放 · ' +
        screens.filter(s => s.borrowed).length + ' 幕借图</span>' :
        '<span>' + screens.filter(s => s.visual_stage === "base_ref").length + ' 白模 · ' +
        screens.filter(s => s.visual_stage === "empty").length + ' 待配图</span>') + '</div>';
    mountEditor(root, {
      snapshot: ch, scope: "story:" + ch.id, selected: scr?.id, header, rows: buildScreens, detail: stageHtml,
      onSelect: id => navigateScreen(id, { triggerTransition: true, playSfx: false }),
    });

    if ($("trial-toggle")) $("trial-toggle").onclick = () => {
      store.trial = !store.trial;
      const url = new URL(location.href);
      if (store.trial) url.searchParams.set("trial", "1");
      else url.searchParams.delete("trial");
      history.replaceState(null, "", url);
      renderStoryboard();
      requestAnimationFrame(() => syncSegmentedLiquidPills(root, { animate: false }));
    };

    // 严格三段式“先视觉变化 → 停顿/稳住 → 再浮现字幕”阶段 2 & 3 调度
    if (stageReveal && scr) {
      const token = stageTransToken;
      const curtain = $("stage-curtain");
      const dlg = $("stage-dialogue");
      const interludeText = $("stage-interlude-text");
      const revealText = () => {
        if (token !== stageTransToken) return;
        dlg?.classList.remove("text-hidden");
        interludeText?.classList.remove("text-hidden");
      };
      if (stageReveal.kind === "curtain" && curtain) {
        const holdMs = stageReveal.mode === "long_fade_black" ? 340 : 210;
        const outMs = stageReveal.mode === "long_fade_black" ? 720 : 520;
        if (scr.is_interlude) {
          // 纯黑/柔白过场幕：幕帘本身与过场底色同色，平滑撤幕零闪屏，呼吸停顿后缓现居中字幕
          requestAnimationFrame(() => {
            curtain.style.transition = "opacity 160ms ease";
            curtain.classList.remove("is-covered");
          });
          stageTimers.push(setTimeout(revealText, holdMs + 80));
        } else {
          // 实景全屏画面幕：先在黑/白幕帘下呼吸停顿 → 先揭幕让纯视觉画面完整亮相 → 再延迟浮现对话框与字幕
          stageTimers.push(setTimeout(() => {
            if (token !== stageTransToken) return;
            curtain.style.transition = "opacity " + outMs + "ms cubic-bezier(.22,1,.36,1)";
            curtain.classList.remove("is-covered");
            stageTimers.push(setTimeout(revealText, outMs + 40));
          }, holdMs));
        }
      } else if (stageReveal.kind === "dissolve") {
        // 溶图换景：先让新镜头画面溶入稳住，再浮现对话框与台词
        stageTimers.push(setTimeout(revealText, stageReveal.mode === "slow_dissolve" ? 1160 : 660));
      }
    }

    $("chapter-select").onchange = e => {
      store.chapterId = e.target.value;
      store.screenId = null;
      renderAll({ animateNav: false });
    };
    $("top-btn-edit-md").onclick = () => {
      const unsaved = screens.find(item => store.screenDrafts.has(ch.id + ":" + item.id));
      if (unsaved) {
        navigateScreen(unsaved.id);
        toast("请先保存或放弃 " + unsaved.id + " 的草稿，再编辑整章。", "info");
        return;
      }
      openDrawer("md-editor", { chapterId: ch.id });
    };
    $("btn-import-md").onclick = () => openDrawer("md-editor", { chapterId: null });
    $("top-btn-add-screen").onclick = async () => {
      let nextNum = screens.length + 1;
      const ids = new Set(screens.map(screen => screen.id));
      const screenId = () => "s" + String(nextNum).padStart(3, "0");
      while (ids.has(screenId())) nextNum++;
      const newId = screenId();
      try {
        await apiPostJson("/api/chapters/" + encodeURIComponent(ch.id) + "/screens", {
          id: newId,
          create: true,
          asset_id: scr?.asset_id || null,
          text: "新的一幕台词……",
          after_screen_id: scr?.id || null,
        });
        store.screenId = newId;
        renderAll({ animateNav: false });
        toast("已新增分屏 " + newId);
      } catch (err) { toast(err.message, "error"); }
    };

    if (scr) {
      $("btn-rehearse").onclick = () => {
        stopStage();
        openRehearsal({
          load: async selection => (await ui.apiPostJson("/api/rehearsal", {
            chapter: ch.id, screen: scr.id, selection,
          }, { apply: false })).plan,
          drafts: screens.some(s => store.screenDrafts.has(ch.id + ":" + s.id)),
        });
      };
      for (const [id, url, player] of [["play-music", scr.bgm_url, musicPlayer], ["play-voice", scr.voice_url, voicePlayer]]) {
        const control = $(id);
        if (!control) continue;
        const name = control.textContent;
        control.onclick = async () => {
          if (!player.paused) { player.pause(); control.textContent = name; return; }
          player.src = url;
          player.onended = () => { control.textContent = name; };
          try { await player.play(); control.textContent = "停止试听"; }
          catch { toast("无法播放音频，请检查文件格式。", "error"); }
        };
      }
      root.querySelectorAll("[data-dlg-style]").forEach(btn => {
        btn.onclick = () => {
          store.dialogueStyle = btn.dataset.dlgStyle;
          renderStoryboard();
          requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
        };
      });
      $("btn-jump-asset")?.addEventListener("click", () => ui.showAsset(scr.asset_id));
      $("btn-jump-portrait")?.addEventListener("click", () => ui.showAsset(scr.speaker_portrait_id));
      $("btn-scr-prev").onclick = () => {
        if (scrIdx > 0) navigateScreen(screens[scrIdx - 1].id, { triggerTransition: false, playSfx: false });
      };
      $("btn-scr-next").onclick = () => {
        if (scrIdx < screens.length - 1) navigateScreen(screens[scrIdx + 1].id, { triggerTransition: true, playSfx: true });
      };
      $("btn-play-sfx")?.addEventListener("click", () => {
        sfxPlayer.src = scr.sfx_url;
        sfxPlayer.play().catch(() => toast("浏览器拦截了音频播放", "info"));
      });
      root.querySelectorAll(".vn-choice-pill").forEach(btn => {
        btn.onclick = () => {
          const target = btn.dataset.jump;
          if (target && screens.some(s => s.id === target)) {
            navigateScreen(target, { triggerTransition: true, playSfx: true });
            toast("已跳转至分屏 " + target, "info");
          }
        };
      });
      $("screen-advanced-box")?.addEventListener("toggle", e => {
        store.screenAdvancedOpen = e.currentTarget.open;
      });
      $("btn-del-screen").onclick = async () => {
        if (!await inkConfirm("关联插画资产将保留。","移除分屏 " + scr.id + "？","移除","取消",true)) return;
        try {
          await apiPostJson("/api/chapters/" + encodeURIComponent(ch.id) + "/screens/" + encodeURIComponent(scr.id) + "/delete", {
            expected_fields: Object.fromEntries([...screenFields, "overlay_ids", "choices"].map(k => [k, scr[k]])),
          });
          store.screenDrafts.delete(draftKey);
          toast("已删除分屏 " + scr.id);
        } catch (err) { toast(err.message, "error"); }
      };
      const form = $("screen-edit-form");
      // Preserve an external reference even when its asset or custom transition
      // is unavailable in this workbench's dropdown.
      for (const name of ["asset_id", "speaker_portrait_id", "transition"]) {
        const field = form.elements.namedItem(name);
        if (edit[name] && field.value !== edit[name]) {
          field.add(new Option(edit[name] + "（当前引用）", edit[name], true, true));
        }
      }
      const marker = root.querySelector('[data-screen="' + scr.id + '"] .draft-marker');
      const captureDraft = () => {
        const previous = store.screenDrafts.get(draftKey);
        const base = {};
        const changes = {};
        for (const [field, value] of Object.entries(readScreenFields(form))) {
          const initial = Object.hasOwn(previous?.changes ?? {}, field) ? previous.base[field] : scr[field];
          if (value !== initial) {
            base[field] = initial;
            changes[field] = value;
          }
        }
        if (Object.keys(changes).length) store.screenDrafts.set(draftKey, { base, changes });
        else store.screenDrafts.delete(draftKey);
        const dirty = store.screenDrafts.has(draftKey);
        form.querySelector('[type="submit"]').disabled = !dirty || saving.has(draftKey);
        $("screen-draft-note").hidden = !dirty;
        if (marker) marker.hidden = !dirty;
        $("btn-discard-screen-draft").hidden = !dirty;
      };
      form.addEventListener("input", captureDraft);
      form.addEventListener("change", captureDraft);
      $("btn-discard-screen-draft").onclick = () => {
        store.screenDrafts.delete(draftKey);
        if (marker) marker.hidden = true;
        renderStoryboard();
        requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: false }));
      };
      form.onsubmit = async e => {
        e.preventDefault();
        captureDraft();
        const current = store.screenDrafts.get(draftKey);
        if (!current || saving.has(draftKey)) return;
        saving.add(draftKey);
        const submitted = readScreenFields(form);
        const changes = current.changes;
        const expected = Object.fromEntries(Object.keys(changes).map(key => [key, current.base[key]]));
        if (e.submitter) e.submitter.disabled = true;
        try {
          const result = await apiPostJson("/api/chapters/" + encodeURIComponent(ch.id) + "/screens",
            { id: scr.id, ...changes, expected_fields: expected }, { apply: false });
          // Edits made while the request was in flight belong to the next save.
          const latest = store.screenDrafts.get(draftKey);
          const saved = result.chapter.screens.find(item => item.id === scr.id);
          if (latest === current) {
            store.screenDrafts.delete(draftKey);
          } else if (latest || form.isConnected) {
            const values = form.isConnected ? readScreenFields(form) : { ...scr, ...latest.changes };
            const next = { base: {}, changes: {} };
            for (const field of screenFields) {
              if (values[field] !== submitted[field] && values[field] !== saved[field]) {
                next.base[field] = Object.hasOwn(changes, field) ? saved[field] : scr[field];
                next.changes[field] = values[field];
              }
            }
            if (Object.keys(next.changes).length) store.screenDrafts.set(draftKey, next);
            else store.screenDrafts.delete(draftKey);
          }
          const field = form.contains(document.activeElement) ? document.activeElement : null;
          const caret = field?.name && field.selectionStart != null ? [field.selectionStart, field.selectionEnd] : null;
          applyState(result.state);
          if (caret) {
            const target = $("screen-edit-form")?.elements.namedItem(field.name);
            target?.focus({ preventScroll: true });
            target?.setSelectionRange(...caret);
          }
          toast("分屏 " + scr.id + " 已保存" + (store.screenDrafts.has(draftKey) ? "，后续修改仍在草稿中" : ""));
        } catch (err) { toast(err.message, "error"); }
        finally {
          saving.delete(draftKey);
          if (e.submitter) e.submitter.disabled = !store.screenDrafts.has(draftKey);
        }
      };
    }
  }

  return { renderStoryboard, stopStage };
}
