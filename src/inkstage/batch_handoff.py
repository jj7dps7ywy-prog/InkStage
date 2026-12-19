"""Generate renderer-agnostic batch illustration handoff sheets and numbered intake manifests."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import DEVELOPMENT_VERSION
from .assets import AssetManager
from .fs import hash_file, now_iso, read_json, write_json
from .handoff_store import handoff_path, publish_handoff
from .production_order import production_order
from .prompts import PromptComposer
from .schema import ASSET_KIND_LABELS, valid_slug
from .storyboard import StoryboardManager
from .workspace import Workspace, WorkspaceConflict

WEB = Path(__file__).with_name("web")


def _input_hint(asset: dict[str, Any], refs: list[dict[str, str]]) -> tuple[str, str]:
    roles = [r["role"] for r in refs]
    if asset["kind"] == "portrait":
        return "portrait", "人物设定转对白半身像" if "identity" in roles else "对白半身像"
    if asset.get("kind") == "diff" and "parent_asset" in roles:
        return "parent_diff", "基于母图局部差分"
    if "blocking_whitebox" in roles:
        return "whitebox", "按白模安排空间"
    if "parent_asset" in roles:
        return "parent_ref", "参考主图续画"
    if roles:
        return "anchor_ref", "附画风/角色锚点"
    return "txt2img", "纯提示词直出"


HANDOFF_SECTIONS = ("all", "character", "portrait", "prop", "scene", "diff")


def _asset_section(kind: str) -> str:
    if kind in ("character", "portrait"):
        return kind
    if kind == "prop":
        return "prop"
    if kind == "diff":
        return "diff"
    return "scene"


def export_render_handoff(
    workspace: Workspace,
    *,
    asset_ids: list[str] | None = None,
    batch_name: str | None = None,
    replace: bool = False,
    expected_revision: str | None = None,
    only_pending: bool = False,
    trial_parents: dict[str, str] | None = None,
    section: str = "all",
    channel: str = "conversational",
    source: str = "批量生图交接",
    model: str = "",
    production_key: str | None = None,
) -> dict[str, Any]:
    """Export a self-contained renderer-agnostic batch handoff HTML page and intake.json manifest."""
    if type(replace) is not bool or (replace and not batch_name) or (expected_revision is not None and not replace):
        raise ValueError("更新交接包须明确指定原批次名称和替换操作")
    if section not in HANDOFF_SECTIONS:
        raise ValueError(f"未知的资产分区：{section}（可选：{', '.join(HANDOFF_SECTIONS)}）")
    workspace.reload()
    am = AssetManager(workspace)
    all_assets = am.list_assets()
    chapters = StoryboardManager(workspace).list_chapters()
    composer = PromptComposer(workspace, inventory={
        "assets": all_assets, "chapters": chapters, "videos": [],
    })
    by_id = {a["id"]: a for a in all_assets}

    if asset_ids is not None:
        chosen: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_id in asset_ids:
            aid = valid_slug(raw_id, "资产编号")
            if aid in seen:
                continue
            if aid not in by_id:
                raise FileNotFoundError(f"找不到视觉资产：{aid}")
            chosen.append(by_id[aid])
            seen.add(aid)
    else:
        chosen = [a for a in all_assets if a["kind"] != "style_anchor"]
    if section != "all":
        chosen = [a for a in chosen if _asset_section(a["kind"]) == section]
    if only_pending:
        chosen = [a for a in chosen if not a.get("selected_candidate_id")]
    if not chosen:
        raise ValueError("没有符合条件的待画资产。" if only_pending else "没有符合所选条件的视觉资产。")

    order, first_use, _ = production_order(chapters, by_id)
    rank = {a["id"]: i for i, a in enumerate(order)}
    # Respect the manual order of unrelated, unplaced assets.
    chosen.sort(key=lambda a: rank[a["id"]] if first_use[a["id"]] else len(rank))

    if trial_parents is None:
        trial_parents = {}
    allowed = {a["parent_asset_id"] for a in chosen if a["kind"] == "diff"}
    if not isinstance(trial_parents, dict) or set(trial_parents) - allowed:
        raise ValueError("试作母图必须关联本批次内的衍生图")
    for cid in trial_parents.values():
        valid_slug(cid, "试作候选编号")
    prompts = {
        a["id"]: composer.compose_for_asset(
            a["id"], trial_candidate=trial_parents.get(a["parent_asset_id"]) if a["kind"] == "diff" else None,
        )
        for a in chosen
    }
    waiting = {aid: cp["waiting_for"] for aid, cp in prompts.items() if cp["waiting_for"]}
    if only_pending:
        chosen = [a for a in chosen if a["id"] not in waiting]
        if not chosen:
            raise ValueError("尚无可绘制的资产。请先采用母图：" + "、".join(dict.fromkeys(waiting.values())))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    name = valid_slug(batch_name or f"handoff-{stamp}", "交接包名称")
    target_dir = handoff_path(workspace, name)

    with publish_handoff(workspace, target_dir, replace=replace, expected=expected_revision) as draft:
        # The automatic batch must retain its production key across all writers.
        if replace and not production_key and read_json(target_dir / "manifest.json").get("production_key"):
            raise WorkspaceConflict("此包由自动编排维护。请在自动编排里更新，或给手工交接包另取名称。")
        # Keep each reference inside the portable bundle only once. A download
        # still uses the shot-specific name, even when its URL is shared.
        source_hashes: dict[Path, str] = {}
        copies: dict[tuple[str, str], str] = {}
        refs_dir = draft / "refs"
        refs_dir.mkdir(parents=True, exist_ok=True)
        wb_dir = draft / "whitebox_all"
        wb_count = 0
        intake_rows: list[dict[str, Any]] = []
        html_items: list[dict[str, Any]] = []
        global_directive = composer.resolve_global_directive()

        for asset in chosen:
            aid = asset["id"]
            composed = prompts[aid]
            local_refs: list[dict[str, str]] = []
            primary_ref_rel: str | None = None
            primary_ref_sha: str | None = None

            base_ref_file = am.asset_dir(aid) / asset["base_ref"] if asset.get("base_ref") else None
            if asset["kind"] not in ("diff", "portrait") and base_ref_file and base_ref_file.is_file():
                wb_dir.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base_ref_file, wb_dir / f"{aid}{base_ref_file.suffix.lower() or '.png'}")
                wb_count += 1

            for idx, ref in enumerate(composed.get("references", []), 1):
                src = workspace.path(ref["path"])
                if not src.is_file():
                    raise ValueError(f"{aid} 的参考图在导出时丢失，请刷新后重试")
                ext = src.suffix.lower() or ".png"
                ref_name = f"{aid}--{idx:02d}-{ref['role']}{ext}"
                if src not in source_hashes:
                    source_hashes[src] = hash_file(src)
                ref_sha = source_hashes[src]
                key = (ref_sha, ext)
                if key not in copies:
                    dest = refs_dir / ref_name
                    shutil.copyfile(src, dest)
                    if hash_file(dest) != ref_sha:
                        raise ValueError(f"{aid} 参考图在复制时发生变化，请重新导出")
                    copies[key] = ref_name
                if primary_ref_rel is None:
                    primary_ref_rel = ref["path"]
                    primary_ref_sha = ref_sha
                local_refs.append({
                    "role": ref["role"],
                    "asset_id": ref.get("asset_id"),
                    "label": ref["label"],
                    "local_path": f"refs/{copies[key]}",
                    "download_name": ref_name,
                    "source_path": ref["path"],
                    "sha256": ref_sha,
                })

            previous_sha: str | None = None
            sel_id = asset.get("selected_candidate_id")
            if sel_id:
                sel_cand = next((c for c in asset["candidates"] if c["id"] == sel_id), None)
                if sel_cand:
                    previous_sha = sel_cand.get("original_sha256")

            input_mode, input_hint = _input_hint(asset, composed.get("references", []))
            if composed.get("author_supplied"):
                input_mode, input_hint = "author", "作者自备 · 按编号交图"
            elif aid in waiting:
                input_mode, input_hint = "waiting_parent", f"等待 {waiting[aid]}"
            elif composed["trial_parent"]:
                input_hint = "候选母图试作"
            elif asset.get("render_brief") and asset["kind"] in {"cg", "bg"}:
                input_mode, input_hint = "illustration", "独立绘制"
            conv = composed["channels"]["conversational"]
            node = composed["channels"]["node_or_webui"]

            row: dict[str, Any] = {
                "asset_id": aid,
                "title": asset["title"],
                "filename": f"{aid}.png",
                "prompt": node["positive"] if channel == "node" else conv["prompt"],
                "negative": node["negative"],
                "input_mode": input_mode,
                "reference": primary_ref_rel,
                "reference_sha256": primary_ref_sha,
                "previous_candidate_id": sel_id,
            }
            if input_mode == "parent_diff" or (input_mode == "portrait" and composed["parent_candidate_id"]):
                parent = by_id[asset["parent_asset_id"]]
                row.update(parent_asset_id=parent["id"], parent_candidate_id=composed["parent_candidate_id"],
                           trial_parent=composed["trial_parent"])
            if previous_sha:
                row["previous_sha256"] = previous_sha
            intake_rows.append(row)

            html_items.append({
                "asset_id": aid,
                "title": asset["title"],
                "kind": asset["kind"],
                "section": _asset_section(asset["kind"]),
                "first_use": first_use[aid],
                "kind_label": ASSET_KIND_LABELS.get(asset["kind"], asset["kind"]),
                "canvas": [node["width"], node["height"]],
                "input_mode": input_mode,
                "input_hint": input_hint,
                "parent_id": asset.get("parent_asset_id"),
                "parent_candidate_id": composed["parent_candidate_id"],
                "trial_parent": composed["trial_parent"],
                "short_brief": bool(asset.get("render_brief")),
                "has_previous": bool(previous_sha),
                "conversational_prompt": conv["prompt"],
                "shot_only_prompt": conv.get("shot_only_prompt", conv["prompt"]),
                "reuse_style_prompt": conv.get("reuse_style_prompt", ""),
                "node_positive": node["positive"],
                "node_negative": node["negative"],
                "node_shot_positive": node.get("shot_positive", node["positive"]),
                "node_shot_negative": node.get("shot_negative", ""),
                "node_mode": node["mode"],
                "suggested_denoise": node["suggested_denoise"],
                "references": local_refs,
            })

        intake = {
            "schema": 1,
            "project": workspace.id,
            "batch_id": name,
            "source": source,
            "model": model,
            "built_at": now_iso(),
            "global_directive": global_directive if global_directive["enabled"] else None,
            "assets": intake_rows,
        }
        write_json(draft / "intake.json", intake)

        data_payload = {
            "project_title": workspace.config["title"],
            "inbox": str(workspace.path("inbox")),
            "version": DEVELOPMENT_VERSION,
            "batch_id": name,
            "intake_sha256": hash_file(draft / "intake.json"),
            "canvas": [workspace.width, workspace.height],
            "default_channel": "node" if channel == "node" else "conversational",
            "global_directive": global_directive,
            "batch_dir": str(target_dir),
            "whitebox_dir": str(target_dir / "whitebox_all") if wb_count > 0 else "",
            "whitebox_count": wb_count,
            "items": html_items,
        }
        safe_json = json.dumps(data_payload, ensure_ascii=False).replace("<", r"\u003c")
        rendered_html = (
            (WEB / "handoff.html").read_text(encoding="utf-8")
            .replace("/*HandoffStyles*/", "\n".join((WEB / f).read_text(encoding="utf-8")
                                                   for f in ("surface.css", "handoff.css", "handoff_glass.css")), 1)
            .replace("/*HandoffScript*/", "\n".join((WEB / f).read_text(encoding="utf-8")
                                                   for f in ("surface.js", "handoff.js")), 1)
            .replace("/*HandoffData*/", safe_json, 1)
        )
        (draft / "handoff.html").write_text(rendered_html, encoding="utf-8")

        manifest = {
            "kind": "handoff",
            **({"production_key": production_key} if production_key else {}),
            "name": name,
            "project": workspace.id,
            "built_at": now_iso(),
            "section": section,
            "asset_ids": [a["id"] for a in chosen],
            "asset_count": len(chosen),
            "waiting_for": waiting,
            "trial_parents": trial_parents,
            "channel": "node" if channel == "node" else "conversational",
            "page": "handoff.html",
            "intake": "intake.json",
        }
        write_json(draft / "manifest.json", manifest)

    return {
        **manifest,
        "export_dir": workspace.rel(target_dir),
        "intake_path": str(target_dir / "intake.json"),
        "page_path": str(target_dir / "handoff.html"),
    }
