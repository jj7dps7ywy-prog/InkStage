"""Build a read-only snapshot shared by the workbench tabs."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from stat import S_ISREG
from typing import Any
from urllib.parse import quote

from . import DEVELOPMENT_VERSION, __version__
from .assets import AssetManager
from .fs import read_json
from .handoff_store import handoff_info
from .media import IMAGE_EXTENSIONS
from .prompts import PromptComposer
from .schema import ASSET_KIND_LABELS
from .video_tasks import VideoTaskManager
from .videos import VideoManager
from .workspace import Workspace, edit_revision


def media_url(ws: Workspace, target: Path | str | None) -> str | None:
    if not target:
        return None
    p = ws.path(target)
    try:
        st = p.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not S_ISREG(st.st_mode):
        return None
    rel = p.relative_to(ws.root).as_posix()
    url = "/media/" + quote(rel)
    if p.suffix.lower() in IMAGE_EXTENSIONS:
        url += f"?v={st.st_mtime_ns:x}-{st.st_size:x}"
    return url


def build_asset_catalog(ws: Workspace) -> list[dict[str, Any]]:
    """Resolve thumbnail and media links independently of the changing screenplay."""
    def url(path: Path) -> str | None:
        return media_url(ws, path)

    assets_view: list[dict[str, Any]] = []
    assets_mgr = AssetManager(ws)

    for asset in assets_mgr.list_assets(include_archived_candidates=True):
        aid = asset["id"]
        folder = assets_mgr.asset_dir(aid)
        base_url = url(folder / asset["base_ref"]) if asset.get("base_ref") else None
        base_thumb = (url(folder / "base_ref_thumb.jpg") or base_url) if base_url else None
        cands_view: list[dict[str, Any]] = []
        selected_url: str | None = None
        selected_thumb_url: str | None = None

        for cand in asset["candidates"]:
            cdir = folder / "candidates" / cand["id"]
            norm_url = url(cdir / cand["normalized"])
            thumb_url = url(cdir / cand["thumb"]) or norm_url
            orig_url = url(cdir / cand["original"])
            align_url = url(cdir / cand["align"]) if cand.get("align") else None
            meta_url = url(cdir / cand["metadata"]) if cand.get("metadata") else None
            is_sel = cand["id"] == asset.get("selected_candidate_id")
            if is_sel:
                selected_url = norm_url
                selected_thumb_url = thumb_url
            cands_view.append({
                **cand,
                "is_selected": is_sel,
                "url": norm_url,
                "thumb_url": thumb_url,
                "original_url": orig_url,
                "align_url": align_url,
                "metadata_url": meta_url,
            })

        active_url = selected_url or base_url
        active_stage = "selected" if selected_url else ("base_ref" if base_url else "empty")
        item_view = {
            **asset,
            "edit_revision": edit_revision(asset),
            "kind_label": ASSET_KIND_LABELS.get(asset["kind"], asset["kind"]),
            "base_ref_url": base_url,
            "base_ref_thumb_url": base_thumb,
            "selected_url": selected_url,
            "selected_thumb_url": selected_thumb_url,
            "active_url": active_url,
            "active_thumb_url": selected_thumb_url or base_thumb,
            "active_stage": active_stage,
            "candidates": cands_view,
        }
        assets_view.append(item_view)
    return assets_view


def build_workbench_state(
    ws: Workspace, *, tools: dict[str, Any] | None = None, revision: str | None = None,
    catalog: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble the complete frontend state graph for all 4 workbench tabs."""
    @lru_cache(maxsize=None)
    def url(path: Path | str) -> str | None:
        return media_url(ws, path)

    revision = revision or ws.compute_revision()
    ws.reload()
    catalog = build_asset_catalog(ws) if catalog is None else catalog
    inventory = ws.inventory(assets=catalog)
    video_mgr = VideoManager(ws)
    task_mgr = VideoTaskManager(ws, videos=video_mgr)
    composer = PromptComposer(ws, inventory=inventory)

    # Recompose prompt text on every script or directive change, even when
    # the referenced files have not changed. Never mutate cached records.
    assets_view = [{**a, "composed_prompt": composer.compose_for_asset(a["id"])} for a in catalog]
    assets_lookup = {a["id"]: a for a in assets_view}

    chapters_view: list[dict[str, Any]] = []
    for ch in inventory["chapters"]:
        screens_view: list[dict[str, Any]] = []
        for scr in ch["screens"]:
            aid = scr.get("asset_id")
            linked = assets_lookup.get(aid) if aid else None
            pid = scr.get("speaker_portrait_id")
            portrait = assets_lookup.get(pid) if pid else None
            is_interlude = not aid and (scr.get("transition") in ("fade_black", "long_fade_black", "fade_white", "blackout"))
            missing_layers = [
                key for key in (pid, *scr["overlay_ids"])
                if key and assets_lookup.get(key, {}).get("active_stage") != "selected"
            ]
            main_ready = is_interlude or (linked is not None and linked["active_stage"] == "selected")
            overlays = []
            for oid in scr["overlay_ids"]:
                layer = assets_lookup.get(oid)
                if not layer:
                    continue
                # Use the original for transparency, just as in the native exporter.
                selected = next((c for c in layer["candidates"] if c["is_selected"]), None)
                source = (selected or {}).get("original_url") or layer["active_url"]
                if source:
                    overlays.append(source)
            screens_view.append({
                "overlay_urls": overlays,
                **scr,
                "is_interlude": is_interlude,
                "missing_layers": missing_layers,
                "visual_ready": main_ready and not missing_layers,
                "asset_title": linked["title"] if linked else (aid or ("柔白过场" if scr.get("transition") == "fade_white" else "黑场过场") if is_interlude else "未绑定画面"),
                "asset_kind": linked["kind"] if linked else None,
                "image_url": linked["active_url"] if linked else None,
                "thumb_url": linked["active_thumb_url"] if linked else None,
                "speaker_portrait_url": portrait["selected_url"] if portrait else None,
                "speaker_portrait_title": portrait["title"] if portrait else (pid or None),
                "visual_stage": linked["active_stage"] if linked else ("interlude" if is_interlude else "empty"),
                "bgm_url": url(scr["bgm"]) if (scr.get("bgm") and scr.get("bgm") != "stop") else None,
                "sfx_url": url(scr["sfx"]) if scr.get("sfx") else None,
                "voice_url": url(scr["voice"]) if scr.get("voice") else None,
            })
        chapters_view.append({**ch, "screens": screens_view})

    videos_view: list[dict[str, Any]] = []
    for plan in inventory["videos"]:
        vid = plan["id"]
        vroot = video_mgr.video_media_dir(vid)
        clips_view: list[dict[str, Any]] = []
        for clip in plan["clips"]:
            cid = clip["id"]
            task_state = task_mgr.status(vid, clip, composer)
            for task in task_state["tasks"]:
                folder = task_mgr.task_dir(vid, cid, task["id"])
                task["archive_url"] = url(folder / "handoff.zip")
                for ref in task["references"]:
                    ref["url"] = url(folder / ref["path"])
            start_a = assets_lookup.get(clip["start_asset_id"]) if clip.get("start_asset_id") else None
            end_a = assets_lookup.get(clip["end_asset_id"]) if clip.get("end_asset_id") else None
            cands_v: list[dict[str, Any]] = []
            selected_video_url: str | None = None
            for cand in clip["candidates"]:
                cdir = vroot / "clips" / cid / cand["id"]
                v_url = url(cdir / cand["normalized"])
                o_url = url(cdir / cand["original"])
                t_url = url(cdir / cand["thumb"])
                is_sel = cand["id"] == clip.get("selected_candidate_id")
                if is_sel:
                    selected_video_url = v_url
                cands_v.append({
                    **cand,
                    "is_selected": is_sel,
                    "url": v_url,
                    "original_url": o_url,
                    "thumb_url": t_url,
                    "view_urls": [url(cdir / vname) for vname in cand.get("views", [])],
                    "align_urls": [url(cdir / aname) for aname in cand.get("alignments", [])],
                })
            clips_view.append({
                **clip,
                "start_frame_url": start_a["active_url"] if start_a else None,
                "end_frame_url": end_a["active_url"] if end_a else None,
                "selected_video_url": selected_video_url,
                "candidates": cands_v,
                "keyframes": task_state["slots"],
                "task_ready": task_state["ready"],
                "task_signature": task_state["signature"],
                "tasks": task_state["tasks"],
            })
        tracks_view = [
            {**trk, "url": url(trk["file"])}
            for trk in plan.get("audio_tracks", [])
        ]
        videos_view.append({**plan, "edit_revision": edit_revision(plan), "clips": clips_view, "audio_tracks": tracks_view})

    inbox_view = [
        {**item, "url": url(item["path"])}
        for item in inventory["inbox"]
    ]

    exports_view: list[dict[str, Any]] = []
    manifests = []
    for path in (ws.root / "exports").glob("*/manifest.json"):
        if path.parent.name.startswith("."):
            continue
        try:
            rec = read_json(path)
            manifests.append((rec.get("built_at", ""), path.stat().st_mtime_ns, path, rec))
        except FileNotFoundError:
            # A concurrent publish or removal will be visible on the next poll.
            continue
    for _, _, mpath, rec in sorted(manifests, reverse=True):
        folder = mpath.parent
        link_fields = {}
        if rec.get("kind") == "handoff":
            try:
                link_fields.update(handoff_info(ws, folder, rec))
            except (ValueError, OSError, KeyError, TypeError) as error:
                link_fields["manage_error"] = str(error)
        for k in ("preview", "archive", "scene", "fcpxml", "edl", "timeline", "roughcut", "poster", "page", "intake"):
            if rec.get(k):
                link_fields[f"{k}_url"] = url(folder / rec[k])
        if rec.get("intake"):
            link_fields["intake_rel"] = ws.rel(folder / rec["intake"])
        exports_view.append({
            **rec,
            "manifest_url": url(mpath),
            **link_fields,
        })

    tools = tools if tools is not None else ws.tools_report()
    return {
        "version": __version__,
        "development_version": DEVELOPMENT_VERSION,
        "revision": revision,
        "workspace_dir": str(ws.root),
        "project": ws.config,
        "global_directive": composer.resolve_global_directive(),
        "bridges": {
            "ffmpeg": tools["ffmpeg"],
            "blender": {"available": bool(tools["blender"]), "exe": tools["blender"]},
            "comfyui": tools["comfyui"],
        },
        "manuscripts": inventory["manuscripts"],
        "assets": assets_view,
        "chapters": chapters_view,
        "videos": videos_view,
        "inbox": inbox_view,
        "exports": exports_view,
        "doctor": ws.doctor(inventory=inventory, tools=tools),
    }
