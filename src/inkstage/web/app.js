// Inkstage Workbench Frontend (Zero-build, Pure Vanilla ES Module)
import { syncSidebarLiquidPill, syncSegmentedLiquidPills, bindFluidFeedback } from "/web/liquid_motion.js";


import { bindDrop, copyFiles, guardDrops } from "/web/file_drop.js";
import { createStoryboard } from "/web/storyboard.js";
import { createGallery } from "/web/gallery.js";
import { createVideos } from "/web/videos.js";
import { createDelivery } from "/web/delivery.js";
import { createDrawers } from "/web/drawers.js";

const VALID_THEMES = new Set(["ios", "ios-dark", "studio"]);

function applyThemePreference(theme) {
  const mode = VALID_THEMES.has(theme) ? theme : "ios";
  document.documentElement.classList.add("theme-switching");
  document.documentElement.dataset.theme = mode;
  void document.documentElement.offsetWidth;
  requestAnimationFrame(() => document.documentElement.classList.remove("theme-switching"));
  try { localStorage.setItem("inkstage-theme", mode); } catch {}
  const glyph = document.getElementById("quick-theme-glyph");
  if (glyph) glyph.textContent = mode === "ios-dark" ? "☀" : "☾";
  return mode;
}

function loadThemePreference() {
  try {
    const saved = localStorage.getItem("inkstage-theme");
    return VALID_THEMES.has(saved) ? saved : "ios";
  } catch {
    return "ios";
  }
}

const KIND_LABELS = {
  cg: "高张力 CG",
  bg: "场景背景",
  character: "人物角色",
  portrait: "对白半身像",
  prop: "物品 / 道具",
  style_anchor: "画风锚点",
  diff: "局部差分",
};

const ASSET_CATEGORY_LABELS = {
  all: "全部资产",
  character: "人物",
  portrait: "对白半身像",
  scene: "场景",
  prop: "物品",
  style_anchor: "画风",
};

const STAGE_LABELS = {
  selected: "已定稿",
  interlude: "换场过场",
  base_ref: "构图白模",
  empty: "待配图",
};

const TRANSITION_LABELS = {
  "": "默认连镜",
  cut: "直接切换",
  dissolve: "轻柔溶图",
  slow_dissolve: "缓慢溶图",
  fade_black: "黑场换场",
  long_fade_black: "长黑场时空转场",
  fade_white: "柔白过场",
  blackout: "纯黑延展",
};

const SCENE_KINDS = new Set(["cg", "bg", "diff"]);

const store = {
  state: null,
  tab: "storyboard",              // storyboard | gallery | videos | exports
  theme: loadThemePreference(),   // ios | ios-dark | studio
  sidebarRail: false,
  mobileMenuOpen: false,
  openGroups: new Set(["create", "assets", "produce", "deliver"]),
  chapterId: null,
  screenId: new URLSearchParams(location.search).get("screen"),
  trial: new URLSearchParams(location.search).get("trial") === "1",
  pendingStageTransition: null,
  dialogueStyle: "gradient",      // gradient | classic | guide | hidden
  screenAdvancedOpen: false,
  assetCategory: "all",           // all | character | scene | prop | style_anchor
  sceneSubFilter: "all",          // all | cg | bg | diff
  assetId: null,
  focusedCandId: null,
  showArchivedCands: false,
  galleryView: "dialogue",        // dialogue | clean | ab | split | onion
  promptDrawerOpen: false,
  abTargetKey: null,
  intakeReport: null,
  reviewBatch: null,
  intakeManifestPath: "",
  splitPos: 50,
  onionOpacity: 50,
  onionDiff: false,
  promptChannel: "conversational", // conversational | node
  promptScope: "shot",
  videoId: null,
  videoPromptChannel: "conversational",
  keyframeReviews: new Map(),
  videoTaskViews: new Map(),
  videoResultTasks: new Map(),
  exportSection: "vn",            // vn | handoff | nle
  expandedExports: new Set(),
  handoff: null,
  handoffPolling: false,
  pendingSync: false,
  polling: false,
  screenDrafts: new Map(),
  promptDrafts: new Map(),
  drawer: null,                   // null | "inbox" | "manuscript" | "settings" | "md-editor" | "asset-form" | "video-form" | "handoff-builder" | "candidate-note"
  drawerData: null,
  drawerLoad: 0,
  drawerOpener: null,
  selectedManuscript: null,
  manuscriptCache: new Map(),
  busy: false,
};


const $ = id => document.getElementById(id);
const esc = v => String(v ?? "").replace(/[&<>"']/g, ch => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
));
const mediaPathUrl = rel => {
  if (!rel) return "";
  return "/media/" + rel.split("/").map(seg => encodeURIComponent(seg)).join("/");
};
const fmtBytes = b => {
  if (b == null) return "";
  if (b < 1024) return b + " B";
  if (b < 1024 * 1024) return (b / 1024).toFixed(0) + " KiB";
  return (b / (1024 * 1024)).toFixed(2) + " MiB";
};

function toast(msg, kind = "ok") {
  const host = $("toast-host");
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  host.appendChild(el);
  setTimeout(() => { el.remove(); }, kind === "error" ? 5000 : 3200);
}

function downloadJson(data, filename) {
  const blob = new Blob([JSON.stringify(data, null, 2) + "\n"], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function copyClipboard(text, label = "内容") {
  try {
    await navigator.clipboard.writeText(text);
    toast(label + "已复制到剪贴板");
    return true;
  } catch {
    const tmp = document.createElement("textarea");
    tmp.value = text;
    tmp.style.position = "fixed";
    tmp.style.opacity = "0";
    document.body.appendChild(tmp);
    tmp.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch {}
    tmp.remove();
    toast(ok ? label + "已复制到剪贴板" : "自动复制受限，请手动 Ctrl+C", ok ? "ok" : "info");
    return ok;
  }
}

async function apiGet(path) {
  const res = await fetch(path, { cache: "no-store" });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || "请求失败 (" + res.status + ")");
  }
  return data;
}

async function apiPostJson(path, payload, { apply = true } = {}) {
  const res = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Inkstage-Client": "inkstage",
    },
    body: JSON.stringify(payload ?? {}),
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || "操作失败 (" + res.status + ")");
  }
  if (apply && data.state) applyState(data.state);
  return data;
}

async function apiPostBinary(path, meta, file, { includeState = true } = {}) {
  if (file.size > 256 * 1024 * 1024) {
    throw new Error("文件超过网页 256 MiB 上限，请放入项目 inbox/ 目录后在收件箱直收。");
  }
  const head = JSON.stringify({ ...meta, filename: file.name });
  const url = includeState ? path : path + "?include_state=0";
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Inkstage-Client": "inkstage",
    },
    body: new Blob([head, "\n", file]),
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || "上传失败 (" + res.status + ")");
  }
  if (data.state) applyState(data.state);
  return data;
}

function assetCategoryOf(kind) {
  if (kind === "character" || kind === "portrait") return kind;
  if (kind === "prop") return "prop";
  if (kind === "style_anchor") return "style_anchor";
  if (SCENE_KINDS.has(kind)) return "scene";
  return "all";
}

function filterAssetsByCategory(allAssets) {
  if (store.assetCategory === "all") return allAssets;
  if (store.assetCategory === "scene") {
    const sceneItems = allAssets.filter(a => SCENE_KINDS.has(a.kind));
    if (store.sceneSubFilter === "all") return sceneItems;
    return sceneItems.filter(a => a.kind === store.sceneSubFilter);
  }
  return allAssets.filter(a => a.kind === store.assetCategory);
}

function applyState(nextState) {
  const isFirst = !store.state;
  if (store.state?.revision !== nextState.revision) store.manuscriptCache.clear();
  if (store.intakeManifestPath) {
    const selected = e => e.intake_rel === store.intakeManifestPath;
    const batch = nextState.exports.find(selected);
    if (!batch || batch.handoff_revision !== store.state?.exports.find(selected)?.handoff_revision) {
      store.intakeReport = null;
      if (!batch) store.intakeManifestPath = "";
    }
  }
  const review = store.reviewBatch;
  if (review && !nextState.exports.some(e => e.intake_rel === review.path && e.handoff_revision === review.revision)) {
    store.reviewBatch = null;
  }
  if (store.reviewBatch) {
    const available = new Set(nextState.assets.flatMap(a => a.candidates.filter(c => c.url && !c.archived)
      .map(c => a.id + "/" + c.id)));
    review.entries = review.entries.filter(item => available.has(item.assetId + "/" + item.candidateId));
  }
  store.state = nextState;
  store.pendingSync = false;

  if (isFirst && store.screenId) {
    store.chapterId = nextState.chapters.find(ch => ch.screens.some(s => s.id === store.screenId))?.id;
  }
  if (!nextState.chapters.some(c => c.id === store.chapterId)) {
    store.chapterId = nextState.chapters[0]?.id ?? null;
    store.screenId = null;
  }
  const activeCh = nextState.chapters.find(c => c.id === store.chapterId);
  if (activeCh && !activeCh.screens.some(s => s.id === store.screenId)) {
    store.screenId = activeCh.screens[0]?.id ?? null;
  }
  if (!nextState.assets.some(a => a.id === store.assetId)) {
    store.assetId = nextState.assets.find(a => a.kind === "cg")?.id ?? nextState.assets[0]?.id ?? null;
    store.focusedCandId = null;
  }
  if (!nextState.videos.some(v => v.id === store.videoId)) {
    store.videoId = nextState.videos[0]?.id ?? null;
  }
  if (isFirst && nextState.chapters.length === 0 && nextState.assets.length > 0) {
    store.tab = "gallery";
  }

  renderAll({ animateNav: !isFirst });
}

function isUserTyping() {
  const el = document.activeElement;
  if (!el) return false;
  return ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) && el.type !== "range" && el.type !== "checkbox";
}

function updateSyncPill(mode, label) {
  const pill = $("sync-pill");
  if (!pill) return;
  pill.classList.remove("syncing", "offline");
  if (mode === "syncing") pill.classList.add("syncing");
  if (mode === "offline") pill.classList.add("offline");
  $("sync-label").textContent = label;
}

async function pollRevision() {
  if (!store.state || store.busy || store.polling || document.hidden) return;
  const before = store.state;
  const load = store.drawerLoad;
  const canSync = () => store.state === before && load === store.drawerLoad && !store.busy && !isUserTyping()
    && !document.querySelector("dialog[open]") && canRefreshDrawer();
  store.polling = true;
  try {
    const res = await apiGet("/api/revision");
    if (store.state !== before) return;
    if (res.revision !== before.revision) {
      if (canSync()) {
        const fresh = await apiGet("/api/state");
        if (canSync()) {
          applyState(fresh.state);
          if (store.drawer) await refreshDrawer();
          return;
        }
      }
      if (store.state !== before) return;
      store.pendingSync = true;
      updateSyncPill("syncing", "有外部更新");
    } else if (!store.pendingSync) {
      updateSyncPill("ok", "已同步");
    }
  } catch {
    updateSyncPill("offline", "连接中断");
  } finally {
    store.polling = false;
  }
}

/* =========================================================
 * 侧边聚合导航、极简顶条与全局渲染
 * ========================================================= */

function setMobileMenu(open) {
  store.mobileMenuOpen = Boolean(open);
  $("sidebar-dock")?.classList.toggle("mobile-open", store.mobileMenuOpen);
  const scrim = $("sidebar-scrim");
  if (scrim) scrim.hidden = !store.mobileMenuOpen;
  if (store.mobileMenuOpen) {
    setTimeout(() => syncSidebarLiquidPill({ animate: false }), 120);
  }
}

function activeNavKey() {
  if (store.tab === "gallery") return "gallery:" + store.assetCategory;
  return store.tab;
}

function ensureGroupOpenForTab(tab) {
  const map = { storyboard: "create", gallery: "assets", videos: "produce", exports: "deliver" };
  const grp = map[tab];
  if (grp) store.openGroups.add(grp);
}

const desktop = matchMedia("(min-width: 921px)");

function syncRail() {
  const shell = $("app-shell");
  const rail = desktop.matches && store.sidebarRail;
  const changed = shell.classList.contains("is-rail") !== rail;
  if (changed && desktop.matches) shell.classList.add("rail-moving");
  shell.classList.toggle("is-rail", rail);
  $("btn-toggle-rail").setAttribute("aria-expanded", String(!rail));
  document.querySelectorAll("[data-toggle-group]").forEach(btn => {
    const expanded = !rail && store.openGroups.has(btn.dataset.toggleGroup);
    btn.setAttribute("aria-expanded", String(expanded));
    btn.nextElementSibling.inert = !expanded;
  });
  if (!changed) return;

  // An interrupted transition owns no final geometry. Re-measure only at rest.
  const finish = () => {
    if (shell.getAnimations().some(a => a.transitionProperty === "grid-template-columns")) return;
    shell.classList.remove("rail-moving");
    syncSidebarLiquidPill({ animate: false });
    syncSegmentedLiquidPills(document, { animate: false });
  };
  const slide = shell.getAnimations().find(a => a.transitionProperty === "grid-template-columns");
  if (slide) slide.finished.then(finish, finish);
  else finish();
}

function syncSidebarChrome({ animateNav = true } = {}) {
  const st = store.state;
  if (!st) return;

  syncRail();
  $("project-crumb").textContent = st.project.title;
  $("project-crumb").title = st.project.title + " · " + st.project.canvas.join("×");
  document.title = st.project.title + " · Inkstage " + (st.development_version || "") + " 视觉小说创作台";

  const counts = st.doctor.counts;
  const assets = st.assets;
  $("count-storyboard").textContent = String(counts.screens);
  $("count-manuscript").textContent = String(st.manuscripts.length);
  $("count-gallery").textContent = counts.assets_ready + "/" + counts.assets;
  $("count-cat-all").textContent = String(assets.length);
  $("count-cat-character").textContent = String(assets.filter(a => a.kind === "character").length);
  $("count-cat-scene").textContent = String(assets.filter(a => SCENE_KINDS.has(a.kind)).length);
  $("count-cat-portrait").textContent = String(assets.filter(a => a.kind === "portrait").length);
  $("count-cat-prop").textContent = String(assets.filter(a => a.kind === "prop").length);
  $("count-cat-style").textContent = String(assets.filter(a => a.kind === "style_anchor").length);
  $("count-videos").textContent = String(counts.videos);
  $("count-exports").textContent = String(st.exports.length);
  $("count-exports-inner").textContent = String(st.exports.length);

  const inbBadge = $("inbox-badge");
  inbBadge.textContent = String(st.inbox.length);
  inbBadge.classList.toggle("has-items", st.inbox.length > 0);
  $("count-inbox-inner").textContent = String(st.inbox.length);

  if (!store.pendingSync) updateSyncPill("ok", "已同步");

  const curKey = activeNavKey();
  document.querySelectorAll(".nav-tab").forEach(btn => {
    const active = btn.dataset.nav === curKey;
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });

  requestAnimationFrame(() => syncSidebarLiquidPill({ animate: animateNav }));
}

function setContextTopbar(sectionLabel, titleLabel, actionsHtml = "") {
  $("view-section-tag").textContent = sectionLabel;
  $("view-title").textContent = titleLabel;
  $("topbar-actions").innerHTML = actionsHtml;
}

function renderAll({ animateNav = true } = {}) {
  const st = store.state;
  if (!st) return;

  if (store.tab !== "storyboard") stopStage();
  syncSidebarChrome({ animateNav });

  if (store.tab === "storyboard") renderStoryboard();
  else if (store.tab === "gallery") renderGallery();
  else if (store.tab === "videos") renderVideos();
  else renderExports();

  requestAnimationFrame(() => syncSegmentedLiquidPills($("tab-root"), { animate: true }));
}

// Candidate IDs are only unique within an asset. Always move the pair together.
function showAsset(id, candidateId = null, review = null) {
  const asset = store.state.assets.find(a => a.id === id);
  if (!asset || (candidateId && !asset.candidates.some(c => c.id === candidateId && c.url && !c.archived))) {
    toast("找不到这张图，请重新核对。", "error");
    return;
  }
  if (store.drawer) closeDrawer();
  store.tab = "gallery";
  store.assetCategory = assetCategoryOf(asset.kind);
  store.sceneSubFilter = "all";
  store.assetId = id;
  store.focusedCandId = candidateId;
  store.reviewBatch = review;
  ensureGroupOpenForTab(store.tab);
  renderAll();
}

function showScreen(chapterId, screenId) {
  const chapter = store.state.chapters.find(c => c.id === chapterId);
  if (!chapter?.screens.some(s => s.id === screenId)) return toast("分镜已变更，请刷新。","error");
  if (store.drawer) closeDrawer();
  store.tab = "storyboard";
  store.chapterId = chapterId;
  store.screenId = screenId;
  ensureGroupOpenForTab(store.tab);
  renderAll();
}

const ui = {
  applyThemePreference, KIND_LABELS, ASSET_CATEGORY_LABELS, STAGE_LABELS, TRANSITION_LABELS, SCENE_KINDS,
  store, $, esc, mediaPathUrl, fmtBytes, toast,
  downloadJson, copyClipboard, apiGet, apiPostJson, apiPostBinary, assetCategoryOf,
  filterAssetsByCategory, applyState, updateSyncPill, setMobileMenu, ensureGroupOpenForTab, setContextTopbar,
  renderAll, showAsset, showScreen,
};
const { openDrawer, closeDrawer, dismissDrawer, hasDrawerDraft, canRefreshDrawer, refreshDrawer } = createDrawers(ui);
ui.openDrawer = openDrawer;
const { renderStoryboard, stopStage } = createStoryboard(ui);
const { renderGallery } = createGallery(ui);
const { renderVideos } = createVideos(ui);
const { renderExports, pollHandoff } = createDelivery(ui);

/* =========================================================
 * 启动初始化、侧边手风琴、液态物理反馈与全局键盘绑定
 * ========================================================= */

function bindGlobalChrome() {
  // 手风琴集合展开/收起（若当前处于窄轨态，点击即自动展开侧边栏与对应集合）
  document.querySelectorAll("[data-toggle-group]").forEach(btn => {
    btn.onclick = () => {
      const grp = btn.dataset.toggleGroup;
      if (desktop.matches && store.sidebarRail) {
        store.sidebarRail = false;
        store.openGroups.add(grp);
      } else if (store.openGroups.has(grp)) {
        store.openGroups.delete(grp);
      } else {
        store.openGroups.add(grp);
      }
      syncSidebarChrome({ animateNav: true });
    };
  });

  // 侧边子项切换（含资产「全部 / 人物 / 场景 / 物品 / 画风」直达）
  document.querySelectorAll(".nav-tab").forEach(btn => {
    btn.onclick = () => {
      store.tab = btn.dataset.tab;
      if (btn.dataset.assetCat) {
        store.reviewBatch = null;
        store.assetCategory = btn.dataset.assetCat;
        store.sceneSubFilter = "all";
        store.focusedCandId = null;
      }
      ensureGroupOpenForTab(store.tab);
      setMobileMenu(false);
      renderAll({ animateNav: true });
    };
  });

  $("btn-toggle-rail").onclick = () => {
    store.sidebarRail = !store.sidebarRail;
    syncRail();
  };
  desktop.addEventListener("change", () => {
    setMobileMenu(false);
    syncRail();
  });
  $("btn-mobile-menu").onclick = () => setMobileMenu(!store.mobileMenuOpen);
  $("sidebar-scrim").onclick = () => setMobileMenu(false);

  guardDrops();
  for (const [id, drawer, folder] of [
    ["btn-open-manuscript", "manuscript", "manuscript"], ["btn-prepare", "production", "manuscript"],
    ["btn-open-inbox", "inbox", "inbox"], ["btn-nav-handoff", "inbox", "inbox"],
  ]) bindDrop($(id), files => copyFiles(ui, folder, files, names => {
    if (folder === "manuscript") store.selectedManuscript = names[0];
    openDrawer(drawer, drawer === "production" && names.length === 1 ? {source:names[0]} : null);
  }));
  $("btn-open-inbox").onclick = () => {
    store.intakeManifestPath = "";
    openDrawer("inbox");
  };
  $("btn-open-directive")?.addEventListener("click", () => openDrawer("directive"));
  $("btn-nav-handoff").onclick = () => openDrawer("handoff-builder");
  $("btn-prepare").onclick = () => openDrawer("production");
  $("btn-open-manuscript").onclick = () => openDrawer("manuscript");
  $("btn-open-settings").onclick = () => openDrawer("settings");
  $("btn-quick-theme").onclick = () => {
    const next = store.theme === "ios-dark" ? "ios" : "ios-dark";
    store.theme = applyThemePreference(next);
    toast(next === "ios-dark" ? "已切换为液态暗室 · 深色" : "已切换为清透玻璃 · 浅色");
  };

  $("drawer-close").onclick = dismissDrawer;
  $("drawer-backdrop").onclick = dismissDrawer;
  window.inkstageDirty = () => !!store.screenDrafts.size || hasDrawerDraft();
  window.addEventListener("beforeunload", e => {
    if (!window.inkstageDirty()) return;
    e.preventDefault();
    e.returnValue = true;
  });
  $("sync-pill").onclick = async () => {
    if (store.drawer || store.busy) return;
    const before = store.state;
    try {
      const fresh = await apiGet("/api/state");
      if (store.state !== before || store.drawer || store.busy) return;
      applyState(fresh.state);
      toast("已同步最新工作区数据");
    } catch (err) { toast(err.message, "error"); }
  };

  bindFluidFeedback();

  document.addEventListener("keydown", e => {
    if (document.querySelector("dialog[open]")) return;
    if (store.drawer) {
      if (e.key === "Escape") dismissDrawer();
      if (e.key === "Tab") {
        const controls = [...$("drawer").querySelectorAll("a[href], button, input, select, textarea")]
          .filter(el => !el.disabled && el.getClientRects().length);
        const edge = e.shiftKey ? controls[0] : controls.at(-1);
        if (document.activeElement === edge) {
          e.preventDefault();
          (e.shiftKey ? controls.at(-1) : controls[0])?.focus();
        }
      }
      return;
    }
    if (e.key === "Escape" && store.mobileMenuOpen) {
      setMobileMenu(false);
      return;
    }
    if (e.defaultPrevented || e.isComposing || store.mobileMenuOpen) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && $("screen-edit-form")) {
      e.preventDefault();
      $("screen-edit-form").querySelector('[type="submit"]').click();
      return;
    }
    if (isUserTyping() || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "/" && $("rail-search")) {
      e.preventDefault();
      $("rail-search").focus();
      return;
    }
    if (store.tab === "gallery" && !e.shiftKey && !e.target.closest("input,select,textarea,[contenteditable=true]")) {
      if (e.key === "ArrowLeft") $("review-prev")?.click();
      if (e.key === "ArrowRight") $("review-next")?.click();
    }
    if (store.tab !== "storyboard") return;
    if (e.key.toLowerCase() === "h") {
      const mode = store.dialogueStyle === "hidden" ? (store.previousDialogueStyle || "gradient") : "hidden";
      store.previousDialogueStyle = store.dialogueStyle;
      document.querySelector('[data-dlg-style="' + mode + '"]')?.click();
    }
    if (e.key === "ArrowRight") $("btn-scr-next")?.click();
    else if (e.key === "ArrowLeft") $("btn-scr-prev")?.click();
  });
}

async function boot() {
  store.theme = applyThemePreference(store.theme);
  bindGlobalChrome();
  window.addEventListener("storage", e => {
    if(e.key==="inkstage-theme" && VALID_THEMES.has(e.newValue) && store.theme!==e.newValue){
      store.theme=applyThemePreference(e.newValue);
      document.querySelectorAll("[data-theme-pick]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.themePick === store.theme)));
    }
  });
  try {
    const data = await apiGet("/api/state");
    applyState(data.state);
    if (location.hash === "#production") openDrawer("production");
    setInterval(pollRevision, 2000);
    setInterval(pollHandoff, 1500);
  } catch (err) {
    $("tab-root").innerHTML = '<div class="card stack"><h3>无法连接工作台</h3><p class="muted-sm">' + esc(err.message) + '</p><div><button type="button" class="btn" id="retry">重新连接</button></div></div>';
    $("retry").onclick = () => location.reload();
    updateSyncPill("offline", "连接失败");
  }
}

boot();
