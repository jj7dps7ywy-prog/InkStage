"""Regression cases for the shared manuscript-to-handoff workflow."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkstage.asset_intake import index_returns, receive_numbered
from inkstage.assets import AssetManager
from inkstage.fs import hash_file
from inkstage.media import write_stage_png
from inkstage.production import prepare, prepare_project
from inkstage.storyboard import StoryboardManager
from inkstage.workspace import Workspace, WorkspaceConflict


class AutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "book"

    def test_nested_markdown_and_quoted_dialogue_keep_original_beats(self):
        text = ("# 夜车\n## 第一章 站台\n场景：车站\n阿秋（轻声）：“还有雨。次日，车会来吗？”她看了眼钟。"
                "次日，晴。\n## Chapter 2 Exit\nLia: \"Hello.\" The gate opened.\n"
                "【阿秋】「到了。」他放下箱子。")
        plan = prepare_project(self.root, asset_mode="agent", text=text)
        self.assertFalse(self.root.exists())
        self.assertEqual([c["title"] for c in plan["chapters"]], ["第一章 站台", "Chapter 2 Exit"])
        saved = prepare_project(self.root, asset_mode="agent", text=text, apply=True, expected_revision=plan["revision"])
        self.assertEqual(saved["outline"], plan["outline"])
        first, second = StoryboardManager(Workspace(self.root)).list_chapters()
        a,b,c = first["screens"]
        self.assertEqual((a["speaker"], a["text"], a["tension_note"]), ("阿秋", "“还有雨。次日，车会来吗？”", "轻声"))
        self.assertEqual((b["speaker"],b["text"]), ("","她看了眼钟。"))
        self.assertEqual(a["asset_id"], b["asset_id"])
        self.assertNotEqual(c["asset_id"], b["asset_id"])
        self.assertEqual([s["speaker"] for s in second["screens"]], ["Lia", "", "阿秋", ""])
        self.assertEqual(second["screens"][2]["speaker_portrait_id"], a["speaker_portrait_id"])

    def test_duplicate_sources_and_bad_encoding_do_not_stop_remaining_script(self):
        folder = self.root / "manuscript"
        folder.mkdir(parents=True)
        (folder / "1.txt").write_bytes(b"\x81\xff")
        for name in ("2.txt", "2-copy.md"):
            (folder / name).write_text("窗外下雪了。", encoding="utf8")
        plan = prepare_project(self.root, asset_mode="agent", apply=True)
        self.assertEqual(plan["new_chapters"], 1)
        self.assertIn("1.txt", plan["decisions"][0]["title"])
        self.assertEqual(prepare_project(self.root)["new_chapters"], 0)
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            prepare_project(self.root, source="1.txt")

    def test_long_paragraph_and_direction_after_narration(self):
        from inkstage.story_draft import beats
        paragraph = ("昼" * 87 + "……”") * 800
        self.assertEqual("".join(beats(paragraph)), paragraph)
        plan = prepare_project(self.root, asset_mode="agent", text="她停下来。小鹿（小声）：“有人吗？”")
        self.assertEqual([row["speaker"] for row in plan["outline"]], ["", "小鹿"])

    def test_jump_in_another_chapter_is_not_a_local_target(self):
        plan = prepare_project(self.root, asset_mode="agent", text=(
            "# 船上\n## s001a\n开门\n- [上岸 -> s002]\n# 码头\n## s002\n细雨。"))
        self.assertEqual([d["type"] for d in plan["decisions"]], ["jump"])
        self.assertEqual(plan["decisions"][0]["screen_id"], "s001a")

    def test_manual_batch_conflict_is_reported_before_saving_new_story(self):
        from inkstage.batch_handoff import export_render_handoff
        ws = Workspace.init(self.root)
        AssetManager(ws).upsert_asset({"id": "ship"})
        result = export_render_handoff(ws, batch_name="production-ready")
        before = hash_file(result["intake_path"])
        with self.assertRaises(WorkspaceConflict):
            prepare(ws, asset_mode="agent", text="落日。", apply=True, pack=True)
        self.assertEqual(hash_file(result["intake_path"]), before)
        self.assertFalse(StoryboardManager(ws).list_chapters())
        self.assertFalse(ws.list_manuscripts())

    def test_manual_replacement_cannot_take_over_live_automatic_batch(self):
        from inkstage.batch_handoff import export_render_handoff
        from inkstage.handoff_store import check_handoff
        ws = Workspace.init(self.root)
        plan = prepare(ws, asset_mode="agent", text="月亮升起。", apply=True, pack=True)
        batch = plan["handoff"]["name"]
        old = check_handoff(ws, batch)
        with self.assertRaisesRegex(WorkspaceConflict, "自动编排"):
            export_render_handoff(ws, batch_name=batch, replace=True, expected_revision=old["handoff_revision"])
        self.assertEqual(check_handoff(ws, batch), old)
        self.assertTrue(prepare(ws)["handoff"]["reused"])
        changed = prepare(ws, asset_mode="agent", text="街灯亮了。", apply=True, pack=True)
        self.assertFalse(changed["handoff"]["reused"])
        self.assertEqual(changed["handoff"]["asset_count"], 2)

    def test_notes_are_indexed_once_and_live_composer_keeps_observing_changes(self):
        from inkstage.prompts import PromptComposer
        ws = Workspace.init(self.root)
        class Counted(list):
            passes = 0
            def __iter__(self):
                self.passes += 1
                return super().__iter__()
        rows = Counted([dict(asset_id="road", tension_note=" 树影 "),
                        dict(asset_id="road", tension_note="树影"),
                        dict(asset_id="road", tension_note="灯光"),
                        dict(asset_id="sky", tension_note="闪电")])
        chapters = [{"screens": rows}]
        composer = PromptComposer(ws, inventory=dict(chapters=chapters, videos=[], assets=[]))
        self.assertEqual(composer._find_screen_tensions("road"), ["树影", "灯光"])
        self.assertEqual(composer._find_screen_tensions("sky"), ["闪电"])
        self.assertEqual(rows.passes, 1)
        live = PromptComposer(ws)
        with patch.object(live.story_mgr, "list_chapters", return_value=chapters):
            self.assertEqual(live._find_screen_tensions("sky"), ["闪电"])
            rows[-1]["tension_note"] = "晚霞"
            self.assertEqual(live._find_screen_tensions("sky"), ["晚霞"])

    def test_preview_cache_uses_file_bytes_and_writes_probe_again(self):
        from inkstage.media import inspect_visual
        ws = Workspace.init(self.root, canvas=(160,90))
        plan = prepare(ws, asset_mode="agent", text="风停。", apply=True, pack=True)
        aid = plan["render"][0]["asset_id"]
        intake = plan["handoff"]["intake_path"]
        file = write_stage_png(ws.path(f"inbox/{aid}.png"),160,90)
        cache = {}
        with patch("inkstage.asset_intake.inspect_visual", wraps=inspect_visual) as probe:
            first = receive_numbered(ws, intake, preview_cache=cache)
            self.assertEqual(first, receive_numbered(ws, intake, preview_cache=cache))
            self.assertEqual(probe.call_count, 1)
            write_stage_png(file,160,90,bg_rgb=(1,2,3))
            receive_numbered(ws, intake, preview_cache=cache)
            self.assertEqual(probe.call_count, 2)
            file.with_name(aid + "（另存）.png").write_bytes(file.read_bytes())
            result = receive_numbered(ws, intake, preview_cache=cache, candidates_only=True)
            self.assertEqual(probe.call_count, 3)
        self.assertEqual(len(result["matched"]), 2)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertIsNone(AssetManager(ws).get_asset(aid)["selected_candidate_id"])

    def test_numbered_manuscripts_and_nested_audio_updates(self):
        ws = Workspace.init(self.root)
        for name in ("10.md","2.md"):
            ws.write_manuscript(name, "\ufeff正文")
        self.assertEqual([m["name"] for m in ws.list_manuscripts()], ["2.md","10.md"])
        self.assertEqual(ws.read_manuscript("2.md"), "正文")
        folder = ws.root / "audio" / "chapter" / "ambience"
        folder.mkdir(parents=True)
        before = ws.compute_revision()
        (folder / ".draft.ogg").write_bytes(b"hidden")
        self.assertEqual(ws.compute_revision(), before)
        (folder / "rain.ogg").write_bytes(b"track")
        self.assertNotEqual(ws.compute_revision(), before)

    def test_ambiguous_cast_and_portraits_do_not_spawn_replacements(self):
        ws = Workspace.init(self.root)
        assets = AssetManager(ws)
        for key, title in [("old","时雨"),("new","时雨"),("friend","小山")]:
            assets.upsert_asset(dict(id=key, title=title, kind="character"))
        for key in ("summer","winter"):
            assets.upsert_asset(dict(id=key, kind="portrait", parent_asset_id="friend"))
        plan = prepare(ws, asset_mode="agent", text="时雨：出发。\n小山：好。", apply=True)
        self.assertEqual(plan["new_assets"], 1)
        self.assertEqual([d["screen_id"] for d in plan["decisions"]], ["s001","s002"])
        self.assertEqual(prepare(ws)["decisions"], plan["decisions"])

    def test_auto_pack_reopens_without_republish_and_recognizes_later_variant(self):
        ws = Workspace.init(self.root, canvas=(160,90))
        plan = prepare(ws, asset_mode="agent", text="海风。", apply=True, pack=True)
        aid = plan["render"][0]["asset_id"]
        old = Path(plan["handoff"]["page_path"])
        first = old.stat().st_mtime_ns
        reopened = prepare(ws)
        self.assertTrue(reopened["handoff"]["reused"])
        self.assertEqual(old.stat().st_mtime_ns, first)
        file = write_stage_png(ws.path(f"inbox/{aid}.png"),160,90)
        receipt = prepare(ws)["incoming"]
        receive_numbered(ws, receipt["manifest_path"], candidates_only=True)
        self.assertIsNone(prepare(ws)["incoming"])
        variant = write_stage_png(ws.path(f"inbox/{aid}（版本2）.png"),160,90,bg_rgb=(23,67,108))
        new = prepare(ws,apply=True,pack=True)
        self.assertEqual(new["status"], "receive")
        self.assertEqual(new["incoming"]["files"], [variant.name])
        self.assertTrue(file.is_file())
        self.assertEqual(old.stat().st_mtime_ns, first)
        receive_numbered(ws, receipt["manifest_path"], candidates_only=True)
        self.assertIsNone(prepare(ws)["incoming"])
        asset = AssetManager(ws).get_asset(aid)
        self.assertEqual(len(asset["candidates"]),2)
        self.assertIsNone(asset["selected_candidate_id"])

    def test_preview_replaced_after_check_requires_new_review(self):
        ws = Workspace.init(self.root, canvas=(160,90))
        plan = prepare(ws, asset_mode="agent", text="夜班。", apply=True, pack=True)
        aid = plan["render"][0]["asset_id"]
        intake = plan["handoff"]["intake_path"]
        file = write_stage_png(ws.path(f"inbox/{aid}.png"),160,90)
        pins = [[aid,file.name,hash_file(file)]]
        write_stage_png(file,160,90,bg_rgb=(5,110,33))
        with self.assertRaises(WorkspaceConflict):
            receive_numbered(ws, intake, apply=True, expected_matches=pins)
        self.assertFalse(AssetManager(ws).get_asset(aid)["candidates"])
        report = receive_numbered(ws, intake, candidates_only=True, expected_matches=[[aid,file.name,hash_file(file)]])
        self.assertEqual(len(report["candidates"]), 1)

    def test_numeric_ids_are_not_copies_and_identical_files_are_probed_once(self):
        paths = [Path(name) for name in ("lamp.png", "lamp-2.png", "lamp（侧）.png", "lamp（侧）（版本2）.jpg", "lamp (1).png")]
        indexed = index_returns(paths, ["lamp", "lamp-2"])
        self.assertEqual(indexed["lamp"], ([paths[0]], [paths[-1]], paths[2:4]))
        self.assertEqual(indexed["lamp-2"], ([paths[1]], [], []))
        ws = Workspace.init(self.root,canvas=(160,90))
        plan = prepare(ws,asset_mode="agent",text="山路。",apply=True,pack=True)
        aid = plan["render"][0]["asset_id"]
        for name in ("中","远"):
            write_stage_png(ws.path(f"inbox/{aid}（{name}）.png"),160,90)
        with patch("inkstage.asset_intake.inspect_visual",return_value={"image_suffixes":[".png"],"width":160,"height":90}) as probe:
            report = receive_numbered(ws,plan["handoff"]["intake_path"])
        probe.assert_called_once()
        self.assertEqual(len(report["matched"]), 2)
        self.assertFalse(report["ready"])
