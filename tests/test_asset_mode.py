"""First-run agreement, reference-only intake and native folder buttons."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkstage.assets import AssetManager
from inkstage.folders import open_folder
from inkstage.mcp_server import MCPDispatcher
from inkstage.production import prepare, prepare_project
from inkstage.prompts import PromptComposer
from inkstage.workspace import Workspace


class AssetModeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.story = "秋白戴着灰色围巾跑过街角。秋白：早上好。"

    def test_no_choice_no_writes(self):
        mcp = MCPDispatcher(self.root)
        args = dict(text=self.story, apply=True, pack=True)
        plan = mcp.call_tool("inkstage_prepare", args)
        self.assertEqual(plan["status"], "needs_asset_mode")
        self.assertFalse(plan["applied"] or plan["handoff"] or self.root.exists())
        with self.assertRaises(ValueError):
            prepare_project(self.root, **args, asset_mode="guess")
        ws = Workspace.init(self.root)
        ws.write_manuscript("story.md", self.story)
        before = ws.compute_revision()
        self.assertEqual(prepare(ws, apply=True)["status"], "needs_asset_mode")
        self.assertEqual(ws.compute_revision(), before)

    def test_author_receipt_without_character_or_prop_prompts(self):
        ws = Workspace.init(self.root)
        AssetManager(ws).upsert_asset(dict(id="pen", title="铅笔", kind="prop", prompt_brief="旧道具描述"))
        p = prepare(ws, asset_mode="author", text=self.story, apply=True, pack=True)
        self.assertEqual(p["status"], "supply")
        rows = json.loads(Path(p["handoff"]["intake_path"]).read_text(encoding="utf8"))["assets"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["input_mode"], "author")
            self.assertFalse(row["prompt"] or row["negative"])
            self.assertFalse(PromptComposer(ws).compose_for_asset(row["asset_id"])["detailed_prompt"])
        self.assertTrue(prepare(Workspace(self.root))["handoff"]["reused"])
        self.assertEqual(AssetManager(ws).get_asset("pen")["prompt_brief"], "旧道具描述")

    def test_assisted_turnaround_and_isolation(self):
        p = prepare_project(self.root, text=self.story, apply=True, asset_mode="agent")
        ws = Workspace(self.root)
        prompt = PromptComposer(ws).compose_for_asset(p["render"][0]["asset_id"])
        for cue in ("正面、侧面、背面", "中性站姿", "灰色围巾"):
            self.assertIn(cue, prompt["agent_brief"])
        self.assertNotIn("早上好", prompt["agent_brief"])
        self.assertNotIn("跑过街角", prompt["agent_brief"])
        self.assertEqual(prepare_project(self.root.parent/"other", text=self.story)["status"], "needs_asset_mode")

    def test_folder_targets(self):
        ws = Workspace.init(self.root)
        (ws.root / "exports" / "demo").mkdir()
        with patch("inkstage.folders.os.startfile", create=True) as win, patch("inkstage.folders.subprocess.Popen") as other:
            for kind, name in (("inbox", None), ("manuscript", None), ("batch", "demo")):
                open_folder(ws, kind, name)
            for kind, name in (("batch", "../"), ("batch", "missing"), ("other", None), ("inbox", "name")):
                with self.assertRaises(ValueError):
                    open_folder(ws, kind, name)
            self.assertEqual((win if sys.platform == "win32" else other).call_count, 3)
