"""Import only the uploaded bytes. The browser never supplies a source path."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess

from .fs import atomic_rename, hash_file, project_lock, read_json
from .handoff_store import check_handoff, handoff_path
from .media import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, inspect_visual, probe, stream_info
from .schema import valid_slug
from .workspace import WorkspaceConflict


def _check(path, ext, target):
    if target == "manuscript":
        if ext not in (".md", ".txt"):
            raise ValueError("原稿只接受 .txt 或 .md。")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeError as error:
            raise ValueError("请另存为 UTF-8 文本后拖入。") from error
        if not text.strip() or any(ord(c) < 32 and c not in "\t\r\n" for c in text):
            raise ValueError("未检测到有效正文，请检查文本内容。")
        return ext
    try:
        if ext in IMAGE_EXTENSIONS:
            suffixes = inspect_visual(path, still=True)["image_suffixes"]
            if not suffixes:
                raise ValueError("请提供可解码的静态图片。")
            return ext if ext in suffixes else suffixes[0]
        if target == "inbox" and ext in VIDEO_EXTENSIONS:
            inspect_visual(path, still=False)
            return ext
        if target == "inbox" and ext in AUDIO_EXTENSIONS:
            stream_info(probe(path), "audio")
            return ext
    except subprocess.CalledProcessError as error:
        raise ValueError("无法解码，请检查文件内容和格式。") from error
    raise ValueError("请拖入 JPG、PNG 等静态图片。" if target != "inbox" else "收件箱仅接受图片、音频和视频。")


def copy_drop(ws, staged, meta):
    target = meta.get("target")
    name = meta.get("filename")
    if target not in ("manuscript", "inbox", "handoff"):
        raise ValueError("无法识别导入位置。")
    if (not isinstance(name, str) or not name or name != name.strip() or name.startswith(".")
            or re.search(r'[/\\:*?"<>|\x00-\x1f]', name) or Path(name).is_reserved()):
        raise ValueError("请使用普通文件名。")
    src = Path(name)
    ext = _check(staged, src.suffix.lower(), target)
    stem = src.stem
    directory = ws.root / ("manuscript" if target == "manuscript" else "inbox")
    if directory.resolve() != directory:
        raise ValueError("导入目录不能是链接。")
    with project_lock(ws.root):
        if target == "handoff":
            aid = valid_slug(meta.get("asset_id"))
            batch = valid_slug(meta.get("batch"))
            check_handoff(ws, batch)
            folder = handoff_path(ws, batch)
            manifest = read_json(folder / "manifest.json")
            if (aid not in manifest["asset_ids"] or aid in manifest.get("waiting_for", {})
                    or hash_file(folder / "intake.json") != meta.get("intake_sha256")):
                raise WorkspaceConflict("交接单已更新或本项仍在等母图，请重新打开交接包。")
            stem = aid
        # Use numbered versions for distinct returns; never overwrite an existing copy.
        original = stem + (src.suffix if ext == src.suffix.lower() else ext)
        candidate = directory / original
        number = 1
        staged_size, staged_digest = staged.stat().st_size, None
        while candidate.exists() or candidate.is_symlink():
            if candidate.resolve() != candidate or not candidate.is_file():
                raise ValueError("同名位置不可用，请更换文件名。")
            if candidate.stat().st_size == staged_size:
                staged_digest = staged_digest or hash_file(staged)
                if hash_file(candidate) == staged_digest:
                    return {"name": candidate.name, "copied": False}
            if target == "manuscript":
                raise WorkspaceConflict("同名原稿内容不同，未覆盖。请给新稿换一个文件名。")
            number += 1
            candidate = directory / f"{stem}（版本{number}）{ext}"
        atomic_rename(staged, candidate)
        return {"name": candidate.name, "copied": True}
