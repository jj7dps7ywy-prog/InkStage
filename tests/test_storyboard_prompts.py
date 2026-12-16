"""Tests for Markdown storyboard round-tripping and context-aware prompt synthesis."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from inkstage.assets import AssetManager
from inkstage.bridges.comfyui import build_comfyui_api_graph
from inkstage.cli import run_cli
from inkstage.fs import safe_rmtree
from inkstage.media import write_stage_png
from inkstage.prompts import PromptComposer
from inkstage.storyboard import StoryboardManager
from inkstage.workspace import Workspace

SAMPLE_MD = """# 序章：钟楼残响
> 暴雨前夕的钟楼对白测试

## s01 | asset: bg-clocktower | kind: bg
> 构图张力：仰视古老齿轮与玻璃钟面，黄昏逆光
齿轮咬合的低鸣在头顶回荡。

## s02 | asset: cg-hero-reach | kind: cg
> 构图张力：特写伸出的右手与飘落的羽毛，极具宿命感
【苏澄】如果时间停在这里，你就不用做选择了。
- [握住她的手 -> s03]
- [退后半步 -> s03]

## s03 | asset: bg-clocktower | kind: bg
钟声敲响了第七下。
"""


class StoryboardPromptsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=".inkstage-test-story-"))
        self.ws = Workspace.init(self.scratch / "proj", title="剧本测试", canvas=(960, 540))

    def tearDown(self) -> None:
        safe_rmtree(self.scratch)

    def test_markdown_import_export_and_prompt_fusion(self) -> None:
        am = AssetManager(self.ws)
        sm = StoryboardManager(self.ws)

        am.upsert_asset({
            "id": "style-gothic",
            "kind": "style_anchor",
            "title": "哥特暖金厚涂",
            "appearance": "强烈明暗对比的古典厚涂插画，暖金逆光与深邃暗部",
        })
        p_style = write_stage_png(self.scratch / "s.png", 960, 540)
        am.add_candidate("style-gothic", p_style, select=True)

        am.upsert_asset({
            "id": "char-sucheng",
            "kind": "character",
            "title": "苏澄",
            "appearance": "浅栗色短发，白色立领衬衫与怀表链",
        })

        res = sm.import_markdown(SAMPLE_MD, chapter_id="prologue", auto_create_assets=True)
        self.assertEqual(res["chapter"]["id"], "prologue")
        self.assertEqual(len(res["chapter"]["screens"]), 3)
        self.assertIn("bg-clocktower", res["created_assets"])
        self.assertIn("cg-hero-reach", res["created_assets"])
        self.assertEqual(res["chapter"]["screens"][1]["speaker"], "苏澄")
        self.assertEqual(len(res["chapter"]["screens"][1]["choices"]), 2)

        # Bind character to auto-created CG and synthesize prompt
        am.upsert_asset({"id": "cg-hero-reach", "kind": "cg", "character_ids": ["char-sucheng"]})
        composed = PromptComposer(self.ws).compose_for_asset("cg-hero-reach")
        self.assertIn("苏澄", composed["agent_brief"])
        self.assertIn("白色立领衬衫", composed["agent_brief"])
        self.assertIn("古典厚涂插画", composed["agent_brief"])
        self.assertIn("完整", composed["agent_brief"])
        self.assertNotIn("对话框", composed["agent_brief"])
        am.upsert_asset({"id": "cg-hero-reach", "leave_dialogue_space": True})
        self.assertIn("对话框阅读空间", PromptComposer(self.ws).compose_for_asset("cg-hero-reach")["agent_brief"])
        self.assertTrue(any(r["role"] == "style_anchor" for r in composed["references"]))

        exported_md = sm.export_markdown("prologue")
        self.assertIn("【苏澄】", exported_md)
        self.assertIn("握住她的手 -> s03", exported_md)

        sm.upsert_screen("prologue", {"id": "s02", "text": "第一行\n第二行", "overlay_ids": ["char-sucheng"],
                                      "choices": [{"text": "继续", "jump": None}]})
        restored, _ = sm.parse_markdown(sm.export_markdown("prologue"), chapter_id="prologue")
        self.assertEqual(restored["screens"][1]["speaker"], "苏澄")
        self.assertEqual(restored["screens"][1]["text"], "第一行\n第二行")
        self.assertEqual(restored["screens"][1]["overlay_ids"], ["char-sucheng"])
        self.assertIsNone(restored["screens"][1]["choices"][0]["jump"])

        # Verify renderer-agnostic multi-channel prompt structures & ComfyUI API graph builder
        node_ch = composed["channels"]["node_or_webui"]
        conv_ch = composed["channels"]["conversational"]
        self.assertEqual(node_ch["width"], 960)
        self.assertEqual(node_ch["mode"], "txt2img")
        self.assertIn("苏澄", conv_ch["prompt"])

        g_txt = build_comfyui_api_graph(
            positive=node_ch["positive"], negative=node_ch["negative"], width=960, height=540, seed=12345
        )
        self.assertEqual(g_txt["4"]["class_type"], "EmptyLatentImage")
        self.assertEqual(g_txt["6"]["inputs"]["denoise"], 1.0)

        g_img = build_comfyui_api_graph(
            positive=node_ch["positive"], negative=node_ch["negative"], width=960, height=540,
            denoise=0.65, reference_image_name="base_ref.png", seed=12345
        )
        self.assertEqual(g_img["4"]["class_type"], "LoadImage")
        self.assertAlmostEqual(g_img["6"]["inputs"]["denoise"], 0.65)

    def test_cli_end_to_end_commands(self) -> None:
        cli_proj = self.scratch / "cli-demo"
        self.assertEqual(run_cli(["init", str(cli_proj), "--title", "CLI 测试", "--canvas", "640x360", "--demo", "--json"]), 0)
        self.assertEqual(run_cli(["-p", str(cli_proj), "doctor"]), 0)
        self.assertEqual(run_cli(["-p", str(cli_proj), "asset", "select", "cg-linxi-turnback", "c001", "--json"]), 0)
        self.assertEqual(run_cli(["-p", str(cli_proj), "export", "renpy", "--name", "cli-renpy", "--json"]), 0)
        self.assertTrue((cli_proj / "exports" / "cli-renpy" / "renpy-kit.zip").is_file())


if __name__ == "__main__":
    unittest.main()
