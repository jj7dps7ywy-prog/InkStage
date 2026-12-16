"""Numbered Flow handoff preflight and retry behavior."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from inkstage.asset_intake import receive_numbered
from inkstage.assets import AssetManager
from inkstage.batch_handoff import export_render_handoff
from inkstage.fs import hash_file, read_json, write_json
from inkstage.media import ffmpeg, write_stage_png
from inkstage.workspace import Workspace


class NumberedIntakeTestCase(unittest.TestCase):
    def test_batch_failure_restores_exact_manifests_and_old_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = Workspace.init(root / "batch", canvas=(160, 90))
            am = AssetManager(ws)
            old = write_stage_png(root / "old.png", 160, 90)
            ids = ["first", "second"]
            for aid in ids:
                am.upsert_asset({"id": aid})
                am.add_candidate(aid, old)
                write_stage_png(ws.path(f"inbox/{aid}.png"), 160, 90, bg_rgb=(92, 44, 80))
            pack = export_render_handoff(ws)
            before = [am.asset_json_path(aid).read_bytes() for aid in ids]
            original = AssetManager.select_candidate

            def fail_last(manager, aid, cid):
                if aid == "second":
                    raise OSError("模拟第二项采用失败")
                return original(manager, aid, cid)

            with patch.object(AssetManager, "select_candidate", fail_last), self.assertRaises(OSError):
                receive_numbered(ws, pack["intake_path"], apply=True)
            self.assertEqual(before, [am.asset_json_path(aid).read_bytes() for aid in ids])
            for aid in ids:
                self.assertTrue(ws.path(f"inbox/{aid}.png").is_file())
                self.assertEqual([p.name for p in (am.asset_dir(aid) / "candidates").iterdir()], ["c001"])
            after = receive_numbered(ws, pack["intake_path"], apply=True)
            self.assertEqual([r["candidate_id"] for r in after["adopted"]], ["c002", "c002"])
            self.assertEqual(receive_numbered(ws, pack["intake_path"], apply=True)["adopted"], after["adopted"])
            am.add_candidate("second", old, select=True)
            stale = receive_numbered(ws, pack["intake_path"], apply=True)
            self.assertFalse(stale["ready"])
            self.assertEqual(am.get_asset("second")["selected_candidate_id"], "c003")

    def test_only_pending_and_parent_reference_use_actual_approved_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = Workspace.init(root / "shots", canvas=(160, 90))
            am = AssetManager(ws)
            am.upsert_asset({"id": "parent", "kind": "cg"})
            am.upsert_asset({"id": "child", "kind": "diff", "parent_asset_id": "parent"})
            image = write_stage_png(root / "base.png", 160, 90)
            for aid in ("parent", "child"):
                am.set_base_ref(aid, image)
            initial = export_render_handoff(ws, only_pending=True)
            self.assertEqual(initial["asset_ids"], ["parent"])
            self.assertEqual(initial["waiting_for"], {"child": "parent"})
            with self.assertRaises(ValueError):
                export_render_handoff(ws, section="diff", only_pending=True)
            am.add_candidate("parent", image)
            with self.assertRaises(ValueError):
                export_render_handoff(ws, section="scene", only_pending=True)
            pack = export_render_handoff(ws, asset_ids=["child", "parent"], section="diff")
            self.assertEqual(pack["asset_ids"], ["child"])
            row = read_json(pack["intake_path"])["assets"][0]
            self.assertEqual(row["input_mode"], "parent_diff")
            self.assertIn("parent/candidates/c001/normalized.png", row["reference"])
            write_stage_png(ws.path("inbox/child.png"), 160, 90)
            am.add_candidate("parent", image, select=True)
            self.assertFalse(receive_numbered(ws, pack["intake_path"], apply=True)["ready"])
            self.assertIsNone(am.get_asset("child")["selected_candidate_id"])

    def test_check_batch_before_adoption_and_reuse_on_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = Workspace.init(root / "trial", canvas=(320, 180))
            assets = AssetManager(workspace)
            first, second = "rqf-001", "rqf-002"
            for asset_id in (first, second):
                assets.upsert_asset({"id": asset_id})
            original = write_stage_png(root / "old.png", 320, 180, bg_rgb=(30, 42, 55))
            old = assets.add_candidate(first, original)
            manifest = write_json(root / "intake.json", {
                "schema": 1, "project": workspace.id,
                "assets": [{"asset_id": asset_id, "filename": f"{asset_id}.png"} for asset_id in (first, second)],
            })
            inbox = workspace.path("inbox")
            new = write_stage_png(inbox / f"{first}.png", 320, 180, bg_rgb=(70, 40, 70))
            report = receive_numbered(workspace, manifest, apply=True)
            self.assertEqual(report["missing"], [f"{second}.png"])
            self.assertEqual(assets.get_asset(first)["selected_candidate_id"], old["id"])

            duplicate = inbox / f"{first} (1).png"
            shutil.copyfile(new, duplicate)
            report = receive_numbered(workspace, manifest, apply=True)
            self.assertEqual(report["duplicates"][0]["asset_id"], first)
            duplicate.unlink()

            mislabeled = inbox / f"{second}.png"
            mislabeled.write_bytes(b"invalid image data")
            report = receive_numbered(workspace, manifest)
            self.assertEqual(report["invalid"][0]["asset_id"], second)
            mislabeled.unlink()
            jpeg = root / "camera.jpg"
            ffmpeg("-i", original, "-frames:v", 1, "-update", 1, jpeg)
            shutil.copyfile(jpeg, mislabeled)
            checked = receive_numbered(workspace, manifest)
            self.assertTrue(checked["ready"])
            self.assertEqual(checked["matched"][1]["archive_filename"], f"{second}.jpg")
            self.assertIsNone(assets.get_asset(second)["selected_candidate_id"])

            after = receive_numbered(workspace, manifest, apply=True)
            self.assertEqual(after["adopted"], [{"asset_id": first, "candidate_id": "c002"},
                                                  {"asset_id": second, "candidate_id": "c001"}])
            self.assertEqual(receive_numbered(workspace, manifest, apply=True)["adopted"], after["adopted"])
            self.assertTrue(new.is_file() and mislabeled.is_file())
            self.assertEqual(len(assets.get_asset(first)["candidates"]), 2)
            self.assertEqual(assets.get_asset(second)["candidates"][0]["original"], "original.jpg")

            # A new handoff specifies the asset number, not an output extension.
            bitmap = inbox / f"{second}.bmp"
            mislabeled.unlink()
            ffmpeg("-i", original, "-frames:v", 1, "-update", 1, bitmap)
            revision = {"asset_id": second, "previous_sha256": hash_file(bitmap)}
            manifest = write_json(manifest, {"schema": 1, "project": workspace.id, "assets": [revision]})
            blocked = receive_numbered(workspace, manifest, apply=True)
            self.assertEqual(blocked["unchanged"], [{"asset_id": second, "file": bitmap.name}])
            self.assertEqual(blocked["adopted"], [])
            revision["previous_sha256"] = hash_file(jpeg)
            write_json(manifest, {"schema": 1, "project": workspace.id, "assets": [revision]})
            applied = receive_numbered(workspace, manifest, apply=True)
            self.assertEqual(applied["matched"][0]["archive_filename"], bitmap.name)
            self.assertEqual(assets.get_asset(second)["candidates"][-1]["original"], "original.bmp")

    def test_batch_handoff_pack_and_numbered_intake_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ws = Workspace.init(root / "handoff-demo", title="半漫画测试", canvas=(640, 360))
            am = AssetManager(ws)
            am.upsert_asset({"id": "cg-01", "kind": "cg", "title": "第一格", "prompt_brief": "雨夜走廊特写"})
            am.upsert_asset({"id": "cg-02", "kind": "diff", "title": "第二格差分", "parent_asset_id": "cg-01", "prompt_brief": "抬眼看镜头"})
            ref_png = write_stage_png(root / "whitebox.png", 640, 360, bg_rgb=(40, 44, 52))
            am.set_base_ref("cg-01", ref_png)

            pack = export_render_handoff(ws, asset_ids=["cg-01", "cg-02"], batch_name="batch-01")
            self.assertEqual(pack["asset_count"], 2)
            page = Path(pack["page_path"])
            intake_path = Path(pack["intake_path"])
            self.assertTrue(page.is_file() and intake_path.is_file())
            html_text = page.read_text(encoding="utf-8")
            self.assertIn("半漫画测试", html_text)
            self.assertIn("cg-01", html_text)
            self.assertIn("refs/cg-01--01-blocking_whitebox.png", html_text)

            inbox = ws.path("inbox")
            write_stage_png(inbox / "cg-01.png", 640, 360, bg_rgb=(90, 40, 60))
            write_stage_png(inbox / "cg-02.png", 640, 360, bg_rgb=(60, 80, 110))
            applied = receive_numbered(ws, intake_path, apply=True)
            self.assertTrue(applied["ready"])
            self.assertEqual(len(applied["adopted"]), 2)
            self.assertEqual(am.get_asset("cg-01")["selected_candidate_id"], "c001")
            self.assertEqual(am.get_asset("cg-02")["selected_candidate_id"], "c001")

            # Re-exporting a revision handoff records previous_sha256 so unchanged inbox files are blocked
            pack_v2 = export_render_handoff(ws, asset_ids=["cg-02"], batch_name="batch-02")
            blocked = receive_numbered(ws, pack_v2["intake_path"], apply=True)
            self.assertFalse(blocked["ready"])
            self.assertEqual(blocked["unchanged"][0]["asset_id"], "cg-02")
