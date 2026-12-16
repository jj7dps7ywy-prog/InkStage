"""Check and receive a batch of numbered still images from the workspace inbox."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .assets import AssetManager
from .fs import hash_file, read_json
from .media import aspect_deviation, inspect_visual
from .schema import valid_slug
from .workspace import Workspace, WorkspaceConflict

COPY_SUFFIX = re.compile(r"(?:\s*(?:\(\d+\)|（\d+）)|[ _-]+(?:copy(?:[ _-]+\d+)?|副本|\d+)|\.[a-z0-9]+)$", re.I)


def _check_trial_parent(assets: AssetManager, parent: dict, row: dict) -> None:
    image = assets.reference_image(parent, row["parent_candidate_id"])
    if hash_file(image) != row["reference_sha256"]:
        raise ValueError(f"{parent['id']} 试作母图已变化，请更新交接包。")


def receive_numbered(
    workspace: Workspace, manifest_path: Path | str, *, apply: bool = False, candidates_only: bool = False,
) -> dict[str, Any]:
    if type(apply) is not bool:
        raise ValueError("apply 必须是布尔值，只有 true 才会整批采用。")
    if type(candidates_only) is not bool or (apply and candidates_only):
        raise ValueError("仅收候选与整批采用不能同时开启。")
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict) or manifest.get("schema") != 1 or manifest.get("project") != workspace.id:
        raise ValueError("收件清单版本或作品编号不匹配。")
    assets = AssetManager(workspace)
    expected = {}
    revisions = {}
    for row in manifest.get("assets", []):
        aid = valid_slug(row["asset_id"], "资产编号")
        filename = row.get("filename")
        if aid in expected or (filename and (Path(filename).name != filename or Path(filename).stem != aid)):
            raise ValueError(f"清单须为每个编号声明唯一的资产。请核对 {aid}。")
        revisions[aid] = hash_file(assets.asset_json_path(aid))
        expected[aid] = row
    if not expected:
        raise ValueError("收件清单没有资产。")

    inbox = workspace.path("inbox")
    entries = sorted((p for p in inbox.iterdir() if p.is_file() and not p.name.startswith(".")), key=lambda p: p.name.casefold())
    report: dict[str, Any] = {
        "inbox": str(inbox), "ready": False, "matched": [], "candidate_only_ids": [],
        "missing": [], "duplicates": [], "misnamed": [], "invalid": [], "unchanged": [], "adopted": [], "candidates": [],
    }
    to_check = []
    for aid, row in expected.items():
        matches = [p for p in entries if p.stem.casefold() == aid]
        near = [p for p in entries if p.stem.casefold() not in expected and COPY_SUFFIX.sub("", p.stem.casefold()) == aid]
        # Parenthesized shot labels identify variants, never a preferred take.
        variants = [p for p in entries if re.fullmatch(
            re.escape(aid) + r"(?:（[^（）]+）|\([^()]+\))(?:（版本\d+）)?", p.stem.casefold()) and p not in near]
        related = matches + near + variants
        if (near and len(related) > 1) or len(matches) > 1:
            report["duplicates"].append({"asset_id": aid, "files": [p.name for p in related]})
            continue
        if variants:
            report["candidate_only_ids"].append(aid)
            to_check.extend((aid, p) for p in matches + variants)
            continue
        if not matches:
            expected_name = row.get("filename") or aid
            report["missing"].append(expected_name)
            if near:
                report["misnamed"].append({"asset_id": aid, "file": near[0].name, "expected": expected_name})
            continue
        to_check.append((aid, matches[0]))
    for aid, entry in to_check:
        row = expected[aid]
        try:
            path = workspace.resolve_inbox_file(entry.name)
            info = inspect_visual(path, still=True)
            suffixes = info["image_suffixes"]
            if not suffixes:
                raise ValueError(f"实际文件须是可解码的静态图，当前识别为 {info['codec'] or '未知格式'}。")
            archive_name = entry.name if entry.suffix.lower() in suffixes else entry.with_suffix(suffixes[0]).name
            digest = hash_file(path)
            if digest == row.get("previous_sha256"):
                report["unchanged"].append({"asset_id": aid, "file": entry.name})
                continue
            asset = assets.get_asset(aid)
            active = asset.get("selected_candidate_id")
            if "previous_candidate_id" in row and row["previous_candidate_id"] != active:
                selected = next((c for c in asset["candidates"] if c["id"] == active), None)
                if not selected or selected.get("original_sha256") != digest:
                    raise ValueError(f"{aid} 的采用图在交接后已变更。请复核后重新生成收件单。")
            # A creator may return both externally drawn images in the same order.
            # Never approve a lone waiting derivative without its source.
            if row.get("input_mode") == "waiting_parent" and asset["parent_asset_id"] not in expected:
                raise ValueError(f"{aid} 尚未交接实际母图，请先更新衍生图交接包。")
            if row.get("parent_candidate_id"):
                parent = assets.get_asset(row["parent_asset_id"])
                if asset["parent_asset_id"] != parent["id"]:
                    raise ValueError(f"{aid} 的母图绑定已变更，请重新交接。")
                if row.get("trial_parent"):
                    _check_trial_parent(assets, parent, row)
                    if parent["selected_candidate_id"] != row["parent_candidate_id"]:
                        report["candidate_only_ids"].append(aid)
                elif parent["selected_candidate_id"] != row["parent_candidate_id"]:
                    raise ValueError(f"{aid} 的母图未采用或已更换。试作请仅收候选。")
            report["matched"].append({
                "asset_id": aid, "filename": entry.name, "sha256": digest,
                "archive_filename": archive_name,
                "size": [info["width"], info["height"]],
                "aspect_padded": aspect_deviation(info["width"], info["height"], *assets.image_size(asset)) > 0.025,
            })
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            report["invalid"].append({"asset_id": aid, "file": entry.name, "error": str(error)})

    # A new parent image and a child based on the old one cannot be approved
    # together. Partial intake may still stage either for visual review.
    by_id = {m["asset_id"]: m for m in report["matched"]}
    for aid, row in expected.items():
        parent_id = row.get("parent_asset_id")
        if aid not in by_id or parent_id not in by_id or not row.get("parent_candidate_id"):
            continue
        _, original = assets.resolve_candidate_image(parent_id, row["parent_candidate_id"])
        if (not original or original["original_sha256"] != by_id[parent_id]["sha256"]) and aid not in report["candidate_only_ids"]:
            report["candidate_only_ids"].append(aid)
    report["ready"] = len(report["matched"]) == len(expected) and not report["candidate_only_ids"]
    if not report["matched"] or not (candidates_only or (apply and report["ready"])):
        return report

    # Snapshot the full batch first. A partial import must not move the inbox files or switch
    # the active images before all candidate files have been accepted.
    with tempfile.TemporaryDirectory(dir=workspace.root, prefix=".numbered-intake-") as temporary:
        staging = Path(temporary)
        for item in report["matched"]:
            src = workspace.resolve_inbox_file(item["filename"])
            dst = staging / item["filename"]
            shutil.copyfile(src, dst)
            if hash_file(dst) != item["sha256"]:
                raise ValueError(f"收件文件 {item['filename']} 刚刚发生变化，请重新检查。")

        matched_ids = list(dict.fromkeys(item["asset_id"] for item in report["matched"]))
        with assets.candidate_batch(matched_ids) as added:
            for aid in matched_ids:
                row = expected[aid]
                if hash_file(assets.asset_json_path(aid)) != revisions[aid]:
                    raise WorkspaceConflict(f"收件期间 {aid} 发生变更，请重新检查。")
                if row.get("parent_candidate_id"):
                    parent = assets.get_asset(row["parent_asset_id"])
                    if row.get("trial_parent"):
                        _check_trial_parent(assets, parent, row)
                    if not (row.get("trial_parent") and candidates_only) and parent["selected_candidate_id"] != row["parent_candidate_id"]:
                        raise WorkspaceConflict(f"{aid} 的母图已更换，请重新核对差分。")
            received = []
            for item in report["matched"]:
                aid, name, archive_name = item["asset_id"], item["filename"], item["archive_filename"]
                asset = assets.get_asset(aid)
                candidate = next((c for c in asset["candidates"]
                                  if c.get("original_sha256") == item["sha256"]
                                  and assets.resolve_candidate_image(aid, c["id"], asset=asset)[0]), None)
                if candidate is None:
                    row = expected[aid]
                    candidate = assets.add_candidate(
                        aid, staging / name, filename=archive_name, select=False,
                        source=manifest.get("source") or "按编号收件",
                        model=manifest.get("model") or "",
                        prompt_used=row.get("prompt") or "",
                        metadata={"batch": manifest.get("batch_id"), "received_filename": name,
                                  "parent_asset_id": row.get("parent_asset_id"),
                                  "parent_candidate_id": row.get("parent_candidate_id"),
                                  "trial_parent": bool(row.get("trial_parent")),
                                  "reference": row.get("reference"), "reference_sha256": row.get("reference_sha256")},
                    )
                    added.append((aid, candidate["id"]))
                received.append({"asset_id": aid, "candidate_id": candidate["id"]})
            if candidates_only:
                report["candidates"] = received
            else:
                for item in received:
                    assets.select_candidate(item["asset_id"], item["candidate_id"])
                report["adopted"] = received
    return report
