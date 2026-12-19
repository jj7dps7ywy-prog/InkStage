"""Context-aware, renderer-agnostic prompt synthesis for any image/video tool (ComfyUI, Flow, MJ, Flux, etc.)."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from .assets import AssetManager
from .storyboard import StoryboardManager
from .workspace import Workspace

SENTENCE_ENDS = ("。", "！", "？", ".", "!", "?")


def _sentence(text: str) -> str:
    s = text.strip()
    if not s:
        return ""
    return s if s.endswith(SENTENCE_ENDS) else s + "。"


class PromptComposer:
    """Synthesize prompts in neutral multi-channel formats without locking into any single generator."""

    def __init__(self, workspace: Workspace, *, inventory: dict[str, list[dict[str, Any]]] | None = None):
        self.ws = workspace
        self.assets_mgr = AssetManager(workspace)
        self.story_mgr = StoryboardManager(workspace)
        self.inventory = inventory
        self._resolved_refs: dict[str, tuple[str | None, str]] = {}
        self._notes_by_asset: dict[str, list[str]] | None = None
        self.assets = {a["id"]: a for a in inventory["assets"]} if inventory is not None else None
        self.videos = {v["id"]: v for v in inventory["videos"]} if inventory is not None else None

    def _asset(self, asset_id: str) -> dict[str, Any] | None:
        if self.assets is not None:
            return self.assets.get(asset_id)
        try:
            return self.assets_mgr.get_asset(asset_id)
        except FileNotFoundError:
            return None

    def _reference(self, asset: dict[str, Any]) -> tuple[str | None, str]:
        """Resolve recurring cast and style references once per inventory."""
        aid = asset["id"]
        if self.inventory is not None and aid in self._resolved_refs:
            return self._resolved_refs[aid]
        image, stage, _ = self.assets_mgr.resolve_active_image(aid, asset=asset)
        if stage == "selected" and asset["kind"] in {"character", "prop", "style_anchor"}:
            image = self.assets_mgr.reference_image(asset, asset["selected_candidate_id"])
        ref = (self.ws.rel(image) if image else None, stage)
        if self.inventory is not None:
            self._resolved_refs[aid] = ref
        return ref

    def _aspect_label(self) -> str:
        frac = Fraction(self.ws.width, self.ws.height)
        return f"{frac.numerator}:{frac.denominator}"

    def _find_screen_tensions(self, asset_id: str) -> list[str]:
        if self._notes_by_asset is not None:
            return self._notes_by_asset.get(asset_id, [])
        chapters = self.inventory["chapters"] if self.inventory is not None else self.story_mgr.list_chapters()
        grouped: dict[str, dict[str, None]] = {}
        for ch in chapters:
            for scr in ch["screens"]:
                aid = scr.get("asset_id")
                note = (scr.get("tension_note") or "").strip()
                if aid and note:
                    grouped.setdefault(aid, {})[note] = None
        # A composer without a snapshot must keep observing external edits.
        if self.inventory is not None:
            self._notes_by_asset = {aid: list(notes) for aid, notes in grouped.items()}
        return list(grouped.get(asset_id, {}))

    def compose_for_asset(self, asset_id: str, *, trial_candidate: str | None = None) -> dict[str, Any]:
        asset = self._asset(asset_id)
        if asset is None:
            raise FileNotFoundError(f"找不到视觉资产：{asset_id}")
        is_portrait = asset["kind"] == "portrait"
        width, height = self.assets_mgr.image_size(asset)
        aspect = "4:5" if is_portrait else self._aspect_label()
        if self.ws.config.get("asset_mode") == "author" and asset["kind"] in ("character", "prop"):
            # Keep the numbered receipt usable without constructing a generation request.
            return dict(asset_id=asset_id, author_supplied=True, aspect=aspect, references=[],
                        waiting_for=None, parent_candidate_id=None, trial_parent=False,
                        global_directive={}, agent_brief="", shot_only_brief="", reuse_brief="",
                        detailed_prompt="", negative_prompt="", channels=dict(
                            conversational=dict(prompt="", shot_only_prompt="", reuse_style_prompt=""),
                            node_or_webui=dict(positive="", negative="", shot_positive="", shot_negative="",
                                              width=width, height=height, mode="author", suggested_denoise=None)))
        references: list[dict[str, str]] = []

        # 1. Blocking whitebox reference or parent asset (for local diffs)
        folder = self.assets_mgr.asset_dir(asset_id)
        has_base_ref = False
        if asset.get("base_ref") and (folder / asset["base_ref"]).is_file():
            has_base_ref = True
            references.append({
                "role": "blocking_whitebox",
                "label": "构图/透视白模底图",
                "path": self.ws.rel(folder / asset["base_ref"]),
            })
        is_diff = asset["kind"] == "diff"
        parent_id = asset.get("parent_asset_id")
        parent = self._asset(parent_id) if parent_id else None
        parent_candidate_id = None
        trial = False
        if trial_candidate is not None and (not is_diff or not parent):
            raise ValueError(f"{asset_id} 未绑定可试作的母图")
        if parent:
            parent_candidate_id = parent.get("selected_candidate_id")
            if trial_candidate is not None and trial_candidate != parent_candidate_id:
                image = self.assets_mgr.reference_image(parent, trial_candidate)
                parent_candidate_id = trial_candidate
                trial = True
                p_img = self.ws.rel(image)
            else:
                p_img, stage = self._reference(parent)
                if stage != "selected":
                    p_img = None
            if p_img:
                references.insert(0 if is_diff else len(references), {
                    "role": "identity" if is_portrait else "parent_asset",
                    "label": ("人物设定" if is_portrait else "试作母图" if trial else "已采用母图") + f" · {parent_id} / {parent_candidate_id}",
                    "path": p_img,
                })
            else:
                parent_candidate_id = None
        has_parent_ref = bool(parent_candidate_id)
        waiting_for = (parent_id or "未绑定母图") if (is_diff or parent_id) and not has_parent_ref else None

        # 2. Style anchor
        style_id = asset.get("style_anchor_id") or self.ws.config.get("default_style_anchor")
        style_desc = self.ws.config.get("default_style_prompt", "").strip()
        if style_id and style_id != asset_id and (style_asset := self._asset(style_id)):
            if style_asset.get("appearance") or style_asset.get("prompt_brief"):
                style_desc = (style_asset.get("appearance") or style_asset.get("prompt_brief")).strip()
            s_img, stage = self._reference(style_asset)
            if s_img and stage == "selected":
                references.append({
                    "role": "style_anchor",
                    "label": f"画风锚点 ({style_asset['title']})",
                    "path": s_img,
                })

        # 3. Character appearance anchors
        char_clauses: list[str] = []
        for cid in asset.get("character_ids", []):
            if cid == asset_id or not (c_asset := self._asset(cid)):
                continue
            desc = (c_asset.get("appearance") or c_asset.get("prompt_brief") or c_asset.get("description")).strip()
            if desc and self.ws.config.get("asset_mode") != "author":
                char_clauses.append(f"{c_asset['title']}：{desc.rstrip('。.')}")
            c_img, stage = self._reference(c_asset)
            if c_img and stage == "selected":
                references.append({
                    "role": "character_ref",
                    "label": ("道具" if c_asset["kind"] == "prop" else "人物") + f" · {c_asset['title']}",
                    "asset_id": cid,
                    "path": c_img,
                })

        # 4. Story tension & composition fusion
        core_parts: list[str] = []
        brief = asset.get("render_brief")
        if brief:
            core_parts.append(_sentence(brief))
        elif asset.get("prompt_brief"):
            core_parts.append(_sentence(asset["prompt_brief"]))
        else:
            screen_notes = self._find_screen_tensions(asset_id)
            if screen_notes:
                core_parts.append(_sentence(screen_notes[0]))
            elif asset.get("description"):
                core_parts.append(_sentence(asset["description"]))
        if not brief and asset.get("composition_note"):
            core_parts.append(_sentence(asset["composition_note"]))
        if not brief and char_clauses:
            core_parts.append(_sentence("登场角色特征——" + "；".join(char_clauses)))

        if not brief and asset["leave_dialogue_space"]:
            pct = round(self.ws.config.get("dialogue_box_ratio", 0.25) * 100)
            core_parts.append(f"画面下方约 {pct}% 区域保持层次简洁干净，留出视觉小说对话框阅读空间，避免关键面部或核心道具被遮挡。")

        # A deliberately short art-direction pass replaces the auto-assembled
        # paragraphs. Keep the original notes editable and available for revision.
        if is_diff:
            lead = "编辑所附母图，保持原画幅、机位、光线、笔触和未提及的部分不变。"
            if not brief:
                core_parts = [_sentence(asset.get("prompt_brief") or asset.get("description") or
                                        next(iter(self._find_screen_tensions(asset_id)), "")),
                              _sentence(asset.get("composition_note") or "")]
            # A whitebox or cast sheet cannot stand in for an actual edit source.
            references = [r for r in references if r["role"] == "parent_asset"]
        elif is_portrait:
            references = [r for r in references if r["role"] == "identity"]
            lead = ("4:5 竖幅，单人对白半身像。只画同一人的一个角度，发顶完整，画到胸腹之间，双肩入画。"
                    "头部接近画面高度的一半，脸朝画面右侧微转。缩小到对话框时仍能读出眉眼、嘴形和领口。"
                    "不画场景、文字、边框或设定排版。优先透明 PNG，不支持透明时用单色浅灰底，不画棋盘格。")
            if has_parent_ref:
                lead = "从所附人设提取同一个人的脸型、年龄、发式和衣着，重新细画。" + lead
        elif asset["kind"] == "character":
            lead = "同一人物的全身多视图设定，一张图内等比例并排正面、侧面、背面，统一中性站姿与服饰，素底无字。只展示固定外形，不画剧情动作、表情变化或临时状态。"
        elif asset["kind"] in ("prop", "style_anchor"):
            lead = ""
        elif brief:
            lead = f"{aspect} 画幅。"
            # Identity and style first. A rough layout is an optional geometry guide.
            references.sort(key=lambda r: r["role"] == "blocking_whitebox")
        elif has_base_ref:
            lead = f"仅参考白模的机位和空间关系，绘制一幅完整的 {aspect} 插画。"
        else:
            lead = f"绘制一幅构图完整的 {aspect} 插画。"
        body_text = "".join(core_parts)
        gd = self.resolve_global_directive()
        style_tail = _sentence(style_desc) if style_desc and not is_diff else ""
        negative_tail = _sentence(f"避免{asset['negative_brief']}") if asset.get("negative_brief") and not brief else ""
        shot = f"{lead}{body_text}{negative_tail}"
        conversational_brief = shot if is_diff else shot + (_sentence(gd["instruction"]) or style_tail)
        shot_only_brief = shot if gd["instruction"] else conversational_brief
        reuse_brief = shot if is_diff else shot + "只沿用画风样张的笔触、纸面和色彩关系，人物与场景依照本镜。"

        shot_positive = ((lead if is_portrait else "") + body_text).rstrip("。.") or asset["title"]
        positive_structured = ", ".join(part for part in (
            "" if is_diff else (gd["positive"] or style_desc).rstrip("。."),
            shot_positive,
        ) if part)
        shot_negative = (asset.get("negative_brief") or "").strip()
        default_neg = "speech bubbles, UI box, watermark, text overlay, deformed anatomy, extra limbs"
        negative = ", ".join(
            part for part in (
                gd["negative"] if gd["enabled"] and gd["negative"] else "",
                shot_negative or ("" if gd["enabled"] and gd["negative"] else default_neg),
            )
            if part
        )

        suggested_denoise = 0.35 if (asset["kind"] == "diff" and has_parent_ref) else (0.68 if has_base_ref else 1.0)
        workflow_mode = "img2img_diff" if (asset["kind"] == "diff" and has_parent_ref) else ("control_or_img2img" if has_base_ref else "txt2img")

        return {
            "asset_id": asset_id,
            "aspect": aspect,
            "waiting_for": waiting_for,
            "parent_candidate_id": parent_candidate_id,
            "trial_parent": trial,
            "global_directive": gd,
            # Neutral multi-renderer output formats
            "agent_brief": conversational_brief,
            "shot_only_brief": shot_only_brief,
            "reuse_brief": reuse_brief,
            "detailed_prompt": positive_structured,
            "negative_prompt": negative,
            "channels": {
                "conversational": {
                    "label": "对话式生图智能体（Flow / Gemini / ChatGPT / 即梦等）",
                    "prompt": conversational_brief,
                    "shot_only_prompt": shot_only_brief,
                    "reuse_style_prompt": reuse_brief,
                },
                "node_or_webui": {
                    "label": "节点式 / 参数化生图（ComfyUI / SD WebUI / Flux / Midjourney）",
                    "positive": positive_structured,
                    "negative": negative,
                    "shot_positive": shot_positive,
                    "shot_negative": shot_negative,
                    "global_positive": gd["positive"] if gd["enabled"] and not is_diff else "",
                    "global_negative": gd["negative"] if gd["enabled"] else "",
                    "width": width,
                    "height": height,
                    "mode": workflow_mode,
                    "suggested_denoise": suggested_denoise,
                },
            },
            "references": references,
        }

    def resolve_global_directive(self) -> dict[str, Any]:
        raw = self.ws.config.get("global_directive")
        if not isinstance(raw, dict):
            return {
                "enabled": False,
                "title": "全片全局画风与光影指令",
                "user_preference": "",
                "instruction": "",
                "flow_prefix": "添加全局指令为——（{instruction}）",
                "flow_command": "",
                "positive": "",
                "negative": "",
                "updated_at": "",
            }
        instruction = str(raw.get("instruction") or "").strip()
        prefix = str(raw.get("flow_prefix") or "添加全局指令为——（{instruction}）").strip()
        if instruction:
            flow_cmd = prefix.replace("{instruction}", instruction) if "{instruction}" in prefix else f"{prefix}{instruction}"
        else:
            flow_cmd = ""
        positive = str(raw.get("positive") or "").strip()
        negative = str(raw.get("negative") or "").strip()
        return {
            "enabled": bool(instruction or positive or negative),
            "title": str(raw.get("title") or "全片全局画风与光影指令").strip(),
            "user_preference": str(raw.get("user_preference") or "").strip(),
            "instruction": instruction,
            "flow_prefix": prefix,
            "flow_command": flow_cmd,
            "positive": positive,
            "negative": negative,
            "updated_at": str(raw.get("updated_at") or ""),
        }

    def compose_for_video_clip(self, video_id: str, clip_id: str) -> dict[str, Any]:
        from .videos import VideoManager

        plan = self.videos.get(video_id) if self.videos is not None else VideoManager(self.ws).get_video(video_id)
        if plan is None:
            raise FileNotFoundError(f"找不到长视频筹备单：{video_id}")
        clip = next((c for c in plan["clips"] if c["id"] == clip_id), None)
        if clip is None:
            raise ValueError(f"长视频 {video_id} 中不存在片段 {clip_id}")

        references: list[dict[str, str]] = []
        for field, role, label in (
            ("start_asset_id", "start_frame", "首帧定稿插画"),
            ("end_asset_id", "end_frame", "尾帧定稿插画"),
        ):
            aid = clip.get(field)
            if aid and (asset := self._asset(aid)):
                img, stage, _ = self.assets_mgr.resolve_active_image(aid, asset=asset)
                if img:
                    references.append({
                        "role": role,
                        "label": f"{label} ({aid} · {stage})",
                        "path": self.ws.rel(img),
                    })
        return self.compose_video_prompt(video_id, clip, references)

    def compose_video_prompt(
        self, video_id: str, clip: dict[str, Any], references: list[dict[str, Any]],
    ) -> dict[str, Any]:
        aspect = self._aspect_label()
        style_desc = self.ws.config.get("default_style_prompt", "").strip()
        has_start = any(reference["role"] == "start_frame" for reference in references)
        has_end = any(reference["role"] == "end_frame" for reference in references)
        lead = (
            f"以所附首帧插画作为开场画面，只生成一条 {aspect}、{clip['seconds']:g} 秒的连续镜头。"
            if has_start
            else f"只生成一条 {aspect}、{clip['seconds']:g} 秒的连续镜头。"
        )
        ending = "让动作自然过渡到所附尾帧构图，在尾帧姿态收住。" if has_end else ""
        motion = _sentence(clip.get("prompt_brief") or clip.get("motion_note") or clip["title"])
        extra_motion = _sentence(clip["motion_note"]) if (clip.get("prompt_brief") and clip.get("motion_note")) else ""
        style_clause = "保持与参考插画一致的画风、角色外貌与光影色调。" if references else (_sentence(f"采用{style_desc}") if style_desc else "")
        conversational_brief = f"{lead}{motion}{extra_motion}{ending}{style_clause}无跳切、无字幕或多余水印。"

        return {
            "video_id": video_id,
            "clip_id": clip["id"],
            "seconds": clip["seconds"],
            "aspect": aspect,
            "agent_brief": conversational_brief,
            "channels": {
                "conversational": {
                    "label": "视频生成工具（Flow / 可灵 / 即梦 / Runway / Veo 等）",
                    "prompt": conversational_brief,
                },
                "local_video_nodes": {
                    "label": "本地视频节点（ComfyUI WanVideo / LTXVideo / FramePack 等）",
                    "positive": " ".join(part for part in (motion, extra_motion, ending, style_desc) if part),
                    "negative": "jump cut, subtitles, watermark, camera jitter, morphing face",
                    "seconds": clip["seconds"],
                    "fps": self.ws.fps,
                    "frames": round(clip["seconds"] * self.ws.fps),
                },
            },
            "references": references,
        }
