"""FFmpeg/ffprobe wrappers and pure-stdlib media synthesis helpers."""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import wave
import zlib
from array import array
from fractions import Fraction
from pathlib import Path
from typing import Any

STILL_IMAGE_SUFFIXES = {
    "png": (".png",), "apng": (".png",), "mjpeg": (".jpg", ".jpeg", ".jpe"),
    "webp": (".webp",), "bmp": (".bmp",), "tiff": (".tiff", ".tif"), "gif": (".gif",),
}
HEIF_BRANDS = {"heic", "heix", "hevc", "hevx", "heim", "heis", "mif1"}
IMAGE_EXTENSIONS = {ext for suffixes in STILL_IMAGE_SUFFIXES.values() for ext in suffixes} | {".avif", ".heic", ".heif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac"}


def find_tool(name: str) -> str | None:
    env_key = f"INKSTAGE_{name.upper()}"
    override = os.environ.get(env_key)
    if override and Path(override).is_file():
        return str(Path(override).resolve())
    return shutil.which(name)


def require_tool(name: str) -> str:
    resolved = find_tool(name)
    if not resolved:
        raise RuntimeError(f"未找到媒体工具 {name}，请将其加入系统 PATH 或设置环境变量 INKSTAGE_{name.upper()}")
    return resolved


def run_tool(program: str, *args: Any, capture: bool = False) -> subprocess.CompletedProcess:
    exe = require_tool(program)
    return subprocess.run(
        [exe, *(str(a) for a in args)],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=capture,
        text=capture,
        encoding="utf-8" if capture else None,
        errors="replace" if capture else None,
    )


def ffmpeg(*args: Any) -> None:
    run_tool("ffmpeg", "-hide_banner", "-loglevel", "error", "-xerror", "-nostdin", "-y", *args)


def probe(path: Path | str, count_frames: bool = False) -> dict[str, Any]:
    extra = ["-count_frames"] if count_frames else []
    out = run_tool(
        "ffprobe", "-v", "error", *extra, "-show_streams", "-show_format", "-of", "json", Path(path),
        capture=True,
    ).stdout
    return json.loads(out)


def stream_info(media: dict[str, Any], kind: str) -> dict[str, Any]:
    stream = next(
        (
            item for item in media.get("streams", [])
            if item.get("codec_type") == kind and not item.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if stream is None:
        raise ValueError(f"媒体文件缺少可用的 {kind} 流")
    return stream


def stream_duration(stream: dict[str, Any], media: dict[str, Any]) -> float:
    val = stream.get("duration")
    if not val or val == "N/A":
        val = (stream.get("tags") or {}).get("DURATION")
    if isinstance(val, str) and ":" in val:
        hh, mm, ss = val.split(":")
        return int(hh) * 3600 + int(mm) * 60 + float(ss)
    if not val or val == "N/A":
        val = (media.get("format") or {}).get("duration")
    if not val or val == "N/A":
        raise ValueError("无法读取媒体时长")
    return float(val)


def time_arg(value: float | Fraction) -> str:
    return f"{float(value):.9f}"


def frame_count(seconds: float | int | str, fps: int) -> int:
    frames = Fraction(str(seconds)) * fps
    if frames < 0 or frames.denominator != 1:
        raise ValueError(f"时间 {seconds} 秒未对齐 {fps} fps 的帧网格")
    return int(frames)


def aspect_deviation(width: int, height: int, target_w: int, target_h: int) -> float:
    if width <= 0 or height <= 0 or target_w <= 0 or target_h <= 0:
        return 1.0
    return abs((width * target_h) / (height * target_w) - 1.0)


def fit_filter(width: int, height: int, *, pad_color: str = "black") -> str:
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={pad_color},setsar=1"
    )


def inspect_visual(path: Path | str, still: bool) -> dict[str, Any]:
    media = probe(path, count_frames=True)
    stream = stream_info(media, "video")
    frames = int(stream.get("nb_read_frames") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in media.get("streams", []))
    fps_val: float | None = None
    rate_str = stream.get("avg_frame_rate") or stream.get("r_frame_rate")
    if rate_str and rate_str not in ("0/0", "N/A"):
        try:
            frac = Fraction(rate_str)
            if frac > 0:
                fps_val = round(float(frac), 3)
        except (ValueError, ZeroDivisionError):
            fps_val = None
    if still and frames != 1:
        raise ValueError(f"需要静态单帧图片，实测 {frames} 帧")
    if not still and frames < 2:
        raise ValueError("视频至少需要包含 2 帧连续可解码画面")
    file_format = media.get("format", {})
    container = file_format.get("format_name", "")
    brand = str((file_format.get("tags") or {}).get("major_brand", "")).strip().lower()
    codec = stream.get("codec_name")
    image_suffixes = ()
    if still and not has_audio:
        if container.endswith("_pipe") or container in {"image2", "image2pipe", "gif", "apng"}:
            image_suffixes = STILL_IMAGE_SUFFIXES.get(codec, ())
        elif codec == "av1" and brand == "avif":
            image_suffixes = (".avif",)
        elif codec == "hevc" and brand in HEIF_BRANDS:
            image_suffixes = (".heif", ".heic") if brand == "mif1" else (".heic", ".heif")
    return {
        "index": stream["index"],
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "frames": frames,
        "has_audio": has_audio,
        "input_fps": fps_val,
        "duration": None if still else stream_duration(stream, media),
        "codec": codec,
        "image_suffixes": image_suffixes,
    }


def normalize_image(
    source: Path,
    dest_png: Path,
    thumb_jpg: Path,
    target_w: int,
    target_h: int,
    thumb_w: int = 480,
    *, preserve_alpha: bool = False,
) -> dict[str, Any]:
    info = inspect_visual(source, still=True)
    stream_sel = f"0:{info['index']}"
    scale = fit_filter(target_w, target_h, pad_color="black@0" if preserve_alpha else "black")
    ffmpeg(
        "-i", source, "-map", stream_sel, "-vf", "format=rgba," + scale if preserve_alpha else scale,
        "-frames:v", 1, "-pix_fmt", "rgba" if preserve_alpha else "rgb24", "-update", 1, dest_png,
    )
    thumb_h = max(2, round(thumb_w * target_h / target_w) // 2 * 2)
    ffmpeg(
        "-i", dest_png, "-vf", fit_filter(thumb_w, thumb_h),
        "-frames:v", 1, "-q:v", "4", "-update", 1, thumb_jpg,
    )
    dev = aspect_deviation(info["width"], info["height"], target_w, target_h)
    return {
        "input_size": [info["width"], info["height"]],
        "size": [target_w, target_h],
        "upscaled": info["width"] < target_w or info["height"] < target_h,
        "aspect_padded": dev > 0.025,
        "aspect_deviation": round(dev, 4),
    }


def write_alignment(ref_png: Path, cand_png: Path, dest_png: Path, width: int, height: int) -> None:
    fit = fit_filter(width, height)
    ffmpeg(
        "-i", ref_png,
        "-i", cand_png,
        "-filter_complex",
        f"[0:v:0]{fit},format=rgb24[ref];[1:v:0]{fit},format=rgb24[cand];"
        "[ref][cand]blend=all_mode=average",
        "-frames:v", 1,
        "-update", 1,
        dest_png,
    )


def extract_video_frames(video_path: Path, total_frames: int, out_dir: Path) -> list[str]:
    targets = [
        (0, "first.png"),
        (total_frames // 2, "middle.png"),
        (max(0, total_frames - 1), "last.png"),
    ]
    unique = sorted({idx for idx, _ in targets})
    if len(unique) == 1:
        first_out = out_dir / targets[0][1]
        ffmpeg("-i", video_path, "-frames:v", 1, "-update", 1, first_out)
        for _, name in targets[1:]:
            if not (out_dir / name).is_file():
                shutil.copyfile(first_out, out_dir / name)
        return [name for _, name in targets]

    splits = "".join(f"[v{i}]" for i in range(len(unique)))
    chains = [f"[0:v:0]split={len(unique)}{splits}"]
    args: list[Any] = ["-i", video_path]
    idx_to_path: dict[int, Path] = {}
    for i, fidx in enumerate(unique):
        fname = next(name for idx, name in targets if idx == fidx)
        fpath = out_dir / fname
        idx_to_path[fidx] = fpath
        chains.append(f"[v{i}]select=eq(n\\,{fidx})[o{i}]")
    args.extend(("-filter_complex", ";".join(chains)))
    for i, fidx in enumerate(unique):
        args.extend(("-map", f"[o{i}]", "-fps_mode", "passthrough", "-frames:v", 1, "-update", 1, idx_to_path[fidx]))
    ffmpeg(*args)
    for fidx, name in targets:
        dest = out_dir / name
        if not dest.is_file():
            shutil.copyfile(idx_to_path[fidx], dest)
    return [name for _, name in targets]


def normalize_video(
    source: Path,
    dest_mp4: Path,
    out_dir: Path,
    target_w: int,
    target_h: int,
    fps: int,
    planned_seconds: float | None = None,
    trim_in: float | str | None = None,
) -> dict[str, Any]:
    info = inspect_visual(source, still=False)
    src_dur = Fraction(str(info["duration"]))
    start = Fraction(str(trim_in).strip()) if (trim_in is not None and str(trim_in).strip() != "") else Fraction(0)
    if start < 0:
        raise ValueError("裁切入点不能为负数")
    available = src_dur - start
    if available <= Fraction(1, fps):
        raise ValueError("裁切入点已超出源视频可用时长")

    if planned_seconds is not None:
        expected_frames = max(2, round(float(planned_seconds) * fps))
        target_dur = Fraction(expected_frames, fps)
        tolerance = Fraction(1, fps)
        if available + tolerance < target_dur:
            raise ValueError(
                f"源视频可用时长 {float(available):.2f}s 短于段落要求 {float(target_dur):.2f}s"
            )
    else:
        expected_frames = max(2, round(float(available) * fps))
        target_dur = Fraction(expected_frames, fps)

    vf = (
        "setpts=PTS-STARTPTS,"
        f"trim=start={time_arg(start)}:duration={time_arg(target_dur)},"
        f"setpts=PTS-STARTPTS,fps={fps},{fit_filter(target_w, target_h)},"
        f"tpad=stop=1:stop_mode=clone,trim=end_frame={expected_frames},setpts=PTS-STARTPTS"
    )
    ffmpeg(
        "-i", source, "-map", f"0:{info['index']}", "-an", "-vf", vf,
        "-frames:v", expected_frames, "-c:v", "libx264", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", dest_mp4,
    )
    views = extract_video_frames(dest_mp4, expected_frames, out_dir)
    # 生成首帧缩略图供画廊展示
    thumb_jpg = out_dir / "thumb.jpg"
    thumb_w = 480
    thumb_h = max(2, round(thumb_w * target_h / target_w) // 2 * 2)
    ffmpeg("-i", out_dir / "first.png", "-vf", fit_filter(thumb_w, thumb_h), "-frames:v", 1, "-q:v", "4", "-update", 1, thumb_jpg)
    dev = aspect_deviation(info["width"], info["height"], target_w, target_h)
    return {
        "input_size": [info["width"], info["height"]],
        "input_fps": info["input_fps"],
        "has_audio": info["has_audio"],
        "source_seconds": round(float(src_dur), 3),
        "source_in": round(float(start), 3),
        "size": [target_w, target_h],
        "fps": fps,
        "frames": expected_frames,
        "seconds": round(float(target_dur), 3),
        "upscaled": info["width"] < target_w or info["height"] < target_h,
        "aspect_padded": dev > 0.025,
        "views": views,
    }


# --- Pure-stdlib deterministic sample media generators (for demos & headless tests) ---

def write_stage_png(
    path: Path,
    width: int = 960,
    height: int = 540,
    bg_rgb: tuple[int, int, int] = (38, 42, 54),
    accent_rgb: tuple[int, int, int] = (212, 165, 116),
    subject_x_ratio: float = 0.35,
) -> Path:
    """Generate a valid RGB PNG blocking frame using only Python's standard zlib/struct."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    horizon_y = int(height * 0.56)
    dialogue_y = int(height * 0.75)
    sub_cx = int(width * subject_x_ratio)
    sub_w = max(16, int(width * 0.09))
    sub_top = int(height * 0.28)
    sub_bot = int(height * 0.68)

    rows = bytearray()
    for y in range(height):
        rows.append(0)  # Filter type 0 (None)
        if y >= dialogue_y:
            base = (max(12, bg_rgb[0] - 14), max(14, bg_rgb[1] - 14), max(18, bg_rgb[2] - 12))
        elif y >= horizon_y:
            base = (min(255, bg_rgb[0] + 18), min(255, bg_rgb[1] + 16), min(255, bg_rgb[2] + 14))
        else:
            base = bg_rgb
        row_bytes = bytearray(base * width)
        if y == dialogue_y:
            # Subtle composition safe-line
            line_rgb = bytes((min(255, bg_rgb[0] + 45), min(255, bg_rgb[1] + 45), min(255, bg_rgb[2] + 50)))
            row_bytes[:] = line_rgb * width
        if sub_top <= y <= sub_bot:
            x0 = max(0, sub_cx - sub_w // 2)
            x1 = min(width, sub_cx + sub_w // 2)
            if x1 > x0:
                row_bytes[x0 * 3:x1 * 3] = bytes(accent_rgb) * (x1 - x0)
        rows.extend(row_bytes)

    def png_chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(rows), level=6)
    data = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", compressed) + png_chunk(b"IEND", b"")
    path.write_bytes(data)
    return path


def write_chord_wav(path: Path, duration: float = 0.28, freq: float = 440.0, rate: int = 48000) -> Path:
    """Generate a gentle chime WAV cue using only the Python standard library."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, round(duration * rate))
    samples = array("h")
    for i in range(total):
        t = i / rate
        attack = min(1.0, t / 0.012)
        decay = math.exp(-8.5 * t / max(0.05, duration))
        wave_val = 0.24 * math.sin(2 * math.pi * freq * t) + 0.12 * math.sin(2 * math.pi * (freq * 1.5) * t)
        samples.append(round(32767 * attack * decay * wave_val))
    with wave.open(str(path), "wb") as wf:
        wf.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(samples.tobytes())
    return path
