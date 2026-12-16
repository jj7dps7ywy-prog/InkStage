"""Populate a self-contained, MIT-friendly original demo project ('Rainy Conservatory')."""

from __future__ import annotations

import tempfile
from pathlib import Path

from .assets import AssetManager
from .fs import safe_rmtree
from .media import write_chord_wav, write_stage_png
from .storyboard import StoryboardManager
from .videos import VideoManager
from .workspace import Workspace

DEMO_MANUSCRIPT = """# 雨夜琴房（节选）

十一点的旧琴房没有开顶灯。窗外的暴雨把走廊的路灯揉成一片潮湿的冷蓝色，斜斜切在三角钢琴黑白相间的琴键上。

我推开门的时候，以为什么人都不在了。直到墙角那架立式旧谱架轻轻晃了一下。

林汐还坐在琴凳边。深蓝色的校服外套搭在肩头，银色发卡在暗处闪着一点微弱的冷光。她没有回头，右手食指悬在中央 C 上方，像在等最后一个拍子落下。

叮——一声清脆而克制的单音在空旷的房间里散开。她终于侧过脸看向门口，眼底映着窗外晃动的雨影：“你比约定的时间，晚了整整七分钟。”
"""

DEMO_STORYBOARD_MD = """# 第一章：雨夜琴房
> 原创开源演示章节：包含固定场景、多候选张力 CG、和弦事件音与分支选项

## s001 | asset: bg-conservatory-rain | kind: bg
> 构图张力：幽暗空旷的旧琴房，窗外雨夜冷蓝月光斜切三角钢琴琴键，无人前景
十一点的旧琴房没有开顶灯，窗外的雨声敲在玻璃上。

## s002 | asset: bg-conservatory-rain | kind: bg
推开门时，墙角的旧谱架轻轻晃了一下。琴凳边还坐着一个人。

## s003 | asset: cg-linxi-turnback | kind: cg | sfx: audio/piano_chord.wav
> 构图张力：高张力主 CG，林汐在三角钢琴前侧身回眸，指尖按下单音，冷蓝雨影与微弱暖光交错
【林汐】你比约定的时间，晚了整整七分钟。
- [诚实解释被暴雨困在车站 -> s004]
- [安静走过去翻开琴谱 -> s004]

## s004 | asset: cg-linxi-turnback | kind: cg
【林汐】算了……谱子还在老位置，趁雨没停，把最后一段合完吧。
"""


def populate_demo_workspace(workspace: Workspace) -> Workspace:
    """Seed an initialized workspace with original manuscript, gallery candidates, storyboard, and PV plan."""
    workspace.write_manuscript("01_rainy_conservatory.md", DEMO_MANUSCRIPT)
    write_chord_wav(workspace.path("audio/piano_chord.wav"), duration=0.35, freq=523.25)

    assets_mgr = AssetManager(workspace)
    story_mgr = StoryboardManager(workspace)
    video_mgr = VideoManager(workspace)

    scratch = Path(tempfile.mkdtemp(prefix=".inkstage-demo-"))
    try:
        w, h = workspace.width, workspace.height
        # 1. Style Anchor
        assets_mgr.upsert_asset({
            "id": "style-nocturne",
            "kind": "style_anchor",
            "title": "夜曲冷蓝厚涂画风",
            "appearance": "低饱和冷蓝与微暖琥珀对比的日系厚涂视觉小说插画风，电影感景深，细腻雨夜反光",
        })
        p_style = write_stage_png(scratch / "style.png", w, h, bg_rgb=(28, 36, 56), accent_rgb=(220, 174, 118), subject_x_ratio=0.5)
        assets_mgr.add_candidate("style-nocturne", p_style, source="内置原创样片", note="全作基准色调锚点", select=True)

        # 2. Character Card
        assets_mgr.upsert_asset({
            "id": "char-linxi",
            "kind": "character",
            "title": "林汐",
            "appearance": "黑长直微卷发尾，左侧佩戴细银色发卡，深蓝色学院风外套搭在肩头，神情克制冷静的少女钢琴手",
        })
        p_char = write_stage_png(scratch / "char.png", w, h, bg_rgb=(36, 44, 62), accent_rgb=(188, 206, 235), subject_x_ratio=0.5)
        assets_mgr.add_candidate("char-linxi", p_char, source="内置原创样片", note="人物设定占位卡", select=True)

        # 3. Background Asset (with blocking whitebox + 2 candidates)
        assets_mgr.upsert_asset({
            "id": "bg-conservatory-rain",
            "kind": "bg",
            "title": "旧琴房 · 雨夜未开灯",
            "prompt_brief": "深夜未开顶灯的学院旧琴房，落地窗外暴雨如注，冷蓝色路灯光斜照在三角钢琴黑白琴键与木地板上。",
            "composition_note": "广角固定机位，钢琴位于中景偏左，右侧留出人物入画空间。",
        })
        p_bg_ref = write_stage_png(scratch / "bg_ref.png", w, h, bg_rgb=(45, 45, 50), accent_rgb=(120, 120, 130), subject_x_ratio=0.32)
        assets_mgr.set_base_ref("bg-conservatory-rain", p_bg_ref)
        p_bg_c1 = write_stage_png(scratch / "bg_c1.png", w, h, bg_rgb=(24, 34, 52), accent_rgb=(98, 132, 168), subject_x_ratio=0.32)
        p_bg_c2 = write_stage_png(scratch / "bg_c2.png", w, h, bg_rgb=(20, 30, 48), accent_rgb=(116, 152, 194), subject_x_ratio=0.32)
        assets_mgr.add_candidate("bg-conservatory-rain", p_bg_c1, source="样片候选 A", note="偏暗冷蓝调")
        assets_mgr.add_candidate("bg-conservatory-rain", p_bg_c2, source="样片候选 B", note="琴键反光更清晰", starred=True, select=True)

        # 4. High-Tension Event CG (with blocking whitebox + 2 candidates)
        assets_mgr.upsert_asset({
            "id": "cg-linxi-turnback",
            "kind": "cg",
            "title": "主 CG · 琴前侧身回眸",
            "character_ids": ["char-linxi"],
            "prompt_brief": "高张力特写中近景 CG：林汐坐在三角钢琴前侧身回眸望向门口，右手食指刚按下中央 C 琴键，窗外雨影滑过脸颊。",
            "composition_note": "人物位于画面右三分之一黄金分割点，视线具有穿透感。",
        })
        p_cg_ref = write_stage_png(scratch / "cg_ref.png", w, h, bg_rgb=(50, 48, 54), accent_rgb=(160, 155, 165), subject_x_ratio=0.66)
        assets_mgr.set_base_ref("cg-linxi-turnback", p_cg_ref)
        p_cg_c1 = write_stage_png(scratch / "cg_c1.png", w, h, bg_rgb=(30, 34, 52), accent_rgb=(208, 164, 124), subject_x_ratio=0.65)
        p_cg_c2 = write_stage_png(scratch / "cg_c2.png", w, h, bg_rgb=(26, 32, 54), accent_rgb=(236, 186, 132), subject_x_ratio=0.66)
        assets_mgr.add_candidate("cg-linxi-turnback", p_cg_c1, source="ComfyUI 本地生图候选", note="冷光较重，情绪清冷")
        assets_mgr.add_candidate("cg-linxi-turnback", p_cg_c2, source="外部生图导入候选", note="侧脸琥珀边缘光张力最强", starred=True, select=True)

        # 5. Storyboard Chapter imported from Markdown
        story_mgr.import_markdown(
            DEMO_STORYBOARD_MD,
            chapter_id="chapter-01",
            source_manuscript="manuscript/01_rainy_conservatory.md",
            auto_create_assets=True,
        )

        # 6. Long-form PV Preparation Plan reusing finalized CGs as keyframes
        video_mgr.upsert_video({
            "id": "pv-teaser",
            "title": "《雨夜琴房》先导预告 PV",
            "description": "用琴房背景和回眸 CG 作为视频首帧参考，收齐片段后导出剪辑时间线。",
            "clips": [
                {
                    "id": "shot-01-empty-room",
                    "title": "空镜 · 雨影扫过琴键",
                    "seconds": 4.0,
                    "start_asset_id": "bg-conservatory-rain",
                    "prompt_brief": "固定广角镜头，窗外雨滴滑落，冷蓝色雨影在三角钢琴琴键上缓慢流动，室内寂静无人。",
                },
                {
                    "id": "shot-02-turnback",
                    "title": "高光镜 · 按键与回眸",
                    "seconds": 5.0,
                    "start_asset_id": "cg-linxi-turnback",
                    "prompt_brief": "镜头极轻微推进，少女按下琴键后发丝微动，缓缓侧眸望向镜头方向，眼神克制而有张力。",
                },
            ],
            "audio_tracks": [
                {"file": "audio/piano_chord.wav", "title": "重音和弦卡点", "at": 4.0, "gain_db": -2.0},
            ],
        })
    finally:
        safe_rmtree(scratch)

    return workspace
