"""A read-only, chapter-scoped view of an existing project.

No Workspace or manager constructors here. Opening a rehearsal must also work
on read-only media without creating a lock, session, cache or project folders.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import quote

from .fs import hash_file, read_json, safe_inside
from .media import IMAGE_EXTENSIONS
from .schema import normalize_asset, normalize_chapter, normalize_project_config, valid_slug
from .workspace import PROJECT_FILENAME

AUDIO = {".ogg", ".wav", ".mp3", ".flac", ".m4a", ".aac"}
BLANK = {"fade_white", "fade_black", "long_fade_black", "blackout"}


def _file(root: Path, relative: Path | str) -> Path:
    """Require the exact local path. No link redirects or drive-relative aliases."""
    rel = Path(relative)
    if rel.anchor or ".." in rel.parts or any(p.startswith(".") or ":" in p for p in rel.parts):
        raise ValueError("排演只能读取作品内的相对路径")
    path = safe_inside(root, rel)
    if path != root / rel:
        raise ValueError("排演不跟随重定向路径")
    return path


def _member(name: str) -> str:
    if not isinstance(name, str) or not name or "/" in name or "\\" in name or ":" in name:
        raise ValueError("素材文件名无效")
    return name


def media_link(root: Path, relative: Path | str, extensions: set[str]) -> str | None:
    path = _file(root, relative)
    if path.suffix.lower() not in extensions or not path.is_file():
        return None
    stat = path.stat()
    return "/media/" + quote(path.relative_to(root).as_posix()) + f"?v={stat.st_mtime_ns:x}-{stat.st_size:x}"


def _asset(root: Path, aid: str, pins: dict | None) -> dict:
    folder = Path("assets", aid)
    manifest = _file(root, folder / "asset.json")
    if not manifest.is_file():
        return {"id": aid, "title": aid, "kind": "missing", "candidates": [], "issue": "缺少资产记录"}
    asset = normalize_asset(read_json(manifest))
    if asset["id"] != aid:
        raise ValueError(f"{aid} 的资产编号与目录不符")
    item = {k: asset[k] for k in ("id", "title", "kind", "parent_asset_id", "selected_candidate_id")}
    pin = pins.get(aid) if pins is not None else None
    if pins is not None:
        item["issue"] = "清单未收录" if pin is None else "未找到清单候选"
    candidates = []
    seen = set()
    for record in asset["candidates"]:
        cid = valid_slug(record["id"], "候选编号")
        if cid in seen:
            raise ValueError(f"{aid} 存在重复的候选 {cid}")
        seen.add(cid)
        cdir = folder / "candidates" / cid

        def image(field):
            name = record.get(field)
            return media_link(root, cdir / _member(name), IMAGE_EXTENSIONS) if name else None

        candidate = {
            "id": cid, "url": image("normalized"), "thumb": image("thumb"),
            "archived": bool(record.get("archived")),
        }
        original = image("original")
        if asset["kind"] in ("portrait", "character"):
            candidate["url"] = original or candidate["url"]
        candidate["original"] = original
        if asset["kind"] == "diff" and record.get("metadata"):
            path = _file(root, cdir / _member(record["metadata"]))
            if path.is_file():
                try:
                    meta = read_json(path)
                    if isinstance(meta, dict) and meta.get("parent_candidate_id"):
                        candidate["parent"] = {
                            "asset": meta.get("parent_asset_id") or asset["parent_asset_id"],
                            "candidate": meta["parent_candidate_id"],
                            "trial": bool(meta.get("trial_parent")),
                        }
                except (ValueError, OSError):
                    candidate["parent_unknown"] = True

        # Pin the exact original, never a thumbnail, a recoded file or the
        # newest candidate. The manifest's external file name is not a path.
        if isinstance(pin, dict) and pin.get("candidate") == cid:
            digest = pin.get("sha256")
            if not original:
                item["issue"] = f"{cid} 原件缺失"
            elif not digest or digest != record.get("original_sha256") or hash_file(
                _file(root, cdir / _member(record["original"]))
            ) != digest:
                item["issue"] = f"{cid} 原件校验不符"
            else:
                item["pinned"] = cid
                item.pop("issue", None)
        candidates.append(candidate)
    item["candidates"] = candidates
    return item


def _screen_plan(root: Path, chapter: dict) -> tuple[list, list]:
    """Compile the linear part. Never invent a branch or inherit across one."""
    screens, required = [], {}
    music = None
    boundary = None
    for screen in chapter["screens"]:
        row = {k: v for k, v in screen.items() if k not in ("tension_note", "voice", "sfx", "bgm")}
        for aid in (screen["asset_id"], screen["speaker_portrait_id"], *screen["overlay_ids"]):
            if aid:
                required[aid] = None
        row["blank"] = None
        if not screen["asset_id"] and screen["transition"] in BLANK:
            row["blank"] = "white" if screen["transition"] == "fade_white" else "black"
        for key in ("voice", "sfx", "bgm"):
            value = screen[key]
            if not value:
                continue
            cue = {"source": screen["id"], "name": Path(value).name}
            if key == "bgm" and value == "stop":
                cue["stop"] = True
            else:
                cue["url"] = media_link(root, value, AUDIO)
            if key == "bgm":
                music = cue
            else:
                row[key] = cue
        row["music"] = music
        row["boundary"] = boundary
        screens.append(row)
        if screen["choices"] and boundary is None:
            boundary = screen["id"]
            music = None
    return screens, list(required)


def build_rehearsal(root, chapter_id=None, screen_id=None, selection=None) -> dict:
    """Read saved data only. Selection is parsed JSON, never a path from a client."""
    root = Path(root).resolve()
    config = normalize_project_config(read_json(_file(root, PROJECT_FILENAME)))
    if chapter_id is None:
        order = config.get("chapter_order", [])
        folder = _file(root, "scenes")
        names = sorted(p.stem for p in folder.glob("*.json") if not p.name.startswith("."))
        chapter_id = next((cid for cid in order if cid in names), names[0] if names else None)
        if not chapter_id:
            raise ValueError("当前作品还没有可排演的章节")
    cid = valid_slug(chapter_id, "章节编号")
    path = _file(root, f"scenes/{cid}.json")
    raw = path.read_bytes()
    chapter = normalize_chapter(json.loads(raw.decode("utf-8-sig")))
    if chapter["id"] != cid:
        raise ValueError("章节编号与文件不匹配")
    fingerprint = hashlib.sha256(raw).hexdigest()
    pins = None
    if selection is not None:
        if not isinstance(selection, dict) or not isinstance(selection.get("assets"), dict):
            raise ValueError("需要带有 assets 和 scene_sha256 的试读选图清单")
        if selection.get("scene_sha256") != fingerprint:
            raise ValueError("选图清单与本章版本不符，请确认章节和清单。")
        pins = selection["assets"]
    rows, required = _screen_plan(root, chapter)
    if not rows:
        raise ValueError("本章尚无演出内容")
    entry = screen_id if screen_id is not None else rows[0]["id"]
    if not any(s["id"] == entry for s in rows):
        raise ValueError("章节中找不到该幕，请重新定位。")
    assets = {aid: _asset(root, aid, pins) for aid in required}
    for asset in list(assets.values()):
        parent = asset.get("parent_asset_id")
        if asset["kind"] == "diff" and parent and parent not in assets:
            assets[parent] = _asset(root, parent, None)
    return {
        "project": config["title"], "canvas": config["canvas"], "dialogue_ratio": config["dialogue_box_ratio"],
        "chapter": cid, "title": chapter["title"], "scene_sha256": fingerprint,
        "entry": entry, "screens": rows, "assets": list(assets.values()),
        "snapshot": None if pins is None else {
            "verified": sum(bool(assets[k].get("pinned")) for k in required), "total": len(required),
        },
    }


def media_allowlist(plan):
    """Only URLs generated by this reader. Never scan arbitrary strings in the script."""
    for asset in plan["assets"]:
        for cand in asset["candidates"]:
            for key in ("url", "original", "thumb"):
                if cand[key]:
                    yield cand[key]
    for row in plan["screens"]:
        for key in ("voice", "sfx", "music"):
            cue = row.get(key)
            if cue and cue.get("url"):
                yield cue["url"]
