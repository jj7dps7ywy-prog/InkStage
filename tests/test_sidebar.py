"""Offline transport, user-mediated handover and stale editor regression tests."""
import io
import hashlib
import shutil
import subprocess
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkstage.cli import run_cli
from inkstage.desktop import serve_window
from inkstage.mcp_server import MCPDispatcher
from inkstage.ownership import Occupied, claim, editing, owner, release, window_claim, window_closed
from inkstage.projects import remember
from inkstage.sidebar import URI
from inkstage.workspace import Workspace


class SidebarTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        env = patch.dict(os.environ, {"INKSTAGE_HOME": str(folder / "library")})
        env.start()
        self.addCleanup(env.stop)
        self.ws = Workspace.init(folder / "A")
        self.other = Workspace.init(folder / "B")
        self.a = MCPDispatcher(panel=True)
        self.b = MCPDispatcher(panel=True)
        for ws in (self.ws, self.other):
            remember(ws)

    def choose(self, client, ws):
        return client.call_tool("inkstage_panel_action", {"action": "choose", "path": str(ws.root)})

    def test_picker_and_manifest(self):
        rpc = self.a.handle_rpc
        listing = rpc({"method": "tools/list", "id": 1})["result"]["tools"]
        self.assertIn({"type": "thread"}, listing[0]["_meta"]["openai/ui"]["entrypoints"])
        self.assertEqual(listing[1]["_meta"]["ui"]["visibility"], ["app"])
        self.assertIn("session_key", listing[2]["inputSchema"]["required"])
        self.assertIn("project_dir", MCPDispatcher().handle_rpc({"method": "tools/list", "id": 1})["result"]["tools"][0]["inputSchema"]["properties"])
        resource = rpc({"method": "resources/read", "params": {"uri": URI}, "id": 2})["result"]["contents"][0]
        self.assertIn("ui/initialize", resource["text"])
        self.assertIn("选择工作内容", resource["text"])
        self.assertFalse(owner(self.ws.root))
        with self.assertRaises(Occupied):
            self.a.call_tool("inkstage_prepare", {"project_dir": str(self.ws.root), "apply": True})
        self.assertEqual(len(self.a.panel.action({"action": "list"})["projects"]), 2)

    @unittest.skipUnless(shutil.which("node"), "Node.js unavailable")
    def test_notification_omits_id_before_any_tool_call(self):
        # Structured clone preserves undefined own properties. JSON round trips
        # in a simulated host would hide a malformed notification.
        page = self.a.handle_rpc({"method": "resources/read", "params": {"uri": URI}, "id": 1})["result"]["contents"][0]["text"]
        self.assertIn(hashlib.sha256(page.encode()).hexdigest()[:16], URI)
        script = page.split("<script>", 1)[1].split("</script>", 1)[0]
        host = """
const vm=require("node:vm"), assert=require("node:assert/strict");
const sent=[];
let onMessage;
const parent={postMessage(m){
 sent.push(structuredClone(m));
 if(m.method==="ui/initialize")queueMicrotask(()=>onMessage({source:parent,origin:"https://host.invalid",
   data:{jsonrpc:"2.0",id:m.id,result:{protocolVersion:"2026-01-26"}}}));
}};
vm.runInNewContext(require("fs").readFileSync(0,"utf8"), {
 parent,document:{querySelector(){return {}}},addEventListener(_,fn){onMessage=fn},
 setTimeout(){},clearTimeout(){},clearInterval(){}
});
setImmediate(()=>{
 assert.deepEqual(sent.map(m=>m.method),["ui/initialize","ui/notifications/initialized","tools/call"]);
 assert.deepEqual(sent[1],{jsonrpc:"2.0",method:"ui/notifications/initialized",params:{}});
 assert.equal(sent[2].params.arguments.action,"list");
 assert.equal(typeof sent[2].id,"number");
});
"""
        subprocess.run([shutil.which("node"), "-e", host], input=script.encode(), check=True, timeout=15)

    def test_user_keeps_or_replaces_exact_session(self):
        old = self.choose(self.a, self.ws)["key"]
        current = self.choose(self.b, self.ws)["conflict"]
        args = {"path": str(self.ws.root), "action": "resolve", "revision": current["revision"]}
        with patch("inkstage.sidebar.confirm_takeover", return_value=False):
            self.assertTrue(self.b.panel.action(args)["cancelled"])
        self.a.call_tool("inkstage_prepare", {"session_key": old, "asset_mode":"agent", "text": "星空。", "apply": True})
        with patch("inkstage.sidebar.confirm_takeover", return_value=True):
            new = self.b.panel.action(args)["key"]
            self.assertTrue(self.a.panel.action(args)["changed"])
        with self.assertRaises(Occupied):
            self.a.call_tool("inkstage_prepare", {"session_key": old, "text": "stale", "apply": True})
        self.a.panel.shutdown()
        refreshed = self.b.panel.action({"session_key": new, "action": "refresh"})
        self.assertEqual(refreshed["screens"], 1)
        self.assertEqual(self.b.panel.action({"session_key": new, "action": "check"})["revision"], refreshed["revision"])
        self.b.panel.shutdown()
        self.assertFalse(owner(self.ws.root))

    def test_different_books_shared_client_and_other_writers(self):
        a = self.choose(self.a, self.ws)["key"]
        self.assertIn("conflict", self.choose(self.a, self.ws))
        b = self.choose(self.a, self.other)["key"]
        self.a.call_tool("inkstage_prepare", {"session_key": b, "project_dir": str(self.ws.root),
                                               "asset_mode":"agent", "text": "海岸。", "apply": True})
        self.assertFalse(self.ws.list_manuscripts())
        self.assertTrue(self.other.list_manuscripts())
        with self.assertRaises(Occupied):
            run_cli(["-p", str(self.ws.root), "prepare", "--text", "no", "--apply"])
        with self.assertRaises(Occupied):
            MCPDispatcher(self.ws.root).call_tool("inkstage_upsert_asset", {"id": "test"})
        w = window_claim(self.ws.root, a)
        with self.assertRaises(Occupied):
            window_claim(self.ws.root, a)
        window_closed(self.ws.root, a, w)
        self.assertTrue(release(self.ws.root, a))
        with self.assertRaises(Occupied), editing(self.ws.root, a):
            self.fail("released keys cannot reopen an unowned project")

    def test_no_listener_or_comfy_probe_and_revocation(self):
        key = claim(self.ws.root, "client")["key"]
        req = {"path": "/api/state", "method": "GET", "length": 0, "headers": {}}
        def read():
            out = io.BytesIO()
            serve_window(self.ws, io.BytesIO(json.dumps(req).encode()+b"\n"), out, key)
            header, body = out.getvalue().split(b"\n", 1)
            return json.loads(header)["status"], json.loads(body) if body else None
        with patch("socket.socket", side_effect=AssertionError), patch("inkstage.bridges.comfyui.probe_comfyui", side_effect=AssertionError):
            status, data = read()
        self.assertEqual(status, 200)
        self.assertEqual(data["state"]["bridges"]["comfyui"]["mode"], "offline")
        release(self.ws.root, key)
        self.assertEqual(read()[0], 423)
