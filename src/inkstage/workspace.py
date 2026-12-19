"""External user project workspace management, health checks, inbox, and hot-reload revision."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat as file_stat
from functools import wraps
from stat import S_ISREG
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .fs import atomic_write_text, inside_resolved, now_iso, project_lock, read_json, safe_inside, write_json
from .media import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, find_tool
from .schema import SCHEMA_VERSION, normalize_project_config, slugify, valid_slug

PROJECT_FILENAME = "vn-project.json"
STANDARD_DIRS = (
    "manuscript",
    "assets",
    "scenes",
    "videos",
    "audio",
    "blender",
    "inbox",
    "exports",
)


class WorkspaceConflict(ValueError):
    """An edit would overwrite a newer version of the same data."""


def manuscript_order(path: Path):
    """Use the same deterministic natural order for reading and preparing a book."""
    parts = re.split(r"([0-9]+)", path.name.casefold())
    return tuple(int(part) if i % 2 else part for i, part in enumerate(parts)), path.name


def edit_revision(record: dict[str, Any]) -> str:
    """Token for an editor. Generated defaults for missing timestamps are not content."""
    content = {k: v for k, v in record.items() if k not in {"updated_at", "created_at"}}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def check_edit(record: dict[str, Any] | None, revision: str | None, require_new: bool) -> None:
    if require_new and record is not None:
        raise WorkspaceConflict("此编号已存在，请更换编号或打开原项目编辑。")
    if revision is not None and (record is None or edit_revision(record) != revision):
        raise WorkspaceConflict("内容已被其他编辑修改。请复制草稿，同步后核对。")


def locked_edit(method):
    """Lock manager operations before reading the state they will modify."""
    @wraps(method)
    def edit(self, *args, **kwargs):
        with project_lock(self.ws.root):
            self.ws.reload()
            return method(self, *args, **kwargs)
    return edit


class Workspace:
    """Represents a self-contained visual novel creation project on disk."""

    def __init__(self, root: Path | str):
        self.root = Path(root).expanduser().resolve()
        self.config_path = self.root / PROJECT_FILENAME
        if not self.config_path.is_file():
            raise FileNotFoundError(
                f"目录 {self.root} 中未找到 {PROJECT_FILENAME}（可先运行 inkstage init 初始化项目）"
            )
        self.config = normalize_project_config(read_json(self.config_path))
        for sub in STANDARD_DIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    @classmethod
    def init(
        cls,
        root: Path | str,
        *,
        title: str = "未命名视觉小说",
        project_id: str | None = None,
        subtitle: str = "",
        canvas: tuple[int, int] | list[int] = (1920, 1080),
        fps: int = 24,
        default_style_prompt: str = "极具叙事张力的日系厚涂视觉小说插画，戏剧化光影，构图干净",
        dialogue_box_ratio: float = 0.25,
    ) -> "Workspace":
        target = Path(root).expanduser().resolve()
        cfg_file = target / PROJECT_FILENAME
        if cfg_file.exists():
            raise FileExistsError(f"项目已存在：{cfg_file}")
        target.mkdir(parents=True, exist_ok=True)
        for sub in STANDARD_DIRS:
            (target / sub).mkdir(parents=True, exist_ok=True)
        pid = valid_slug(project_id, "项目 ID") if project_id else slugify(target.name, fallback="vn-project")
        config = normalize_project_config({
            "schema": SCHEMA_VERSION,
            "id": pid,
            "title": title,
            "subtitle": subtitle,
            "canvas": list(canvas),
            "fps": fps,
            "dialogue_box_ratio": dialogue_box_ratio,
            "default_style_prompt": default_style_prompt,
            "chapter_order": [],
        })
        write_json(cfg_file, config)
        return cls(target)

    @property
    def id(self) -> str:
        return self.config["id"]

    @property
    def width(self) -> int:
        return self.config["canvas"][0]

    @property
    def height(self) -> int:
        return self.config["canvas"][1]

    @property
    def fps(self) -> int:
        return self.config["fps"]

    def path(self, relative: Path | str) -> Path:
        return inside_resolved(self.root, relative)

    def rel(self, target: Path | str) -> str:
        resolved = self.path(target)
        return resolved.relative_to(self.root).as_posix()

    def reload(self) -> dict[str, Any]:
        self.config = normalize_project_config(read_json(self.config_path))
        return self.config

    def update_config(self, patch: dict[str, Any], *, expected: dict[str, Any] | None = None) -> dict[str, Any]:
        with project_lock(self.root):
            current = self.reload()
            if expected is not None:
                if not isinstance(expected, dict):
                    raise ValueError("项目设置原始字段须为对象")
                for key, before in expected.items():
                    if key in patch and current.get(key) not in (before, patch[key]):
                        raise WorkspaceConflict("项目设置的同一字段已被修改，请同步后核对。")
            updated = normalize_project_config({
                **current, **patch, "id": current["id"], "schema": SCHEMA_VERSION, "updated_at": now_iso(),
            })
            write_json(self.config_path, updated)
            self.config = updated
            return updated

    def update_directive(self, changes: dict[str, Any]) -> dict[str, Any]:
        fields = ("title", "user_preference", "instruction", "flow_prefix", "positive", "negative")
        patch = {k: changes[k].strip() for k in fields if isinstance(changes.get(k), str)}
        if any(changes.get(k) is not None and k not in patch for k in fields):
            raise ValueError("全局指令的各字段须为文本")
        clear = changes.get("clear", False)
        expected = changes.get("expected_fields", {})
        if type(clear) is not bool or not isinstance(expected, dict):
            raise ValueError("清空标记须为布尔值，原始字段须为对象")
        with project_lock(self.root):
            current = self.reload().get("global_directive") or {}
            for key, previous in expected.items():
                if key in fields and current.get(key) != previous and (clear or current.get(key) != patch.get(key)):
                    raise WorkspaceConflict("全局指令的同一字段已被修改。请复制草稿，重新打开后核对。")
            if not clear and not patch:
                return self.config
            updated = None if clear else {**current, **patch, "updated_at": now_iso()}
            return self.update_config({"global_directive": updated})

    # --- Manuscripts (Original Novel Source Texts) ---

    def list_manuscripts(self) -> list[dict[str, Any]]:
        folder = self.root / "manuscript"
        items: list[dict[str, Any]] = []
        if not folder.is_dir() or folder.resolve() != folder:
            return items
        for entry in sorted(folder.iterdir(), key=manuscript_order):
            if entry.name.startswith(".") or not entry.is_file():
                continue
            if entry.suffix.lower() not in {".md", ".txt"} or entry.resolve() != entry:
                continue
            try:
                text = entry.read_text(encoding="utf-8-sig", errors="replace")
                stat = entry.stat()
            except OSError:
                continue  # The file may have been renamed while the list was loading.
            items.append({
                "name": entry.name,
                "path": self.rel(entry),
                "chars": len(text),
                "lines": len(text.splitlines()),
                "preview": text.strip()[:240],
                "updated_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            })
        return items

    def read_manuscript(self, name: str) -> str:
        folder = self.root / "manuscript"
        if folder.resolve() != folder or not name or Path(name).name != name or Path(name).suffix.lower() not in {".md", ".txt"}:
            raise FileNotFoundError("请指定原稿目录内的文本文件")
        target = safe_inside(folder, name)
        if target != folder / name:
            raise FileNotFoundError("原稿不能指向其他位置")
        if any(p.startswith(".") for p in target.relative_to(self.root / "manuscript").parts) or not target.is_file():
            raise FileNotFoundError(f"找不到小说原文文件：{name}")
        return target.read_text(encoding="utf-8-sig")

    def write_manuscript(self, name: str, content: str, *, replace: bool = False) -> Path:
        clean_name = Path(name).name
        if not clean_name or clean_name.startswith(".") or Path(clean_name).suffix.lower() not in {".md", ".txt"}:
            raise ValueError("原文文件名须以 .md 或 .txt 结尾")
        target = safe_inside(self.root / "manuscript", clean_name)
        with project_lock(self.root):
            if target.exists() and not replace:
                raise WorkspaceConflict("同名原文已存在，请为新稿换一个文件名。")
            return atomic_write_text(target, content)

    # --- Zero-Friction Inbox ---

    def scan_inbox(self) -> list[dict[str, Any]]:
        folder = self.root / "inbox"
        if not folder.is_dir():
            return []
        allowed = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
        items: list[tuple[int, dict[str, Any]]] = []
        for entry in folder.iterdir():
            ext = entry.suffix.lower()
            if entry.name.startswith(".") or ext not in allowed:
                continue
            try:
                stat = entry.stat()
                rel = self.rel(entry)
            except (OSError, ValueError):
                continue
            if not S_ISREG(stat.st_mode):
                continue
            if ext in IMAGE_EXTENSIONS:
                kind = "image"
            elif ext in VIDEO_EXTENSIONS:
                kind = "video"
            else:
                kind = "audio"
            items.append((stat.st_mtime_ns, {
                "name": entry.name,
                "path": rel,
                "kind": kind,
                "bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            }))
        return [item for _, item in sorted(items, key=lambda row: (row[0], row[1]["name"]), reverse=True)]

    def resolve_inbox_file(self, name_or_rel: str) -> Path:
        inbox_root = (self.root / "inbox").resolve()
        raw = name_or_rel.strip()
        if raw.startswith("inbox/"):
            raw = raw[len("inbox/"):]
        target = safe_inside(inbox_root, raw)
        if any(p.startswith(".") for p in target.relative_to(inbox_root).parts) or not target.is_file():
            raise FileNotFoundError(f"收件箱 inbox/ 中找不到文件：{name_or_rel}")
        return target

    # --- Fast Revision Fingerprint for Agent <-> Workbench Hot Sync ---

    def compute_revision(self) -> str:
        return self.revision_info()[0]

    def revision_info(self) -> tuple[str, int, str]:
        """Fingerprint manifests and inbox in one pass using directory metadata."""
        digest = hashlib.sha1()
        asset_digest = hashlib.sha1()
        inbox_count = 0
        allowed = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

        def track(rel: str, stat: os.stat_result) -> None:
            if S_ISREG(stat.st_mode):
                row = f"{rel}:{stat.st_size}:{stat.st_mtime_ns}\n".encode("utf-8")
                digest.update(row)
                if rel.startswith("assets/"):
                    asset_digest.update(row)

        track(PROJECT_FILENAME, self.config_path.stat())
        def audio_tree(directory: Path, prefix: str) -> None:
            # Ambience and voice tracks are commonly grouped into subdirectories.
            # Observe file metadata only and never descend through junctions.
            try:
                with os.scandir(directory) as scan:
                    entries = sorted(scan, key=lambda item: item.name)
            except OSError:
                return
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if getattr(info, "st_file_attributes", 0) & file_stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                rel = f"{prefix}/{entry.name}"
                if file_stat.S_ISDIR(info.st_mode):
                    audio_tree(Path(entry.path), rel)
                elif os.path.splitext(entry.name)[1].lower() in AUDIO_EXTENSIONS:
                    track(rel, info)

        audio = self.root / "audio"
        if audio.resolve() == audio:
            audio_tree(audio, "audio")
        for folder in ("manuscript", "scenes", "videos", "inbox", "assets", "exports"):
            try:
                with os.scandir(self.root / folder) as scan:
                    entries = sorted(scan, key=lambda entry: entry.name)
            except FileNotFoundError:
                continue
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                rel = f"{folder}/{entry.name}"
                try:
                    if folder in ("assets", "exports"):
                        filename = "asset.json" if folder == "assets" else "manifest.json"
                        if entry.is_dir():
                            track(f"{rel}/{filename}", os.stat(os.path.join(entry.path, filename)))
                    elif folder == "videos" and entry.is_dir():
                        for pattern in ("clips/*/keyframes/*.json", "clips/*/tasks/t*/task.json"):
                            for item in sorted(Path(entry.path).glob(pattern)):
                                track(item.relative_to(self.root).as_posix(), item.stat())
                    elif folder not in ("scenes", "videos") or entry.name.endswith(".json"):
                        st = entry.stat()
                        track(rel, st)
                        if folder == "inbox" and S_ISREG(st.st_mode) and os.path.splitext(entry.name)[1].lower() in allowed:
                            if not entry.is_symlink() or Path(entry.path).resolve().is_relative_to(self.root / "inbox"):
                                inbox_count += 1
                except OSError:
                    # An editor may be replacing this entry. The next poll will see it.
                    continue
        return digest.hexdigest(), inbox_count, asset_digest.hexdigest()

    # --- Non-Destructive Project Health Check (Doctor) ---

    def inventory(self, *, assets: list[dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]]:
        from .assets import AssetManager
        from .storyboard import StoryboardManager
        from .videos import VideoManager

        return {
            "assets": assets if assets is not None else AssetManager(self).list_assets(include_archived_candidates=True),
            "chapters": StoryboardManager(self).list_chapters(),
            "videos": VideoManager(self).list_videos(),
            "manuscripts": self.list_manuscripts(),
            "inbox": self.scan_inbox(),
        }

    @staticmethod
    def tools_report(*, offline: bool = False) -> dict[str, Any]:
        from .bridges.blender import find_blender
        from .bridges.comfyui import probe_comfyui

        blender = find_blender()
        return {
            "ffmpeg": bool(find_tool("ffmpeg") and find_tool("ffprobe")),
            "blender": str(blender) if blender else None,
            "comfyui": {"available": False, "mode": "offline"} if offline else probe_comfyui(),
        }

    def doctor(
        self,
        *,
        inventory: dict[str, list[dict[str, Any]]] | None = None,
        tools: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if inventory is None:
            self.reload()
            inventory = self.inventory()
        if tools is None:
            tools = self.tools_report()
        issues: list[str] = []
        warnings: list[str] = []

        if not tools["ffmpeg"]:
            issues.append("未检测到可用的 ffmpeg 或 ffprobe，媒体入库与导出功能将受限")

        assets = {asset["id"]: asset for asset in inventory["assets"]}
        chapters = inventory["chapters"]
        videos = inventory["videos"]

        default_anchor = self.config.get("default_style_anchor")
        if default_anchor and default_anchor not in assets:
            warnings.append(f"默认画风锚点 {default_anchor} 尚未创建")

        unselected_assets = []
        ready = set()
        for aid, asset in assets.items():
            selected = asset.get("selected_candidate_id")
            if not selected:
                unselected_assets.append(aid)
            else:
                if "active_stage" in asset:
                    present = asset["active_stage"] == "selected"
                else:
                    candidate = next(c for c in asset["candidates"] if c["id"] == selected)
                    path = Path("assets") / aid / "candidates" / selected / candidate["normalized"]
                    present = self.path(path).is_file()
                if present:
                    ready.add(aid)
                else:
                    issues.append(f"资产 {aid} 采用的候选 {selected} 缺少画面文件，请重新选择或修复。")
            parent_id = asset.get("parent_asset_id")
            if parent_id and parent_id not in assets:
                warnings.append(f"资产 {aid} 引用的母图 {parent_id} 尚未创建")
            if asset.get("blender"):
                bfile = self.root / asset["blender"]["scene"]
                if not bfile.is_file():
                    warnings.append(f"资产 {aid} 绑定的 Blender 场景不存在：{asset['blender']['scene']}")

        if unselected_assets:
            warnings.append(f"有 {len(unselected_assets)} 项视觉资产尚未选定采用图：{', '.join(unselected_assets[:8])}")

        missing_screen_assets = 0
        pending_layers = set()
        for ch in chapters:
            screen_ids = {s["id"] for s in ch["screens"]}
            for scr in ch["screens"]:
                for choice in scr["choices"]:
                    if choice["jump"] and choice["jump"] not in screen_ids:
                        issues.append(f"章节 {ch['id']} 分屏 {scr['id']} 的跳转目标 {choice['jump']} 不存在")
                for layer in [scr["speaker_portrait_id"], *scr["overlay_ids"]]:
                    if layer and layer not in ready:
                        pending_layers.add(layer)
                aid = scr.get("asset_id")
                is_interlude = not aid and (scr.get("transition") in ("fade_black", "long_fade_black", "fade_white", "blackout"))
                if is_interlude:
                    pass
                elif not aid:
                    missing_screen_assets += 1
                elif aid not in assets:
                    issues.append(f"章节 {ch['id']} 分屏 {scr['id']} 引用了不存在的资产：{aid}")
                elif aid not in ready:
                    missing_screen_assets += 1
                for audio_field in ("bgm", "sfx", "voice"):
                    rel_audio = scr.get(audio_field)
                    if rel_audio and (audio_field, rel_audio) != ("bgm", "stop") and not self.path(rel_audio).is_file():
                        issues.append(f"章节 {ch['id']} 分屏 {scr['id']} 缺少音频文件：{rel_audio}")

        if missing_screen_assets:
            warnings.append(f"剧本分屏中尚有 {missing_screen_assets} 幕未就绪正式画面")
        if pending_layers:
            warnings.append("部分小像或叠加图尚未就绪：" + "、".join(sorted(pending_layers)[:8]))

        for vid in videos:
            for clip in vid["clips"]:
                for ref_field in ("start_asset_id", "end_asset_id"):
                    ref_id = clip.get(ref_field)
                    if ref_id and ref_id not in assets:
                        issues.append(f"长视频 {vid['id']} 片段 {clip['id']} 引用了不存在的插画资产：{ref_id}")
            for trk in vid.get("audio_tracks", []):
                if not self.path(trk["file"]).is_file():
                    issues.append(f"长视频 {vid['id']} 缺少音轨文件：{trk['file']}")

        return {
            "project": self.id,
            "title": self.config["title"],
            "ok": len(issues) == 0,
            "issues": issues,
            "warnings": warnings,
            "tools": tools,
            "counts": {
                "manuscripts": len(inventory["manuscripts"]),
                "assets": len(assets),
                "assets_ready": len(ready),
                "chapters": len(chapters),
                "screens": sum(len(c["screens"]) for c in chapters),
                "videos": len(videos),
                "inbox": len(inventory["inbox"]),
            },
        }
