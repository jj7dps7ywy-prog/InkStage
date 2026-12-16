"""Optional cross-platform Blender (.blend) bridge for whitebox blocking and previews."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..assets import AssetManager
from ..fs import hash_file, read_json, safe_rmtree, write_json
from ..media import ffmpeg
from ..videos import VideoManager
from ..workspace import Workspace

BLENDER_WORKER_SCRIPT = """
import json
import sys
from pathlib import Path
import bpy

spec_path = Path(sys.argv[sys.argv.index("--") + 1])
spec = json.loads(spec_path.read_text(encoding="utf-8"))
scene = bpy.context.scene
mode = spec["mode"]

if mode == "inspect":
    cameras = sorted(obj.name for obj in bpy.data.objects if obj.type == "CAMERA")
    markers = [
        {"name": m.name, "frame": int(m.frame), "camera": m.camera.name if m.camera else None}
        for m in sorted(scene.timeline_markers, key=lambda item: item.frame)
    ]
    report = {
        "engine": scene.render.engine,
        "fps": int(scene.render.fps),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "resolution": [int(scene.render.resolution_x), int(scene.render.resolution_y)],
        "active_camera": scene.camera.name if scene.camera else None,
        "cameras": cameras,
        "markers": markers,
    }
    Path(spec["output"]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
else:
    scene.render.resolution_x = int(spec["width"])
    scene.render.resolution_y = int(spec["height"])
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    def bind_camera(camera_name):
        if not camera_name:
            if scene.camera is None:
                raise RuntimeError("Blender 场景没有默认激活相机，请在配置中指定 camera")
            return scene.camera.name
        obj = bpy.data.objects.get(camera_name)
        if obj is None or obj.type != "CAMERA":
            available = ", ".join(sorted(o.name for o in bpy.data.objects if o.type == "CAMERA")) or "无"
            raise RuntimeError(f"找不到相机 {camera_name}（可用相机：{available}）")
        # Clear timeline marker camera bindings in-memory so frame_set never hijacks the camera
        for marker in scene.timeline_markers:
            marker.camera = None
        scene.camera = obj
        return obj.name

    if mode == "still":
        cam = bind_camera(spec.get("camera"))
        frame = int(spec.get("frame", scene.frame_current))
        scene.frame_set(frame)
        target = Path(spec["output"])
        target.parent.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(target)
        bpy.ops.render.render(write_still=True)
        Path(spec["report"]).write_text(
            json.dumps({"engine": scene.render.engine, "camera": cam, "frame": frame}, ensure_ascii=False),
            encoding="utf-8",
        )
    elif mode == "animation":
        cam = bind_camera(spec.get("camera"))
        start = int(spec["frame_start"])
        end = int(spec["frame_end"])
        step = max(1, int(spec.get("frame_step", 1)))
        out_dir = Path(spec["frames_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        for idx, frame in enumerate(range(start, end + 1, step)):
            scene.frame_set(frame)
            scene.render.filepath = str(out_dir / f"frame-{idx:05d}.png")
            bpy.ops.render.render(write_still=True)
            count += 1
        Path(spec["report"]).write_text(
            json.dumps({
                "engine": scene.render.engine,
                "camera": cam,
                "frame_start": start,
                "frame_end": end,
                "rendered_frames": count,
                "scene_fps": int(scene.render.fps),
            }, ensure_ascii=False),
            encoding="utf-8",
        )
"""


def find_blender(explicit: Path | str | None = None) -> Path | None:
    """Locate Blender cross-platform without hardcoded user directories."""
    if explicit:
        p = Path(explicit).expanduser()
        return p.resolve() if p.is_file() else None
    for env_key in ("INKSTAGE_BLENDER", "BLENDER_EXE"):
        env_val = os.environ.get(env_key)
        if env_val and Path(env_val).expanduser().is_file():
            return Path(env_val).expanduser().resolve()
    which_hit = shutil.which("blender")
    if which_hit:
        return Path(which_hit).resolve()

    if sys.platform == "win32":
        prog_roots = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramW6432", r"C:\Program Files"),
        ]
        for root_str in dict.fromkeys(prog_roots):
            foundation = Path(root_str) / "Blender Foundation"
            if foundation.is_dir():
                matches = sorted(foundation.glob("Blender */blender.exe"), reverse=True)
                if matches:
                    return matches[0].resolve()
    elif sys.platform == "darwin":
        mac_app = Path("/Applications/Blender.app/Contents/MacOS/Blender")
        if mac_app.is_file():
            return mac_app
    else:
        for linux_path in (Path("/usr/bin/blender"), Path("/snap/bin/blender")):
            if linux_path.is_file():
                return linux_path
    return None


def _run_blender(blender_exe: Path, blend_file: Path, scratch: Path, spec: dict[str, Any]) -> None:
    worker_py = scratch / "worker.py"
    spec_json = scratch / "spec.json"
    user_res = scratch / "blender-user"
    (user_res / "extensions").mkdir(parents=True, exist_ok=True)
    worker_py.write_text(BLENDER_WORKER_SCRIPT, encoding="utf-8")
    write_json(spec_json, spec)
    env = {
        **os.environ,
        "BLENDER_USER_RESOURCES": str(user_res),
        "BLENDER_USER_EXTENSIONS": str(user_res / "extensions"),
        "PYTHONIOENCODING": "utf-8",
    }
    proc = subprocess.run(
        [
            str(blender_exe), "--background", "--factory-startup", "-noaudio",
            str(blend_file), "--python-exit-code", "1", "--python", str(worker_py),
            "--", str(spec_json),
        ],
        stdin=subprocess.DEVNULL,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if proc.returncode != 0:
        tail = (proc.stdout + "\n" + proc.stderr).strip()[-2000:]
        raise RuntimeError(f"Blender 后台运行失败：\n{tail}")


def inspect_blend(blend_file: Path | str, explicit_blender: Path | str | None = None) -> dict[str, Any]:
    blender_exe = find_blender(explicit_blender)
    if blender_exe is None:
        raise RuntimeError("未检测到本机 Blender（可通过环境变量 INKSTAGE_BLENDER 指定）")
    bpath = Path(blend_file).expanduser().resolve()
    if not bpath.is_file() or bpath.suffix.lower() != ".blend":
        raise FileNotFoundError(f"无效的 .blend 场景文件：{blend_file}")
    scratch = Path(tempfile.mkdtemp(prefix=".inkstage-blend-"))
    try:
        out_json = scratch / "inspect.json"
        _run_blender(blender_exe, bpath, scratch, {"mode": "inspect", "output": str(out_json)})
        info = read_json(out_json)
        info["blend_file"] = str(bpath)
        info["blender_exe"] = str(blender_exe)
        return info
    finally:
        safe_rmtree(scratch)


def render_asset_base_ref(
    workspace: Workspace,
    asset_id: str,
    explicit_blender: Path | str | None = None,
) -> dict[str, Any]:
    blender_exe = find_blender(explicit_blender)
    if blender_exe is None:
        raise RuntimeError("未检测到本机 Blender（可通过环境变量 INKSTAGE_BLENDER 指定）")
    assets_mgr = AssetManager(workspace)
    asset = assets_mgr.get_asset(asset_id)
    binding = asset.get("blender")
    if not binding:
        raise ValueError(f"资产 {asset_id} 未配置 blender 场景与相机绑定")
    blend_file = workspace.path(binding["scene"])
    if not blend_file.is_file():
        raise FileNotFoundError(f"找不到绑定的 Blender 场景：{binding['scene']}")

    scratch = Path(tempfile.mkdtemp(dir=workspace.root, prefix=".blend-still-"))
    try:
        out_png = scratch / "rendered.png"
        report_json = scratch / "report.json"
        _run_blender(blender_exe, blend_file, scratch, {
            "mode": "still",
            "width": workspace.width,
            "height": workspace.height,
            "camera": binding.get("camera"),
            "frame": int(binding.get("frame", 1)),
            "output": str(out_png),
            "report": str(report_json),
        })
        if not out_png.is_file():
            raise RuntimeError("Blender 未能生成参考图 PNG")
        updated = assets_mgr.set_base_ref(asset_id, out_png, filename="base_ref.png")
        return updated
    finally:
        safe_rmtree(scratch)


def render_video_clip_preview(
    workspace: Workspace,
    video_id: str,
    clip_id: str,
    explicit_blender: Path | str | None = None,
    select: bool = True,
) -> dict[str, Any]:
    blender_exe = find_blender(explicit_blender)
    if blender_exe is None:
        raise RuntimeError("未检测到本机 Blender（可通过环境变量 INKSTAGE_BLENDER 指定）")
    vm = VideoManager(workspace)
    plan = vm.get_video(video_id)
    clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
    if clip is None:
        raise ValueError(f"长视频 {video_id} 中不存在片段 {clip_id}")
    binding = clip.get("blender")
    if not binding or binding.get("frame_start") is None or binding.get("frame_end") is None:
        raise ValueError(f"视频片段 {clip_id} 未配置完整的 blender.scene / frame_start / frame_end")
    blend_file = workspace.path(binding["scene"])
    if not blend_file.is_file():
        raise FileNotFoundError(f"找不到绑定的 Blender 场景：{binding['scene']}")

    scratch = Path(tempfile.mkdtemp(dir=workspace.root, prefix=".blend-anim-"))
    try:
        frames_dir = scratch / "frames"
        report_json = scratch / "report.json"
        _run_blender(blender_exe, blend_file, scratch, {
            "mode": "animation",
            "width": workspace.width,
            "height": workspace.height,
            "camera": binding.get("camera"),
            "frame_start": int(binding["frame_start"]),
            "frame_end": int(binding["frame_end"]),
            "frames_dir": str(frames_dir),
            "report": str(report_json),
        })
        report = read_json(report_json)
        count = int(report["rendered_frames"])
        if count < 2:
            raise RuntimeError("Blender 动画至少需要渲染 2 帧")
        rate = (
            Fraction(int(binding["render_fps"]), 1)
            if binding.get("render_fps")
            else Fraction(count, Fraction(str(clip["seconds"])))
        )
        preview_mp4 = scratch / f"{clip_id}-blender.mp4"
        ffmpeg(
            "-framerate", f"{rate.numerator}/{rate.denominator}",
            "-start_number", 0,
            "-i", frames_dir / "frame-%05d.png",
            "-frames:v", count,
            "-pix_fmt", "yuv420p",
            "-c:v", "libx264",
            "-crf", "18",
            "-movflags", "+faststart",
            preview_mp4,
        )
        return vm.add_clip_candidate(
            video_id,
            clip_id,
            preview_mp4,
            source="Blender 本地三维预演",
            model=f"Blender ({report['engine']})",
            credits=0,
            note=f"{report['camera']} 机位 · 帧 {report['frame_start']}..{report['frame_end']} ({hash_file(blend_file)[:8]})",
            select=select,
        )
    finally:
        safe_rmtree(scratch)
