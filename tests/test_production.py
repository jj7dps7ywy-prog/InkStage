"""Portable first run, dependency resolution, safe re-entry and numbered intake."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from inkstage.assets import AssetManager
from inkstage.batch_handoff import export_render_handoff
from inkstage.cli import run_cli
from inkstage.asset_intake import receive_numbered
from inkstage.media import write_stage_png
from inkstage.mcp_server import MCPDispatcher
from inkstage.production import prepare_project, prepare
from inkstage.storyboard import StoryboardManager
from inkstage.workspace import Workspace, WorkspaceConflict


class ProductionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "new book"

    def test_isolated_first_run_and_resume(self):
        story = "# 海岛\n场景：码头\n渔船离岸。\n【舟舟】等等。\n差分：嘴角微微上扬。\n# 城市\n舟舟：我到了。"
        preview = prepare_project(self.root, asset_mode="agent", text=story)
        self.assertFalse(self.root.exists())
        self.assertEqual(preview["new_chapters"], 2)
        self.assertEqual(preview["new_assets"], 5)
        self.assertEqual([r["title"] for r in preview["render"]], ["舟舟"])
        self.assertEqual(len(preview["waiting"]), 4)
        result = prepare_project(self.root, asset_mode="agent", text=story, apply=True, pack=True, expected_revision=preview["revision"])
        self.assertEqual(result["outline"], preview["outline"])
        page = Path(result["handoff"]["page_path"])
        self.assertIn("舟舟", page.read_text(encoding="utf-8"))
        self.assertIn("blank-frame", page.read_text(encoding="utf-8"))
        before = page.stat().st_mtime_ns
        again = prepare_project(self.root, apply=True, pack=True)
        self.assertTrue(again["handoff"]["reused"])
        self.assertEqual(again["new_chapters"], 0)
        self.assertEqual(page.stat().st_mtime_ns, before)
        work = Workspace(self.root)
        am = AssetManager(work)
        cast = result["render"][0]["asset_id"]
        am.add_candidate(cast, write_stage_png(self.root / "art.png", 160, 90), select=False)
        pending = prepare(work)
        self.assertFalse(pending["render"])
        self.assertEqual(pending["decisions"][0]["type"], "choose")
        am.select_candidate(cast, "c001")
        later = prepare(work, apply=True, pack=True)
        self.assertEqual([r["kind"] for r in later["render"]], ["cg", "portrait", "cg"])
        self.assertEqual([r["kind"] for r in later["waiting"]], ["diff"])
        self.assertEqual(len(list(work.path("exports").iterdir())), 1)
        self.assertFalse(later["handoff"]["reused"])

    def test_natural_order_legacy_chapters_and_source_changes(self):
        folder = self.root / "manuscript"
        folder.mkdir(parents=True)
        (folder / "10.md").write_text("# 后\n天气很好。", encoding="utf-8")
        early = folder / "2.txt"
        early.write_text("第一章 出发\n阿夏说：“快走。”\n“好。”", encoding="utf-8-sig")
        prep = prepare_project(self.root, asset_mode="agent", apply=True)
        self.assertEqual([r["title"] for r in prep["chapters"]], ["第一章 出发", "后"])
        self.assertEqual(prep["outline"][0]["speaker"], "阿夏")
        self.assertEqual(prep["decisions"][0]["type"], "speaker")
        ws = Workspace(self.root)
        sm = StoryboardManager(ws)
        ch = sm.list_chapters()[0]
        sm.upsert_chapter(dict(id=ch["id"], title="保留手改"))
        early.write_text("新的开头", encoding="utf-8")
        newer = prepare(ws, apply=True)
        self.assertEqual(newer["new_chapters"], 0)
        self.assertEqual(newer["decisions"][0]["type"], "changed_source")
        self.assertEqual(sm.list_chapters()[0]["title"], "保留手改")
        with self.assertRaises(WorkspaceConflict):
            prepare(ws, apply=True, expected_revision=prep["revision"])
        with self.assertRaises(ValueError):
            prepare(ws, source="../test.txt")

    def test_tagged_branches_and_order(self):
        text = ("# Signal\n## s010 | asset: z-last | kind: cg | bgm: audio/a.wav\n"
                "Start\n- [Go -> s012]\n## s012 | asset: a-first | kind: diff\n> Color\nEnd")
        result = prepare_project(self.root, asset_mode="agent", text=text, apply=True)
        self.assertEqual(result["waiting"][0]["requires"], ["z-last"])
        ws = Workspace(self.root)
        scene = StoryboardManager(ws).list_chapters()[0]["screens"][0]
        self.assertEqual(scene["choices"][0]["jump"], "s012")
        self.assertEqual(scene["bgm"], "audio/a.wav")
        exported = export_render_handoff(ws, asset_ids=["a-first", "z-last"])
        self.assertEqual(exported["asset_ids"], ["z-last", "a-first"])
        self.assertEqual(exported["waiting_for"], {"a-first": "z-last"})

    def test_cross_host_and_cli_no_shared_story(self):
        mcp = MCPDispatcher(self.root)
        init = mcp.handle_rpc({"id": 1, "method": "initialize"})
        self.assertIn("inkstage_prepare", init["result"]["instructions"])
        self.assertEqual(mcp.call_tool("inkstage_prepare", {})["status"], "needs_story")
        self.assertFalse(self.root.exists())
        result = mcp.call_tool("inkstage_prepare", {"asset_mode":"agent", "text": "EXT. BEACH\nLia: Hello!", "apply": True})
        self.assertEqual(result["render"][0]["title"], "Lia")
        second = self.root.parent / "other"
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_cli(["-p", str(second), "prepare", "--asset-mode", "agent", "--text", "天空出现一座城。", "--apply", "--json"])
        self.assertNotIn("Lia", buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue())["render"][0]["kind"], "cg")
        with self.assertRaises(ValueError):
            mcp.call_tool("inkstage_prepare", {"apply": "false"})
        with self.assertRaises(ValueError):
            mcp.call_tool("inkstage_prepare", {"pack": True})

    def test_resume_surfaces_unreceived_auto_batch_in_bound_project(self):
        mcp = MCPDispatcher(self.root)
        with patch.dict("os.environ", {"INKSTAGE_PROJECT": str(self.root.parent / "different")}):
            plan = mcp.call_tool("inkstage_prepare", {"asset_mode":"agent", "text": "小院起风。", "apply": True, "pack": True})
            self.assertTrue((self.root / "vn-project.json").exists())
            asset_id = plan["render"][0]["asset_id"]
            write_stage_png(self.root / "inbox" / f"{asset_id}.png", 160, 90)
            resumed = mcp.call_tool("inkstage_prepare", {"apply": True, "pack": True})
            self.assertEqual(resumed["status"], "receive")
            self.assertIsNone(resumed["handoff"])
            self.assertEqual(resumed["incoming"]["manifest_path"], plan["handoff"]["intake_path"])
            mcp.call_tool("inkstage_receive_numbered", {"manifest_path": resumed["incoming"]["manifest_path"],
                                                       "candidates_only": True})
            self.assertEqual(mcp.call_tool("inkstage_prepare", {})["status"], "decide")

    def test_new_write_rolls_back(self):
        ws = Workspace.init(self.root)
        with patch.object(ws, "update_config", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            prepare(ws, asset_mode="agent", text="海风起了。", apply=True)
        for folder in ("scenes", "assets", "manuscript"):
            self.assertFalse(list(ws.path(folder).iterdir()))

    def test_story_context_inline_speech_and_long_prose(self):
        text = "清晨，阿蕊戴着灰色围巾。阿蕊低声说：“走吧。”她先出了门。次日，起了大风。" + "树枝摇曳。" * 152
        result = prepare_project(self.root, asset_mode="agent", text=text, apply=True)
        chapter = StoryboardManager(Workspace(self.root)).list_chapters()[0]
        self.assertEqual(chapter["screens"][1]["speaker"], "阿蕊")
        self.assertEqual(chapter["screens"][2]["text"], "她先出了门。")
        self.assertNotEqual(chapter["screens"][2]["asset_id"], chapter["screens"][3]["asset_id"])
        self.assertEqual("".join(s["text"] for s in chapter["screens"]).count("树枝摇曳。"), 152)
        cast = AssetManager(Workspace(self.root)).get_asset(result["render"][0]["asset_id"])
        self.assertIn("灰色围巾", cast["render_brief"])

    def test_isolation_of_unlinked_or_incomplete_sources(self):
        ws = Workspace.init(self.root)
        sm = StoryboardManager(ws)
        sm.upsert_chapter({"id": "original", "screens": [{"text": "keep me"}]})
        ws.write_manuscript("fresh.md", "# 新篇\n猫跑开了。")
        self.assertEqual(prepare(ws, asset_mode="agent", apply=True)["decisions"][0]["type"], "unlinked")
        self.assertEqual(prepare(ws, asset_mode="agent", source="fresh.md", apply=True)["new_chapters"], 1)
        self.assertEqual(sm.list_chapters()[0]["screens"][0]["text"], "keep me")
        old = ws.compute_revision()
        broken = prepare(ws, text="丢失的序言\n## s001 | asset: abc\n正文", apply=True)
        self.assertEqual(broken["new_chapters"], 0)
        self.assertEqual(broken["decisions"][0]["type"], "source")
        self.assertEqual(ws.compute_revision(), old)

    def test_variants_receive_only_and_retry(self):
        ws = Workspace.init(self.root, canvas=(160, 90))
        am = AssetManager(ws)
        am.upsert_asset({"id": "harbor"})
        manifest = export_render_handoff(ws)["intake_path"]
        for i, label in enumerate(["中", "远"]):
            write_stage_png(ws.path(f"inbox/harbor（{label}）.png"), 160, 90, bg_rgb=(i*80,30,80))
        report = receive_numbered(ws, manifest, apply=True)
        self.assertEqual(report["candidate_only_ids"], ["harbor"])
        self.assertFalse(report["adopted"])
        for _ in range(2):
            result = receive_numbered(ws, manifest, candidates_only=True)
            self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(len(am.get_asset("harbor")["candidates"]), 2)
        self.assertIsNone(am.get_asset("harbor")["selected_candidate_id"])
