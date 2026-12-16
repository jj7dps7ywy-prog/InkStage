"""Shot-level prompt, provisional artwork and independent handoff checks."""

import json
import tempfile
import unittest
from pathlib import Path

from inkstage.asset_intake import receive_numbered
from inkstage.assets import AssetManager
from inkstage.batch_handoff import export_render_handoff
from inkstage.fs import hash_file, read_json
from inkstage.handoff_store import check_handoff
from inkstage.exporters.renpy import export_renpy_kit
from inkstage.media import ffmpeg, probe, stream_info, write_stage_png
from inkstage.prompts import PromptComposer
from inkstage.storyboard import StoryboardManager
from inkstage.workbench import build_workbench_state
from inkstage.workspace import Workspace


class RenderHandoffTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Workspace.init(Path(tmp.name) / "demo", canvas=(320, 180))
        self.am = AssetManager(self.ws)
        self.am.upsert_asset({"id": "rain", "kind": "cg", "prompt_brief": "原长稿",
                              "render_brief": "雨停在门外。", "composition_note": "旧机位"})
        self.am.upsert_asset({"id": "look", "kind": "diff", "parent_asset_id": "rain",
                              "render_brief": "只让她抬眼。", "character_ids": ["cast"]})
        self.am.upsert_asset({"id": "cast", "kind": "character", "appearance": "人设整段"})
        self.ws.update_directive({"instruction": "不透明水彩", "positive": "gouache"})

    def image(self, name, color=(43, 41, 36)):
        return write_stage_png(self.ws.path(f"inbox/{name}.png"), 480, 270, bg_rgb=color)

    def test_shot_and_global_stay_separate(self):
        cp = PromptComposer(self.ws)
        shot = cp.compose_for_asset("rain")
        self.assertIn("雨停在门外", shot["shot_only_brief"])
        self.assertNotIn("不透明水彩", shot["shot_only_brief"])
        self.assertEqual(shot["agent_brief"].count("不透明水彩"), 1)
        self.assertNotIn("旧机位", shot["agent_brief"])
        self.assertNotIn("原长稿", shot["agent_brief"])
        self.assertNotIn("masterpiece", shot["detailed_prompt"])
        self.am.upsert_asset({"id": "rain", "render_brief": ""})
        self.assertIn("原长稿", cp.compose_for_asset("rain")["agent_brief"])

    def test_only_received_images_can_be_staged_and_retries_deduplicate(self):
        pack = export_render_handoff(self.ws, asset_ids=["rain", "cast"])
        image = self.image("rain")
        self.ws.path("inbox/cast.png").write_bytes(b"invalid")
        manifest = pack["intake_path"]
        self.assertFalse(receive_numbered(self.ws, manifest, apply=True)["ready"])
        self.assertFalse(self.am.get_asset("rain")["candidates"])
        for _ in range(2):
            result = receive_numbered(self.ws, manifest, candidates_only=True)
            self.assertEqual(result["candidates"], [{"asset_id": "rain", "candidate_id": "c001"}])
            self.assertFalse(result["adopted"])
            self.assertFalse(result["ready"])
            self.assertTrue(result["invalid"])
        self.assertIsNone(self.am.get_asset("rain")["selected_candidate_id"])
        self.assertEqual(len(self.am.get_asset("rain")["candidates"]), 1)
        self.assertTrue(image.is_file())
        with self.assertRaises(ValueError):
            receive_numbered(self.ws, manifest, apply=True, candidates_only=True)

    def test_trial_derivative_has_one_full_resolution_source_and_no_style_reset(self):
        master = self.image("rain")
        self.am.add_candidate("rain", master, select=False)
        self.am.add_candidate("cast", self.image("cast"), select=True)
        self.am.set_base_ref("look", master)
        pending = export_render_handoff(self.ws, section="diff")
        row = read_json(pending["intake_path"])["assets"][0]
        self.assertEqual(row["input_mode"], "waiting_parent")
        self.assertIsNone(row["reference"])
        self.assertFalse(list((Path(pending["page_path"]).parent / "refs").iterdir()))
        with self.assertRaises(ValueError):
            export_render_handoff(self.ws, section="diff", only_pending=True)
        with self.assertRaises(ValueError):
            export_render_handoff(self.ws, section="diff", trial_parents={"rain":"c999"})
        result = export_render_handoff(self.ws, section="diff", only_pending=True, trial_parents={"rain":"c001"})
        self.assertFalse(result["waiting_for"])
        check_handoff(self.ws, result["name"])
        page = Path(result["page_path"])
        data, _ = json.JSONDecoder().raw_decode(page.read_text(encoding="utf-8").split("const DATA = ", 1)[1])
        item = data["items"][0]
        self.assertEqual([r["role"] for r in item["references"]], ["parent_asset"])
        self.assertTrue(item["trial_parent"])
        self.assertEqual(hash_file(page.parent / item["references"][0]["local_path"]), hash_file(master))
        for field in ("conversational_prompt", "shot_only_prompt", "node_positive"):
            self.assertIn("抬眼", item[field])
            self.assertNotIn("水彩", item[field])
            self.assertNotIn("人设整段", item[field])
        self.image("look", (12, 72, 50))
        refused = receive_numbered(self.ws, result["intake_path"], apply=True)
        self.assertFalse(refused["adopted"])
        self.assertEqual(refused["candidate_only_ids"], ["look"])
        staged = receive_numbered(self.ws, result["intake_path"], candidates_only=True)
        self.assertEqual(staged["candidates"][0]["asset_id"], "look")
        self.assertIsNone(self.am.get_asset("look")["selected_candidate_id"])
        self.am.select_candidate("rain", "c001")
        approved = receive_numbered(self.ws, result["intake_path"], apply=True)
        self.assertEqual(approved["adopted"][0]["candidate_id"], "c001")

    def test_portrait_stays_separate_from_cast_and_preserves_vertical_alpha(self):
        self.am.add_candidate("cast", self.image("cast"), select=True)
        self.am.add_candidate("rain", self.image("rain"), select=True)
        self.am.upsert_asset({"id": "speaker", "kind": "portrait", "parent_asset_id": "cast",
                              "render_brief": "眉眼舒展，像要说话。"})
        sm = StoryboardManager(self.ws)
        sm.upsert_chapter({"id": "story", "screens": [
            {"id": "s1", "asset_id": "rain", "speaker": "苏澄", "text": "早。",
             "speaker_portrait_id": "speaker"},
        ]})
        tools = {"ffmpeg": True, "comfyui": {}, "blender": None}

        def screen():
            return build_workbench_state(self.ws, tools=tools)["chapters"][0]["screens"][0]

        self.assertIsNone(screen()["speaker_portrait_url"])
        self.assertEqual(screen()["missing_layers"], ["speaker"])
        order = export_render_handoff(self.ws, section="portrait", only_pending=True)
        data = read_json(order["intake_path"])["assets"][0]
        self.assertEqual(data["parent_asset_id"], "cast")
        self.assertIn("4:5", data["prompt"])
        self.assertNotIn("16:9", data["prompt"])
        self.assertIn("original.png", data["reference"])
        path = self.ws.path("inbox/speaker.png")
        ffmpeg("-f", "lavfi", "-i", "color=teal@0.5:s=240x300,format=rgba",
               "-frames:v", 1, "-update", 1, path)
        check = receive_numbered(self.ws, order["intake_path"], candidates_only=True)
        self.assertFalse(check["matched"][0]["aspect_padded"])
        self.assertIsNone(screen()["speaker_portrait_url"])
        self.am.select_candidate("speaker", "c001")
        self.assertIn("/speaker/candidates/c001/normalized.png", screen()["speaker_portrait_url"])
        self.assertEqual(self.am.get_asset("speaker")["candidates"][0]["size"], [1024, 1280])
        self.assertEqual(self.am.get_asset("cast")["candidates"][0]["size"], [320, 180])
        result = export_renpy_kit(self.ws, allow_fallback=False)
        folder = self.ws.path(result["export_dir"])
        image = read_json(folder / "scene.json")["chapters"][0]["screens"][0]["speaker_portrait"]
        stream = stream_info(probe(folder / image), "video")
        self.assertEqual((stream["width"], stream["height"], stream["pix_fmt"]), (320, 400, "rgba"))

    def test_mixed_return_never_approves_a_new_parent_with_an_old_child(self):
        self.am.add_candidate("rain", self.image("old"), select=True)
        self.image("rain", (45, 25, 50))
        self.image("look", (60, 70, 80))
        order = export_render_handoff(self.ws, asset_ids=["rain", "look"])
        report = receive_numbered(self.ws, order["intake_path"], apply=True)
        self.assertEqual(report["candidate_only_ids"], ["look"])
        self.assertFalse(report["adopted"])
        self.assertEqual(self.am.get_asset("rain")["selected_candidate_id"], "c001")
        self.assertIsNone(self.am.get_asset("look")["selected_candidate_id"])
