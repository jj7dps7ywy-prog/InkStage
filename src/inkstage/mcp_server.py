"""Zero-dependency standard JSON-RPC 2.0 stdio MCP Server (supports both NDJSON and Content-Length framing)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, BinaryIO

from . import __version__
from .asset_intake import receive_numbered
from . import sidebar
from .ownership import editing
from .fs import project_lock
from .assets import AssetManager
from .batch_handoff import export_render_handoff
from .bridges.blender import render_asset_base_ref
from .bridges.comfyui import asset_api_graph
from .exporters.nle import export_nle_pack
from .exporters.renpy import export_renpy_kit
from .fs import resolve_local_input
from .production import prepare_project
from .prompts import PromptComposer
from .storyboard import StoryboardManager
from .video_tasks import VideoTaskManager
from .videos import VideoManager
from .workspace import Workspace

MCP_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

START_HERE = (
    "创作或接手作品先调用 inkstage_prepare。只处理当前用户绑定的项目，不需要其他会话、示例作品或预设编号。"
    "直接使用用户给的故事作为 text，否则省略 text 自动读取 manuscript 和已有分镜。原稿只是创作素材。"
    "先确认人设和物品由谁准备。needs_asset_mode 时询问作者，已明确则直接传 asset_mode；不得代选。"
    "author 只交接编号和收件位置，跳过人设、物品提示词。agent 依据正文提取固定外形，合理补全缺项并注明推定，"
    "用 inkstage_upsert_asset 更新对应 render_brief 后刷新交接。每人一张中性全身正侧背多视图，动作和临时状态只进分镜。"
    "两种分工均不授权调用生成工具。用户另有具体协作要求时仅按指定范围协助。"
    "制作已获授权时用 apply=true, pack=true 自动建档并生成待渲染包，只读时省略两个开关。"
    "交付 handoff.page_path 和 decisions。waiting 自动排队，无需逐项追问。"
    "如有 incoming，先按其中的 manifest_path 收图。收到回图用 inkstage_receive_numbered 的 candidates_only=true，按用户选择采用，再调用 inkstage_prepare。"
)

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "inkstage_prepare",
        "description": START_HERE,
        "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "project_dir": {"type": "string", "description": "当前作品目录，默认用绑定目录。可绑定空目录。"},
                "asset_mode": {"type": "string", "enum": ["author", "agent"], "description": "仅传作者明确选择。author 自备人设和物品，agent 只协助补全外形提示词。按作品保存。"},
                "source": {"type": "string", "description": "可选，仅编排 manuscript 内这一个文件名。"},
                "text": {"type": "string", "description": "想法、故事或剧本，与 source 二选一。"},
                "apply": {"type": "boolean", "default": False, "description": "初始化空工程、保存新增分镜和资产，保留既有编辑。"},
                "pack": {"type": "boolean", "default": False, "description": "配合 apply 生成或刷新 production-ready。"},
                "expected_revision": {"type": "string", "description": "可选，核对预览返回的 revision。"},
            },
        },
    },
    {
        "name": "inkstage_status",
        "description": "读取视觉小说工作区概览、健康体检报告（doctor）、收件箱待归位文件列表与可用渲染桥（Blender/ComfyUI）状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string", "description": "可选：项目根目录路径（省略则使用默认绑定项目）"},
            },
        },
    },
    {
        "name": "inkstage_read_manuscript",
        "description": "列出项目 manuscript/ 下的小说原文文件，或读取指定原文全文用于改编分屏与提炼插画提示词。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "name": {"type": "string", "description": "可选：原文文件名（省略则仅返回所有原文列表与字数摘要）"},
            },
        },
    },
    {
        "name": "inkstage_set_global_directive",
        "description": "设置或更新项目的「全片全局画风指令」（含对话式智能体首句指令与 ComfyUI 全局正/负向提示词）。AI Agent 在分析完小说原文并结合用户画风偏好后，应在生成分镜提示词时同步调用此工具自动补全全局指令。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "title": {"type": "string", "description": "全局指令标题，如：全片全局画风与光影指令"},
                "user_preference": {"type": "string", "description": "创作者原始画风偏好描述"},
                "instruction": {"type": "string", "description": "润色后可直接注入 Google Flow / Gemini 等智能体的对话式全局指令正文"},
                "flow_prefix": {"type": "string", "description": "可选：注入前缀模板，默认 '添加全局指令为——（{instruction}）'"},
                "positive": {"type": "string", "description": "ComfyUI / SD 全局正向画风提示词（将通过独立全局节点串联每镜）"},
                "negative": {"type": "string", "description": "ComfyUI / SD 全局负向约束提示词"},
                "clear": {"type": "boolean", "description": "传 true 清空全局指令"},
            },
        },
    },
    {
        "name": "inkstage_upsert_asset",
        "description": "创建或更新视觉资产（cg 高张力插画 / bg 场景背景 / character 角色定稿卡 / portrait 对白半身像 / prop 物品道具 / style_anchor 画风锚点 / diff 局部差分）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "id": {"type": "string", "description": "资产稳定 ID，如 cg-rain-turnback"},
                "kind": {"type": "string", "enum": ["cg", "bg", "character", "portrait", "prop", "style_anchor", "diff"]},
                "title": {"type": "string"},
                "appearance": {"type": "string", "description": "角色外观或画风核心视觉特征"},
                "prompt_brief": {"type": "string", "description": "画面核心剧情张力与动作描述"},
                "render_brief": {"type": "string", "description": "独立出图短稿或衍生编辑指令，省去自动拼接的长设定"},
                "composition_note": {"type": "string", "description": "机位、构图与空间锚点说明"},
                "negative_brief": {"type": "string"},
                "character_ids": {"type": "array", "items": {"type": "string"}},
                "style_anchor_id": {"type": "string"},
                "parent_asset_id": {"type": "string"},
                "leave_dialogue_space": {"type": "boolean"},
                "blender": {
                    "type": "object",
                    "description": "可选 Blender 构图绑定，如 {scene:'blender/stage.blend', camera:'Wide', frame:1}",
                },
            },
            "required": ["id"],
        },
    },
    {
        "name": "inkstage_compose_prompt",
        "description": "为插画资产生成提示词和参考路径，或预览视频片段的提示词草稿。需要固定采用版本时，用 PV 视频任务包交接。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_id": {"type": "string", "description": "视觉资产 ID（与 video_id 二选一）"},
                "video_id": {"type": "string", "description": "长视频筹备单 ID"},
                "clip_id": {"type": "string", "description": "长视频片段 ID"},
            },
        },
    },
    {
        "name": "inkstage_import_candidate",
        "description": "将生成的候选图片导入指定视觉资产的画廊（支持外部文件路径或项目 inbox/ 文件名），所有旧候选自动保留。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_id": {"type": "string"},
                "file_path": {"type": "string", "description": "本地图片路径，或 inbox/<文件名>"},
                "source": {"type": "string"},
                "model": {"type": "string"},
                "prompt_used": {"type": "string"},
                "note": {"type": "string"},
                "select": {"type": "boolean", "description": "传 true 立即采用，默认仅导入候选"},
            },
            "required": ["asset_id", "file_path"],
        },
    },
    {
        "name": "inkstage_select_candidate",
        "description": "在画廊候选中一键切换指定资产（或视频片段）的当前采用项。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_id": {"type": "string"},
                "video_id": {"type": "string"},
                "clip_id": {"type": "string"},
                "candidate_id": {"type": "string", "description": "候选 ID（如 c002 或 v001），传空字符串可取消采用"},
            },
            "required": ["candidate_id"],
        },
    },
    {
        "name": "inkstage_import_markdown_chapter",
        "description": "将 Markdown 格式的视觉小说剧本分屏稿导入为结构化章节，并自动为新出现的画面 ID 创建待出图资产槽位。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "markdown": {"type": "string", "description": "完整 Markdown 分屏剧本内容"},
                "chapter_id": {"type": "string", "description": "省略时自动分配未使用的章节 ID"},
                "replace": {"type": "boolean", "description": "明确替换 chapter_id 指定的已有章节，默认拒绝覆盖"},
                "expected_revision": {"type": "string", "description": "仅当目标章节仍与读取时的 SHA-256 一致时替换"},
                "source_manuscript": {"type": "string", "description": "可选：对应的小说原文文件名"},
                "auto_create_assets": {"type": "boolean"},
            },
            "required": ["markdown"],
        },
    },
    {
        "name": "inkstage_upsert_chapter",
        "description": "以结构化 JSON 创建或更新剧本章节及其分屏列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "chapter": {"type": "object", "description": "包含 id, title, screens[] 的章节对象"},
            },
            "required": ["chapter"],
        },
    },
    {
        "name": "inkstage_upsert_video",
        "description": "创建或更新长视频/PV 筹备单，片段可直接通过 start_asset_id / end_asset_id 复用已定稿的高张力插画 CG。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "video": {"type": "object", "description": "包含 id, title, clips[], audio_tracks[] 的长视频筹备对象"},
            },
            "required": ["video"],
        },
    },
    {
        "name": "inkstage_render_blender_ref",
        "description": "调用本机 Blender 从绑定的 .blend 场景为指定资产渲染构图白模底图 base_ref.png。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_id": {"type": "string"},
            },
            "required": ["asset_id"],
        },
    },
    {
        "name": "inkstage_export",
        "description": "导出视觉小说工程包（含离线浏览器试玩 preview.html）或剪辑时间线包（Final Cut Pro XML、CMX 3600 EDL、剪辑素材）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "target": {"type": "string", "enum": ["renpy", "nle"]},
                "video_id": {"type": "string", "description": "当 target='nle' 时必填"},
                "chapter_ids": {"type": "array", "items": {"type": "string"}},
                "export_name": {"type": "string"},
                "allow_fallback": {"type": "boolean", "description": "是否允许未定稿画面使用白模/占位回退"},
                "managed": {"type": "boolean", "description": "导出 Ren'Py 时将可更新内容隔离在 game/inkstage_generated/"},
                "build_roughcut": {"type": "boolean"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "inkstage_build_handoff",
        "description": "生成渠道中立的批量生图交接页（handoff.html）与机器收件清单（intake.json），自动打包参考白模/母图并防重收旧图。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_ids": {"type": "array", "items": {"type": "string"}, "description": "可选：指定纳入的资产编号列表"},
                "batch_name": {"type": "string"},
                "trial_parents": {"type": "object", "additionalProperties": {"type": "string"},
                                  "description": "试作所用母图编号到候选编号的映射，不切换采用"},
                "replace": {"type": "boolean", "description": "仅在明确要求更新已有批次时使用，须指定 batch_name"},
                "only_pending": {"type": "boolean", "description": "仅纳入未采用且无需等待母图的资产"},
                "section": {"type": "string", "enum": ["all", "character", "portrait", "prop", "scene", "diff"], "description": "按资产类型分区导出（人物/对白半身像/物品/剧情母图/局部差分），避免混装"},
                "channel": {"type": "string", "enum": ["conversational", "node"]},
                "source": {"type": "string"},
                "model": {"type": "string"},
            },
        },
    },
    {
        "name": "inkstage_receive_numbered",
        "description": "按编号收件清单（intake.json）校验项目 inbox/ 中的批量成图。传 apply=true 时在整批通过后导入并采用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "manifest_path": {"type": "string", "description": "收件清单路径（如 exports/handoff-.../intake.json）"},
                "candidates_only": {"type": "boolean", "description": "仅收取已匹配项为候选，不要求整批到齐，不切换采用"},
                "apply": {"type": "boolean", "description": "false 为仅校验，true 为校验通过后整批导入并采用"},
            },
            "required": ["manifest_path"],
        },
    },
    {
        "name": "inkstage_comfyui_graph",
        "description": "为指定静态资产生成便携式 ComfyUI API 节点图 JSON（自动按白模/母图区分 txt2img 或 img2img）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "asset_id": {"type": "string"},
                "checkpoint": {"type": "string", "description": "ComfyUI 中实际的 checkpoint 模型文件名"},
                "input_image": {"type": "string", "description": "可选：图生图时 ComfyUI input/ 中的参考文件名"},
                "seed": {"type": "integer"},
            },
            "required": ["asset_id", "checkpoint"],
        },
    },
    {
        "name": "inkstage_pv_keyframe",
        "description": "为 PV 视频片段绑定首尾帧资产，或正式采用某候选图作为该镜关键帧。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "video_id": {"type": "string"},
                "clip_id": {"type": "string"},
                "role": {"type": "string", "enum": ["start", "end"]},
                "asset_id": {"type": "string"},
                "candidate_id": {"type": "string", "description": "提供时执行关键帧采用；省略时仅绑定资产"},
                "create": {"type": "boolean", "description": "省略 asset_id 时自动新建对应关键帧资产"},
            },
            "required": ["video_id", "clip_id", "role"],
        },
    },
    {
        "name": "inkstage_pv_task",
        "description": "为已采用关键帧的 PV 镜头发布不可变视频任务包（含提示词与首尾帧 PNG 快照）；省略 clip_id 则批量补齐所有就绪镜头。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_dir": {"type": "string"},
                "video_id": {"type": "string"},
                "clip_id": {"type": "string"},
            },
            "required": ["video_id"],
        },
    },
]


class MCPDispatcher:
    def __init__(self, default_project: Path | str | None = None, *, panel=False):
        self.panel = sidebar.Sidebar() if panel else None
        self.default_project = Path(default_project).expanduser().resolve() if default_project else None

    def _open_ws(self, args: dict[str, Any]) -> Workspace:
        return Workspace(args.get("project_dir") or self.default_project or os.environ.get("INKSTAGE_PROJECT") or Path.cwd())

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "inkstage_panel":
            return {"status": "choose_project"}
        if self.panel:
            if name == "inkstage_panel_action":
                return self.panel.action(arguments)
            key = arguments.get("session_key", "")
            ws = self.panel.active(key)
            with editing(ws.root, key):
                params = {k: v for k, v in arguments.items() if k != "session_key"}
                params["project_dir"] = str(ws.root)
                return self._execute(name, params)
        if name == "inkstage_prepare":
            return self._execute(name, arguments)
        with project_lock(self._open_ws(arguments).root):
            return self._execute(name, arguments)

    def _execute(self, name, arguments):
        if name == "inkstage_prepare":
            root = arguments.get("project_dir") or self.default_project or os.environ.get("INKSTAGE_PROJECT")
            if not root:
                root = self._open_ws(arguments).root
            result = prepare_project(root, **{k: v for k, v in arguments.items() if k != "project_dir"})
            # Long novels stay in the workspace. Agents need the queue and just a sample.
            if result.get("asset_mode") == "agent":
                result["brief_requests"] = [
                    {"id": row["asset_id"], "title": row["title"], "kind": row["kind"]}
                    for row in result["render"] if row["kind"] in ("character", "prop")
                ]
                if result["brief_requests"] and result["applied"] and not result["incoming"]:
                    result["next_action"] = ("核对 brief_requests 的外形设定。仅对未补全项按原文补写固定外形，"
                                             "推定项注明建议。用 inkstage_upsert_asset 更新原编号后刷新交接包。"
                                             "已补全则直接交付，不派生人物动作或临时状态。")
            result["outline_count"] = len(result["outline"])
            result["outline"] = result["outline"][:12]
            return result
        ws = self._open_ws(arguments)
        if name == "inkstage_status":
            return {
                "doctor": ws.doctor(tools=ws.tools_report(offline=True)) if self.panel else ws.doctor(),
                "inbox": ws.scan_inbox(),
                "manuscripts": ws.list_manuscripts(),
                "revision": ws.compute_revision(),
            }
        if name == "inkstage_read_manuscript":
            mname = arguments.get("name")
            if not mname:
                return {"manuscripts": ws.list_manuscripts()}
            return {"name": mname, "content": ws.read_manuscript(mname)}
        if name == "inkstage_set_global_directive":
            cfg = ws.update_directive(arguments)
            return {
                "project": cfg,
                "global_directive": PromptComposer(ws).resolve_global_directive(),
            }
        if name == "inkstage_upsert_asset":
            payload = {k: v for k, v in arguments.items() if k != "project_dir"}
            return {"asset": AssetManager(ws).upsert_asset(payload)}
        if name == "inkstage_compose_prompt":
            composer = PromptComposer(ws)
            if arguments.get("asset_id"):
                return composer.compose_for_asset(arguments["asset_id"])
            if arguments.get("video_id") and arguments.get("clip_id"):
                return composer.compose_for_video_clip(arguments["video_id"], arguments["clip_id"])
            raise ValueError("请提供 asset_id，或同时提供 video_id 与 clip_id")
        if name == "inkstage_import_candidate":
            am = AssetManager(ws)
            raw_path = str(arguments["file_path"]).strip()
            if raw_path.startswith("inbox/"):
                src = ws.resolve_inbox_file(raw_path)
            else:
                src = resolve_local_input(raw_path, fallback_root=ws.root)
            cand = am.add_candidate(
                arguments["asset_id"],
                src,
                source=arguments.get("source") or "Agent MCP 导入",
                model=arguments.get("model") or "",
                prompt_used=arguments.get("prompt_used") or "",
                note=arguments.get("note") or "",
                select=arguments.get("select") is True,
            )
            return {"candidate": cand}
        if name == "inkstage_select_candidate":
            cid = arguments.get("candidate_id") or None
            if arguments.get("asset_id"):
                return {"asset": AssetManager(ws).select_candidate(arguments["asset_id"], cid)}
            if arguments.get("video_id") and arguments.get("clip_id"):
                return {"video": VideoManager(ws).select_clip_candidate(arguments["video_id"], arguments["clip_id"], cid)}
            raise ValueError("请指定 asset_id 或 video_id + clip_id")
        if name == "inkstage_import_markdown_chapter":
            return StoryboardManager(ws).import_markdown(
                arguments["markdown"],
                chapter_id=arguments.get("chapter_id"),
                source_manuscript=arguments.get("source_manuscript"),
                auto_create_assets=bool(arguments.get("auto_create_assets", True)),
                replace=arguments.get("replace", False),
                expected_revision=arguments.get("expected_revision"),
            )
        if name == "inkstage_upsert_chapter":
            return {"chapter": StoryboardManager(ws).upsert_chapter(arguments["chapter"])}
        if name == "inkstage_upsert_video":
            return {"video": VideoManager(ws).upsert_video(arguments["video"])}
        if name == "inkstage_render_blender_ref":
            return {"asset": render_asset_base_ref(ws, arguments["asset_id"])}
        if name == "inkstage_export":
            target = arguments["target"]
            if target == "renpy":
                return export_renpy_kit(
                    ws,
                    chapter_ids=arguments.get("chapter_ids"),
                    export_name=arguments.get("export_name"),
                    allow_fallback=bool(arguments.get("allow_fallback", True)),
                    managed=bool(arguments.get("managed", False)),
                )
            if target == "nle":
                vid = arguments.get("video_id")
                if not vid:
                    raise ValueError("导出 nle 工程包时需提供 video_id")
                return export_nle_pack(
                    ws,
                    vid,
                    export_name=arguments.get("export_name"),
                    build_roughcut=bool(arguments.get("build_roughcut", True)),
                )
            raise ValueError(f"未知的导出目标：{target}")
        if name == "inkstage_build_handoff":
            return export_render_handoff(
                ws,
                asset_ids=arguments.get("asset_ids"),
                batch_name=arguments.get("batch_name") or None,
                trial_parents=arguments.get("trial_parents"),
                replace=arguments.get("replace", False),
                only_pending=bool(arguments.get("only_pending", False)),
                section=str(arguments.get("section") or "all"),
                channel=str(arguments.get("channel") or "conversational"),
                source=str(arguments.get("source") or "批量生图交接"),
                model=str(arguments.get("model") or ""),
            )
        if name == "inkstage_receive_numbered":
            manifest = resolve_local_input(arguments["manifest_path"], fallback_root=ws.root)
            return receive_numbered(ws, manifest, apply=arguments.get("apply", False),
                                    candidates_only=arguments.get("candidates_only", False))
        if name == "inkstage_comfyui_graph":
            return {
                "graph": asset_api_graph(
                    ws,
                    arguments["asset_id"],
                    checkpoint=arguments["checkpoint"],
                    input_image=arguments.get("input_image", ""),
                    seed=arguments.get("seed"),
                )
            }
        if name == "inkstage_pv_keyframe":
            vid, cid, role = arguments["video_id"], arguments["clip_id"], arguments["role"]
            if arguments.get("candidate_id"):
                return {
                    "approval": VideoTaskManager(ws).adopt_keyframe(
                        vid, cid, role, arguments["asset_id"], arguments["candidate_id"],
                    )
                }
            return {
                "clip": VideoManager(ws).bind_keyframe(
                    vid, cid, role, arguments.get("asset_id"), create=bool(arguments.get("create", False)),
                )
            }
        if name == "inkstage_pv_task":
            manager = VideoTaskManager(ws)
            vid = arguments["video_id"]
            if arguments.get("clip_id"):
                return {"task": manager.create(vid, arguments["clip_id"])}
            return manager.create_ready(vid)
        raise KeyError(f"未知的 MCP 工具：{name}")

    def handle_rpc(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        # Notifications do not carry an id and expect no response
        if msg_id is None:
            return None

        if method == "initialize":
            requested = params.get("protocolVersion")
            protocol = requested if requested in MCP_VERSIONS else MCP_VERSIONS[0]
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {}, **({"resources": {}} if self.panel else {})},
                    "instructions": (("先调用 inkstage_panel，让用户在侧栏选择工作内容。仅使用本会话侧栏传入的 session_key。"
                                      "没有该值时请在侧栏内操作，不得自行接管其他会话。") if self.panel else "") + START_HERE,
                    "serverInfo": {"name": "inkstage", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if self.panel and method == "resources/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": [sidebar.RESOURCE]}}
        if self.panel and method == "resources/read" and params.get("uri") == sidebar.URI:
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"contents": [sidebar.resource()]}}
        if method == "tools/list":
            specs = TOOLS_SPEC
            if self.panel:
                import copy
                specs = copy.deepcopy(TOOLS_SPEC)
                for spec in specs:
                    schema = spec["inputSchema"]
                    schema["properties"].pop("project_dir", None)
                    schema["properties"]["session_key"] = {"type": "string", "description": "仅用本会话侧栏分配的编辑凭据，不向其他会话转发。"}
                    schema.setdefault("required", []).append("session_key")
                specs = sidebar.TOOLS + specs
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": specs}}
        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}
            try:
                output = self.call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        **({"structuredContent": output} if tool_name.startswith("inkstage_panel") else {}),
                        "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def read_mcp_message(stream: BinaryIO) -> tuple[dict[str, Any] | None, str]:
    """Read one JSON-RPC message supporting both NDJSON and Content-Length headers."""
    while True:
        line = stream.readline()
        if not line:
            return None, "ndjson"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            return json.loads(stripped.decode("utf-8")), "ndjson"
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            if not body:
                return None, "header"
            return json.loads(body.decode("utf-8")), "header"


def write_mcp_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "header":
        stream.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(default_project: Path | str | None = None, *, panel=False) -> None:
    dispatcher = MCPDispatcher(default_project, panel=panel)
    try:
        _serve(dispatcher)
    finally:
        if dispatcher.panel:
            dispatcher.panel.shutdown()


def _serve(dispatcher):
    inp = sys.stdin.buffer
    out = sys.stdout.buffer
    while True:
        msg, framing = read_mcp_message(inp)
        if msg is None:
            break
        reply = dispatcher.handle_rpc(msg)
        if reply is not None:
            write_mcp_message(out, reply, framing)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Inkstage standard stdio MCP server.")
    parser.add_argument("-p", "--project", type=Path, help="Default visual novel workspace directory")
    args = parser.parse_args(argv)
    serve_stdio(args.project)


if __name__ == "__main__":
    main()
