"""Schema v2 validation and normalization for Inkstage visual novel workspaces."""

from __future__ import annotations

import re
from typing import Any

from .fs import now_iso

SCHEMA_VERSION = 2
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
ASSET_KINDS = ("cg", "bg", "character", "portrait", "prop", "style_anchor", "diff")
ASSET_KIND_LABELS = {
    "cg": "高张力插画 CG",
    "bg": "场景背景",
    "character": "角色定稿卡",
    "portrait": "对白半身像",
    "prop": "物品 / 道具",
    "style_anchor": "画风锚点",
    "diff": "局部/表情差分",
}
SCREEN_TRANSITIONS = {
    "dissolve": "轻柔溶图",
    "slow_dissolve": "缓慢溶图",
    "fade_black": "黑场换场",
    "long_fade_black": "长黑场时空转场",
    "fade_white": "柔白过场",
    "cut": "直接切换",
}


def valid_slug(value: Any, label: str = "ID") -> str:
    if not isinstance(value, str) or not SLUG_RE.fullmatch(value.strip()):
        raise ValueError(f"{label} 格式无效（需使用小写字母、数字、连字符或下划线，1-64 字符）：{value!r}")
    return value.strip()


def slugify(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"{fallback}-{cleaned}".strip("-_")
    return cleaned[:64] or fallback


def validate_canvas(canvas: Any) -> list[int]:
    if (
        not isinstance(canvas, (list, tuple))
        or len(canvas) != 2
        or any(type(n) is not int or n < 64 or n % 2 != 0 for n in canvas)
    ):
        raise ValueError(f"画幅须为两个不小于 64 的正偶数像素值，例如 [1920, 1080]，收到：{canvas!r}")
    return [int(canvas[0]), int(canvas[1])]


def normalize_global_directive(data: Any) -> dict[str, Any] | None:
    if not data:
        return None
    if not isinstance(data, dict):
        raise ValueError("global_directive 须为对象")
    instruction = str(data.get("instruction") or "").strip()
    positive = str(data.get("positive") or "").strip()
    negative = str(data.get("negative") or "").strip()
    user_pref = str(data.get("user_preference") or "").strip()
    if not any((instruction, positive, negative, user_pref)):
        return None
    flow_prefix = str(data.get("flow_prefix") or "添加全局指令为——（{instruction}）").strip()
    return {
        "title": str(data.get("title") or "全片全局画风与光影指令").strip(),
        "user_preference": user_pref,
        "instruction": instruction,
        "flow_prefix": flow_prefix,
        "positive": positive,
        "negative": negative,
        "updated_at": str(data.get("updated_at") or now_iso()),
    }


def asset_mode(value):
    if value not in (None, "author", "agent"):
        raise ValueError("资产分工只能选择 author（作者自备）或 agent（Agent 补全提示词）")
    return value


def normalize_project_config(data: dict[str, Any]) -> dict[str, Any]:
    if int(data.get("schema", SCHEMA_VERSION)) != SCHEMA_VERSION:
        raise ValueError(f"不支持的项目配置版本：{data.get('schema')}（当前支持 schema={SCHEMA_VERSION}）")
    pid = valid_slug(data["id"], "项目 ID")
    title = str(data.get("title") or pid).strip()
    canvas = validate_canvas(data.get("canvas", [1920, 1080]))
    fps = data.get("fps", 24)
    if type(fps) is not int or not (1 <= fps <= 120):
        raise ValueError("项目帧率须为 1–120 之间的整数")
    ratio = float(data.get("dialogue_box_ratio", 0.25))
    if not (0.0 <= ratio <= 0.6):
        raise ValueError("对话框安全区占比须在 0.0 到 0.6 之间")
    default_anchor = data.get("default_style_anchor")
    if default_anchor:
        default_anchor = valid_slug(default_anchor, "默认画风锚点 ID")
    else:
        default_anchor = None
    return {
        "schema": SCHEMA_VERSION,
        "id": pid,
        "title": title,
        "subtitle": str(data.get("subtitle") or "").strip(),
        "asset_mode": asset_mode(data.get("asset_mode")),
        "canvas": canvas,
        "fps": fps,
        "dialogue_box_ratio": round(ratio, 3),
        "default_style_anchor": default_anchor,
        "default_style_prompt": str(data.get("default_style_prompt") or "").strip(),
        "global_directive": normalize_global_directive(data.get("global_directive")),
        "chapter_order": [valid_slug(c, "章节 ID") for c in data.get("chapter_order", [])],
        "created_at": data.get("created_at") or now_iso(),
        "updated_at": data.get("updated_at") or now_iso(),
    }


def normalize_blender_binding(binding: Any) -> dict[str, Any] | None:
    if not binding:
        return None
    if not isinstance(binding, dict):
        raise ValueError("blender 绑定须为对象")
    scene = str(binding.get("scene") or "").strip()
    if not scene:
        raise ValueError("blender 绑定需指定 scene（相对于项目的 .blend 文件路径）")
    out: dict[str, Any] = {
        "scene": scene,
        "camera": str(binding.get("camera") or "").strip() or None,
    }
    if "frame" in binding and binding["frame"] is not None:
        out["frame"] = int(binding["frame"])
    if "frame_start" in binding and binding["frame_start"] is not None:
        out["frame_start"] = int(binding["frame_start"])
    if "frame_end" in binding and binding["frame_end"] is not None:
        out["frame_end"] = int(binding["frame_end"])
    if "render_fps" in binding and binding["render_fps"] is not None:
        out["render_fps"] = int(binding["render_fps"])
    return out


def normalize_asset(data: dict[str, Any]) -> dict[str, Any]:
    aid = valid_slug(data["id"], "资产 ID")
    kind = str(data.get("kind") or "cg").strip()
    if kind not in ASSET_KINDS:
        raise ValueError(f"不支持的资产类别 {kind!r}，可选：{', '.join(ASSET_KINDS)}")
    parent_id = valid_slug(data["parent_asset_id"], "父资产 ID") if data.get("parent_asset_id") else None
    style_anchor_id = valid_slug(data["style_anchor_id"], "画风锚点 ID") if data.get("style_anchor_id") else None
    char_ids = [valid_slug(cid, "角色资产 ID") for cid in data.get("character_ids", [])]
    candidates = list(data.get("candidates") or [])
    cand_ids = {c["id"] for c in candidates if isinstance(c, dict) and "id" in c}
    selected = data.get("selected_candidate_id")
    if selected and selected not in cand_ids:
        selected = None
    return {
        "id": aid,
        "kind": kind,
        "title": str(data.get("title") or aid).strip(),
        "description": str(data.get("description") or "").strip(),
        "tags": [str(t).strip() for t in data.get("tags", []) if str(t).strip()],
        "parent_asset_id": parent_id,
        "style_anchor_id": style_anchor_id,
        "character_ids": char_ids,
        "appearance": str(data.get("appearance") or "").strip(),  # 供 character / style_anchor 描述核心视觉特征
        "prompt_brief": str(data.get("prompt_brief") or "").strip(),
        "composition_note": str(data.get("composition_note") or "").strip(),
        "render_brief": str(data.get("render_brief") or "").strip(),
        "negative_brief": str(data.get("negative_brief") or "").strip(),
        "leave_dialogue_space": bool(data.get("leave_dialogue_space", False)),
        "blender": normalize_blender_binding(data.get("blender")),
        "base_ref": data.get("base_ref") or None,
        "selected_candidate_id": selected,
        "candidates": candidates,
        "created_at": data.get("created_at") or now_iso(),
        "updated_at": data.get("updated_at") or now_iso(),
    }


def normalize_screen(data: dict[str, Any], index: int = 1) -> dict[str, Any]:
    sid = valid_slug(data.get("id") or f"s{index:03d}", "分屏 ID")
    asset_id = valid_slug(data["asset_id"], "画面资产 ID") if data.get("asset_id") else None
    overlay_ids = [valid_slug(oid, "叠加差分/立绘 ID") for oid in data.get("overlay_ids", [])]
    portrait_id = valid_slug(data["speaker_portrait_id"], "对话小像资产 ID") if data.get("speaker_portrait_id") else None
    return {
        "id": sid,
        "asset_id": asset_id,
        "overlay_ids": overlay_ids,
        "speaker": str(data.get("speaker") or "").strip(),
        "speaker_portrait_id": portrait_id,
        "text": str(data.get("text") or "").strip(),
        "bgm": str(data.get("bgm") or "").strip() or None,
        "sfx": str(data.get("sfx") or "").strip() or None,
        "voice": str(data.get("voice") or "").strip() or None,
        "transition": str(data.get("transition") or "").strip() or None,
        "tension_note": str(data.get("tension_note") or "").strip(),
        "choices": [
            {
                "text": str(ch.get("text") or "").strip(),
                "jump": valid_slug(ch["jump"], "跳转目标 ID") if ch.get("jump") else None,
            }
            for ch in data.get("choices", [])
            if isinstance(ch, dict) and str(ch.get("text") or "").strip()
        ],
    }


def normalize_chapter(data: dict[str, Any]) -> dict[str, Any]:
    cid = valid_slug(data["id"], "章节 ID")
    raw_screens = data.get("screens") or []
    screens = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_screens, 1):
        scr = normalize_screen(item, idx)
        if scr["id"] in seen:
            raise ValueError(f"章节 {cid} 中存在重复的分屏 ID：{scr['id']}")
        seen.add(scr["id"])
        screens.append(scr)
    return {
        "id": cid,
        "title": str(data.get("title") or cid).strip(),
        "summary": str(data.get("summary") or "").strip(),
        "source_manuscript": str(data.get("source_manuscript") or "").strip() or None,
        **({"source_sha256": data["source_sha256"]} if data.get("source_sha256") else {}),
        "screens": screens,
        "created_at": data.get("created_at") or now_iso(),
        "updated_at": data.get("updated_at") or now_iso(),
    }


def normalize_video_clip(data: dict[str, Any], index: int = 1) -> dict[str, Any]:
    cid = valid_slug(data.get("id") or f"clip-{index:02d}", "视频片段 ID")
    seconds = float(data.get("seconds", 6.0))
    if seconds <= 0.1 or seconds > 600:
        raise ValueError(f"视频片段 {cid} 时长须在 0.1–600 秒之间")
    start_asset = valid_slug(data["start_asset_id"], "首帧插画资产 ID") if data.get("start_asset_id") else None
    end_asset = valid_slug(data["end_asset_id"], "尾帧插画资产 ID") if data.get("end_asset_id") else None
    candidates = list(data.get("candidates") or [])
    cand_ids = {c["id"] for c in candidates if isinstance(c, dict) and "id" in c}
    selected = data.get("selected_candidate_id")
    if selected and selected not in cand_ids:
        selected = None
    return {
        "id": cid,
        "title": str(data.get("title") or cid).strip(),
        "seconds": round(seconds, 3),
        "source_in": round(float(data.get("source_in", 0.0)), 3),
        "start_asset_id": start_asset,
        "end_asset_id": end_asset,
        "prompt_brief": str(data.get("prompt_brief") or "").strip(),
        "motion_note": str(data.get("motion_note") or "").strip(),
        "keep_audio": bool(data.get("keep_audio", False)),
        "audio_gain_db": float(data.get("audio_gain_db", 0.0)),
        "blender": normalize_blender_binding(data.get("blender")),
        "selected_candidate_id": selected,
        "candidates": candidates,
    }


def normalize_video_plan(data: dict[str, Any]) -> dict[str, Any]:
    vid = valid_slug(data["id"], "长视频筹备单 ID")
    raw_clips = data.get("clips") or []
    clips = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_clips, 1):
        clip = normalize_video_clip(item, idx)
        if clip["id"] in seen:
            raise ValueError(f"长视频 {vid} 中存在重复的片段 ID：{clip['id']}")
        seen.add(clip["id"])
        clips.append(clip)
    audio_events = []
    for ev in data.get("audio_tracks", []):
        file_rel = str(ev.get("file") or "").strip()
        if not file_rel:
            continue
        audio_events.append({
            "file": file_rel,
            "title": str(ev.get("title") or file_rel).strip(),
            "at": round(float(ev.get("at", 0.0)), 3),
            "source_in": round(float(ev.get("source_in", 0.0)), 3),
            "seconds": round(float(ev["seconds"]), 3) if ev.get("seconds") is not None else None,
            "gain_db": float(ev.get("gain_db", 0.0)),
        })
    return {
        "id": vid,
        "title": str(data.get("title") or vid).strip(),
        "description": str(data.get("description") or "").strip(),
        "clips": clips,
        "audio_tracks": audio_events,
        "created_at": data.get("created_at") or now_iso(),
        "updated_at": data.get("updated_at") or now_iso(),
    }
