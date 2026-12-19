"""Read-only rehearsal, source recovery and exact selection tests."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from inkstage.cli import run_cli
from inkstage.desktop import DesktopRequest, serve_rehearsal
from types import SimpleNamespace
from inkstage.fs import hash_file, write_json
from inkstage.ownership import Occupied
from inkstage.rehearsal import build_rehearsal, media_allowlist


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "novel"
        write_json(self.root / "vn-project.json", {"id": "river", "chapter_order": ["pier"]})
        self.scene = self.root / "scenes/pier.json"
        self.rows = [
            {"id": "a", "asset_id": "pier", "bgm": "audio/sea.ogg", "sfx": "audio/bell.wav"},
            {"id": "b", "asset_id": "turn", "speaker_portrait_id": "reader", "text": "到了吗？"},
            {"id": "b2", "transition": "fade_white", "text": "午后", "bgm": "audio/bell.wav"},
            {"id": "c", "asset_id": "pier", "transition": "fade_white"},
            {"id": "d", "bgm": "stop", "choices": [{"text": "回去", "jump": "a"}]},
            {"id": "e", "text": "可核对文字，不猜来路"},
        ]
        write_json(self.scene, {"id": "pier", "screens": self.rows})
        self.selection = {"scene_sha256": hash_file(self.scene), "assets": {}}
        for aid, kind in (("pier", "cg"), ("turn", "diff"), ("reader", "portrait")):
            folder = self.root / "assets" / aid
            options = []
            for cid in ("c001", "c002"):
                target = folder / "candidates" / cid
                target.mkdir(parents=True)
                content = (aid + cid).encode()
                for name in ["original.jpg", "normalized.png", "thumb.jpg"]:
                    (target / name).write_bytes(content)
                digest = hash_file(target / "original.jpg")
                options.append({"id": cid, "original": "original.jpg", "original_sha256": digest,
                                "normalized": "normalized.png", "thumb": "thumb.jpg", "metadata": "meta.json"})
                if kind == "diff":
                    write_json(target / "meta.json", {"parent_asset_id": "pier",
                               "parent_candidate_id": "c001", "trial_parent": True})
                if cid == "c001":
                    self.selection["assets"][aid] = {"candidate": cid, "sha256": digest, "file": "../other.png"}
            write_json(folder / "asset.json", {"id": aid, "kind": kind, "candidates": options,
                       "parent_asset_id": "pier" if kind == "diff" else None, "prompt_brief": "private note"})
        (self.root / "audio").mkdir()
        (self.root / "audio/sea.ogg").write_bytes(b"sea")
        (self.root / "audio/bell.wav").write_bytes(b"bell")

    def tree(self):
        return {p.relative_to(self.root): (hash_file(p) if p.is_file() else None)
                for p in self.root.rglob("*")}

    def test_no_workspace_creation_and_cli_matches_plan(self):
        path = self.root.parent / "selection.json"
        write_json(path, self.selection)
        before = self.tree()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            run_cli(["rehearse", "-p", str(self.root), "--selection", str(path), "--screen", "b", "--json"])
        plan = json.loads(out.getvalue())
        self.assertEqual(plan, build_rehearsal(self.root, "pier", "b", self.selection))
        self.assertEqual(self.tree(), before)
        self.assertNotIn("private note", out.getvalue())
        self.assertNotIn("other.png", out.getvalue())
        self.assertEqual(plan["entry"], "b")
        self.assertEqual(plan["snapshot"], {"verified": 3, "total": 3})
        self.assertEqual(plan["assets"][0]["pinned"], "c001")
        self.assertIsNone(plan["assets"][0]["selected_candidate_id"])
        self.assertTrue(plan["assets"][1]["candidates"][0]["parent"]["trial"])

    def test_state_sources_interludes_and_choice_boundary(self):
        a, b, white, scene, stop, unknown = build_rehearsal(self.root)["screens"]
        self.assertEqual(b["music"]["source"], "a")
        self.assertIn("/audio/sea.ogg", b["music"]["url"])
        self.assertNotIn("sfx", b)
        self.assertEqual(white["blank"], "white")
        self.assertIsNone(scene["blank"])
        self.assertEqual(scene["music"]["source"], "b2")
        self.assertTrue(stop["music"]["stop"])
        self.assertIsNone(unknown["music"])
        self.assertEqual(unknown["boundary"], "d")
        self.assertIsNone(unknown["blank"])

    def test_changed_or_missing_snapshot_never_falls_forward(self):
        original = self.root / "assets/pier/candidates/c001/original.jpg"
        original.write_bytes(b"other")
        self.selection["assets"].pop("reader")
        plan = build_rehearsal(self.root, selection=self.selection)
        self.assertEqual(plan["snapshot"]["verified"], 1)
        self.assertIn("校验", plan["assets"][0]["issue"])
        self.assertNotIn("pinned", plan["assets"][0])
        self.assertIn("清单未收录", plan["assets"][2]["issue"])
        original.unlink()
        asset = build_rehearsal(self.root, selection=self.selection)["assets"][0]
        self.assertIn("缺失", asset["issue"])
        self.scene.write_bytes(self.scene.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "本章版本"):
            build_rehearsal(self.root, selection=self.selection)

    def test_bad_reference_and_unknown_entry(self):
        for key in ("../a", "wrong"):
            with self.assertRaises(ValueError):
                build_rehearsal(self.root, screen_id=key)
        with self.assertRaises(ValueError):
            build_rehearsal(self.root, chapter_id="../a")
        self.rows[0]["bgm"] = "../unrelated.wav"
        write_json(self.scene, {"id": "pier", "screens": self.rows})
        with self.assertRaises(ValueError):
            build_rehearsal(self.root)

    def test_detached_window_exposes_only_scoped_media_and_no_writes(self):
        plan = build_rehearsal(self.root)
        before = self.tree()
        def request(path, method="GET"):
            message = {"path": path, "method": method, "headers": {}, "length": 0}
            out = io.BytesIO()
            serve_rehearsal(self.root, plan, io.BytesIO(json.dumps(message).encode() + b"\n"), out)
            out.seek(0)
            return json.loads(out.readline()), out.read()

        self.assertIn(b"openRehearsal", request("/")[1])
        self.assertEqual(json.loads(request("/api/rehearsal")[1])["plan"], plan)
        self.assertEqual(request("/api/state")[0]["status"], 404)
        self.assertEqual(request("/media/scenes/pier.json")[0]["status"], 404)
        self.assertEqual(request("/api/project/config", "POST")[0]["status"], 405)
        for url in media_allowlist(plan):
            self.assertEqual(request(url)[0]["status"], 200)
        self.assertEqual(before, self.tree())
        (self.root / "audio/sea.ogg").write_bytes(b"music changed")
        self.assertEqual(request(plan["screens"][0]["music"]["url"])[0]["status"], 409)
        write_json(self.root / ".inkstage-session.json", {"editor": "occupied"})
        self.assertEqual(request("/api/rehearsal")[0]["status"], 423)
        with self.assertRaises(Occupied):
            run_cli(["rehearse", "-p", str(self.root), "--json"])

    def test_embedded_plan_only_uses_bound_root_and_supplied_data(self):
        session = SimpleNamespace(workspace=SimpleNamespace(root=self.root))
        def send(selection):
            data = json.dumps({"chapter": "pier", "screen": "b", "selection": selection,
                               "root": "../unselected"}).encode()
            msg = {"method": "POST", "path": "/api/rehearsal", "length": len(data),
                   "headers": {"X-Inkstage-Client": "inkstage", "Content-Type": "application/json"}}
            req = DesktopRequest(session, msg, io.BytesIO(data))
            return req.result["status"], json.loads(req.wfile.getvalue())

        before = self.tree()
        code, body = send(self.selection)
        self.assertEqual(code, 200)
        self.assertNotIn("state", body)
        self.assertEqual(body["plan"]["entry"], "b")
        self.assertEqual(body["plan"]["snapshot"]["verified"], 3)
        self.assertEqual(send("../selection.json")[0], 422)
        self.assertEqual(send(dict(self.selection, scene_sha256="bad"))[0], 422)
        self.assertEqual(before, self.tree())

    @unittest.skipUnless(shutil.which("node"), "Node optional for browser model checks")
    def test_browser_model_keeps_trials_local(self):
        plan = build_rehearsal(self.root, selection=self.selection)
        source = Path(__file__).resolve().parents[1] / "src/inkstage/web/rehearsal_model.js"
        script = source.read_text(encoding="utf-8") + """
import assert from "node:assert/strict";
const plan = """ + json.dumps(plan) + """;
const saved = JSON.stringify(plan);
assert.deepEqual([...compareSelections(plan).keys()], [0, 1, 3]);
assert.equal(compareSelections({...plan,snapshot:null}).size, 0);
assert.equal(compareSelections({...plan,assets:plan.assets.map(a => ({
  ...a, selected_candidate_id:"c001"
}))}).size, 0);
const s = makeStage(plan, "snapshot");
assert.equal(s.at(0).main.cid, "c001");
assert.equal(s.at(1).portrait.cid, "c001");
assert.equal(s.at(2).main, null);
assert.equal(s.at(0).warnings.length, 0);
const image = s.options(0).find(opt => opt.cid === "c002");
Object.assign(s.override, {index:0, enabled:true, image});
assert.equal(s.at(0).warnings.length, 1);
assert.equal(s.at(1).warnings.length, 1);
assert.equal(s.at(3).main.cid, "c001");
s.override.enabled = false;
assert.equal(s.at(0).main.cid, "c001");
assert.deepEqual(s.range(1, true), {from:0,end:2,back:1});
assert.equal(s.range(0, false).end, 4);
assert.equal(s.range(5, false), null);
assert.equal(makeStage(plan, "adopted").at(0).main.url, undefined);
assert.equal(makeStage(plan, "trial").at(0).main.cid, "c002");
assert.equal(saved, JSON.stringify(plan));
"""
        result = subprocess.run(["node", "--input-type=module", "-"], input=script.encode(),
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
