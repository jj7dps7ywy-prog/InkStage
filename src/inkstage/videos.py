"""Long-form video / PV preparation zone reusing finalized VN illustrations as keyframes."""

from __future__ import annotations

import shutil
from hashlib import sha256
from pathlib import Path
from typing import Any

from .assets import AssetManager
from .fs import hash_file, now_iso, publish_dir, read_json, safe_inside, write_json
from .media import VIDEO_EXTENSIONS, normalize_video, write_alignment
from .schema import normalize_video_plan, valid_slug
from .workspace import Workspace, check_edit, locked_edit

KEYFRAME_ROLES = ("start", "end")


class VideoManager:
    def __init__(self, workspace: Workspace):
        self.ws = workspace
        self.videos_root = self.ws.root / "videos"
        self.videos_root.mkdir(parents=True, exist_ok=True)

    def video_json_path(self, video_id: str) -> Path:
        vid = valid_slug(video_id, "长视频 ID")
        return safe_inside(self.videos_root, f"{vid}.json")

    def video_media_dir(self, video_id: str) -> Path:
        vid = valid_slug(video_id, "长视频 ID")
        return safe_inside(self.videos_root, vid)

    def clip_media_dir(self, video_id: str, clip_id: str) -> Path:
        return self.ws.path(self.video_media_dir(video_id) / "clips" / valid_slug(clip_id, "片段 ID"))

    def exists(self, video_id: str) -> bool:
        return self.video_json_path(video_id).is_file()

    def get_video(self, video_id: str) -> dict[str, Any]:
        p = self.video_json_path(video_id)
        if not p.is_file():
            raise FileNotFoundError(f"找不到长视频筹备单：{video_id}")
        return normalize_video_plan(read_json(p))

    def get_clip(self, video_id: str, clip_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        plan = self.get_video(video_id)
        clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"长视频 {video_id} 中不存在片段 {clip_id}")
        return plan, clip

    def list_videos(self) -> list[dict[str, Any]]:
        plans: list[dict[str, Any]] = []
        for fpath in sorted(self.videos_root.glob("*.json"), key=lambda p: p.name):
            if fpath.name.startswith("."):
                continue
            plans.append(normalize_video_plan(read_json(fpath)))
        return plans

    @locked_edit
    def upsert_video(
        self, payload: dict[str, Any], *, revision: str | None = None, require_new: bool = False,
    ) -> dict[str, Any]:
        vid = valid_slug(payload["id"], "长视频 ID")
        p = self.video_json_path(vid)
        existing = normalize_video_plan(read_json(p)) if p.is_file() else None
        check_edit(existing, revision, require_new)
        if existing:
            existing_clips = {c["id"]: c for c in existing["clips"]}
            if "clips" in payload:
                merged_clips = []
                for raw_clip in payload["clips"]:
                    cid = raw_clip.get("id")
                    if cid and cid in existing_clips:
                        old_c = existing_clips[cid]
                        merged_clips.append({
                            **old_c,
                            **raw_clip,
                            "candidates": raw_clip.get("candidates", old_c["candidates"]),
                            "selected_candidate_id": raw_clip.get("selected_candidate_id", old_c["selected_candidate_id"]),
                        })
                    else:
                        merged_clips.append(raw_clip)
                payload = {**payload, "clips": merged_clips}
            merged = {**existing, **payload, "id": vid, "created_at": existing["created_at"], "updated_at": now_iso()}
        else:
            merged = {**payload, "id": vid, "created_at": now_iso(), "updated_at": now_iso()}
        plan = normalize_video_plan(merged)
        for clip in plan["clips"]:
            if not clip["start_asset_id"]:
                clip["start_asset_id"] = self._create_keyframe_asset(vid, clip, "start")
        write_json(p, plan)
        return plan

    def _create_keyframe_asset(self, video_id: str, clip: dict[str, Any], role: str) -> str:
        cid = clip["id"]
        key = sha256(f"{video_id}/{cid}/{role}".encode()).hexdigest()[:12]
        aid = f"kf-{video_id[:15]}-{cid[:20]}-{role}-{key}"
        assets = AssetManager(self.ws)
        if not assets.exists(aid):
            label = "首帧" if role == "start" else "尾帧"
            binding = clip["blender"]
            assets.upsert_asset({
                "id": aid,
                "title": f"{clip['title']} · {label}",
                "kind": "cg",
                "leave_dialogue_space": False,
                "prompt_brief": clip["prompt_brief"] or clip["title"],
                "composition_note": f"只画该镜头的{label}瞬间，保持空间、角色、机位和光线连续。",
                "blender": {
                    "scene": binding["scene"], "camera": binding.get("camera"),
                    "frame": binding.get(f"frame_{role}", binding.get("frame", 1)),
                } if binding else None,
            })
        return aid

    @locked_edit
    def bind_keyframe(
        self, video_id: str, clip_id: str, role: str, asset_id: str | None, *, create: bool = False,
    ) -> dict[str, Any]:
        if role not in KEYFRAME_ROLES:
            raise ValueError("关键帧位置应为首帧或尾帧。")
        plan, clip = self.get_clip(video_id, clip_id)
        if asset_id:
            AssetManager(self.ws).get_asset(asset_id)
        elif create or role == "start":
            asset_id = self._create_keyframe_asset(video_id, clip, role)
        clip[f"{role}_asset_id"] = asset_id or None
        plan["updated_at"] = now_iso()
        write_json(self.video_json_path(video_id), plan)
        return clip

    def _next_clip_cand_id(self, clip: dict[str, Any], clip_dir: Path) -> str:
        nums = [0]
        for c in clip.get("candidates", []):
            cid = c.get("id", "")
            if cid.startswith("v") and cid[1:].isdigit():
                nums.append(int(cid[1:]))
        if clip_dir.is_dir():
            for sub in clip_dir.iterdir():
                if sub.name.startswith("v") and sub.name[1:].isdigit():
                    nums.append(int(sub.name[1:]))
        return f"v{max(nums) + 1:03d}"

    @locked_edit
    def add_clip_candidate(
        self,
        video_id: str,
        clip_id: str,
        source_file: Path | str,
        *,
        filename: str | None = None,
        trim_in: float | str | None = None,
        strict_duration: bool = False,
        source: str = "外部视频导入",
        model: str = "",
        prompt_used: str = "",
        credits: int | None = None,
        note: str = "",
        select: bool | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        plan, clip = self.get_clip(video_id, clip_id)
        task_references = None
        if task_id:
            from .video_tasks import VideoTaskManager
            task_references = VideoTaskManager(self.ws, videos=self).result_references(video_id, clip_id, task_id)

        src = Path(source_file)
        orig_name = Path(filename or src.name).name
        ext = Path(orig_name).suffix.lower()
        if ext not in VIDEO_EXTENSIONS or not src.is_file():
            raise ValueError(f"视频候选须为受支持的视频格式（{', '.join(sorted(VIDEO_EXTENSIONS))}）：{orig_name}")

        clip_root = self.clip_media_dir(video_id, clip_id)
        cand_id = self._next_clip_cand_id(clip, clip_root)
        cand_dir = clip_root / cand_id
        assets_mgr = AssetManager(self.ws)

        with publish_dir(cand_dir) as draft:
            raw_file = draft / f"original{ext}"
            shutil.copyfile(src, raw_file)
            norm_mp4 = draft / "normalized.mp4"
            planned = clip["seconds"] if (strict_duration or trim_in is not None) else None
            # 若原片比段落长且未设 strict_duration，默认按段落长度取前段（或从 trim_in 起取）以免超长破坏粗剪节奏
            stats = normalize_video(
                raw_file, norm_mp4, draft, self.ws.width, self.ws.height, self.ws.fps,
                planned_seconds=planned, trim_in=trim_in,
            )
            alignments: list[str] = []
            alignment_refs = {}
            for role, frame in (("start", "first"), ("end", "last")):
                if task_references is not None:
                    used = task_references.get(role)
                else:
                    asset_id = clip.get(f"{role}_asset_id")
                    image, stage, reference = assets_mgr.resolve_active_image(asset_id) if asset_id else (None, None, None)
                    used = {
                        "asset_id": asset_id, "candidate_id": reference["id"] if reference else None,
                        "stage": stage, "path": self.ws.rel(image), "sha256": hash_file(image),
                    } if image else None
                if used:
                    output_name = f"align-{frame}.png"
                    write_alignment(self.ws.path(used["path"]), draft / f"{frame}.png", draft / output_name,
                                    self.ws.width, self.ws.height)
                    alignments.append(output_name)
                    alignment_refs[role] = used

            record = {
                "id": cand_id,
                "original_name": orig_name,
                "original": raw_file.name,
                "original_sha256": hash_file(raw_file),
                "normalized": norm_mp4.name,
                "normalized_sha256": hash_file(norm_mp4),
                "thumb": "thumb.jpg",
                "alignments": alignments,
                "alignment_references": alignment_refs,
                "source": (source or "外部视频导入").strip(),
                "model": model.strip() or None,
                "prompt_used": prompt_used.strip() or None,
                "credits": credits,
                "note": note.strip(),
                "created_at": now_iso(),
                **stats,
            }
            if task_id:
                record["task_id"] = task_id
            write_json(draft / "candidate.json", record)

        # Keep plan edits made while FFmpeg was decoding the clip.
        plan, clip = self.get_clip(video_id, clip_id)
        clip["candidates"].append(record)
        if select is True or (select is None and not clip.get("selected_candidate_id")):
            clip["selected_candidate_id"] = cand_id
        plan["updated_at"] = now_iso()
        write_json(self.video_json_path(video_id), plan)
        return record

    @locked_edit
    def select_clip_candidate(self, video_id: str, clip_id: str, candidate_id: str | None) -> dict[str, Any]:
        plan = self.get_video(video_id)
        clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"长视频 {video_id} 中不存在片段 {clip_id}")
        if not candidate_id:
            clip["selected_candidate_id"] = None
        else:
            if not any(c["id"] == candidate_id for c in clip["candidates"]):
                raise ValueError(f"片段 {clip_id} 中不存在候选 {candidate_id}")
            clip["selected_candidate_id"] = candidate_id
        plan["updated_at"] = now_iso()
        write_json(self.video_json_path(video_id), plan)
        return plan

    def resolve_clip_video(self, video_id: str, clip_id: str) -> tuple[Path | None, Path | None, dict[str, Any] | None]:
        """Return (normalized_mp4, original_video, candidate_record) for the selected candidate."""
        plan = self.get_video(video_id)
        clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
        if not clip or not clip.get("selected_candidate_id"):
            return None, None, None
        sel_id = clip["selected_candidate_id"]
        cand = next((c for c in clip["candidates"] if c["id"] == sel_id), None)
        if not cand:
            return None, None, None
        cdir = self.video_media_dir(video_id) / "clips" / clip_id / sel_id
        norm = cdir / cand["normalized"]
        orig = cdir / cand["original"]
        return (norm if norm.is_file() else None), (orig if orig.is_file() else None), cand
