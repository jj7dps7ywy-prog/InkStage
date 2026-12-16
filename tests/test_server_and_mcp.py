"""Integration tests for the HTTP workbench REST API and dual-framing stdio MCP server."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from inkstage.demo import populate_demo_workspace
from inkstage.fs import safe_rmtree
from inkstage.mcp_server import MCPDispatcher, read_mcp_message, write_mcp_message
from inkstage.media import write_stage_png
from inkstage.server import InkstageHTTPServer
from inkstage.storyboard import StoryboardManager
from inkstage.workspace import Workspace


class ServerAndMCPTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-api-"))
        self.ws = Workspace.init(self.scratch / "api-vn", title="接口测试工程", canvas=(640, 360))
        populate_demo_workspace(self.ws)

    def tearDown(self) -> None:
        safe_rmtree(self.scratch)

    def test_http_rest_api_hot_sync_and_security(self) -> None:
        with InkstageHTTPServer(("127.0.0.1", 0), self.ws) as httpd:
            port = httpd.server_port
            origin = f"http://127.0.0.1:{port}"
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            try:
                def req(method: str, path: str, body: bytes | None = None, headers: dict | None = None, expected: int = 200) -> bytes:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                    try:
                        conn.request(method, path, body, headers or {})
                        resp = conn.getresponse()
                        data = resp.read()
                        self.assertEqual(resp.status, expected, (path, resp.status, data[:500]))
                        return data
                    finally:
                        conn.close()

                # Index, static web assets & initial state
                html = req("GET", "/").decode("utf-8")
                self.assertIn("Inkstage", html)
                self.assertIn("app.css", html)
                self.assertIn("theme-ios.css", html)
                self.assertIn(".topbar", req("GET", "/web/app.css").decode("utf-8"))
                self.assertIn('data-theme="ios"', req("GET", "/web/theme-ios.css").decode("utf-8"))
                self.assertIn("renderGallery", req("GET", "/web/app.js").decode("utf-8"))
                self.assertIn("buildAbStageMarkup", req("GET", "/web/cg_inspector.js").decode("utf-8"))
                self.assertIn("syncSidebarLiquidPill", req("GET", "/web/liquid_motion.js").decode("utf-8"))
                rev_a = json.loads(req("GET", "/api/revision"))["revision"]
                state = json.loads(req("GET", "/api/state"))["state"]
                self.assertEqual(state["project"]["title"], "接口测试工程")

                # Security: cross-origin POST blocked (403) & traversal blocked (404)
                req(
                    "POST", "/api/assets",
                    json.dumps({"id": "bad"}).encode(),
                    {"Origin": "https://evil.example", "Content-Type": "application/json"},
                    expected=403,
                )
                req("GET", "/media/../../outside.txt", expected=404)

                # Range streaming on WAV audio
                wav_bytes = self.ws.path("audio/piano_chord.wav").read_bytes()
                partial = req("GET", "/media/audio/piano_chord.wav", headers={"Range": "bytes=4-19"}, expected=206)
                self.assertEqual(partial, wav_bytes[4:20])

                # Binary candidate upload + revision change verification
                img_file = write_stage_png(self.scratch / "upload.png", 640, 360)
                meta = json.dumps({"filename": "upload.png", "note": "HTTP 直传测试", "select": True}).encode("utf-8")
                up_res = json.loads(req(
                    "POST",
                    "/api/assets/cg-linxi-turnback/candidates?include_state=0",
                    meta + b"\n" + img_file.read_bytes(),
                    {"Origin": origin, "Content-Type": "application/octet-stream"},
                ))
                self.assertTrue(up_res["ok"])
                self.assertEqual(up_res["candidate"]["id"], "c003")
                self.assertNotIn("state", up_res)

                rev_b = json.loads(req("GET", "/api/revision"))["revision"]
                self.assertNotEqual(rev_a, rev_b)

                headers = {"Origin": origin, "Content-Type": "application/json"}
                chapter_url = "/api/chapters/chapter-01"
                markdown = json.loads(req("GET", chapter_url + "/markdown"))
                storyboard = StoryboardManager(self.ws)
                initial = storyboard.get_chapter("chapter-01")["screens"][0]
                storyboard.upsert_screen("chapter-01", {"id": initial["id"], "speaker": "外部写入"})
                saved = json.loads(req("POST", chapter_url + "/screens", json.dumps({
                    "id": initial["id"], "text": "仅更新本地编辑的字段",
                    "expected_fields": {"text": initial["text"]},
                }).encode(), headers))
                self.assertEqual(saved["chapter"]["screens"][0]["speaker"], "外部写入")
                req("POST", chapter_url + "/screens", json.dumps({
                    "id": initial["id"], "text": "过时草稿",
                    "expected_fields": {"text": initial["text"]},
                }).encode(), headers, expected=409)
                req("POST", "/api/chapters", json.dumps({
                    "id": "chapter-01", "markdown": markdown["markdown"],
                    "expected_revision": markdown["revision"],
                }).encode(), headers, expected=409)
                self.assertEqual(storyboard.get_chapter("chapter-01")["screens"][0]["text"], "仅更新本地编辑的字段")

                graph = json.loads(req("POST", "/api/assets/cg-linxi-turnback/comfyui-graph?include_state=0",
                                       b'{"checkpoint":"demo.safetensors","input_image":"ref.png","seed":7}',
                                       headers))["graph"]
                self.assertEqual(graph["4"]["inputs"]["image"], "ref.png")
                self.assertEqual(graph["6"]["inputs"]["seed"], 7)

                # Batch render handoff export + numbered intake preflight via REST API
                ho_res = json.loads(req(
                    "POST",
                    "/api/export/handoff",
                    json.dumps({"asset_ids": ["cg-linxi-turnback"], "name": "web-ho-01"}).encode("utf-8"),
                    {"Origin": origin, "Content-Type": "application/json"},
                ))
                self.assertTrue(ho_res["ok"])
                self.assertEqual(ho_res["export"]["kind"], "handoff")
                intake_chk = json.loads(req(
                    "POST",
                    "/api/intake/numbered",
                    json.dumps({"manifest_path": "exports/web-ho-01/intake.json", "apply": False}).encode("utf-8"),
                    {"Origin": origin, "Content-Type": "application/json"},
                ))
                self.assertFalse(intake_chk["report"]["ready"])
                self.assertEqual(intake_chk["report"]["missing"], ["cg-linxi-turnback.png"])

                # Prop asset kind & slow-transition interlude roundtrip
                prop_res = json.loads(req(
                    "POST",
                    "/api/assets",
                    json.dumps({"id": "prop-demo-key", "kind": "prop", "title": "旧铜钥匙"}).encode("utf-8"),
                    headers,
                ))
                self.assertEqual(prop_res["asset"]["kind"], "prop")
                interlude_res = json.loads(req(
                    "POST",
                    chapter_url + "/screens",
                    json.dumps({
                        "id": "s099",
                        "create": True,
                        "asset_id": None,
                        "speaker": "林汐",
                        "speaker_portrait_id": "char-linxi",
                        "text": "多年以后｜琴房",
                        "transition": "fade_black",
                    }).encode("utf-8"),
                    headers,
                ))
                self.assertTrue(interlude_res["ok"])
                self.assertEqual(interlude_res["chapter"]["screens"][-1]["speaker_portrait_id"], "char-linxi")

                # Ren'Py export via REST API
                exp_res = json.loads(req(
                    "POST",
                    "/api/export/renpy",
                    json.dumps({"name": "web-renpy-01", "managed": True}).encode("utf-8"),
                    {"Origin": origin, "Content-Type": "application/json"},
                ))
                self.assertTrue(exp_res["ok"])
                self.assertEqual(exp_res["export"]["managed_game_dir"], "inkstage_generated")
                self.assertEqual(exp_res["state"]["exports"][0]["name"], "web-renpy-01")
                rpy_text = (self.ws.root / "exports/web-renpy-01/game/inkstage_generated/ink_api_vn.rpy").read_text(encoding="utf-8")
                self.assertIn("define ink_fade_black = Fade(", rpy_text)
                self.assertIn("window hide", rpy_text)
                self.assertIn("scene black", rpy_text)
                self.assertIn("window show", rpy_text)
                self.assertNotIn("chapter-01:s099", exp_res["export"]["fallback_screens"])
                scene_data = json.loads((self.ws.root / "exports/web-renpy-01/scene.json").read_text(encoding="utf-8"))
                self.assertEqual(scene_data["chapters"][0]["screens"][-1]["speaker_portrait_id"], "char-linxi")
            finally:
                httpd.shutdown()
                worker.join()

    def test_mcp_dispatcher_and_dual_framing(self) -> None:
        dispatcher = MCPDispatcher(self.ws.root)

        # 1. Test both NDJSON and Content-Length wire framing
        for mode in ("ndjson", "header"):
            buf = io.BytesIO()
            req_msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
            write_mcp_message(buf, req_msg, mode)
            buf.seek(0)
            decoded, detected = read_mcp_message(buf)
            self.assertEqual(detected, mode)
            reply = dispatcher.handle_rpc(decoded)
            self.assertEqual(reply["result"]["serverInfo"]["name"], "inkstage")
            self.assertEqual(reply["result"]["protocolVersion"], "2024-11-05")

        unsupported = dispatcher.handle_rpc({"jsonrpc": "2.0", "id": 9, "method": "initialize",
                                             "params": {"protocolVersion": "2099-01-01"}})
        self.assertEqual(unsupported["result"]["protocolVersion"], "2025-11-25")

        # 2. Tools list & tool invocations
        tools_reply = dispatcher.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in tools_reply["result"]["tools"]}
        self.assertIn("inkstage_compose_prompt", tool_names)
        self.assertIn("inkstage_import_markdown_chapter", tool_names)
        self.assertIn("inkstage_build_handoff", tool_names)
        self.assertIn("inkstage_receive_numbered", tool_names)
        self.assertIn("inkstage_comfyui_graph", tool_names)
        self.assertIn("inkstage_pv_keyframe", tool_names)
        self.assertIn("inkstage_pv_task", tool_names)

        # Call newly aligned MCP tools: build handoff + comfyui graph + pv keyframe/task
        ho_call = dispatcher.handle_rpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "inkstage_build_handoff",
                "arguments": {"asset_ids": ["cg-linxi-turnback"], "batch_name": "mcp-ho"},
            },
        })
        self.assertFalse(ho_call["result"]["isError"])
        ho_out = json.loads(ho_call["result"]["content"][0]["text"])
        self.assertEqual(ho_out["name"], "mcp-ho")

        comfy_call = dispatcher.handle_rpc({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "inkstage_comfyui_graph",
                "arguments": {"asset_id": "cg-linxi-turnback", "checkpoint": "demo.safetensors", "seed": 11},
            },
        })
        self.assertFalse(comfy_call["result"]["isError"])
        self.assertEqual(json.loads(comfy_call["result"]["content"][0]["text"])["graph"]["6"]["inputs"]["seed"], 11)

        call_reply = dispatcher.handle_rpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "inkstage_compose_prompt",
                "arguments": {"asset_id": "cg-linxi-turnback"},
            },
        })
        self.assertFalse(call_reply["result"]["isError"])
        prompt_data = json.loads(call_reply["result"]["content"][0]["text"])
        self.assertIn("林汐", prompt_data["agent_brief"])


if __name__ == "__main__":
    unittest.main()
