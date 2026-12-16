"""Tests for gallery-driven assets, multi-candidate switching, alignments, and SDXL off-ratio tolerance."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from inkstage.assets import AssetManager
from inkstage.fs import hash_file, safe_rmtree
from inkstage.media import inspect_visual, write_stage_png
from inkstage.workspace import Workspace


class AssetsGalleryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-assets-"))
        self.ws = Workspace.init(self.scratch / "proj", title="画廊测试", canvas=(960, 540))
        self.am = AssetManager(self.ws)

    def tearDown(self) -> None:
        safe_rmtree(self.scratch)

    def test_gallery_candidates_switching_and_immutability(self) -> None:
        # First style anchor automatically becomes project default_style_anchor
        self.am.upsert_asset({"id": "style-main", "kind": "style_anchor", "title": "主画风", "appearance": "赛博水彩"})
        self.assertEqual(self.ws.config["default_style_anchor"], "style-main")

        self.am.upsert_asset({"id": "cg-climax", "kind": "cg", "title": "高潮对峙 CG"})
        ref_img = write_stage_png(self.scratch / "ref.png", 960, 540, bg_rgb=(40, 40, 45))
        self.am.set_base_ref("cg-climax", ref_img)

        # Candidate 1: exact 16:9 -> auto-selected as first candidate, generates align.png
        c1_src = write_stage_png(self.scratch / "c1.png", 960, 540, bg_rgb=(60, 30, 50))
        c1 = self.am.add_candidate("cg-climax", c1_src, note="初版偏红")
        self.assertEqual(c1["id"], "c001")
        self.assertEqual(c1["align"], "align.png")
        self.assertEqual(self.am.get_asset("cg-climax")["selected_candidate_id"], "c001")

        # Keep the old base reference while adopting a smaller project canvas.
        self.ws.update_config({"canvas": [640, 360]})
        c2_src = write_stage_png(self.scratch / "c2.png", 672, 384, bg_rgb=(25, 45, 75))
        c2 = self.am.add_candidate("cg-climax", c2_src, note="二版冷蓝张力更强", starred=True)
        self.assertEqual(c2["id"], "c002")
        align = self.am.asset_dir("cg-climax") / "candidates" / "c002" / c2["align"]
        info = inspect_visual(align, still=True)
        self.assertEqual((info["width"], info["height"]), (640, 360))
        # Previous selection remains c001 until user explicitly clicks 'select'
        self.assertEqual(self.am.get_asset("cg-climax")["selected_candidate_id"], "c001")

        # Switch to c002, verify c001 original file is untouched
        c1_orig = self.am.asset_dir("cg-climax") / "candidates" / "c001" / c1["original"]
        c1_sha_before = hash_file(c1_orig)
        self.am.select_candidate("cg-climax", "c002")
        self.assertEqual(self.am.get_asset("cg-climax")["selected_candidate_id"], "c002")
        self.assertEqual(hash_file(c1_orig), c1_sha_before)

        # Active selected candidate cannot be archived accidentally
        with self.assertRaises(ValueError):
            self.am.update_candidate("cg-climax", "c002", archived=True)
        # Non-selected old candidate can be archived & unarchived
        self.am.update_candidate("cg-climax", "c001", archived=True)
        visible = self.am.list_assets(include_archived_candidates=False)
        cg_vis = next(a for a in visible if a["id"] == "cg-climax")
        self.assertEqual([c["id"] for c in cg_vis["candidates"]], ["c002"])

        # Switch back to c001 seamlessly unarchives and activates it
        self.am.select_candidate("cg-climax", "c001")
        self.assertEqual(self.am.get_asset("cg-climax")["selected_candidate_id"], "c001")


if __name__ == "__main__":
    unittest.main()
