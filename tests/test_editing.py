"""Cross-client regression tests using isolated projects and the public entry points."""

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from inkstage.assets import AssetManager
from inkstage.bridges.comfyui import asset_api_graph
from inkstage.fs import hash_file
from inkstage.mcp_server import MCPDispatcher
from inkstage.media import write_stage_png
from inkstage.server import InkstageHTTPServer
from inkstage.storyboard import StoryboardConflict, StoryboardManager
from inkstage.workspace import Workspace, WorkspaceConflict


class EditingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Workspace.init(Path(tmp.name) / "sample", canvas=(320, 180))
        self.sm = StoryboardManager(self.ws)
        self.mcp = MCPDispatcher(self.ws.root)

    def cli(self, *args):
        script = Path(__file__).resolve().parents[1] / "inkstage.py"
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(script), "-p", str(self.ws.root), *args, "--json"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )

    def test_cli_and_mcp_never_silently_replace_a_chapter(self):
        md = self.ws.root / "剧本.md"
        md.write_text("# 初雪\n## s01\n雪。", encoding="utf-8-sig")
        result = self.cli("scene", "import-md", md)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["chapter"]["id"], "chapter-01")
        args = {"markdown": "# 暮色\n## s01\n云。"}
        second = self.mcp.call_tool("inkstage_import_markdown_chapter", args)
        self.assertEqual(second["chapter"]["id"], "chapter-02")
        self.assertNotEqual(self.cli("scene", "import-md", md, "--id", "chapter-02").returncode, 0)
        self.assertEqual(self.sm.get_chapter("chapter-02")["title"], "暮色")
        with self.assertRaises(StoryboardConflict):
            self.mcp.call_tool("inkstage_import_markdown_chapter", dict(args, chapter_id="chapter-01"))
        self.assertEqual(self.sm.get_chapter("chapter-01")["title"], "初雪")
        self.assertEqual(self.cli("scene", "import-md", md, "--id", "chapter-02", "--replace").returncode, 0)
        self.assertEqual(self.sm.get_chapter("chapter-02")["title"], "初雪")

    def test_handoff_replacement_is_explicit_across_cli_and_mcp(self):
        AssetManager(self.ws).upsert_asset({"id": "cg"})
        args = ("asset", "handoff", "--name", "work")
        self.assertEqual(self.cli(*args).returncode, 0)
        self.assertNotEqual(self.cli(*args).returncode, 0)
        self.assertEqual(self.cli(*args, "--replace").returncode, 0)
        updated = self.mcp.call_tool("inkstage_build_handoff", {
            "batch_name": "work", "replace": True, "channel": "node",
        })
        self.assertEqual(updated["channel"], "node")
        self.assertEqual(updated["name"], "work")

    def test_parallel_editors_keep_distinct_changes(self):
        self.sm.upsert_chapter({"id": "first", "screens": [{"id": "s01"}]})
        edit = StoryboardManager(Workspace(self.ws.root))
        wait = threading.Barrier(2)

        def write(manager, key):
            wait.wait(timeout=10)
            manager.upsert_screen("first", {"id": "s01", key: key}, expected={key: ""})

        with ThreadPoolExecutor(2) as threads:
            futures = [threads.submit(write, manager, key) for manager, key in
                       [(self.sm, "speaker"), (edit, "text")]]
            for future in futures:
                future.result()
        screen = self.sm.get_chapter("first")["screens"][0]
        self.assertEqual((screen["speaker"], screen["text"]), ("speaker", "text"))
        with self.assertRaises(StoryboardConflict):
            edit.delete_screen("first", "s01", expected={"text": ""})

    def test_processes_allocate_distinct_automatic_ids(self):
        files = [self.ws.root / f"{i}.md" for i in range(4)]
        for title, p in zip("春夏秋冬", files):
            p.write_text(f"# {title}\n## s01\n{title}", encoding="utf-8")
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda p: self.cli("scene", "import-md", p), files))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({c["title"] for c in self.sm.list_chapters()}, set("春夏秋冬"))
        self.assertEqual(len(self.ws.reload()["chapter_order"]), 4)

    def test_markdown_preserves_portraits_notes_and_literal_dialogue(self):
        chapter = self.sm.upsert_chapter({
            "id": "portrait", "source_manuscript": "old.md", "summary": "序幕\n\n> 续篇",
            "screens": [
                {"speaker": "琴师", "speaker_portrait_id": "pianist", "overlay_ids": ["pose"],
                 "text": "第一行\n\n## 第二行\n> 继续\n- [原样 -> s01]", "voice": "audio/test.wav"},
                {"text": "时间：凌晨", "tension_note": "近景\n\n慢慢推远"}, {"text": "【不是人物】"},
            ],
        })
        path = self.sm.chapter_path("portrait")
        revision = hash_file(path)
        exported = self.sm.export_markdown("portrait")
        for invalid in ("# 空章", "# 多章\n## s\n# 重复"):
            with self.assertRaises(ValueError):
                self.sm.import_markdown(invalid, chapter_id="portrait", replace=True)
            self.assertEqual(hash_file(path), revision)
        restored = self.sm.import_markdown(exported, chapter_id="portrait", expected_revision=revision)
        self.assertEqual(restored["chapter"]["summary"], chapter["summary"])
        self.assertEqual(restored["chapter"]["screens"], chapter["screens"])
        self.assertEqual(restored["chapter"]["source_manuscript"], "old.md")
        self.ws.write_manuscript("old.md", "初稿")
        with self.assertRaises(WorkspaceConflict):
            self.ws.write_manuscript("old.md", "另一份")
        self.assertEqual(self.ws.read_manuscript("old.md"), "初稿")

    def test_manual_uploads_wait_for_selection_and_failed_batch_leaves_no_candidates(self):
        manager = AssetManager(self.ws)
        manager.upsert_asset({"id": "img"})
        path = write_stage_png(self.ws.path("inbox/test.png"), 320, 180)
        broken = self.ws.path("inbox/broken.png")
        broken.write_bytes(b"not an image")
        result = self.cli("asset", "import", "img", str(path), str(broken), "--select")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(manager.get_asset("img")["candidates"])
        result = self.cli("asset", "import", "img", str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(manager.get_asset("img")["selected_candidate_id"])
        manager.import_from_inbox("img", ["test.png"])
        self.mcp.call_tool("inkstage_import_candidate", {"asset_id": "img", "file_path": "inbox/test.png"})
        self.assertIsNone(manager.get_asset("img")["selected_candidate_id"])
        result = self.cli("asset", "import-inbox", "img", "test.png", "--select")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(manager.get_asset("img")["selected_candidate_id"], "c004")
        self.assertTrue(path.exists())
        with self.assertRaisesRegex(ValueError, "apply"):
            self.mcp.call_tool("inkstage_receive_numbered", {"manifest_path": "vn-project.json", "apply": "false"})

    def test_deleting_target_does_not_break_a_branch(self):
        self.sm.upsert_chapter({"id": "a", "screens": [
            {"id": "start", "choices": [{"text": "去天台", "jump": "roof"}]},
            {"id": "roof", "text": "夜风。"},
        ]})
        with self.assertRaisesRegex(StoryboardConflict, "start"):
            self.sm.delete_screen("a", "roof")
        self.assertEqual(len(self.sm.get_chapter("a")["screens"]), 2)
        self.sm.upsert_screen("a", {"id": "start", "choices": []})
        self.assertEqual(len(self.sm.delete_screen("a", "roof")["screens"]), 1)

    def test_directive_persistence_conflict_and_snapshot_invalidation(self):
        stale = Workspace(self.ws.root)
        tools = {"ffmpeg": True, "comfyui": {}, "blender": None}
        with patch.object(self.ws, "tools_report", return_value=tools), InkstageHTTPServer(("127.0.0.1", 0), self.ws) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()

            def request(obj=None, status=200):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    data = json.dumps(obj).encode() if obj is not None else None
                    conn.request("GET" if data is None else "POST", "/api/directive", data,
                                 {"X-Inkstage-Client": "inkstage", "Content-Type": "application/json"})
                    reply = conn.getresponse()
                    result = json.loads(reply.read())
                    self.assertEqual(reply.status, status, result)
                    return result
                finally:
                    conn.close()

            try:
                response = request({"instruction": "初雪", "flow_prefix": "画风 {instruction}"})
                self.assertEqual(response["state"]["global_directive"]["flow_command"], "画风 初雪")
                self.assertEqual(Workspace(self.ws.root).config["global_directive"]["instruction"], "初雪")
                self.assertIs(server.workbench_state(), server.workbench_state())
                self.mcp.call_tool("inkstage_set_global_directive", {"positive": "white", "instruction": "暮色"})
                self.assertEqual(request()["global_directive"]["instruction"], "暮色")
                request({"instruction": "覆盖", "expected_fields": {"instruction": "初雪"}}, 409)
                request({"negative": 3}, 422)
                request(["bad"], 422)
                stale.update_config({"title": "更新项目名"})
                self.assertEqual(self.cli("directive", "set", "--negative", "noise").returncode, 0)
                state = server.workbench_state()
                self.assertEqual(state["project"]["title"], "更新项目名")
                gd = state["global_directive"]
                self.assertEqual((gd["instruction"], gd["positive"], gd["negative"]), ("暮色", "white", "noise"))
                self.assertFalse(request({"clear": True})["global_directive"]["enabled"])
                self.assertIsNone(self.ws.reload()["global_directive"])
            finally:
                server.shutdown()
                worker.join()

    def test_comfyui_independent_channels_and_overrides(self):
        AssetManager(self.ws).upsert_asset({"id": "cg", "prompt_brief": "落叶"})
        self.ws.update_directive({"positive": "watercolor"})
        graph = asset_api_graph(self.ws, "cg", checkpoint="test.safetensors")
        self.assertNotIn("13", graph)
        self.assertIn("watermark", graph["3"]["inputs"]["text"])
        self.ws.update_directive({"negative": "noise"})
        graph = asset_api_graph(self.ws, "cg", checkpoint="test.safetensors")
        for key in ("12", "13"):
            self.assertEqual(graph[key]["class_type"], "ConditioningConcat")
        self.assertEqual(graph["6"]["inputs"]["positive"], ["12", 0])
        self.assertEqual(graph["6"]["inputs"]["negative"], ["13", 0])
        self.assertNotIn("watercolor", graph["2"]["inputs"]["text"])
        graph = asset_api_graph(self.ws, "cg", checkpoint="test.safetensors", positive="manual")
        self.assertNotIn("12", graph)
        self.assertEqual(graph["2"]["inputs"]["text"], "manual")
        self.assertIn("13", graph)
