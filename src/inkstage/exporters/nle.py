"""Export Final Cut Pro XML, CMX 3600 EDL, and an optional rough-cut MP4."""

from __future__ import annotations

import math
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..fs import hash_file, now_iso, publish_dir, write_json
from ..media import ffmpeg, fit_filter, probe, stream_duration, stream_info, time_arg
from ..schema import valid_slug
from ..videos import VideoManager
from ..workspace import Workspace

AUDIO_RATE = 48000


def _smpte_tc(frame_index: int, fps: int) -> str:
    total_sec, ff = divmod(int(frame_index), int(fps))
    minutes, ss = divmod(total_sec, 60)
    hh, mm = divmod(minutes, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def _file_url(path: Path) -> str:
    posix = path.resolve().as_posix()
    encoded = quote(posix, safe="/:")
    return f"file://localhost/{encoded.lstrip('/')}"


def _add_xml_rate(parent: ET.Element, fps: int) -> None:
    rate = ET.SubElement(parent, "rate")
    ET.SubElement(rate, "timebase").text = str(fps)
    ET.SubElement(rate, "ntsc").text = "FALSE"


def export_nle_pack(
    workspace: Workspace,
    video_id: str,
    *,
    export_name: str | None = None,
    build_roughcut: bool = True,
) -> dict[str, Any]:
    vm = VideoManager(workspace)
    plan = vm.get_video(video_id)
    fps = workspace.fps

    ready_clips: list[dict[str, Any]] = []
    for idx, clip in enumerate(plan["clips"], 1):
        norm_mp4, orig_vid, cand = vm.resolve_clip_video(video_id, clip["id"])
        if norm_mp4 is None or cand is None:
            continue
        ready_clips.append({
            "order": idx,
            "clip": clip,
            "candidate": cand,
            "norm_mp4": norm_mp4,
            "orig_vid": orig_vid,
        })

    if not ready_clips:
        raise ValueError(f"长视频 {video_id} 尚无任何已选定候选视频的片段，无法导出剪辑工程包")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    name = (
        valid_slug(export_name.strip(), "导出目录名")
        if (export_name and export_name.strip())
        else f"nle-{video_id}-{stamp}"
    )
    target_dir = workspace.path(Path("exports") / name)

    with publish_dir(target_dir) as draft:
        footage_dir = draft / "footage"
        audio_dir = draft / "audio"
        footage_dir.mkdir(parents=True, exist_ok=True)
        audio_dir.mkdir(parents=True, exist_ok=True)

        cuts: list[dict[str, Any]] = []
        timeline_frame = 0
        for item in ready_clips:
            clip = item["clip"]
            cand = item["candidate"]
            staged_name = f"{item['order']:02d}_{clip['id']}_{cand['id']}.mp4"
            staged_mp4 = footage_dir / staged_name
            if cand.get("fps", fps) == fps:
                shutil.copyfile(item["norm_mp4"], staged_mp4)
                avail_frames = int(cand["frames"])
            else:
                ffmpeg("-i", item["norm_mp4"], "-map", "0:v:0", "-an", "-vf", f"fps={fps}",
                       "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", staged_mp4)
                avail_frames = int(stream_info(probe(staged_mp4, count_frames=True), "video")["nb_read_frames"])
            in_frame = max(0, round(float(clip.get("source_in", 0.0)) * fps))
            wanted_frames = max(2, round(float(clip["seconds"]) * fps))
            use_frames = min(wanted_frames, avail_frames - in_frame)
            if use_frames < 2:
                raise ValueError(f"片段 {clip['id']} 的源入点超出有效范围，请为入点保留至少两帧")

            staged_orig_audio: Path | None = None
            if clip.get("keep_audio") and cand.get("has_audio") and item["orig_vid"]:
                orig_probe = probe(item["orig_vid"])
                has_a = any(s.get("codec_type") == "audio" for s in orig_probe.get("streams", []))
                if has_a:
                    staged_orig_audio = audio_dir / f"{item['order']:02d}_{clip['id']}_sync.wav"
                    take_in = float(cand.get("source_in") or 0.0) + (in_frame / fps)
                    ffmpeg(
                        "-ss", time_arg(take_in), "-i", item["orig_vid"], "-t", time_arg(use_frames / fps),
                        "-map", "0:a:0", "-af", "apad", "-ar", AUDIO_RATE, "-ac", 2,
                        "-c:a", "pcm_s16le", staged_orig_audio,
                    )

            cuts.append({
                "clip_id": clip["id"],
                "title": clip["title"],
                "candidate_id": cand["id"],
                "task_id": cand.get("task_id"),
                "alignment_references": cand.get("alignment_references"),
                "footage": f"footage/{staged_name}",
                "footage_abs": staged_mp4,
                "total_clip_frames": avail_frames,
                "source_in_frame": in_frame,
                "source_out_frame": in_frame + use_frames,
                "frame_in": timeline_frame,
                "frame_out": timeline_frame + use_frames,
                "sync_audio": staged_orig_audio,
                "audio_gain_db": float(clip.get("audio_gain_db", 0.0)),
            })
            timeline_frame += use_frames

        staged_audio_events: list[dict[str, Any]] = []
        for idx, trk in enumerate(plan.get("audio_tracks", []), 1):
            src_audio = workspace.path(trk["file"])
            if not src_audio.is_file():
                raise FileNotFoundError(f"缺少长视频配乐/音效文件：{trk['file']}")
            a_media = probe(src_audio)
            a_stream = stream_info(a_media, "audio")
            src_dur = stream_duration(a_stream, a_media)
            at_frame = max(0, round(float(trk.get("at", 0.0)) * fps))
            if at_frame >= timeline_frame:
                continue
            in_sec = max(0.0, float(trk.get("source_in", 0.0)))
            max_avail = min(src_dur - in_sec, (timeline_frame - at_frame) / fps)
            if max_avail <= 0:
                raise ValueError(f"音轨 {trk['file']} 的源入点超出了可用时长")
            use_sec = min(max_avail, float(trk["seconds"])) if trk.get("seconds") else max_avail
            staged_snd_name = f"track_{idx:02d}_{src_audio.name}"
            staged_snd = audio_dir / staged_snd_name
            shutil.copyfile(src_audio, staged_snd)
            source_frames = max(1, math.ceil(src_dur * fps))
            in_frame = min(round(in_sec * fps), source_frames - 1)
            staged_audio_events.append({
                "title": trk.get("title") or src_audio.name,
                "file": f"audio/{staged_snd_name}",
                "abs_path": staged_snd,
                "at_frame": at_frame,
                "in_sec": in_sec,
                "in_frame": in_frame,
                "seconds": round(use_sec, 3),
                "frames": min(max(1, round(use_sec * fps)), source_frames - in_frame, timeline_frame - at_frame),
                "source_frames": source_frames,
                "channels": int(a_stream["channels"]),
                "gain_db": float(trk.get("gain_db", 0.0)),
            })

        # 1. Write CMX 3600 EDL
        edl_lines = [
            f"TITLE: {workspace.config['title']} - {plan['title']}",
            "FCM: NON-DROP FRAME",
            "",
        ]
        for idx, cut in enumerate(cuts, 1):
            edl_lines.append(
                f"{idx:03d}  AX       V     C        "
                f"{_smpte_tc(cut['source_in_frame'], fps)} {_smpte_tc(cut['source_out_frame'], fps)} "
                f"{_smpte_tc(cut['frame_in'], fps)} {_smpte_tc(cut['frame_out'], fps)}"
            )
            edl_lines.append(f"* FROM CLIP NAME: {Path(cut['footage']).name}")
            edl_lines.append(f"* SOURCE FILE: {cut['footage']}")
            edl_lines.append("")
        (draft / "timeline.edl").write_text("\n".join(edl_lines), encoding="utf-8")

        # 2. Write Final Cut Pro XML Interchange Format (xmeml v4)
        xmeml = ET.Element("xmeml", version="4")
        seq = ET.SubElement(xmeml, "sequence", id=f"seq-{name}")
        ET.SubElement(seq, "name").text = f"{plan['title']} ({name})"
        ET.SubElement(seq, "duration").text = str(timeline_frame)
        _add_xml_rate(seq, fps)
        media_el = ET.SubElement(seq, "media")

        v_el = ET.SubElement(media_el, "video")
        vf_el = ET.SubElement(v_el, "format")
        sc_el = ET.SubElement(vf_el, "samplecharacteristics")
        _add_xml_rate(sc_el, fps)
        ET.SubElement(sc_el, "width").text = str(workspace.width)
        ET.SubElement(sc_el, "height").text = str(workspace.height)
        ET.SubElement(sc_el, "pixelaspectratio").text = "square"

        v_track = ET.SubElement(v_el, "track")
        for idx, cut in enumerate(cuts, 1):
            ci = ET.SubElement(v_track, "clipitem", id=f"vclip-{idx}")
            ET.SubElement(ci, "name").text = f"{cut['clip_id']}:{cut['candidate_id']}"
            ET.SubElement(ci, "duration").text = str(cut["total_clip_frames"])
            _add_xml_rate(ci, fps)
            ET.SubElement(ci, "start").text = str(cut["frame_in"])
            ET.SubElement(ci, "end").text = str(cut["frame_out"])
            ET.SubElement(ci, "in").text = str(cut["source_in_frame"])
            ET.SubElement(ci, "out").text = str(cut["source_out_frame"])
            f_el = ET.SubElement(ci, "file", id=f"file-v-{idx}")
            ET.SubElement(f_el, "name").text = Path(cut["footage"]).name
            ET.SubElement(f_el, "pathurl").text = _file_url(target_dir / cut["footage"])
            _add_xml_rate(f_el, fps)
            ET.SubElement(f_el, "duration").text = str(cut["total_clip_frames"])

        all_xml_audio = [
            *(
                {
                    "abs_path": cut["sync_audio"],
                    "at_frame": cut["frame_in"],
                    "in_frame": 0,
                    "frames": cut["frame_out"] - cut["frame_in"],
                    "source_frames": cut["frame_out"] - cut["frame_in"],
                    "channels": 2,
                }
                for cut in cuts if cut["sync_audio"] is not None
            ),
            *staged_audio_events,
        ]
        if all_xml_audio:
            a_el = ET.SubElement(media_el, "audio")
            for idx, snd in enumerate(all_xml_audio, 1):
                a_trk = ET.SubElement(a_el, "track")
                aci = ET.SubElement(a_trk, "clipitem", id=f"aclip-{idx}")
                ET.SubElement(aci, "name").text = snd["abs_path"].name
                ET.SubElement(aci, "duration").text = str(snd["source_frames"])
                _add_xml_rate(aci, fps)
                ET.SubElement(aci, "start").text = str(snd["at_frame"])
                ET.SubElement(aci, "end").text = str(snd["at_frame"] + snd["frames"])
                ET.SubElement(aci, "in").text = str(snd["in_frame"])
                ET.SubElement(aci, "out").text = str(snd["in_frame"] + snd["frames"])
                af = ET.SubElement(aci, "file", id=f"file-a-{idx}")
                ET.SubElement(af, "name").text = snd["abs_path"].name
                ET.SubElement(af, "pathurl").text = _file_url(target_dir / snd["abs_path"].relative_to(draft))
                _add_xml_rate(af, fps)
                ET.SubElement(af, "duration").text = str(snd["source_frames"])
                audio_file_media = ET.SubElement(ET.SubElement(af, "media"), "audio")
                ET.SubElement(audio_file_media, "channelcount").text = str(snd["channels"])
                source_track = ET.SubElement(aci, "sourcetrack")
                ET.SubElement(source_track, "mediatype").text = "audio"
                ET.SubElement(source_track, "trackindex").text = "1"

        ET.indent(xmeml, space="  ")
        (draft / "timeline.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(xmeml, encoding="unicode") + "\n",
            encoding="utf-8",
        )

        # 3. Optional Rough-cut MP4 for quick rhythm preview
        roughcut_file: str | None = None
        poster_file: str | None = None
        total_sec = Fraction(timeline_frame, fps)
        if build_roughcut:
            inputs: list[Any] = []
            filters: list[str] = []
            for i, cut in enumerate(cuts):
                inputs.extend(("-i", cut["footage_abs"]))
                filters.append(
                    f"[{i}:v:0]fps={fps},trim=start_frame={cut['source_in_frame']}:end_frame={cut['source_out_frame']},"
                    f"setpts=PTS-STARTPTS,{fit_filter(workspace.width, workspace.height)},format=yuv420p[v{i}]"
                )
            v_concat = "".join(f"[v{i}]" for i in range(len(cuts)))
            filters.append(f"{v_concat}concat=n={len(cuts)}:v=1:a=0[vout]")

            total_samples = round(total_sec * AUDIO_RATE)
            filters.append(f"anullsrc=r={AUDIO_RATE}:cl=stereo,atrim=end_sample={total_samples}[bed]")
            a_labels = ["[bed]"]
            next_idx = len(cuts)

            for s_idx, cut in enumerate(cuts):
                if cut["sync_audio"] is None:
                    continue
                delay_s = round(Fraction(cut["frame_in"], fps) * AUDIO_RATE)
                gain = cut["audio_gain_db"] if math.isfinite(cut["audio_gain_db"]) else 0.0
                inputs.extend(("-i", cut["sync_audio"]))
                filters.append(
                    f"[{next_idx}:a:0]asetpts=PTS-STARTPTS,"
                    f"aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo,volume={gain}dB,"
                    f"adelay={delay_s}S:all=1[sync{s_idx}]"
                )
                a_labels.append(f"[sync{s_idx}]")
                next_idx += 1

            for e_idx, ev in enumerate(staged_audio_events):
                delay_s = round(Fraction(ev["at_frame"], fps) * AUDIO_RATE)
                gain = ev["gain_db"] if math.isfinite(ev["gain_db"]) else 0.0
                inputs.extend(("-i", ev["abs_path"]))
                filters.append(
                    f"[{next_idx}:a:0]atrim=start={time_arg(ev['in_sec'])}:duration={time_arg(ev['seconds'])},"
                    f"asetpts=PTS-STARTPTS,aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo,"
                    f"volume={gain}dB,adelay={delay_s}S:all=1[trk{e_idx}]"
                )
                a_labels.append(f"[trk{e_idx}]")
                next_idx += 1

            filters.append(
                f"{''.join(a_labels)}amix=inputs={len(a_labels)}:duration=first:normalize=0,"
                f"alimiter=limit=0.95:latency=1,apad,atrim=end_sample={total_samples}[aout]"
            )
            rc_mp4 = draft / "roughcut.mp4"
            ffmpeg(
                *inputs, "-filter_complex", ";".join(filters),
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
                "-r", fps, "-c:a", "aac", "-ar", AUDIO_RATE, "-b:a", "160k", "-movflags", "+faststart",
                rc_mp4,
            )
            ffmpeg("-i", rc_mp4, "-frames:v", 1, "-q:v", "3", "-update", 1, draft / "poster.jpg")
            roughcut_file = "roughcut.mp4"
            poster_file = "poster.jpg"

        timeline_summary = {
            "video_id": video_id,
            "title": plan["title"],
            "fps": fps,
            "frames": timeline_frame,
            "seconds": round(float(total_sec), 3),
            "cuts": [
                {
                    "clip_id": c["clip_id"],
                    "candidate_id": c["candidate_id"],
                    "task_id": c["task_id"],
                    "alignment_references": c["alignment_references"],
                    "footage": c["footage"],
                    "source_in_frame": c["source_in_frame"],
                    "source_out_frame": c["source_out_frame"],
                    "frame_in": c["frame_in"],
                    "frame_out": c["frame_out"],
                }
                for c in cuts
            ],
            "audio": [
                {
                    "title": e["title"],
                    "file": e["file"],
                    "at_frame": e["at_frame"],
                    "seconds": e["seconds"],
                    "gain_db": e["gain_db"],
                }
                for e in staged_audio_events
            ],
        }
        write_json(draft / "timeline.json", timeline_summary)
        (draft / "README.md").write_text(
            f"# {plan['title']} · 剪辑时间线包 ({name})\n\n"
            "- 在支持 Final Cut Pro XML 的剪辑软件中导入 `timeline.xml`（xmeml v4），保留切点和音轨位置。"
            "只需视频切点时也可以使用 `timeline.edl`（CMX 3600）。\n"
            "- 素材在 `footage/` 与 `audio/`。移动本包后，可在剪辑软件中从这两个目录重新链接。\n"
            "- 在剪映中可直接导入上述素材或已生成的 `roughcut.mp4`。"
            "按 `timeline.json` 中的源入点和时间线帧号手工复现剪辑。\n",
            encoding="utf-8",
        )
        manifest = {
            "kind": "nle",
            "name": name,
            "video_id": video_id,
            "project": workspace.id,
            "built_at": now_iso(),
            "fps": fps,
            "frames": timeline_frame,
            "seconds": round(float(total_sec), 3),
            "clip_count": len(cuts),
            "total_planned_clips": len(plan["clips"]),
            "fcpxml": "timeline.xml",
            "edl": "timeline.edl",
            "timeline": "timeline.json",
            "roughcut": roughcut_file,
            "poster": poster_file,
            "roughcut_sha256": hash_file(draft / roughcut_file) if roughcut_file else None,
        }
        write_json(draft / "manifest.json", manifest)

    return {**manifest, "export_dir": workspace.rel(target_dir)}
