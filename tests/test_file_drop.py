"""Exercise browser upload framing against a fresh, unrelated workbench."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from inkstage.fs import hash_file
from inkstage.media import write_stage_png
from inkstage.server import InkstageHTTPServer
from inkstage.workspace import Workspace


class DropTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ws = Workspace.init(self.tmp / "book")
        self.server = InkstageHTTPServer(("127.0.0.1", 0), self.ws)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def post(self, payload, data=None, expected=200):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        try:
            route = "/api/prepare" if data is None else "/api/drop"
            body = json.dumps(payload).encode()
            if data is not None:
                body += b"\n" + data
            conn.request("POST", route + "?include_state=0", body, {
                "X-Inkstage-Client": "inkstage",
                "Content-Type": "application/json" if data is None else "application/octet-stream",
            })
            resp = conn.getresponse()
            msg = resp.read()
            self.assertEqual(resp.status, expected, msg)
            return json.loads(msg)
        finally:
            conn.close()

    def test_text_conflict_types_and_revision(self):
        story = self.tmp / "story.txt"
        story.write_bytes("友人从雪里来。".encode("utf-8-sig"))
        before = self.ws.compute_revision()
        meta = {"filename": story.name, "target": "manuscript"}
        self.assertTrue(self.post(meta, story.read_bytes())["file"]["copied"])
        self.assertNotEqual(before, self.ws.compute_revision())
        self.assertFalse(self.post(meta, story.read_bytes())["file"]["copied"])
        self.post(meta, b"other version", 409)
        self.post(meta, b"\0\1\0", 422)
        self.post(dict(meta, filename="../unsafe.md"), b"test", 422)
        self.post(dict(meta, filename="image.jpg"), b"text", 422)
        self.post(dict(meta, target="inbox"), story.read_bytes(), 422)
        self.post({"filename": "fake.png", "target": "inbox"}, b"not an image", 422)
        self.assertFalse(list(self.ws.root.glob(".upload-*")))
        self.assertEqual(story.read_bytes(), self.ws.path("manuscript/story.txt").read_bytes())
        self.assertEqual(self.post({"asset_mode":"agent"})["production"]["new_chapters"], 1)

    def test_per_task_copy_checks_real_format_and_stale_manifest(self):
        plan = self.post({"asset_mode":"agent", "text": "A lighthouse at dusk.", "apply": True, "pack": True})["production"]
        pack = plan["handoff"]
        aid = plan["render"][0]["asset_id"]
        meta = dict(filename="desktop.jpg", target="handoff", batch=pack["name"], asset_id=aid,
                    intake_sha256=hash_file(pack["intake_path"]))
        picture = write_stage_png(self.tmp / "a.png", 32, 18)
        other = write_stage_png(self.tmp / "b.png", 32, 18, bg_rgb=(255, 48, 44))
        self.post(dict(meta, intake_sha256="stale"), picture.read_bytes(), 409)
        self.post(dict(meta, asset_id="other"), picture.read_bytes(), 409)
        self.assertFalse(self.ws.scan_inbox())
        self.assertEqual(self.post(meta, picture.read_bytes())["file"]["name"], aid + ".png")
        self.assertEqual(self.post(meta, other.read_bytes())["file"]["name"], aid + "（版本2）.png")
        self.assertFalse(self.post(meta, other.read_bytes())["file"]["copied"])
        self.assertEqual(picture.read_bytes(), self.ws.path("inbox/" + aid + ".png").read_bytes())
        self.assertEqual(len(self.ws.scan_inbox()), 2)
