"""Pin reviewed keyframes per shot and publish immutable video handoffs."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from .assets import AssetManager
from .fs import hash_file, now_iso, publish_dir, read_json, safe_inside, write_json
from .prompts import PromptComposer
from .schema import valid_slug
from .videos import KEYFRAME_ROLES, VideoManager
from .workspace import Workspace, locked_edit


class VideoTaskManager:
    def __init__(self, workspace: Workspace, *, videos: VideoManager | None = None):
        self.ws = workspace
        self.videos = videos if videos is not None else VideoManager(workspace)
        self.assets = AssetManager(workspace)

    def _approval_path(self, video_id: str, clip_id: str, role: str) -> Path:
        return self.ws.path(self.videos.clip_media_dir(video_id, clip_id) / "keyframes" / f"{role}.json")

    @locked_edit
    def adopt_keyframe(
        self, video_id: str, clip_id: str, role: str, asset_id: str, candidate_id: str,
    ) -> dict[str, Any]:
        if role not in KEYFRAME_ROLES:
            raise ValueError("关键帧位置应为首帧或尾帧。")
        _, clip = self.videos.get_clip(video_id, clip_id)
        if not asset_id or asset_id != clip[f"{role}_asset_id"]:
            raise ValueError("关键帧资产已变更，请重新打开候选后采用。")
        image, candidate = self.assets.resolve_candidate_image(asset_id, candidate_id)
        if not image or not candidate or candidate.get("archived"):
            raise ValueError("请先回收一张可审阅的候选图。")
        digest = hash_file(image)
        if candidate.get("normalized_sha256") not in (None, digest):
            raise ValueError("候选图文件已变化，请作为新候选回收后再采用。")
        approval = {
            "asset_id": asset_id, "candidate_id": candidate_id,
            "path": self.ws.rel(image), "sha256": digest,
        }
        write_json(self._approval_path(video_id, clip_id, role), approval)
        return approval

    def slots(
        self, video_id: str, clip: dict[str, Any], *, assets: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, dict[str, Any]]:
        slots = {}
        for role in KEYFRAME_ROLES:
            aid = clip[f"{role}_asset_id"]
            approved = None
            path = self._approval_path(video_id, clip["id"], role)
            if aid and path.is_file():
                record = read_json(path)
                if record.get("asset_id") == aid:
                    try:
                        asset = assets.get(aid) if assets is not None else None
                        image, candidate = self.assets.resolve_candidate_image(aid, record["candidate_id"], asset=asset)
                    except FileNotFoundError:
                        image, candidate = None, None
                    if (image and candidate and self.ws.rel(image) == record["path"]
                            and candidate.get("normalized_sha256") in (None, record["sha256"])):
                        approved = record
            slots[role] = {"asset_id": aid, "required": role == "start" or bool(aid), "approved": approved}
        return slots

    def task_dir(self, video_id: str, clip_id: str, task_id: str) -> Path:
        return self.ws.path(self.videos.clip_media_dir(video_id, clip_id) / "tasks" / valid_slug(task_id, "任务版本"))

    def list_tasks(self, video_id: str, clip_id: str) -> list[dict[str, Any]]:
        root = self.task_dir(video_id, clip_id, "t001").parent
        paths = sorted(
            (p for p in root.glob("t*/task.json") if p.parent.name[1:].isdigit()),
            key=lambda p: int(p.parent.name[1:]), reverse=True,
        )
        return [read_json(path) for path in paths]

    def _spec(
        self, video_id: str, clip: dict[str, Any], slots: dict[str, dict[str, Any]], composer: PromptComposer,
    ) -> tuple[dict[str, Any], str]:
        missing = [label for role, label in (("start", "首帧"), ("end", "尾帧"))
                   if slots[role]["required"] and not slots[role]["approved"]]
        if missing:
            raise ValueError(f"{clip['title']} 须先回收、审阅并采用{'和'.join(missing)}。")
        references = [
            {"role": f"{role}_frame", **slot["approved"]}
            for role, slot in slots.items() if slot["approved"]
        ]
        payload = composer.compose_video_prompt(video_id, clip, references)
        payload["canvas"] = [self.ws.width, self.ws.height]
        signature = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        return payload, signature

    def status(
        self, video_id: str, clip: dict[str, Any], composer: PromptComposer,
    ) -> dict[str, Any]:
        slots = self.slots(video_id, clip, assets=composer.assets)
        tasks = self.list_tasks(video_id, clip["id"])
        ready = all(not slot["required"] or slot["approved"] for slot in slots.values())
        signature = self._spec(video_id, clip, slots, composer)[1] if ready else None
        return {"slots": slots, "tasks": tasks, "ready": ready, "signature": signature}

    def _publish(self, payload: dict[str, Any], signature: str) -> dict[str, Any]:
        video_id, clip_id = payload["video_id"], payload["clip_id"]
        root = self.task_dir(video_id, clip_id, "t001").parent
        for _ in range(5):
            used = [int(p.name[1:]) for p in root.glob("t*") if p.name[1:].isdigit()]
            task_id = f"t{max(used, default=0) + 1:03d}"
            folder = self.task_dir(video_id, clip_id, task_id)
            try:
                with publish_dir(folder) as draft:
                    references = []
                    for ref in payload["references"]:
                        role = ref["role"].removesuffix("_frame")
                        name = f"{role}.png"
                        shutil.copyfile(self.ws.path(ref["path"]), draft / name)
                        if hash_file(draft / name) != ref["sha256"]:
                            raise ValueError("已采用的关键帧文件发生变化，请重新回收并采用。")
                        references.append({**ref, "asset_path": ref["path"], "path": name})
                    task = {
                        **payload, "schema": 1, "id": task_id, "signature": signature, "built_at": now_iso(),
                        "references": references, "return_filename": f"{clip_id}--{task_id}.mp4",
                    }
                    write_json(draft / "task.json", task)
                    (draft / "prompt.txt").write_text(task["agent_brief"] + "\n", encoding="utf-8")
                    with ZipFile(draft / "handoff.zip", "w", compression=ZIP_DEFLATED) as archive:
                        for name in ("task.json", "prompt.txt", *(r["path"] for r in references)):
                            archive.write(draft / name, name)
                return {**task, "directory": self.ws.rel(folder)}
            except FileExistsError:
                if not folder.exists():
                    raise
        raise FileExistsError("有其他任务正在发布，请重试。")

    @locked_edit
    def create(self, video_id: str, clip_id: str) -> dict[str, Any]:
        _, clip = self.videos.get_clip(video_id, clip_id)
        return self._publish(*self._spec(video_id, clip, self.slots(video_id, clip), PromptComposer(self.ws)))

    @locked_edit
    def create_ready(self, video_id: str) -> dict[str, Any]:
        composer = PromptComposer(self.ws)
        created, skipped = [], []
        for clip in self.videos.get_video(video_id)["clips"]:
            state = self.status(video_id, clip, composer)
            if not state["ready"]:
                skipped.append({"clip_id": clip["id"], "reason": "关键帧未采用"})
                continue
            if state["tasks"] and state["tasks"][0]["signature"] == state["signature"]:
                skipped.append({"clip_id": clip["id"], "reason": "已有当前版本"})
                continue
            try:
                created.append(self._publish(*self._spec(video_id, clip, state["slots"], composer)))
            except (OSError, ValueError) as error:
                skipped.append({"clip_id": clip["id"], "reason": str(error)})
        return {"created": created, "skipped": skipped}

    def result_references(self, video_id: str, clip_id: str, task_id: str) -> dict[str, dict[str, Any]]:
        folder = self.task_dir(video_id, clip_id, task_id)
        record = read_json(folder / "task.json")
        if (record["video_id"], record["clip_id"], record["id"]) != (video_id, clip_id, task_id):
            raise ValueError("视频任务与当前镜头不匹配。")
        refs = {}
        for ref in record["references"]:
            path = self.ws.path(safe_inside(folder, ref["path"]))
            if not path.is_file() or hash_file(path) != ref["sha256"]:
                raise ValueError(f"任务 {task_id} 的快照缺失或已修改。")
            refs[ref["role"].removesuffix("_frame")] = {
                "asset_id": ref["asset_id"], "candidate_id": ref["candidate_id"], "stage": "selected",
                "path": self.ws.rel(path), "sha256": ref["sha256"],
            }
        return refs
