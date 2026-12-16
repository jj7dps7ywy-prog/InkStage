"""Ren'Py scene/chapter kit and standalone offline browser playable preview exporter."""

from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..assets import AssetManager
from ..fs import hash_file, now_iso, publish_dir, safe_inside, write_json
from ..media import ffmpeg, fit_filter, probe, stream_info, write_stage_png
from ..schema import valid_slug
from ..storyboard import StoryboardManager
from ..workspace import Workspace

AUDIO_RATE = 48000
MANAGED_GAME_DIR = "inkstage_generated"
BLACKOUT_TRANSITIONS = {"fade_black", "long_fade_black", "fade_white", "blackout"}
RENPY_TRANSITION_DEFS = {
    "slow_dissolve": ("ink_slow_dissolve", "Dissolve(1.1)"),
    "fade_black": ("ink_fade_black", "Fade(0.65, 0.35, 0.65)"),
    "long_fade_black": ("ink_long_fade", "Fade(0.95, 0.65, 0.95)"),
    "fade_white": ("ink_fade_white", 'Fade(0.7, 0.35, 0.85, color="#f6f2ea")'),
}

PREVIEW_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>视觉小说 · 试玩预览</title>
<style>
  :root {
    --bg: #0c0d11; --card: #181a21; --ink: #f4f5f8; --muted: #9ea4b3;
    --accent: #0a84ff; --line: rgba(255,255,255,.12);
    font: 15px/1.64 -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif;
    color: var(--ink); background: var(--bg);
  }
  * { box-sizing: border-box; }
  body { margin: 0; }
  main { width: min(1040px, calc(100% - 28px)); margin: 20px auto 36px; }
  header, .controls { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
  header { margin-bottom: 12px; }
  h1 { font-size: 1.24rem; margin: 0; letter-spacing: -0.015em; }
  select, button {
    font: inherit; color: var(--ink); background: var(--card); border: 1px solid var(--line);
    border-radius: 999px; padding: 7px 15px; min-height: 38px; cursor: pointer;
    transition: transform .12s ease, border-color .16s ease, background .16s ease;
  }
  button:hover:not(:disabled) { border-color: var(--accent); background: #222530; }
  button:active:not(:disabled) { transform: scale(0.97); }
  button:disabled { opacity: .45; cursor: default; }
  #next { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 640; }
  .stage {
    position: relative; border-radius: 18px; overflow: hidden; cursor: pointer;
    border: 1px solid var(--line); background: #07080a; box-shadow: 0 18px 48px rgba(0,0,0,.5);
  }
  [hidden] { display: none !important; }
  #art { position: relative; aspect-ratio: 16/9; background: #07080a; overflow: hidden; }
  #frame-prev, #frame, #overlays img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  #frame-prev { opacity: 0; pointer-events: none; }
  #frame { transition: opacity .35s ease; }
  #frame.dissolve-fast { animation: inkFade .58s cubic-bezier(.22,1,.36,1); }
  #frame.dissolve-slow { animation: inkFade 1.15s cubic-bezier(.22,1,.36,1); }
  @keyframes inkFade { from { opacity: 0; } to { opacity: 1; } }
  #curtain {
    position: absolute; inset: 0; z-index: 6; pointer-events: none; opacity: 0;
    background: #040507; transition: opacity .55s ease;
  }
  #curtain.white { background: #f6f2ea; }
  .dialogue {
    background: linear-gradient(180deg, rgba(20,22,29,.94), rgba(14,15,21,.98));
    border-top: 1px solid var(--line); padding: 16px 22px 18px; min-height: 112px;
    display: flex; align-items: flex-end; gap: 16px;
    opacity: 1; transform: translateY(0);
    transition: opacity .36s cubic-bezier(.22,1,.36,1), transform .36s cubic-bezier(.22,1,.36,1);
  }
  .dialogue.text-hidden { opacity: 0; transform: translateY(8px); pointer-events: none; }
  .dlg-body { flex: 1; min-width: 0; }
  #portrait-box {
    width: 72px; height: 92px; flex-shrink: 0; border-radius: 12px; overflow: hidden;
    border: 1px solid rgba(255,255,255,.22); background: rgba(255,255,255,.06);
    box-shadow: 0 6px 18px rgba(0,0,0,.42); display: grid; place-items: center; text-align: center;
  }
  #portrait-box[hidden] { display: none; }
  #portrait-box img { width: 100%; height: 100%; object-fit: cover; object-position: center 18%; }
  #interlude-card {
    position: absolute; inset: 0; z-index: 4; display: grid; place-items: center; padding: 8% 12%;
    text-align: center; background: #050608; color: rgba(244,242,236,.94);
    font-family: "Songti SC", "STSong", "Noto Serif SC", Georgia, serif;
    font-size: clamp(1.1rem, 2.2vw, 1.55rem); line-height: 1.95; letter-spacing: .08em;
    white-space: pre-wrap;
  }
  #interlude-card.white-mode { background: #f4f0e8; color: #24211c; }
  #interlude-text {
    opacity: 1; transform: translateY(0);
    transition: opacity .56s cubic-bezier(.22,1,.36,1), transform .56s cubic-bezier(.22,1,.36,1);
  }
  #interlude-text.text-hidden { opacity: 0; transform: translateY(6px); }
  #speaker {
    display: inline-block; margin-bottom: 6px; padding: 2px 11px; border-radius: 999px;
    background: rgba(10,132,255,.18); color: #7cc0ff; border: 1px solid rgba(10,132,255,.36);
    font-size: .84rem; font-weight: 700;
  }
  #speaker:empty { display: none; }
  #line { margin: 0; font-size: 1.04rem; line-height: 1.72; white-space: pre-wrap; }
  .hud-badge {
    position: absolute; top: 12px; right: 12px; z-index: 8; padding: 3px 11px; border-radius: 999px;
    background: rgba(18,20,26,.72); backdrop-filter: blur(12px); border: 1px solid rgba(255,255,255,.14);
    font-size: .76rem; color: var(--muted);
  }
  #choices { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .choice-btn { background: rgba(10,132,255,.16); border-color: rgba(10,132,255,.45); }
  .controls { margin-top: 12px; }
  .btn-group { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  #status { color: var(--muted); font-size: .84rem; margin: 9px 0 0; min-height: 22px; }
</style>
</head>
<body>
<main>
  <header>
    <h1 id="title">视觉小说预览</h1>
    <div class="btn-group">
      <select id="chapter-select" aria-label="选择章节"></select>
      <span id="progress" style="color:var(--muted);font-size:.86rem"></span>
    </div>
  </header>
  <div class="stage" id="stage-box">
    <div id="art">
      <img id="frame-prev" alt="" aria-hidden="true">
      <img id="frame" alt="当前幕画面">
      <div id="overlays" aria-hidden="true"></div>
      <div id="interlude-card" hidden><div id="interlude-text"></div></div>
      <div id="curtain" aria-hidden="true"></div>
    </div>
    <span class="hud-badge" id="stage-badge"></span>
    <div class="dialogue" id="dialogue">
      <div id="portrait-box" hidden></div>
      <div class="dlg-body">
        <div id="speaker"></div>
        <p id="line" aria-live="polite"></p>
        <div id="choices"></div>
      </div>
    </div>
  </div>
  <div class="controls">
    <div class="btn-group">
      <button type="button" id="prev">上一幕</button>
      <button type="button" id="next">推进</button>
      <button type="button" id="skip">跳至章末</button>
      <button type="button" id="art-mode" aria-pressed="false" aria-keyshortcuts="H">赏图模式</button>
    </div>
    <div class="btn-group">
      <button type="button" id="save">临时存档</button>
      <button type="button" id="restore">读档恢复</button>
    </div>
  </div>
  <p id="status" role="status">点击画面、空格或方向键推进；段落转场自带缓慢黑/白场呼吸停顿（可随时按键跳过等待），H 切换赏图模式。</p>
</main>
<script id="vn-data" type="application/json">/*VNSceneData*/</script>
<script>
  "use strict";
  const $ = id => document.getElementById(id);
  const bundle = JSON.parse($("vn-data").textContent);
  const sfxAudio = new Audio();
  const voiceAudio = new Audio();
  const bgmAudio = new Audio();
  bgmAudio.loop = true;
  const TRANSITION_LABELS = {
    dissolve: "轻柔溶图",
    slow_dissolve: "缓慢溶图",
    fade_black: "黑场换场",
    long_fade_black: "长黑场转场",
    fade_white: "柔白过场",
  };
  let chIdx = 0;
  let scrIdx = 0;
  let activeBgm = null;
  let lastPicture = null;
  let saved = null;
  let artMode = false;
  let transToken = 0;
  let transTimers = [];

  function clearTransitionTimers() {
    transTimers.forEach(t => clearTimeout(t));
    transTimers = [];
  }

  $("title").textContent = bundle.title + " · 试玩预览";
  $("chapter-select").replaceChildren(...bundle.chapters.map((c, i) => new Option(c.title, i)));
  $("chapter-select").style.display = bundle.chapters.length > 1 ? "" : "none";

  function applyVisualOnly(cur, fadeMode) {
    const frameEl = $("frame");
    const prevEl = $("frame-prev");
    const interlude = $("interlude-card");
    const interludeText = $("interlude-text");
    const dlg = $("dialogue");
    const isInterlude = !cur.picture;

    if (isInterlude) {
      frameEl.style.opacity = "0";
      frameEl.removeAttribute("src");
      prevEl.style.opacity = "0";
      lastPicture = null;
      interlude.hidden = false;
      interlude.classList.toggle("white-mode", cur.transition === "fade_white");
      interludeText.classList.add("text-hidden");
      interludeText.textContent = cur.text || "……";
      dlg.hidden = true;
    } else {
      interlude.hidden = true;
      dlg.hidden = artMode;
      if (cur.picture !== lastPicture) {
        if (lastPicture && (fadeMode === "dissolve" || fadeMode === "slow_dissolve")) {
          prevEl.src = lastPicture;
          prevEl.style.opacity = "1";
        } else {
          prevEl.style.opacity = "0";
        }
        frameEl.classList.remove("dissolve-fast", "dissolve-slow");
        frameEl.style.opacity = "1";
        void frameEl.offsetWidth;
        frameEl.src = cur.picture;
        if (fadeMode === "slow_dissolve" || fadeMode === "dissolve") {
          frameEl.classList.add(fadeMode === "slow_dissolve" ? "dissolve-slow" : "dissolve-fast");
        }
        lastPicture = cur.picture;
      }
    }

    $("art").style.aspectRatio = bundle.canvas.join("/");
    $("overlays").replaceChildren(...(cur.overlays || []).map(path => {
      const img = new Image();
      img.alt = "";
      img.src = path;
      return img;
    }));
    const tLabel = TRANSITION_LABELS[cur.transition] ? (" · " + TRANSITION_LABELS[cur.transition]) : "";
    $("stage-badge").textContent = (cur.stage_kind === "selected" ? cur.id : (cur.id + " · " + cur.stage_label)) + tLabel;
  }

  function applyTextAndAudio(cur, chapter, playSfx, immediate) {
    const dlg = $("dialogue");
    const interludeText = $("interlude-text");
    const pBox = $("portrait-box");
    const isInterlude = !cur.picture;

    if (isInterlude) {
      interludeText.textContent = cur.text || "……";
      if (immediate) interludeText.classList.remove("text-hidden");
      else requestAnimationFrame(() => interludeText.classList.remove("text-hidden"));
    } else {
      if (cur.speaker_portrait) {
        pBox.hidden = false;
        const img = new Image();
        img.src = cur.speaker_portrait;
        img.alt = cur.speaker || "说话人头像";
        pBox.replaceChildren(img);
      } else {
        pBox.hidden = true;
        pBox.replaceChildren();
      }
      $("speaker").textContent = cur.speaker || "";
      $("line").textContent = cur.text || "……";
      const choicesBox = $("choices");
      choicesBox.innerHTML = "";
      for (const ch of (cur.choices || [])) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "choice-btn";
        btn.textContent = ch.text;
        btn.onclick = ev => {
          ev.stopPropagation();
          const targetIdx = chapter.screens.findIndex(s => s.id === ch.jump);
          if (targetIdx >= 0) showScreen(chIdx, targetIdx, true, true);
          else $("next").click();
        };
        choicesBox.appendChild(btn);
      }
      dlg.hidden = artMode;
      if (immediate) dlg.classList.remove("text-hidden");
      else requestAnimationFrame(() => dlg.classList.remove("text-hidden"));
    }

    // Returning, skipping and changing chapters must restore the score as well as the picture.
    const cue = chapter.screens.slice(0, scrIdx + 1).reverse().find(s => s.bgm)?.bgm;
    const track = cue && cue !== "stop" ? cue : null;
    if (activeBgm !== track) {
      bgmAudio.pause();
      activeBgm = track;
      if (track) bgmAudio.src = track;
    }
    if (track && bgmAudio.paused) bgmAudio.play().catch(() => {});
    if (playSfx && cur.voice) {
      voiceAudio.src = cur.voice;
      voiceAudio.play().catch(() => { $("status").textContent = "请允许播放语音。"; });
    }
    sfxAudio.pause();
    if (playSfx && cur.sfx) {
      sfxAudio.src = cur.sfx;
      sfxAudio.play().catch(() => { $("status").textContent = "浏览器拦截了自动音频播放，画面已推进。"; });
    }
  }

  function showScreen(newCh, newScr, playSfx = false, animate = true) {
    voiceAudio.pause();
    sfxAudio.pause();
    clearTransitionTimers();
    const token = ++transToken;
    chIdx = Math.max(0, Math.min(bundle.chapters.length - 1, newCh));
    const chapter = bundle.chapters[chIdx];
    $("chapter-select").value = String(chIdx);
    scrIdx = Math.max(0, Math.min(chapter.screens.length - 1, newScr));
    const cur = chapter.screens[scrIdx];
    $("progress").textContent = "第 " + (scrIdx + 1) + " / " + chapter.screens.length + " 幕";
    $("prev").disabled = scrIdx === 0 && chIdx === 0;
    $("next").disabled = scrIdx === chapter.screens.length - 1 && chIdx === bundle.chapters.length - 1;
    $("restore").disabled = saved === null;

    const curtain = $("curtain");
    const dlg = $("dialogue");
    const interludeText = $("interlude-text");
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const t = cur.transition || "";
    const isCurtain = animate && !reduced && (t === "fade_black" || t === "long_fade_black" || t === "fade_white");
    const isDissolve = animate && !reduced && (t === "dissolve" || t === "slow_dissolve") && cur.picture && cur.picture !== lastPicture;

    if (isCurtain) {
      // 阶段 1：先淡出旧字，再拉满幕帘遮住旧画面（绝不提前闪出新字！）
      const inMs = t === "long_fade_black" ? 640 : 440;
      const holdMs = t === "long_fade_black" ? 340 : 210;
      const outMs = t === "long_fade_black" ? 720 : 520;
      const textDelayMs = cur.picture ? outMs + 40 : 260;

      dlg.classList.add("text-hidden");
      interludeText.classList.add("text-hidden");
      curtain.classList.toggle("white", t === "fade_white");
      curtain.style.transition = "opacity " + inMs + "ms cubic-bezier(.4,0,.2,1)";
      curtain.style.opacity = "1";

      transTimers.push(setTimeout(() => {
        if (token !== transToken) return;
        // 阶段 2：在 100% 幕帘遮盖下静默切换视觉（字幕保持隐藏）
        applyVisualOnly(cur, t);
        if (!cur.picture) {
          // 纯黑/柔白过场幕：幕帘本身与底色一致，无缝撤幕后只缓现居中字幕（零二次闪屏）
          curtain.style.transition = "opacity 160ms ease";
          curtain.style.opacity = "0";
          transTimers.push(setTimeout(() => {
            if (token !== transToken) return;
            applyTextAndAudio(cur, chapter, playSfx, false);
          }, textDelayMs));
        } else {
          // 实景画面幕：呼吸停顿 → 先揭开幕帘让画面完整亮相 → 再优雅浮现字幕
          transTimers.push(setTimeout(() => {
            if (token !== transToken) return;
            curtain.style.transition = "opacity " + outMs + "ms cubic-bezier(.22,1,.36,1)";
            curtain.style.opacity = "0";
            transTimers.push(setTimeout(() => {
              if (token !== transToken) return;
              applyTextAndAudio(cur, chapter, playSfx, false);
            }, textDelayMs));
          }, holdMs));
        }
      }, inMs));
    } else if (isDissolve) {
      // 溶图换景：同样先隐字 → 画面先溶入显现 → 再浮现新字幕
      curtain.style.transition = "opacity .16s ease";
      curtain.style.opacity = "0";
      dlg.classList.add("text-hidden");
      applyVisualOnly(cur, t);
      transTimers.push(setTimeout(() => {
        if (token !== transToken) return;
        applyTextAndAudio(cur, chapter, playSfx, false);
      }, t === "slow_dissolve" ? 1190 : 620));
    } else {
      curtain.style.transition = "opacity .16s ease";
      curtain.style.opacity = "0";
      applyVisualOnly(cur, "cut");
      applyTextAndAudio(cur, chapter, playSfx, true);
    }
  }

  $("chapter-select").onchange = e => showScreen(Number(e.target.value), 0, false, false);
  $("prev").onclick = () => {
    if (scrIdx === 0 && chIdx > 0) showScreen(chIdx - 1, bundle.chapters[chIdx - 1].screens.length - 1, false, false);
    else showScreen(chIdx, scrIdx - 1, false, false);
  };
  $("next").onclick = () => {
    if ($("next").disabled) return;
    if (scrIdx + 1 < bundle.chapters[chIdx].screens.length) showScreen(chIdx, scrIdx + 1, true, true);
    else showScreen(chIdx + 1, 0, true, true);
  };
  $("stage-box").onclick = () => $("next").click();
  $("skip").onclick = () => {
    showScreen(chIdx, bundle.chapters[chIdx].screens.length - 1, false, false);
    $("status").textContent = "已跳至章末终态（未重播动作音）。";
  };
  $("save").onclick = () => {
    saved = { chIdx, scrIdx };
    $("restore").disabled = false;
    $("status").textContent = "已保存当前进度。";
  };
  $("restore").onclick = () => {
    if (saved) {
      showScreen(saved.chIdx, saved.scrIdx, false, false);
      $("status").textContent = "已恢复画面与台词状态（未重播动作音）。";
    }
  };
  function toggleArtMode() {
    artMode = !artMode;
    const cur = bundle.chapters[chIdx].screens[scrIdx];
    $("dialogue").hidden = artMode || !cur.picture;
    $("stage-badge").hidden = artMode;
    $("art-mode").setAttribute("aria-pressed", String(artMode));
    $("status").textContent = artMode ? "正在欣赏插画，按 H 显示对白。" : "已显示对白。";
  }
  $("art-mode").onclick = toggleArtMode;
  document.addEventListener("keydown", e => {
    if (e.key.toLowerCase() === "h" && !e.repeat && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      toggleArtMode();
      return;
    }
    if (e.target && ["SELECT", "INPUT"].includes(e.target.tagName)) return;
    if (e.target?.tagName === "BUTTON" && (e.key === " " || e.key === "Enter")) return;
    if (e.key === "ArrowRight" || e.key === " " || e.key === "Enter") {
      e.preventDefault();
      $("next").click();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      $("prev").click();
    }
  });
  showScreen(0, 0, false, false);
</script>
</body>
</html>
"""


def _unique_name(base: str, used: set[str]) -> str:
    """Distinct Inkstage IDs can collapse to the same Ren'Py identifier."""
    name = base
    i = 2
    while name in used:
        name = f"{base}_{i}"
        i += 1
    used.add(name)
    return name


def _rpy_quote(text: str) -> str:
    escaped = text.replace("[", "[[").replace("{", "{{")
    return json.dumps(escaped, ensure_ascii=False)


def _archive_zip(destination: Path, entries: list[tuple[Path, str]]) -> None:
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path, arc_name in entries:
            zf.write(file_path, arc_name)


def export_renpy_kit(
    workspace: Workspace,
    *,
    chapter_ids: list[str] | None = None,
    export_name: str | None = None,
    allow_fallback: bool = True,
    managed: bool = False,
) -> dict[str, Any]:
    workspace.reload()
    story_mgr = StoryboardManager(workspace)
    assets_mgr = AssetManager(workspace)

    all_chapters = story_mgr.list_chapters()
    if chapter_ids:
        wanted = [valid_slug(cid, "章节 ID") for cid in chapter_ids]
        by_id = {c["id"]: c for c in all_chapters}
        missing = [cid for cid in wanted if cid not in by_id]
        if missing:
            raise ValueError(f"找不到指定的章节：{', '.join(missing)}")
        chapters = [by_id[cid] for cid in wanted]
    else:
        chapters = all_chapters

    if len({ch["id"] for ch in chapters}) != len(chapters):
        raise ValueError("导出章节列表中有重复的 ID")
    chapters = [ch for ch in chapters if ch["screens"]]
    if not chapters:
        raise ValueError("项目中尚无包含分屏的剧本章节可导出")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    name = valid_slug(export_name.strip(), "导出目录名") if (export_name and export_name.strip()) else f"renpy-{stamp}"
    target_dir = workspace.path(Path("exports") / name)
    prefix = "ink_" + workspace.id.replace("-", "_")

    with publish_dir(target_dir) as draft:
        game_dir = draft / "game"
        content_dir = game_dir / MANAGED_GAME_DIR if managed else game_dir
        asset_folder = content_dir / "inkstage_assets" / workspace.id
        asset_folder.mkdir(parents=True, exist_ok=True)

        declarations: list[str] = []
        image_aliases: set[str] = set()
        used_transitions: set[str] = set()
        rpy_blocks: list[str] = []
        exported_images: dict[tuple[str, bool], tuple[str, str, str, str, str]] = {}
        exported_portraits: dict[str, str | None] = {}
        exported_audio: dict[str, str] = {}
        fallback_screens: list[str] = []
        preview_chapters: list[dict[str, Any]] = []

        def prepare_portrait(portrait_id: str | None) -> str | None:
            if not portrait_id:
                return None
            if portrait_id in exported_portraits:
                return exported_portraits[portrait_id]
            rel_out: str | None = None
            if assets_mgr.exists(portrait_id):
                src_img, portrait_kind, _ = assets_mgr.resolve_active_image(portrait_id)
                if src_img and portrait_kind == "selected":
                    p_dir = asset_folder / "portraits"
                    p_dir.mkdir(exist_ok=True)
                    portrait_png = p_dir / f"{portrait_id}.png"
                    ffmpeg("-i", src_img, "-vf", "scale=320:-2", "-frames:v", 1,
                           "-pix_fmt", "rgba", "-update", 1, portrait_png)
                    rel_out = "game/" + portrait_png.relative_to(game_dir).as_posix()
            if not rel_out and not allow_fallback:
                raise ValueError(f"小像 {portrait_id} 尚未选定正式采用图")
            exported_portraits[portrait_id] = rel_out
            return rel_out

        def rpy_transition_clause(trans: str | None) -> str:
            if not trans or trans == "cut":
                return ""
            if trans == "dissolve":
                return "with dissolve"
            if trans in RENPY_TRANSITION_DEFS:
                used_transitions.add(trans)
                return f"with {RENPY_TRANSITION_DEFS[trans][0]}"
            return ""

        def prepare_visual(
            asset_id: str | None, fallback_key: str, *, overlay: bool = False,
        ) -> tuple[str, str, str, str, str]:
            key = asset_id or f"__placeholder_{fallback_key}"
            cache_key = (key, overlay)
            if cache_key in exported_images:
                return exported_images[cache_key]

            src_img: Path | None = None
            candidate = None
            stage_kind = "placeholder"
            stage_label = "空白占位"
            if asset_id and assets_mgr.exists(asset_id):
                src_img, resolved_kind, candidate = assets_mgr.resolve_active_image(asset_id)
                if resolved_kind == "selected":
                    stage_kind, stage_label = "selected", "定稿画面"
                    if overlay and candidate and candidate.get("original"):
                        candidate_dir = assets_mgr.asset_dir(asset_id) / "candidates" / candidate["id"]
                        original = safe_inside(candidate_dir, candidate["original"])
                        if original.is_file():
                            src_img = original
                elif resolved_kind == "base_ref":
                    if not allow_fallback:
                        raise ValueError(f"资产 {asset_id} 尚未选定正式采用图（当前禁止白模回退）")
                    stage_kind, stage_label = "base_ref", "构图白模占位"

            # Keep overlay aliases separate from aliases used by the scene statement.
            image_dir = asset_folder / "overlays" if overlay else asset_folder
            image_dir.mkdir(exist_ok=True)
            out_png = image_dir / f"{key}.png"
            if src_img and stage_kind == "selected" and not overlay and candidate and candidate.get("size") == [workspace.width, workspace.height]:
                # The normalized PNG is already at project resolution.
                shutil.copyfile(src_img, out_png)
            elif src_img and src_img.is_file():
                scale = fit_filter(workspace.width, workspace.height, pad_color="black@0" if overlay else "black")
                ffmpeg_format = "rgba" if overlay else "rgb24"
                ffmpeg(
                    "-i", src_img, "-vf", f"format=rgba,{scale}" if overlay else scale,
                    "-frames:v", 1, "-pix_fmt", ffmpeg_format, "-update", 1, out_png,
                )
            else:
                if not allow_fallback:
                    raise ValueError(f"分屏缺少画面资产：{asset_id or fallback_key}")
                if overlay:
                    color = f"color=c=black@0:s={workspace.width}x{workspace.height},format=rgba"
                    ffmpeg("-f", "lavfi", "-i", color, "-frames:v", 1, "-update", 1, out_png)
                else:
                    write_stage_png(out_png, workspace.width, workspace.height)

            rel_game = out_png.relative_to(game_dir).as_posix()
            key_alias = key.replace("-", "_").strip("_")
            alias = f"{prefix}_ov_{key_alias}" if overlay else f"{prefix}_{key_alias}"
            alias = _unique_name(alias, image_aliases)
            declarations.append(
                f'image {alias} = Transform("{rel_game}", '
                'xysize=(config.screen_width, config.screen_height), fit="contain", '
                'xalign=0.5, yalign=0.5)'
            )
            info = (rel_game, hash_file(out_png), alias, stage_kind, stage_label)
            exported_images[cache_key] = info
            return info

        def prepare_audio(rel_source: str) -> str:
            if rel_source in exported_audio:
                return exported_audio[rel_source]
            src_audio = workspace.path(rel_source)
            if not src_audio.is_file():
                raise FileNotFoundError(f"缺少音频文件：{rel_source}")
            safe_stem = Path(rel_source).stem.replace("-", "_")
            out_wav = asset_folder / f"snd_{len(exported_audio) + 1:02d}_{safe_stem}.wav"
            ffmpeg("-i", src_audio, "-map", "0:a:0", "-ar", AUDIO_RATE, "-ac", 2, "-c:a", "pcm_s16le", out_wav)
            stream_info(probe(out_wav), "audio")
            rel_game = out_wav.relative_to(game_dir).as_posix()
            exported_audio[rel_source] = rel_game
            return rel_game

        entry_label = f"{prefix}_start"
        used_labels = {entry_label}
        chapter_labels = [
            _unique_name(f"{prefix}_{ch['id'].replace('-', '_')}", used_labels) for ch in chapters
        ]
        for ch, ch_label in zip(chapters, chapter_labels):
            screen_labels = {
                scr["id"]: _unique_name(f"{ch_label}_{scr['id'].replace('-', '_')}", used_labels)
                for scr in ch["screens"]
            }
            first_label = screen_labels[ch["screens"][0]["id"]]
            stmts = [f"label {ch_label}:", f"    jump {first_label}"]
            active_layers: tuple[str, ...] = ()
            active_bgm: str | None = None
            preview_screens: list[dict[str, Any]] = []
            visuals = {s["id"]: (s.get("asset_id") or (None, s["id"]), tuple(s["overlay_ids"]))
                       for s in ch["screens"]}
            jump_origins: dict[str, set[tuple[Any, ...]]] = {}
            for screen in ch["screens"]:
                for choice in screen["choices"]:
                    target = choice.get("jump")
                    if target:
                        if target not in visuals:
                            raise ValueError(f"章节 {ch['id']} 的分屏 {screen['id']} 跳转到不存在的 {target}")
                        jump_origins.setdefault(target, set()).add(visuals[screen["id"]])

            for scr in ch["screens"]:
                scr_label = screen_labels[scr["id"]]
                stmts.append(f"label {scr_label}:")
                trans = scr.get("transition") or None
                is_interlude = not scr.get("asset_id") and trans in BLACKOUT_TRANSITIONS
                if is_interlude:
                    rel_img, img_sha, alias, stage_kind, stage_label = (
                        None, None, ('expression Solid("#f4f0e8")' if trans == "fade_white" else "black"), "interlude", "柔白过场" if trans == "fade_white" else "黑场过场",
                    )
                else:
                    rel_img, img_sha, alias, stage_kind, stage_label = prepare_visual(scr.get("asset_id"), f"{ch['id']}_{scr['id']}")
                    if stage_kind != "selected":
                        fallback_screens.append(f"{ch['id']}:{scr['id']}")

                overlay_images = [prepare_visual(ov_id, ov_id, overlay=True) for ov_id in scr["overlay_ids"]]
                preview_portrait = prepare_portrait(scr.get("speaker_portrait_id"))
                if any(img[3] != "selected" for img in overlay_images) or (scr.get("speaker_portrait_id") and not preview_portrait):
                    key = f"{ch['id']}:{scr['id']}"
                    if not fallback_screens or fallback_screens[-1] != key:
                        fallback_screens.append(key)
                overlays = tuple(image[2] for image in overlay_images)
                layers = (alias, *overlays)
                arrivals = jump_origins.get(scr["id"], set())
                with_clause = rpy_transition_clause(trans)
                has_slow_visual = bool(with_clause) and (
                    layers != active_layers or any(visual != visuals[scr["id"]] for visual in arrivals) or is_interlude
                )
                if has_slow_visual:
                    stmts.append("    window hide")
                if layers != active_layers or any(visual != visuals[scr["id"]] for visual in arrivals) or (with_clause and is_interlude):
                    stmts.append(f"    scene {alias}")
                    stmts.extend(f"    show {overlay}" for overlay in overlays)
                    if with_clause:
                        stmts.append(f"    {with_clause}")
                    active_layers = layers
                elif with_clause:
                    stmts.append(f"    {with_clause}")
                if has_slow_visual:
                    stmts.append("    pause 0.35" if trans in ("fade_black", "long_fade_black", "fade_white") else "    pause 0.2")
                    stmts.append("    window show")

                preview_bgm: str | None = None
                if scr.get("bgm") == "stop":
                    stmts.append("    stop music fadeout 0.5")
                    active_bgm = None
                    preview_bgm = "stop"
                elif scr.get("bgm"):
                    rel_bgm = prepare_audio(scr["bgm"])
                    preview_bgm = "game/" + rel_bgm
                    if rel_bgm != active_bgm or arrivals:
                        stmts.append(f'    play music "{rel_bgm}" fadein 0.5')
                        active_bgm = rel_bgm

                preview_sfx: str | None = None
                if scr.get("sfx"):
                    rel_sfx = prepare_audio(scr["sfx"])
                    preview_sfx = "game/" + rel_sfx
                    stmts.extend((
                        "    if not renpy.is_skipping():",
                        f'        play sound "{rel_sfx}"',
                    ))

                if preview_portrait and not is_interlude:
                    rel_portrait = preview_portrait.removeprefix("game/")
                    stmts.append(
                        f'    show expression Transform("{rel_portrait}", xsize=int(config.screen_width * 0.12), '
                        f'ysize=int(config.screen_height * 0.18), fit="contain", xalign=0.03, yalign=0.68) as {prefix}_portrait'
                    )

                preview_voice = None
                if scr.get("voice"):
                    rel_voice = prepare_audio(scr["voice"])
                    preview_voice = "game/" + rel_voice
                    stmts.append(f'    voice "{rel_voice}"')

                if is_interlude:
                    color = "#24211c" if trans == "fade_white" else "#f4f0e8"
                    text = _rpy_quote(scr["text"] or "……")[1:-1]
                    stmts.append(f'    centered "{{color={color}}}{text}{{/color}}"')
                elif scr.get("speaker"):
                    stmts.append(f"    {_rpy_quote(scr['speaker'])} {_rpy_quote(scr['text'])}")
                else:
                    stmts.append(f"    {_rpy_quote(scr['text'] or '……')}")
                if preview_portrait and not is_interlude:
                    stmts.append(f"    hide {prefix}_portrait")

                if scr.get("choices"):
                    stmts.append("    menu:")
                    for choice in scr["choices"]:
                        stmts.append(f"        {_rpy_quote(choice['text'])}:")
                        if choice.get("jump"):
                            target_lbl = screen_labels[choice["jump"]]
                            stmts.append(f"            jump {target_lbl}")
                        else:
                            stmts.append("            pass")

                preview_screens.append({
                    "id": scr["id"],
                    "asset_id": scr.get("asset_id"),
                    "speaker": scr.get("speaker") or "",
                    "speaker_portrait_id": scr.get("speaker_portrait_id"),
                    "speaker_portrait": preview_portrait,
                    "text": scr.get("text") or "",
                    "transition": trans,
                    "picture": ("game/" + rel_img) if rel_img else None,
                    "overlays": ["game/" + image[0] for image in overlay_images],
                    "sha256": img_sha,
                    "stage_kind": stage_kind,
                    "stage_label": stage_label,
                    "bgm": preview_bgm,
                    "sfx": preview_sfx,
                    "voice": preview_voice,
                    "choices": scr.get("choices", []),
                })

            stmts.append("    return")
            rpy_blocks.append("\n".join(stmts))
            preview_chapters.append({
                "id": ch["id"],
                "title": ch["title"],
                "entry_label": ch_label,
                "screens": preview_screens,
            })

        # Master entry calling all exported chapters in sequence
        master_block = [f"label {entry_label}:"]
        for idx, ch_lbl in enumerate(chapter_labels, 1):
            master_block.append(f"    call {ch_lbl} from _call_{ch_lbl}_{idx}")
        master_block.append("    return")

        transition_decls = [
            f"define {RENPY_TRANSITION_DEFS[t][0]} = {RENPY_TRANSITION_DEFS[t][1]}"
            for t in ("slow_dissolve", "fade_black", "long_fade_black", "fade_white")
            if t in used_transitions
        ]
        all_decls = "\n".join((*declarations, *transition_decls))
        rpy_path = content_dir / f"{prefix}.rpy"
        rpy_path.write_text(
            "\n\n".join(part for part in (all_decls, "\n".join(master_block), *rpy_blocks) if part) + "\n",
            encoding="utf-8",
        )

        scene_bundle = {
            "title": workspace.config["title"],
            "canvas": [workspace.width, workspace.height],
            "entry_label": entry_label,
            "chapters": preview_chapters,
        }
        write_json(draft / "scene.json", scene_bundle)
        safe_json = json.dumps(scene_bundle, ensure_ascii=False).replace("<", r"\u003c")
        (draft / "preview.html").write_text(
            PREVIEW_HTML_TEMPLATE.replace("/*VNSceneData*/", safe_json, 1),
            encoding="utf-8",
        )
        (draft / "README.md").write_text(
            f"# {workspace.config['title']} · Ren’Py 导出包 ({name})\n\n"
            "1. 双击 `preview.html` 可在本地浏览器直接离线试玩分屏、选项、音效与读档恢复。\n"
            f"2. 将 `game/` 目录合入目标 Ren’Py 工程，在脚本中调用 `call {entry_label}` 即可进入本段剧情。\n",
            encoding="utf-8",
        )

        zip_files = sorted(p for p in game_dir.rglob("*") if p.is_file())
        zip_files.extend(draft / fname for fname in ("scene.json", "preview.html", "README.md"))
        _archive_zip(draft / "renpy-kit.zip", [(p, p.relative_to(draft).as_posix()) for p in zip_files])

        manifest = {
            "kind": "renpy",
            "name": name,
            "project": workspace.id,
            "built_at": now_iso(),
            "entry_label": entry_label,
            "chapters": [c["id"] for c in chapters],
            "screen_count": sum(len(c["screens"]) for c in preview_chapters),
            "fallback_screens": fallback_screens,
            "preview": "preview.html",
            "scene": "scene.json",
            "archive": "renpy-kit.zip",
            "archive_sha256": hash_file(draft / "renpy-kit.zip"),
        }
        if managed:
            manifest["managed_game_dir"] = MANAGED_GAME_DIR
        write_json(draft / "manifest.json", manifest)

    return {**manifest, "export_dir": workspace.rel(target_dir)}
