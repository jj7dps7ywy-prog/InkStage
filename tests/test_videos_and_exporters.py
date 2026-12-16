"""Tests for video preparation, visual novel export, and editing timelines."""

from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from inkstage.assets import AssetManager
from inkstage.demo import populate_demo_workspace
from inkstage.exporters.nle import export_nle_pack
from inkstage.exporters.renpy import export_renpy_kit
from inkstage.fs import hash_file, safe_rmtree
from inkstage.media import ffmpeg, probe, stream_info
from inkstage.prompts import PromptComposer
from inkstage.video_tasks import VideoTaskManager
from inkstage.videos import VideoManager
from inkstage.server import InkstageHTTPServer
from inkstage.storyboard import StoryboardManager
from inkstage.workspace import Workspace, WorkspaceConflict


class VideosAndExportersTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-exp-"))
        self.ws = Workspace.init(self.scratch / "demo-vn", title="雨夜琴房", canvas=(640, 360), fps=24)
        populate_demo_workspace(self.ws)

    def tearDown(self) -> None:
        safe_rmtree(self.scratch)

    def test_renpy_export_deduplication_and_escaping(self) -> None:
        # Inject brackets into screen text to verify Ren'Py interpolation escaping
        sm = StoryboardManager(self.ws)
        sm.upsert_screen("chapter-01", {"id": "s002", "asset_id": "bg-conservatory-rain", "text": "推开门 [测试插值] {标签}。"})
        sm.upsert_screen("chapter-01", {"id": "s001", "choices": [{"text": "直接前进", "jump": "s004"}]})

        out = export_renpy_kit(self.ws, export_name="vn-alpha")
        exp_dir = self.ws.path(out["export_dir"])
        self.assertTrue((exp_dir / "preview.html").is_file())
        self.assertTrue((exp_dir / "renpy-kit.zip").is_file())

        # 4 screens use only 2 distinct assets (bg-conservatory-rain x2, cg-linxi-turnback x2)
        pngs = list((exp_dir / "game" / "inkstage_assets").rglob("*.png"))
        self.assertEqual(len(pngs), 2)

        rpy_files = list((exp_dir / "game").glob("*.rpy"))
        rpy_text = rpy_files[0].read_text(encoding="utf-8")
        # Sequential reuse stays deduplicated. The branch to s004 must set its scene too.
        self.assertEqual(rpy_text.count("    scene "), 3)
        self.assertIn("label ink_demo_vn_chapter_01_s004:\n    scene ink_demo_vn_cg_linxi_turnback", rpy_text)
        self.assertIn("[[测试插值]", rpy_text)
        self.assertIn("{{标签}", rpy_text)
        self.assertIn("if not renpy.is_skipping():", rpy_text)
        self.assertIn("menu:", rpy_text)

        with zipfile.ZipFile(exp_dir / "renpy-kit.zip") as zf:
            self.assertIsNone(zf.testzip())

    def test_editor_refresh_after_external_selection_and_plan_change(self) -> None:
        other = Workspace(self.ws.root)
        story = StoryboardManager(other)
        story.upsert_screen("chapter-01", {"id": "s001", "speaker_portrait_id": "char-linxi"})
        with InkstageHTTPServer(("127.0.0.1", 0), self.ws) as server:
            old = server.workbench_state()
            person = next(a for a in old["assets"] if a["id"] == "char-linxi")
            plan = old["videos"][0]
            self.assertTrue(old["chapters"][0]["screens"][0]["visual_ready"])
            AssetManager(other).select_candidate("char-linxi", None, revision=person["edit_revision"])
            with self.assertRaises(WorkspaceConflict):
                AssetManager(self.ws).upsert_asset({"id": "char-linxi", "title": "旧编辑"}, revision=person["edit_revision"])
            VideoManager(other).upsert_video({"id": plan["id"], "title": "新版"}, revision=plan["edit_revision"])
            with self.assertRaises(WorkspaceConflict):
                VideoManager(self.ws).upsert_video({"id": plan["id"], "title": "旧版"}, revision=plan["edit_revision"])
            fresh = server.workbench_state()
            scr = fresh["chapters"][0]["screens"][0]
            self.assertNotEqual(old["revision"], fresh["revision"])
            self.assertEqual(fresh["videos"][0]["title"], "新版")
            self.assertFalse(scr["visual_ready"])
            self.assertEqual(scr["missing_layers"], ["char-linxi"])
            self.assertTrue(old["chapters"][0]["screens"][0]["visual_ready"])
            draft = export_renpy_kit(self.ws, export_name="test-draft")
            self.assertIn("chapter-01:s001", draft["fallback_screens"])
            with self.assertRaisesRegex(ValueError, "小像"):
                export_renpy_kit(self.ws, export_name="test-strict", allow_fallback=False)
            self.assertFalse(self.ws.path("exports/test-strict").exists())

    def test_white_interlude_portrait_and_unique_renpy_labels(self) -> None:
        sm = StoryboardManager(self.ws)
        sm.upsert_chapter({"id": "empty"})
        # The master entry is named ..._start and both screen IDs normalize to ..._s_1.
        sm.upsert_chapter({"id": "start", "screens": [
            {"id": "s-1", "text": "转身", "asset_id": "cg-linxi-turnback",
             "speaker_portrait_id": "char-linxi", "voice": "audio/piano_chord.wav",
             "choices": [{"text": "等待", "jump": "s_1"}]},
            {"id": "s_1", "text": "午后", "transition": "fade_white"},
        ]})
        result = export_renpy_kit(self.ws, chapter_ids=["empty", "start"], allow_fallback=False)
        folder = self.ws.path(result["export_dir"])
        chapters = json.loads((folder / "scene.json").read_text(encoding="utf-8"))["chapters"]
        self.assertEqual([ch["id"] for ch in chapters], ["start"])
        first, second = chapters[0]["screens"]
        for key in ("voice", "speaker_portrait"):
            self.assertTrue((folder / first[key]).is_file())
        self.assertEqual(second["stage_kind"], "interlude")
        script = next((folder / "game").glob("*.rpy")).read_text(encoding="utf-8")
        labels = [s[6:-1] for s in script.splitlines() if s.startswith("label ")]
        self.assertEqual(len(labels), 4)
        self.assertEqual(len(set(labels)), 4)
        self.assertIn(f"            jump {labels[3]}", script)
        self.assertIn('Solid("#f4f0e8")', script)
        self.assertIn("hide ink_demo_vn_portrait", script)

    def test_managed_renpy_export_preserves_sprite_alpha(self) -> None:
        sprite = self.scratch / "sprite.png"
        ffmpeg("-f", "lavfi", "-i", "color=gold@0.5:s=64x64,format=rgba",
               "-frames:v", 1, "-update", 1, sprite)
        assets = AssetManager(self.ws)
        assets.upsert_asset({"id": "sprite", "kind": "character"})
        assets.add_candidate("sprite", sprite)
        StoryboardManager(self.ws).upsert_screen("chapter-01", {"id": "s002", "overlay_ids": ["sprite"]})

        result = export_renpy_kit(self.ws, export_name="managed", managed=True)
        export = self.ws.path(result["export_dir"])
        scene = json.loads((export / "scene.json").read_text(encoding="utf-8"))
        screen = scene["chapters"][0]["screens"][1]
        self.assertEqual(result["managed_game_dir"], "inkstage_generated")
        self.assertEqual(len(screen["overlays"]), 1)
        overlay = screen["overlays"][0]
        self.assertIn("/inkstage_generated/", overlay)
        self.assertEqual(stream_info(probe(export / overlay), "video")["pix_fmt"], "rgba")
        with zipfile.ZipFile(export / "renpy-kit.zip") as archive:
            self.assertIn(overlay, archive.namelist())

    def test_video_prep_cg_reuse_and_nle_xml_export(self) -> None:
        # Prompt for clip automatically references finalized CG start_frame
        vp = PromptComposer(self.ws).compose_for_video_clip("pv-teaser", "shot-02-turnback")
        self.assertEqual(len(vp["references"]), 1)
        self.assertEqual(vp["references"][0]["role"], "start_frame")

        # Synthesize a 6-second voiced test clip via FFmpeg, trim 4s from 0.5s into shot-01
        raw_mp4 = self.scratch / "gen_long.mp4"
        ffmpeg(
            "-f", "lavfi", "-i", "color=c=0x1e2838:s=640x360:r=24:d=6",
            "-i", self.ws.path("audio/piano_chord.wav"),
            "-filter_complex", "[1:a]apad,atrim=duration=6[a]",
            "-map", "0:v:0", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            raw_mp4,
        )
        vm = VideoManager(self.ws)
        c1 = vm.add_clip_candidate("pv-teaser", "shot-01-empty-room", raw_mp4, trim_in=0.5, select=True)
        self.assertEqual(c1["frames"], 96)  # 4.0s * 24fps
        self.assertTrue(c1["has_audio"])
        self.assertIn("align-first.png", c1["alignments"])
        used = c1["alignment_references"]["start"]
        AssetManager(self.ws).select_candidate(used["asset_id"], "c001")
        self.assertEqual(used["candidate_id"], "c002")

        c2 = vm.add_clip_candidate("pv-teaser", "shot-02-turnback", raw_mp4, trim_in=0, select=True)
        self.assertEqual(c2["frames"], 120)  # 5.0s * 24fps

        clips = vm.get_video("pv-teaser")["clips"]
        clips[0]["keep_audio"] = True
        vm.upsert_video({
            "id": "pv-teaser",
            "clips": clips,
            "audio_tracks": [{"file": "audio/piano_chord.wav", "at": 8.75, "source_in": 0.10}],
        })
        nle = export_nle_pack(self.ws, "pv-teaser", export_name="pv-cut-01", build_roughcut=True)
        exp_dir = self.ws.path(nle["export_dir"])
        self.assertTrue((exp_dir / "timeline.xml").is_file())
        self.assertTrue((exp_dir / "timeline.edl").is_file())
        self.assertTrue((exp_dir / "roughcut.mp4").is_file())
        self.assertEqual(nle["frames"], 216)  # 96 + 120 = 9.0s

        xml_root = ET.fromstring((exp_dir / "timeline.xml").read_text(encoding="utf-8"))
        self.assertEqual(xml_root.tag, "xmeml")
        self.assertEqual(len(xml_root.findall(".//video/track/clipitem")), 2)
        path_urls = xml_root.findall(".//file/pathurl")
        self.assertEqual(len(path_urls), 4)
        for uri in path_urls:
            actual = Path(url2pathname(urlsplit(uri.text).path))
            self.assertTrue(actual.is_relative_to(exp_dir) and actual.is_file(), actual)
        audio_items = xml_root.findall(".//sequence/media/audio/track/clipitem")
        self.assertEqual(len(audio_items), 2)
        for item in audio_items:
            self.assertEqual(item.findtext("sourcetrack/mediatype"), "audio")
            self.assertEqual(item.findtext("file/rate/timebase"), "24")
            self.assertEqual(item.findtext("duration"), item.findtext("file/duration"))
            self.assertGreaterEqual(int(item.findtext("file/duration")), int(item.findtext("out")))
        last = audio_items[-1]
        self.assertEqual((last.findtext("start"), last.findtext("end")), ("210", "216"))
        self.assertEqual((last.findtext("in"), last.findtext("out")), ("2", "8"))
        timeline = json.loads((exp_dir / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(timeline["cuts"][0]["alignment_references"]["start"], used)

    def test_keyframe_approval_and_shot_versions(self) -> None:
        vm = VideoManager(self.ws)
        tasks = VideoTaskManager(self.ws, videos=vm)
        assets = AssetManager(self.ws)
        plan = vm.upsert_video({
            "id": "keyframes", "clips": [{"id": "shot-a", "seconds": 2}, {"id": "shot-b", "seconds": 2}],
        })
        start, other_start = [clip["start_asset_id"] for clip in plan["clips"]]
        self.assertNotEqual(start, other_start)
        self.assertTrue(assets.exists(start))
        vm.bind_keyframe("keyframes", "shot-b", "start", start)
        end = vm.bind_keyframe("keyframes", "shot-b", "end", None, create=True)["end_asset_id"]
        fixtures = assets.get_asset("cg-linxi-turnback")
        originals = [
            assets.asset_dir(fixtures["id"]) / "candidates" / c["id"] / c["original"]
            for c in fixtures["candidates"]
        ]
        assets.set_base_ref(start, originals[0])
        with self.assertRaisesRegex(ValueError, "首帧"):
            tasks.create("keyframes", "shot-a")
        first = assets.add_candidate(start, originals[0], select=True)
        with self.assertRaisesRegex(ValueError, "先回收、审阅并采用"):
            tasks.create("keyframes", "shot-a")
        before = self.ws.compute_revision()
        tasks.adopt_keyframe("keyframes", "shot-a", "start", start, first["id"])
        self.assertNotEqual(self.ws.compute_revision(), before)
        tasks.adopt_keyframe("keyframes", "shot-b", "start", start, first["id"])
        partial = tasks.create_ready("keyframes")
        self.assertEqual([item["clip_id"] for item in partial["created"]], ["shot-a"])
        snapshot = partial["created"][0]
        before = self.ws.compute_revision()
        tail = assets.add_candidate(end, originals[-1], select=False)
        tasks.adopt_keyframe("keyframes", "shot-b", "end", end, tail["id"])
        second_shot = tasks.create_ready("keyframes")["created"][0]
        self.assertEqual([ref["role"] for ref in second_shot["references"]], ["start_frame", "end_frame"])
        self.assertIn("尾帧", second_shot["agent_brief"])
        self.assertNotEqual(self.ws.compute_revision(), before)

        archive_a = self.ws.path(snapshot["directory"]) / "handoff.zip"
        archive_b = self.ws.path(second_shot["directory"]) / "handoff.zip"
        old_hashes = (hash_file(archive_a), hash_file(archive_b))
        new_frame = assets.add_candidate(start, originals[-1], select=True)
        self.assertEqual(tasks.create_ready("keyframes")["created"], [])
        tasks.adopt_keyframe("keyframes", "shot-a", "start", start, new_frame["id"])
        latest = tasks.create("keyframes", "shot-a")
        self.assertEqual(latest["id"], "t002")
        self.assertEqual(latest["references"][0]["candidate_id"], new_frame["id"])
        self.assertEqual(len(tasks.list_tasks("keyframes", "shot-b")), 1)
        self.assertEqual((hash_file(archive_a), hash_file(archive_b)), old_hashes)
        self.assertEqual(tasks.create_ready("keyframes")["created"], [])
        with zipfile.ZipFile(archive_a) as archive:
            self.assertEqual(set(archive.namelist()), {"task.json", "prompt.txt", "start.png"})
            self.assertEqual(archive.read("start.png"), (self.ws.path(snapshot["directory"]) / "start.png").read_bytes())

        mp4 = self.scratch / "test-motion.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=2", "-c:v", "libx264", mp4)
        returned = vm.add_clip_candidate("keyframes", "shot-a", mp4, task_id="t001", select=True)
        self.assertEqual(returned["task_id"], "t001")
        self.assertEqual(returned["alignment_references"]["start"]["candidate_id"], first["id"])
        self.assertEqual(returned["alignment_references"]["start"]["sha256"], first["normalized_sha256"])
        direct = vm.add_clip_candidate("keyframes", "shot-b", mp4, select=True)
        self.assertNotIn("task_id", direct)
        result = export_nle_pack(self.ws, "keyframes", build_roughcut=False)
        timeline_path = self.ws.path(result["export_dir"]) / "timeline.json"
        timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
        self.assertEqual([cut["task_id"] for cut in timeline["cuts"]], ["t001", None])


if __name__ == "__main__":
    unittest.main()
