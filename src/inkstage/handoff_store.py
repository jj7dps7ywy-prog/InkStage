"""Manage only self-contained prompt handoffs, never arbitrary export paths."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .fs import atomic_rename, hash_file, project_lock, publish_dir, read_json, safe_rmtree
from .media import IMAGE_EXTENSIONS
from .schema import valid_slug
from .workspace import Workspace, WorkspaceConflict


def _plain(info: os.stat_result) -> bool:
    # Includes Windows junctions, which are not necessarily symbolic links.
    return not (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def handoff_path(ws: Workspace, name: str) -> Path:
    folder = ws.root / "exports" / valid_slug(name, "交接包名称")
    if not _plain(folder.parent.lstat()) or folder.resolve() != folder:
        raise ValueError("交接包目录不能使用链接或重定向")
    return folder


def handoff_info(ws: Workspace, folder: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Count actual files and fingerprint the displayed version without decoding images."""
    name = folder.name
    if (folder != handoff_path(ws, name) or not _plain(folder.lstat())
            or manifest.get("name") != name or manifest.get("project") != ws.id
            or manifest.get("kind") != "handoff" or manifest.get("page") != "handoff.html"
            or manifest.get("intake") != "intake.json"):
        raise ValueError("只能管理本作品生成的生图交接包")
    ids = {valid_slug(aid) for aid in manifest["asset_ids"]}
    if not ids or len(ids) != manifest.get("asset_count"):
        raise ValueError("交接包编号清单不完整")
    required = {"manifest.json", "intake.json", "handoff.html"}
    files = {}
    for directory in (folder, folder / "refs", folder / "whitebox_all"):
        if directory != folder and not directory.exists():
            continue
        with os.scandir(directory) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if not _plain(info):
                    raise ValueError("交接包内含链接，已停止操作")
                if directory == folder and entry.name in {"refs", "whitebox_all"} and stat.S_ISDIR(info.st_mode):
                    continue
                if directory == folder:
                    known = entry.name in required
                    required.discard(entry.name)
                else:
                    path = Path(entry.name)
                    if directory.name == "refs":
                        label, sep, role = path.stem.rpartition("--")
                        index, _, kind = role.partition("-")
                        known = bool(sep and label in ids and index.isdigit() and kind.isidentifier())
                    else:
                        known = path.stem in ids
                    known = known and path.suffix.lower() in IMAGE_EXTENSIONS
                if not known or not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"交接包内有额外文件或目录，请先移出 {entry.name}")
                key = entry.name if directory == folder else directory.name + "/" + entry.name
                files[key] = (info.st_size, info.st_mtime_ns)
    if required:
        raise ValueError("交接包缺少必要文件，已停止操作")
    digest = hashlib.sha256(repr(sorted(files.items())).encode())
    digest.update(hash_file(folder / "manifest.json").encode())
    return {"size_bytes": sum(size for size, _ in files.values()), "handoff_revision": digest.hexdigest()}


def check_handoff(ws: Workspace, name: str, expected: str | None = None) -> dict[str, Any]:
    folder = handoff_path(ws, name)
    if not (folder / "manifest.json").is_file():
        raise WorkspaceConflict("原交接包已不存在，请刷新后核对")
    if not _plain((folder / "manifest.json").lstat()):
        raise ValueError("交接包清单不能是链接")
    manifest = read_json(folder / "manifest.json")
    info = handoff_info(ws, folder, manifest)
    if expected is not None and expected != info["handoff_revision"]:
        raise WorkspaceConflict("交接包已变化，请刷新后核对新版本")
    intake = read_json(folder / "intake.json")
    if (intake.get("schema") != 1 or intake.get("batch_id") != name or intake.get("project") != ws.id
            or [row["asset_id"] for row in intake["assets"]] != manifest["asset_ids"]):
        raise ValueError("收件单与交接包不符，已停止操作")
    return info


def _check_contents(folder: Path) -> None:
    # Legacy handoffs list their reference files in the offline page. Do not
    # remove unrelated artwork just because it has a plausible file name.
    page = (folder / "handoff.html").read_text(encoding="utf-8")
    try:
        payload = page.split("const DATA = ", 1)[1]
        data, _ = json.JSONDecoder().raw_decode(payload)
        refs = {ref["local_path"]: ref["sha256"] for row in data["items"] for ref in row["references"]}
        if data["batch_id"] != folder.name:
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("无法核对原交接页，请先保留原包") from exc
    paths = list((folder / "refs").glob("*"))
    if set(refs) != {"refs/" + path.name for path in paths}:
        raise ValueError("参考图文件与交接页记录不符，请先核对原包")
    for path in paths:
        if hash_file(path) != refs["refs/" + path.name]:
            raise ValueError(f"交接包内的 {path.name} 已被改动，请先另存")
    if "whitebox_count" in data and data["whitebox_count"] != len(list((folder / "whitebox_all").glob("*"))):
        raise ValueError("白模文件数量与交接页记录不符，请先核对原包")


@contextmanager
def _staging(folder: Path) -> Iterator[Path]:
    scratch = Path(tempfile.mkdtemp(dir=folder.parent, prefix=".handoff-"))
    try:
        yield scratch
    finally:
        # A failed restore must never remove the last good copy.
        if not (scratch / "previous").exists():
            safe_rmtree(scratch)


def _commit(ws: Workspace, folder: Path, expected: str, scratch: Path, *, replace: bool) -> int:
    previous = scratch / "previous"
    with project_lock(ws.root):
        info = check_handoff(ws, folder.name, expected)
        _check_contents(folder)
        atomic_rename(folder, previous)
        if replace:
            try:
                atomic_rename(scratch / "ready", folder)
            except BaseException:
                try:
                    atomic_rename(previous, folder)
                except OSError as error:
                    raise RuntimeError(f"无法还原旧交接包，请保留备份 {previous}") from error
                raise
    safe_rmtree(previous)
    if previous.exists():
        raise RuntimeError(f"交接包已从列表移除或更新，但旧文件仍被占用，请关闭后核对 {previous}")
    return info["size_bytes"]


def delete_handoff(ws: Workspace, name: str, expected_revision: str) -> int:
    if not expected_revision:
        raise ValueError("删除前请先读取交接包的当前版本")
    folder = handoff_path(ws, name)
    with _staging(folder) as scratch:
        return _commit(ws, folder, expected_revision, scratch, replace=False)


@contextmanager
def publish_handoff(ws: Workspace, folder: Path, *, replace: bool, expected: str | None) -> Iterator[Path]:
    if not replace:
        with publish_dir(folder) as draft:
            yield draft
        return
    # Stage beside the old package. Never include old files in a smaller replacement.
    revision = check_handoff(ws, folder.name, expected)["handoff_revision"]
    with _staging(folder) as scratch:
        with publish_dir(scratch / "ready") as draft:
            yield draft
        _commit(ws, folder, revision, scratch, replace=True)
