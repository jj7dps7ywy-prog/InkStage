"""Gallery-driven visual asset and candidate management (CG, BG, Character, Style Anchor, Diff)."""

from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .fs import (
    atomic_replace_file, hash_file, now_iso, project_lock, publish_dir, read_json,
    safe_inside, safe_rmtree, write_json,
)
from .media import IMAGE_EXTENSIONS, normalize_image, write_alignment
from .schema import ASSET_KINDS, normalize_asset, valid_slug
from .workspace import Workspace, check_edit, locked_edit


class AssetManager:
    def __init__(self, workspace: Workspace):
        self.ws = workspace
        self.assets_root = self.ws.root / "assets"
        self.assets_root.mkdir(parents=True, exist_ok=True)

    def asset_dir(self, asset_id: str) -> Path:
        aid = valid_slug(asset_id, "资产 ID")
        return safe_inside(self.assets_root, aid)

    def image_size(self, asset: dict[str, Any]) -> tuple[int, int]:
        return (1024, 1280) if asset["kind"] == "portrait" else (self.ws.width, self.ws.height)

    def asset_json_path(self, asset_id: str) -> Path:
        return self.asset_dir(asset_id) / "asset.json"

    def exists(self, asset_id: str) -> bool:
        return self.asset_json_path(asset_id).is_file()

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        p = self.asset_json_path(asset_id)
        if not p.is_file():
            raise FileNotFoundError(f"找不到视觉资产：{asset_id}")
        return normalize_asset(read_json(p))

    def list_assets(self, kind: str | None = None, include_archived_candidates: bool = False) -> list[dict[str, Any]]:
        if kind is not None and kind not in ASSET_KINDS:
            raise ValueError(f"无效的资产类别：{kind}")
        results: list[dict[str, Any]] = []
        for manifest in sorted(self.assets_root.glob("*/asset.json"), key=lambda p: p.parent.name):
            asset = normalize_asset(read_json(manifest))
            if kind and asset["kind"] != kind:
                continue
            if not include_archived_candidates:
                asset["candidates"] = [
                    c for c in asset["candidates"]
                    if not c.get("archived") or c["id"] == asset["selected_candidate_id"]
                ]
            results.append(asset)
        # 按重要度排序：style_anchor -> character -> prop -> cg -> bg -> diff
        order_rank = {"style_anchor": 0, "character": 1, "portrait": 2, "prop": 3, "cg": 4, "bg": 5, "diff": 6}
        results.sort(key=lambda item: (order_rank.get(item["kind"], 9), item["id"]))
        return results

    @locked_edit
    def upsert_asset(
        self, payload: dict[str, Any], *, revision: str | None = None, require_new: bool = False,
    ) -> dict[str, Any]:
        aid = valid_slug(payload["id"], "资产 ID")
        folder = self.asset_dir(aid)
        manifest = folder / "asset.json"
        existing = normalize_asset(read_json(manifest)) if manifest.is_file() else None
        check_edit(existing, revision, require_new)
        if existing:
            # 保护已有的候选列表、采用项和底图不被普通的元数据更新冲掉
            protected = {
                "candidates": existing["candidates"],
                "selected_candidate_id": existing["selected_candidate_id"],
                "base_ref": existing["base_ref"],
                "created_at": existing["created_at"],
            }
            merged = {**existing, **payload, **protected, "id": aid, "updated_at": now_iso()}
        else:
            merged = {**payload, "id": aid, "created_at": now_iso(), "updated_at": now_iso()}

        record = normalize_asset(merged)
        if record["kind"] == "portrait" and record["parent_asset_id"]:
            parent_id = record["parent_asset_id"]
            if parent_id == aid or self.get_asset(parent_id)["kind"] != "character":
                raise ValueError("对白半身像须关联角色设定图")
        if existing and existing["candidates"] and (existing["kind"] == "portrait") != (record["kind"] == "portrait"):
            raise ValueError("已有候选不能跨画幅改为其他类型，请单独新建半身像资产")
        write_json(manifest, record)

        # 如果是首个 style_anchor 且项目尚未绑定默认风格锚点，自动绑定
        if record["kind"] == "style_anchor" and not self.ws.config.get("default_style_anchor"):
            self.ws.update_config({"default_style_anchor": aid})
        return record

    @locked_edit
    def set_base_ref(self, asset_id: str, source_file: Path | str, filename: str | None = None) -> dict[str, Any]:
        asset = self.get_asset(asset_id)
        src = Path(source_file)
        ext = Path(filename or src.name).suffix.lower()
        if ext not in IMAGE_EXTENSIONS or not src.is_file():
            raise ValueError(f"构图底图须为有效图片文件（{', '.join(sorted(IMAGE_EXTENSIONS))}）")
        folder = self.asset_dir(asset_id)
        base_png = folder / "base_ref.png"
        base_thumb = folder / "base_ref_thumb.jpg"
        normalize_image(src, base_png, base_thumb, *self.image_size(asset), preserve_alpha=asset["kind"] == "portrait")

        # 为已有候选刷新或补齐 50/50 叠影对位图
        for cand in asset["candidates"]:
            cand_dir = folder / "candidates" / cand["id"]
            norm_file = cand_dir / cand["normalized"]
            if norm_file.is_file():
                align_file = cand_dir / "align.png"
                write_alignment(base_png, norm_file, align_file, *self.image_size(asset))
                cand["align"] = align_file.name

        asset["base_ref"] = base_png.name
        asset["updated_at"] = now_iso()
        write_json(self.asset_json_path(asset_id), asset)
        return asset

    def _next_candidate_id(self, asset: dict[str, Any], folder: Path) -> str:
        nums = [0]
        for c in asset.get("candidates", []):
            cid = c.get("id", "")
            if cid.startswith("c") and cid[1:].isdigit():
                nums.append(int(cid[1:]))
        cand_root = folder / "candidates"
        if cand_root.is_dir():
            for sub in cand_root.iterdir():
                if sub.name.startswith("c") and sub.name[1:].isdigit():
                    nums.append(int(sub.name[1:]))
        return f"c{max(nums) + 1:03d}"

    @locked_edit
    def add_candidate(
        self,
        asset_id: str,
        source_file: Path | str,
        *,
        filename: str | None = None,
        source: str = "外部生图导入",
        model: str = "",
        prompt_used: str = "",
        credits: int | None = None,
        note: str = "",
        starred: bool = False,
        select: bool | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        asset = self.get_asset(asset_id)
        src = Path(source_file)
        orig_name = Path(filename or src.name).name
        ext = Path(orig_name).suffix.lower()
        if ext not in IMAGE_EXTENSIONS or not src.is_file():
            raise ValueError(f"候选图须为有效静态图片（支持 {', '.join(sorted(IMAGE_EXTENSIONS))}）：{orig_name}")
        if credits is not None and (type(credits) is not int or credits < 0):
            raise ValueError("点数记录须为非负整数")

        folder = self.asset_dir(asset_id)
        cand_id = self._next_candidate_id(asset, folder)
        cand_dir = folder / "candidates" / cand_id
        base_png = folder / asset["base_ref"] if asset.get("base_ref") else None

        with publish_dir(cand_dir) as draft:
            raw_file = draft / f"original{ext}"
            shutil.copyfile(src, raw_file)
            norm_file = draft / "normalized.png"
            thumb_file = draft / "thumb.jpg"
            img_stats = normalize_image(raw_file, norm_file, thumb_file, *self.image_size(asset),
                                        preserve_alpha=asset["kind"] == "portrait")
            align_name = None
            if base_png and base_png.is_file():
                align_file = draft / "align.png"
                write_alignment(base_png, norm_file, align_file, *self.image_size(asset))
                align_name = align_file.name
            meta_name = None
            if isinstance(metadata, dict) and metadata:
                write_json(draft / "metadata.json", metadata)
                meta_name = "metadata.json"

            cand_record = {
                "id": cand_id,
                "original_name": orig_name,
                "original": raw_file.name,
                "original_sha256": hash_file(raw_file),
                "normalized": norm_file.name,
                "normalized_sha256": hash_file(norm_file),
                "thumb": thumb_file.name,
                "align": align_name,
                "metadata": meta_name,
                "source": (source or "外部生图导入").strip(),
                "model": model.strip() or None,
                "prompt_used": prompt_used.strip() or None,
                "credits": credits,
                "note": note.strip(),
                "starred": bool(starred),
                "archived": False,
                "created_at": now_iso(),
                **img_stats,
            }
            write_json(draft / "candidate.json", cand_record)

        asset["candidates"].append(cand_record)
        # 若此前尚未选定任何采用图，或调用方明确要求 select=True，则自动设为采用
        if select is True or (select is None and not asset.get("selected_candidate_id")):
            asset["selected_candidate_id"] = cand_id
        asset["updated_at"] = now_iso()
        try:
            write_json(self.asset_json_path(asset_id), asset)
        except Exception:
            safe_rmtree(cand_dir)
            raise
        return cand_record

    @contextmanager
    def candidate_batch(self, asset_ids: list[str]) -> Iterator[list[tuple[str, str]]]:
        """Undo failed imports without ever removing an existing candidate or an inbox file."""
        with project_lock(self.ws.root):
            backups = Path(tempfile.mkdtemp(dir=self.ws.root, prefix=".intake-backup-"))
            added: list[tuple[str, str]] = []
            failed: set[str] = set()
            try:
                for aid in asset_ids:
                    shutil.copyfile(self.asset_json_path(aid), backups / f"{aid}.json")
                try:
                    yield added
                except BaseException as error:
                    for aid in asset_ids:
                        original = backups / f"{aid}.json"
                        target = self.asset_json_path(aid)
                        try:
                            if not target.exists() or original.read_bytes() != target.read_bytes():
                                atomic_replace_file(original, target)
                        except OSError:
                            failed.add(aid)
                    for aid, cid in added:
                        if aid not in failed:
                            safe_rmtree(self.asset_dir(aid) / "candidates" / valid_slug(cid))
                    if failed:
                        raise RuntimeError(
                            f"收件中断，{', '.join(sorted(failed))} 未能恢复。请保留备份目录 {backups.name}。"
                        ) from error
                    raise
            finally:
                if not failed:
                    safe_rmtree(backups)

    def import_from_inbox(
        self,
        asset_id: str,
        inbox_names: list[str],
        *,
        select_latest: bool = False,
        move: bool = False,
        source: str = "收件箱导入",
        model: str = "",
        prompt_used: str = "",
    ) -> list[dict[str, Any]]:
        if not inbox_names:
            raise ValueError("请至少选择一个收件箱图片文件")
        imported: list[dict[str, Any]] = []
        paths = [self.ws.resolve_inbox_file(name) for name in inbox_names]
        if len(set(paths)) != len(paths):
            raise ValueError("同一收件文件不能重复导入")
        with self.candidate_batch([asset_id]) as added:
            for idx, inbox_path in enumerate(paths):
                should_select = select_latest and idx == len(paths) - 1
                cand = self.add_candidate(
                    asset_id, inbox_path, filename=inbox_path.name, source=source,
                    model=model, prompt_used=prompt_used, select=should_select,
                )
                added.append((asset_id, cand["id"]))
                imported.append(cand)
        if move:
            for inbox_path, cand in zip(paths, imported):
                try:
                    if hash_file(inbox_path) == cand["original_sha256"]:
                        inbox_path.unlink()
                except OSError:
                    pass
        return imported

    @locked_edit
    def select_candidate(
        self, asset_id: str, candidate_id: str | None, *, revision: str | None = None,
    ) -> dict[str, Any]:
        asset = self.get_asset(asset_id)
        check_edit(asset, revision, False)
        if not candidate_id:
            asset["selected_candidate_id"] = None
        else:
            target = next((c for c in asset["candidates"] if c["id"] == candidate_id), None)
            if target is None:
                raise ValueError(f"资产 {asset_id} 中不存在候选 {candidate_id}")
            target["archived"] = False
            asset["selected_candidate_id"] = candidate_id
        asset["updated_at"] = now_iso()
        write_json(self.asset_json_path(asset_id), asset)
        return asset

    @locked_edit
    def update_candidate(
        self,
        asset_id: str,
        candidate_id: str,
        *,
        starred: bool | None = None,
        note: str | None = None,
        archived: bool | None = None,
        prompt_used: str | None = None,
    ) -> dict[str, Any]:
        asset = self.get_asset(asset_id)
        target = next((c for c in asset["candidates"] if c["id"] == candidate_id), None)
        if target is None:
            raise ValueError(f"资产 {asset_id} 中不存在候选 {candidate_id}")
        if starred is not None:
            target["starred"] = bool(starred)
        if note is not None:
            target["note"] = note.strip()
        if prompt_used is not None:
            target["prompt_used"] = prompt_used.strip() or None
        if archived is not None:
            if archived and asset.get("selected_candidate_id") == candidate_id:
                raise ValueError("当前正在采用此候选图，请先切换到其他候选或取消采用后再归档折叠")
            target["archived"] = bool(archived)
        asset["updated_at"] = now_iso()
        write_json(self.asset_json_path(asset_id), asset)
        cand_json = self.asset_dir(asset_id) / "candidates" / candidate_id / "candidate.json"
        if cand_json.is_file():
            write_json(cand_json, target)
        return target

    def resolve_candidate_image(
        self, asset_id: str, candidate_id: str, *, asset: dict[str, Any] | None = None,
    ) -> tuple[Path | None, dict[str, Any] | None]:
        asset = asset if asset is not None else self.get_asset(asset_id)
        candidate = next((c for c in asset["candidates"] if c["id"] == candidate_id), None)
        if candidate:
            image = self.ws.path(self.asset_dir(asset_id) / "candidates" / candidate_id / candidate["normalized"])
            if image.is_file():
                return image, candidate
        return None, None

    def reference_image(self, asset: dict[str, Any], candidate_id: str) -> Path:
        """Use the original still for handoffs, avoiding canvas padding on cast sheets."""
        path, candidate = self.resolve_candidate_image(asset["id"], candidate_id, asset=asset)
        if path is None or not candidate or candidate.get("archived"):
            raise ValueError(f"母图或参考图候选已失效：{asset['id']}/{candidate_id}")
        source = safe_inside(path.parent, candidate["original"])
        if source.is_file() and source.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return source
        return path

    def resolve_active_image(
        self, asset_id: str, *, asset: dict[str, Any] | None = None
    ) -> tuple[Path | None, str, dict[str, Any] | None]:
        """Return (image_path, stage_kind['selected'|'base_ref'|'empty'], candidate_or_none)."""
        if asset is None:
            try:
                asset = self.get_asset(asset_id)
            except FileNotFoundError:
                return None, "missing", None
        folder = self.asset_dir(asset_id)
        sel_id = asset.get("selected_candidate_id")
        if sel_id:
            image, candidate = self.resolve_candidate_image(asset_id, sel_id, asset=asset)
            if image:
                return image, "selected", candidate
        if asset.get("base_ref"):
            base_path = folder / asset["base_ref"]
            if base_path.is_file():
                return base_path, "base_ref", None
        return None, "empty", None
