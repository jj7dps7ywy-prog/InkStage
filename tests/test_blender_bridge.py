"""Self-contained optional Blender bridge test (auto-skipped on machines without Blender)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from inkstage.assets import AssetManager
from inkstage.bridges.blender import find_blender, inspect_blend, render_asset_base_ref
from inkstage.fs import safe_rmtree
from inkstage.workspace import Workspace

MAKE_BLEND_SCRIPT = """
import sys
import bpy

out_path = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.eevee.taa_render_samples = 4
scene.frame_start, scene.frame_end = 1, 24

bpy.ops.mesh.primitive_cube_add(size=1.2, location=(0, 0, 0.6))
bpy.ops.object.camera_add(location=(0, -4.5, 2.2), rotation=(1.2, 0, 0))
cam_wide = bpy.context.object
cam_wide.name = "WideCam"
bpy.ops.object.camera_add(location=(2.0, -3.0, 1.8), rotation=(1.2, 0, 0.5))
cam_close = bpy.context.object
cam_close.name = "CloseCam"

scene.camera = cam_wide
scene.timeline_markers.new("M1", frame=1).camera = cam_close
bpy.ops.wm.save_as_mainfile(filepath=out_path)
"""


class BlenderBridgeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.blender = find_blender()
        if self.blender is None:
            self.skipTest("本机未安装 Blender，跳过可选三维桥集成测试")
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-blend-"))

    def tearDown(self) -> None:
        if hasattr(self, "scratch"):
            safe_rmtree(self.scratch)

    def test_inspect_and_render_asset_base_ref(self) -> None:
        ws = Workspace.init(self.scratch / "blend-vn", title="三维桥测试", canvas=(640, 360))
        maker_py = self.scratch / "make_scene.py"
        maker_py.write_text(MAKE_BLEND_SCRIPT, encoding="utf-8")
        blend_file = ws.path("blender/test_stage.blend")

        subprocess.run(
            [
                str(self.blender), "--background", "--factory-startup", "-noaudio",
                "--python-exit-code", "1", "--python", str(maker_py), "--", str(blend_file),
            ],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            timeout=120,
        )

        info = inspect_blend(blend_file, explicit_blender=self.blender)
        self.assertIn("WideCam", info["cameras"])
        self.assertIn("CloseCam", info["cameras"])

        am = AssetManager(ws)
        am.upsert_asset({
            "id": "bg-stage",
            "kind": "bg",
            "title": "白模测试场景",
            "blender": {"scene": "blender/test_stage.blend", "camera": "WideCam", "frame": 1},
        })
        updated = render_asset_base_ref(ws, "bg-stage", explicit_blender=self.blender)
        self.assertEqual(updated["base_ref"], "base_ref.png")
        self.assertTrue((am.asset_dir("bg-stage") / "base_ref.png").is_file())


if __name__ == "__main__":
    unittest.main()
