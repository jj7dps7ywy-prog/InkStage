"""Unified command-line interface for human creators and terminal-based AI Agent Harnesses."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import DEVELOPMENT_VERSION, __version__
from .asset_intake import receive_numbered
from .assets import AssetManager
from .batch_handoff import export_render_handoff
from .bridges.blender import inspect_blend, render_asset_base_ref, render_video_clip_preview
from .bridges.comfyui import asset_api_graph
from .demo import populate_demo_workspace
from .exporters.nle import export_nle_pack
from .exporters.renpy import export_renpy_kit
from .fs import read_json, resolve_local_input, write_json
from .mcp_server import serve_stdio
from .production import prepare_project
from .prompts import PromptComposer
from .schema import ASSET_KINDS
from .server import run_server
from .storyboard import StoryboardManager
from .videos import VideoManager
from .video_tasks import VideoTaskManager
from .workspace import Workspace


def _parse_canvas(spec: str) -> tuple[int, int]:
    sep = "x" if "x" in spec.lower() else ":"
    parts = spec.lower().split(sep)
    if len(parts) != 2:
        raise ValueError(f"画幅格式须为 宽x高（如 1920x1080），收到：{spec}")
    return int(parts[0].strip()), int(parts[1].strip())


def _open_workspace(explicit: Path | None) -> Workspace:
    env_dir = os.environ.get("INKSTAGE_PROJECT")
    target = explicit or (Path(env_dir) if env_dir else Path.cwd())
    return Workspace(target)


def _emit(payload: Any, as_json: bool, human_lines: list[str] | None = None) -> None:
    if as_json or human_lines is None:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in human_lines:
            print(line)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-p", "--project", dest="_sub_project", type=Path, default=argparse.SUPPRESS,
        help="视觉小说项目根目录（可在主命令或子命令任意位置传入）",
    )
    common.add_argument(
        "--json", dest="_sub_json", action="store_true", default=argparse.SUPPRESS,
        help="以机器可读的 JSON 格式输出结果（可在任意位置传入）",
    )

    parser = argparse.ArgumentParser(
        prog="inkstage",
        description="Inkstage: Visual-novel-first asset gallery, storyboard workbench, and cross-harness agent CLI.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"inkstage {DEVELOPMENT_VERSION} (Python {__version__})")
    parser.add_argument("-p", "--project", type=Path, help="视觉小说项目根目录（默认使用 INKSTAGE_PROJECT 或当前目录）")
    parser.add_argument("--json", action="store_true", help="以机器可读的 JSON 格式输出结果")

    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", parents=[common], help="在目标目录初始化一个新的视觉小说工作区")
    p_init.add_argument("directory", nargs="?", type=Path, default=Path("."), help="项目目录路径")
    p_init.add_argument("--id", dest="project_id", help="项目稳定英文 ID")
    p_init.add_argument("--title", default="未命名视觉小说", help="作品标题")
    p_init.add_argument("--canvas", default="1920x1080", help="画幅分辨率，如 1920x1080 或 1280x720")
    p_init.add_argument("--fps", type=int, default=24, help="视频/时间线基准帧率")
    p_init.add_argument("--style", default="极具叙事张力的日系厚涂视觉小说插画，戏剧化光影，构图干净", help="默认全作画风提示")
    p_init.add_argument("--demo", action="store_true", help="注入原创开源演示章节《雨夜琴房》样例数据")

    p_prepare = sub.add_parser("prepare", parents=[common], help="自动编排故事并按依赖生成制作清单，默认只预览")
    inputs = p_prepare.add_mutually_exclusive_group()
    inputs.add_argument("--source", help="仅处理 manuscript 中的指定原稿，默认按自然顺序读取全部原稿")
    inputs.add_argument("--text", help="直接提供故事或剧本正文")
    inputs.add_argument("--file", type=Path, help="从指定的本地 UTF-8 文本文件读取，- 表示标准输入")
    p_prepare.add_argument("--apply", action="store_true", help="保存新分镜与资产，显式绑定的空项目会自动初始化")
    p_prepare.add_argument("--asset-mode", choices=("author", "agent"), help="作者自备人设及物品，或 Agent 补全外形提示词")
    p_prepare.add_argument("--pack", action="store_true", help="同时生成或更新待渲染交接包 production-ready")
    p_prepare.add_argument("--expected-revision", help="可选，要求项目版本与预览一致")

    # status & doctor
    sub.add_parser("status", parents=[common], help="查看项目资产、章节分屏、长视频与收件箱状态概览")
    sub.add_parser("doctor", parents=[common], help="执行非破坏性健康自检（缺图、音频缺失、工具可用性）")

    # directive (global style & lighting directive)
    p_dir = sub.add_parser("directive", parents=[common], help="查看或设置全片全局画风指令（自动置顶至批量交接包与 ComfyUI 全局节点）")
    dir_sub = p_dir.add_subparsers(dest="dir_action", required=True)
    dir_sub.add_parser("show", parents=[common], help="查看当前全局指令")
    dir_set = dir_sub.add_parser("set", parents=[common], help="写入或更新项目全局画风指令")
    dir_set.add_argument("--title", help="全局指令标题")
    dir_set.add_argument("--preference", help="创作者原始画风偏好说明")
    dir_set.add_argument("--instruction", help="润色后的对话式全局指令正文")
    dir_set.add_argument("--flow-prefix", help="对话式智能体注入模板，默认：添加全局指令为——（{instruction}）")
    dir_set.add_argument("--positive", help="ComfyUI / 节点管线全局正向画风提示词")
    dir_set.add_argument("--negative", help="ComfyUI / 节点管线全局负向约束提示词")
    dir_set.add_argument("--clear", action="store_true", help="清空当前全局指令")

    # manuscript
    p_ms = sub.add_parser("manuscript", parents=[common], help="列出或读取小说原文")
    ms_sub = p_ms.add_subparsers(dest="ms_action", required=True)
    ms_sub.add_parser("list", parents=[common], help="列出 manuscript/ 下的所有原文文件")
    ms_show = ms_sub.add_parser("show", parents=[common], help="输出指定原文内容")
    ms_show.add_argument("name", help="原文文件名")

    # asset
    p_asset = sub.add_parser("asset", parents=[common], help="管理插画 CG、场景背景、角色卡、画风锚点与候选画廊")
    as_sub = p_asset.add_subparsers(dest="asset_action", required=True)

    as_list = as_sub.add_parser("list", parents=[common], help="列出视觉资产及候选进度")
    as_list.add_argument("--kind", choices=ASSET_KINDS, help="按类别筛选")

    as_up = as_sub.add_parser("upsert", parents=[common], help="创建或更新资产定义")
    as_up.add_argument("id", help="资产 ID，如 cg-rain-turnback")
    as_up.add_argument("--kind", choices=ASSET_KINDS, default="cg")
    as_up.add_argument("--title", help="显示名称")
    as_up.add_argument("--appearance", help="角色外观或画风核心视觉特征")
    as_up.add_argument("--render-brief", help="用于实际出图的短稿，留空时按原设定合成")
    as_up.add_argument("--brief", help="核心剧情张力与画面描述")
    as_up.add_argument("--composition", help="机位、构图与空间锚点说明")
    as_up.add_argument("--negative", help="负向避忌说明")
    as_up.add_argument("--character", action="append", default=[], help="关联登场角色资产 ID（可多次指定）")
    as_up.add_argument("--style-anchor", help="指定画风锚点资产 ID")
    as_up.add_argument("--parent", help="父资产 ID（用于局部差分 diff）")
    dialogue_space = as_up.add_mutually_exclusive_group()
    dialogue_space.add_argument("--leave-dialogue-space", action="store_true", help="在该资产提示词里明确要求对白留白")
    dialogue_space.add_argument("--no-dialogue-space", action="store_true", help="为该资产关闭对白留白要求")
    as_up.add_argument("--blend-scene", help="可选绑定 .blend 相对路径，如 blender/stage.blend")
    as_up.add_argument("--blend-camera", help="可选绑定 Blender 相机名")
    as_up.add_argument("--blend-frame", type=int, help="可选绑定 Blender 帧号")

    as_imp = as_sub.add_parser("import", parents=[common], help="将一张或多张图片批量导入资产候选画廊")
    as_imp.add_argument("asset_id")
    as_imp.add_argument("files", nargs="+", type=Path, help="本地图片文件路径（支持多选）")
    as_imp.add_argument("--source", default="CLI 导入")
    as_imp.add_argument("--model", default="")
    as_imp.add_argument("--note", default="")
    as_imp.add_argument("--select", action="store_true", help="将最后导入的一张直接设为当前采用图")

    as_inb = as_sub.add_parser("import-inbox", parents=[common], help="从项目 inbox/ 批量归位候选图片")
    as_inb.add_argument("asset_id")
    as_inb.add_argument("names", nargs="+", help="inbox/ 中的文件名")
    as_inb.add_argument("--select", action="store_true", help="明确采用最后一张，默认仅导入候选")
    as_inb.add_argument("--move", action="store_true", help="归位后从 inbox/ 移出原文件")

    as_intake = as_sub.add_parser("receive-numbered", parents=[common], help="按编号检查或回收一批收件箱图片")
    as_intake.add_argument("manifest", type=Path)
    as_intake.add_argument("--candidates-only", action="store_true", help="只将已匹配的图片导入为候选，允许分批回图，不切换采用")
    as_intake.add_argument("--apply", action="store_true", help="整批校验通过后导入并采用")

    as_ho = as_sub.add_parser("handoff", parents=[common], help="生成渠道中立的批量生图交接页 (handoff.html) 与编号收件单 (intake.json)")
    as_ho.add_argument("asset_ids", nargs="*", help="指定要交接的资产编号（省略则纳入所有非画风锚点资产）")
    as_ho.add_argument("--name", help="自定义批次目录名")
    as_ho.add_argument("--trial-parent", action="append", default=[], metavar="ID=CANDIDATE", help="指定衍生试作的母图候选，可重复")
    as_ho.add_argument("--pending", action="store_true", help="仅纳入未采用且无需等待母图的资产")
    as_ho.add_argument("--replace", action="store_true", help="成功生成后替换 --name 指定的已有生图交接包")
    as_ho.add_argument("--section", choices=("all", "character", "portrait", "prop", "scene", "diff"), default="all", help="按资产分区导出（人物 / 对白半身像 / 物品 / 剧情母图 / 局部差分 / 全部）")
    as_ho.add_argument("--channel", choices=("conversational", "node"), default="conversational", help="交接页默认显示的提示词格式")
    as_ho.add_argument("--source", default="批量生图交接", help="写入收件清单的来源标记")
    as_ho.add_argument("--model", default="", help="可选：记录预设渲染模型名称")

    as_ref = as_sub.add_parser("set-ref", parents=[common], help="为资产设置构图/白模参考底图")
    as_ref.add_argument("asset_id")
    as_ref.add_argument("file", type=Path)

    as_sel = as_sub.add_parser("select", parents=[common], help="一键切换资产的当前采用候选图")
    as_sel.add_argument("asset_id")
    as_sel.add_argument("candidate_id", help="候选 ID（如 c002，传 none 取消采用）")

    as_pmt = as_sub.add_parser("prompt", parents=[common], help="合成该资产可直接交给生图工具/智能体的提示词与参考清单")
    as_pmt.add_argument("asset_id")

    as_comfy = as_sub.add_parser("comfyui", parents=[common], help="导出静态资产的 ComfyUI API 工作流 JSON")
    as_comfy.add_argument("asset_id")
    as_comfy.add_argument("--checkpoint", required=True, help="ComfyUI 中实际显示的 checkpoint 文件名")
    as_comfy.add_argument("--input-image", default="", help="可选，从 ComfyUI 输入目录读取的图生图参考文件名")
    as_comfy.add_argument("--seed", type=int)
    as_comfy.add_argument("--output", type=Path, help="写入 UTF-8 JSON 文件，省略则输出到控制台")

    as_rnd = as_sub.add_parser("render-ref", parents=[common], help="调用本机 Blender 从绑定的 .blend 渲染构图白模底图")
    as_rnd.add_argument("asset_id")
    as_rnd.add_argument("--blender", type=Path)

    # scene (storyboard)
    p_sc = sub.add_parser("scene", parents=[common], help="管理剧本章节与分屏故事板")
    sc_sub = p_sc.add_subparsers(dest="scene_action", required=True)
    sc_sub.add_parser("list", parents=[common], help="列出所有剧本章节与分屏数量")

    sc_imp = sc_sub.add_parser("import-md", parents=[common], help="导入 Markdown 分屏剧本并自动创建缺失资产槽位")
    sc_imp.add_argument("file", type=Path, help="Markdown 剧本文件路径")
    sc_imp.add_argument("--id", dest="chapter_id", help="指定章节 ID")
    sc_imp.add_argument("--replace", action="store_true", help="明确替换 --id 指定的已有章节")
    sc_imp.add_argument("--manuscript", help="关联的原文文件名")
    sc_imp.add_argument("--no-auto-assets", action="store_true", help="不自动创建新发现的资产槽位")

    sc_exp = sc_sub.add_parser("export-md", parents=[common], help="将指定章节导出为可读 Markdown 分屏剧本")
    sc_exp.add_argument("chapter_id")

    # video
    p_vid = sub.add_parser("video", parents=[common], help="管理 1-2 段长视频 / PV 筹备区")
    vd_sub = p_vid.add_subparsers(dest="video_action", required=True)
    vd_sub.add_parser("list", parents=[common], help="列出所有长视频筹备单")

    vd_up = vd_sub.add_parser("upsert", parents=[common], help="从 JSON 文件创建或更新长视频筹备单")
    vd_up.add_argument("file", type=Path)

    vd_imp = vd_sub.add_parser("import-clip", parents=[common], help="为指定长视频片段导入候选视频")
    vd_imp.add_argument("video_id")
    vd_imp.add_argument("clip_id")
    vd_imp.add_argument("file", type=Path)
    vd_imp.add_argument("--trim-in", help="可选：长片裁切起始秒数")
    vd_imp.add_argument("--task", help="按该镜视频任务的关键帧快照接收成片")
    vd_imp.add_argument("--source", default="CLI 导入")
    vd_imp.add_argument("--model", default="")
    vd_imp.add_argument("--note", default="")
    vd_imp.add_argument("--select", action="store_true")

    vd_sel = vd_sub.add_parser("select-clip", parents=[common], help="切换长视频片段的当前采用候选")
    vd_sel.add_argument("video_id")
    vd_sel.add_argument("clip_id")
    vd_sel.add_argument("candidate_id")

    vd_pmt = vd_sub.add_parser("prompt", parents=[common], help="预览视频片段的提示词草稿")
    vd_pmt.add_argument("video_id")
    vd_pmt.add_argument("clip_id")

    vd_kf = vd_sub.add_parser("adopt-keyframe", parents=[common], help="采用回收后的关键帧候选")
    vd_kf.add_argument("video_id")
    vd_kf.add_argument("clip_id")
    vd_kf.add_argument("role", choices=("start", "end"))
    vd_kf.add_argument("asset_id")
    vd_kf.add_argument("candidate_id")

    vd_task = vd_sub.add_parser("task", parents=[common], help="导出已采用关键帧的视频任务包")
    vd_task.add_argument("video_id")
    vd_task.add_argument("clip_id", nargs="?", help="指定则只为该镜生成新版")

    vd_rnd = vd_sub.add_parser("render-preview", parents=[common], help="调用本机 Blender 渲染长视频片段三维预演")
    vd_rnd.add_argument("video_id")
    vd_rnd.add_argument("clip_id")
    vd_rnd.add_argument("--blender", type=Path)

    # blender inspect
    p_bl = sub.add_parser("inspect-blend", parents=[common], help="探测 .blend 场景中的相机列表、标记与帧范围")
    p_bl.add_argument("blend_file", type=Path)
    p_bl.add_argument("--blender", type=Path)

    # export
    p_ex = sub.add_parser("export", parents=[common], help="导出视觉小说试玩或剪辑时间线包")
    ex_sub = p_ex.add_subparsers(dest="export_target", required=True)

    ex_rp = ex_sub.add_parser("renpy", parents=[common], help="导出 Ren'Py 独立场景/章节包及离线试玩 preview.html")
    ex_rp.add_argument("--chapter", action="append", dest="chapters", help="仅导出指定章节（可多次传，省略则导出全部）")
    ex_rp.add_argument("--name", help="自定义导出目录名")
    ex_rp.add_argument("--strict", action="store_true", help="禁止白模或占位图回退（所有幕均须选定正式图）")
    ex_rp.add_argument("--managed", action="store_true", help="将可更新内容放在 game/inkstage_generated/ 内")

    ex_nle = ex_sub.add_parser("nle", parents=[common], help="导出 Final Cut Pro XML、CMX 3600 EDL 和剪辑素材")
    ex_nle.add_argument("video_id")
    ex_nle.add_argument("--name", help="自定义导出目录名")
    ex_nle.add_argument("--no-roughcut", action="store_true", help="跳过 FFmpeg 粗剪 MP4 生成，仅导出 XML/EDL 与素材包")

    # Desktop runs without a browser listener. The optional HTTP transport is explicit.
    sub.add_parser("desktop", parents=[common], help="在 Windows 独立窗口中离线编辑，不监听网络端口")
    rehearsal = sub.add_parser("rehearse", parents=[common], help="只读排演一章，不创建工程目录或会话")
    rehearsal.add_argument("--chapter", help="章节 ID，默认第一章")
    rehearsal.add_argument("--screen", help="开始幕的 ID")
    rehearsal.add_argument("--selection", type=Path, help="校验并试读指定的选图清单")
    p_srv = sub.add_parser("serve", parents=[common], help="启动本地可视化创作工作台服务")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--open", action="store_true", help="启动后在默认浏览器打开")
    p_srv.add_argument("--app", action="store_true", help="启动后以无地址栏独立桌面应用窗口打开")
    p_srv.add_argument("--handoff", type=Path, help="挂接本机信任的下游交接配置 JSON")

    mcp = sub.add_parser("mcp", parents=[common], help="启动标准 JSON-RPC stdio MCP Server 供 AI Harness 挂载")
    mcp.add_argument("--sidebar", action="store_true", help="启用需人工选作品的独占式 MCP Apps 侧栏")

    return parser


def run_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(args.json or getattr(args, "_sub_json", False))
    project_arg = getattr(args, "_sub_project", None) or args.project

    if args.command == "init":
        w, h = _parse_canvas(args.canvas)
        target = project_arg or args.directory
        ws = Workspace.init(
            target,
            title=args.title,
            project_id=args.project_id,
            canvas=(w, h),
            fps=args.fps,
            default_style_prompt=args.style,
        )
        if args.demo:
            populate_demo_workspace(ws)
        _emit(
            {"ok": True, "workspace": str(ws.root), "project": ws.config, "demo": args.demo},
            as_json,
            [f"已初始化项目：{ws.config['title']} ({ws.id}) -> {ws.root}"],
        )
        return 0

    if args.command == "rehearse":
        from .ownership import verify
        from .rehearsal import build_rehearsal
        if not project_arg:
            raise ValueError("请用 --project 明确选择要排演的作品")
        root = project_arg.expanduser().resolve()
        verify(root)
        selection = read_json(args.selection) if args.selection is not None else None
        plan = build_rehearsal(root, args.chapter, args.screen, selection)
        verify(root)
        if as_json:
            _emit(plan, True)
        else:
            from .desktop import run_rehearsal
            run_rehearsal(root, plan)
        return 0

    if args.command == "mcp":
        serve_stdio(project_arg, panel=args.sidebar)
        return 0

    if args.command == "inspect-blend":
        bpath = resolve_local_input(args.blend_file)
        report = inspect_blend(bpath, explicit_blender=args.blender)
        _emit(report, True)
        return 0

    if args.command == "prepare":
        root = project_arg or os.environ.get("INKSTAGE_PROJECT")
        if not root:
            root = _open_workspace(None).root
        text = args.text
        if args.file:
            text = sys.stdin.read() if str(args.file) == "-" else args.file.read_text(encoding="utf-8-sig")
        result = prepare_project(root, asset_mode=args.asset_mode, source=args.source, text=text, apply=args.apply, pack=args.pack,
                                 expected_revision=args.expected_revision)
        lines = [f"{len(result['chapters'])} 章 · 新编 {result['new_chapters']} 章 · 新建资产 {result['new_assets']} 项"]
        for key, label in (("render", "待渲染"), ("decisions", "待决定"), ("waiting", "等参考图")):
            lines.append(f"{label} {len(result[key])} 项")
            lines.extend("  " + " ".join(filter(None, (r.get("screen_id"), r.get("asset_id"), r["title"])))
                         for r in result[key])
        if result["handoff"]:
            lines.append(result["handoff"]["page_path"])
        lines.append(result["next_action"])
        _emit(result, as_json, lines)
        return 0

    ws = _open_workspace(project_arg)

    if args.command == "desktop":
        from .desktop import run_desktop
        run_desktop(ws)
        return 0

    if args.command == "serve":
        run_server(ws, host=args.host, port=args.port, open_browser=args.open, app_window=args.app,
                   handoff_profile=args.handoff)
        return 0

    from .fs import project_lock
    with project_lock(ws.root):
        return _workspace_command(ws, args, as_json)


def _workspace_command(ws, args, as_json):
    if args.command == "directive":
        if args.dir_action == "show":
            gd = PromptComposer(ws).resolve_global_directive()
            lines = (
                [f"全局指令：{gd['title']}", f"对话式首句：{gd['flow_command']}", f"ComfyUI 正向：{gd['positive']}", f"ComfyUI 负向：{gd['negative']}"]
                if gd["enabled"]
                else ["当前项目尚未配置全局画风指令（可使用 inkstage directive set 写入）。"]
            )
            _emit(gd, as_json, lines)
            return 0
        if args.dir_action == "set":
            ws.update_directive({
                "title": args.title, "user_preference": args.preference, "instruction": args.instruction,
                "flow_prefix": args.flow_prefix, "positive": args.positive, "negative": args.negative,
                "clear": args.clear,
            })
            gd = PromptComposer(ws).resolve_global_directive()
            _emit(
                {"ok": True, "global_directive": gd},
                as_json,
                ["已清空全局指令。" if not gd["enabled"] else f"已更新全局指令：{gd['title']}"],
            )
            return 0

    if args.command == "status":
        doc = ws.doctor()
        c = doc["counts"]
        lines = [
            f"项目：{ws.config['title']} ({ws.id}) · {ws.width}×{ws.height} @ {ws.fps}fps",
            f"原文：{c['manuscripts']} 篇 | 视觉资产：{c['assets_ready']}/{c['assets']} 已采用 | "
            f"章节：{c['chapters']} 章 ({c['screens']} 幕) | 长视频：{c['videos']} 项 | 收件箱：{c['inbox']} 个文件",
        ]
        for warn in doc["warnings"]:
            lines.append(f"  [提示] {warn}")
        for iss in doc["issues"]:
            lines.append(f"  [问题] {iss}")
        _emit({"doctor": doc, "inbox": ws.scan_inbox(), "revision": ws.compute_revision()}, as_json, lines)
        return 0

    if args.command == "doctor":
        doc = ws.doctor()
        _emit(doc, True)
        return 0 if doc["ok"] else 1

    if args.command == "manuscript":
        if args.ms_action == "list":
            items = ws.list_manuscripts()
            _emit(items, as_json, [f"{m['name']}  ({m['chars']} 字)" for m in items] or ["manuscript/ 目录暂无原文文件。"])
        else:
            text = ws.read_manuscript(args.name)
            if as_json:
                _emit({"name": args.name, "content": text}, True)
            else:
                print(text)
        return 0

    if args.command == "asset":
        am = AssetManager(ws)
        act = args.asset_action
        if act == "list":
            items = am.list_assets(kind=args.kind)
            lines = [
                f"{a['id']} [{a['kind']}] {a['title']}  "
                f"采用:{a['selected_candidate_id'] or '未选'}  候选:{len(a['candidates'])}"
                for a in items
            ]
            _emit(items, as_json, lines or ["暂无视觉资产。"])
        elif act == "upsert":
            payload: dict[str, Any] = {"id": args.id, "kind": args.kind}
            if args.title:
                payload["title"] = args.title
            if args.appearance is not None:
                payload["appearance"] = args.appearance
            if args.brief is not None:
                payload["prompt_brief"] = args.brief
            if args.render_brief is not None:
                payload["render_brief"] = args.render_brief
            if args.composition is not None:
                payload["composition_note"] = args.composition
            if args.negative is not None:
                payload["negative_brief"] = args.negative
            if args.character:
                payload["character_ids"] = args.character
            if args.style_anchor:
                payload["style_anchor_id"] = args.style_anchor
            if args.parent:
                payload["parent_asset_id"] = args.parent
            if args.leave_dialogue_space or args.no_dialogue_space:
                payload["leave_dialogue_space"] = args.leave_dialogue_space
            if args.blend_scene:
                payload["blender"] = {
                    "scene": args.blend_scene,
                    "camera": args.blend_camera,
                    "frame": args.blend_frame if args.blend_frame is not None else 1,
                }
            rec = am.upsert_asset(payload)
            _emit(rec, as_json, [f"已保存资产：{rec['id']} ({rec['title']})"])
        elif act == "import":
            sources = [resolve_local_input(path, fallback_root=ws.root) for path in args.files]
            imported = []
            with am.candidate_batch([args.asset_id]) as added:
                for idx, src in enumerate(sources):
                    cand = am.add_candidate(
                        args.asset_id, src, source=args.source, model=args.model, note=args.note,
                        select=args.select and idx == len(sources) - 1,
                    )
                    added.append((args.asset_id, cand["id"]))
                    imported.append(cand)
            _emit(imported, as_json, [f"已导入 {len(imported)} 张候选图 -> {args.asset_id} ({', '.join(c['id'] for c in imported)})"])
        elif act == "import-inbox":
            imported = am.import_from_inbox(args.asset_id, args.names, select_latest=args.select, move=args.move)
            _emit(imported, as_json, [f"已从收件箱导入 {len(imported)} 张候选图 -> {args.asset_id}"])
        elif act == "receive-numbered":
            manifest = resolve_local_input(args.manifest, fallback_root=ws.root)
            report = receive_numbered(ws, manifest, apply=args.apply, candidates_only=args.candidates_only)
            lines = [
                f"已匹配 {len(report['matched'])} 张，已归入候选 {len(report['candidates'])} 张，已采用 {len(report['adopted'])} 张。",
                *(f"按实际格式归档 {row['filename']} → {row['archive_filename']}"
                  for row in report["matched"] if row["filename"] != row["archive_filename"]),
                *(f"仅可收为候选，请核对版本 {name}" for name in report["candidate_only_ids"]),
                *(f"缺图 {name}" for name in report["missing"]),
                *(f"重名 {row['asset_id']} · {', '.join(row['files'])}" for row in report["duplicates"]),
                *(f"文件名不符 {row['file']} → {row['expected']}" for row in report["misnamed"]),
                *(f"无效图片 {row['file']} · {row['error']}" for row in report["invalid"]),
                *(f"仍是上一轮图片 {row['file']}" for row in report["unchanged"]),
            ]
            _emit(report, as_json, lines)
            return 0 if report["ready"] or not args.apply else 1
        elif act == "handoff":
            trials = {}
            for value in args.trial_parent:
                name, sep, cid = value.partition("=")
                if not sep or not name or not cid or name in trials:
                    raise ValueError("请为每张母图指定一个候选，如 --trial-parent cg-01=c001")
                trials[name] = cid
            res = export_render_handoff(
                ws,
                trial_parents=trials,
                asset_ids=args.asset_ids or None,
                batch_name=args.name,
                replace=args.replace,
                only_pending=args.pending,
                section=args.section,
                channel=args.channel,
                source=args.source,
                model=args.model,
            )
            _emit(res, as_json, [
                f"已生成批量生图交接包：{res['export_dir']}（共 {res['asset_count']} 项资产）",
                f"  交接页：{res['page_path']}",
                f"  收件单：{res['intake_path']}",
                *([f"  仍待采用母图的资产：{', '.join(res['waiting_for'])}"] if res["waiting_for"] else []),
            ])
        elif act == "set-ref":
            src = resolve_local_input(args.file, fallback_root=ws.root)
            rec = am.set_base_ref(args.asset_id, src)
            _emit(rec, as_json, [f"已更新构图参考底图：{args.asset_id}/base_ref.png"])
        elif act == "select":
            cid = None if args.candidate_id.lower() in ("none", "null", "") else args.candidate_id
            rec = am.select_candidate(args.asset_id, cid)
            _emit(rec, as_json, [f"资产 {args.asset_id} 当前采用：{rec['selected_candidate_id'] or '无'}"])
        elif act == "prompt":
            res = PromptComposer(ws).compose_for_asset(args.asset_id)
            _emit(res, as_json, [res["agent_brief"] or "作者自备，请按资产编号交图。"])
        elif act == "comfyui":
            graph = asset_api_graph(ws, args.asset_id, checkpoint=args.checkpoint,
                                    input_image=args.input_image, seed=args.seed)
            if args.output:
                output = args.output.expanduser().resolve()
                if output.exists():
                    raise FileExistsError(f"工作流文件已存在：{output}")
                write_json(output, graph)
                _emit({"output": str(output)}, as_json, [f"已导出 ComfyUI 工作流：{output}"])
            else:
                _emit(graph, True)
        elif act == "render-ref":
            rec = render_asset_base_ref(ws, args.asset_id, explicit_blender=args.blender)
            _emit(rec, as_json, [f"Blender 已渲染构图白模：{args.asset_id}/base_ref.png"])
        return 0

    if args.command == "scene":
        sm = StoryboardManager(ws)
        if args.scene_action == "list":
            chapters = sm.list_chapters()
            _emit(chapters, as_json, [f"{c['id']}  {c['title']} ({len(c['screens'])} 幕)" for c in chapters] or ["暂无章节。"])
        elif args.scene_action == "import-md":
            md_path = resolve_local_input(args.file, fallback_root=ws.root)
            out = sm.import_markdown(
                md_path.read_text(encoding="utf-8"),
                chapter_id=args.chapter_id,
                source_manuscript=args.manuscript,
                auto_create_assets=not args.no_auto_assets,
                replace=args.replace,
            )
            ch = out["chapter"]
            _emit(out, as_json, [f"已导入章节 {ch['id']}（{len(ch['screens'])} 幕，新建资产 {len(out['created_assets'])} 项）"])
        elif args.scene_action == "export-md":
            md = sm.export_markdown(args.chapter_id)
            if as_json:
                _emit({"chapter_id": args.chapter_id, "markdown": md}, True)
            else:
                print(md, end="")
        return 0

    if args.command == "video":
        vm = VideoManager(ws)
        vact = args.video_action
        if vact == "list":
            vids = vm.list_videos()
            _emit(vids, as_json, [f"{v['id']}  {v['title']} ({len(v['clips'])} 片段)" for v in vids] or ["暂无长视频筹备单。"])
        elif vact == "upsert":
            jpath = resolve_local_input(args.file, fallback_root=ws.root)
            rec = vm.upsert_video(read_json(jpath))
            _emit(rec, as_json, [f"已保存长视频筹备单：{rec['id']} ({len(rec['clips'])} 片段)"])
        elif vact == "import-clip":
            src = resolve_local_input(args.file, fallback_root=ws.root)
            cand = vm.add_clip_candidate(
                args.video_id, args.clip_id, src,
                trim_in=args.trim_in, source=args.source, model=args.model, note=args.note,
                select=True if args.select else None, task_id=args.task,
            )
            _emit(cand, as_json, [f"已导入视频片段候选：{args.video_id}/{args.clip_id} -> {cand['id']}"])
        elif vact == "select-clip":
            cid = None if args.candidate_id.lower() in ("none", "null", "") else args.candidate_id
            rec = vm.select_clip_candidate(args.video_id, args.clip_id, cid)
            _emit(rec, as_json, [f"已更新片段 {args.clip_id} 采用候选为：{cid or '无'}"])
        elif vact == "prompt":
            res = PromptComposer(ws).compose_for_video_clip(args.video_id, args.clip_id)
            _emit(res, as_json, [res["agent_brief"]])
        elif vact == "adopt-keyframe":
            approved = VideoTaskManager(ws, videos=vm).adopt_keyframe(
                args.video_id, args.clip_id, args.role, args.asset_id, args.candidate_id,
            )
            _emit(approved, as_json, [f"已采用 {approved['asset_id']}/{approved['candidate_id']}"])
        elif vact == "task":
            manager = VideoTaskManager(ws, videos=vm)
            if args.clip_id:
                task = manager.create(args.video_id, args.clip_id)
                _emit(task, as_json, [task["directory"]])
            else:
                result = manager.create_ready(args.video_id)
                _emit(result, as_json, [
                    *(item["directory"] for item in result["created"]),
                    *(f"{item['clip_id']} · {item['reason']}" for item in result["skipped"]),
                ])
        elif vact == "render-preview":
            cand = render_video_clip_preview(ws, args.video_id, args.clip_id, explicit_blender=args.blender)
            _emit(cand, as_json, [f"Blender 三维预演已导入片段 {args.clip_id} -> {cand['id']}"])
        return 0

    if args.command == "export":
        if args.export_target == "renpy":
            res = export_renpy_kit(
                ws,
                chapter_ids=args.chapters,
                export_name=args.name,
                allow_fallback=not args.strict,
                managed=args.managed,
            )
            _emit(res, as_json, [f"已导出 Ren'Py 场景包：{res['export_dir']} (含 preview.html 与 renpy-kit.zip)"])
        elif args.export_target == "nle":
            res = export_nle_pack(
                ws,
                args.video_id,
                export_name=args.name,
                build_roughcut=not args.no_roughcut,
            )
            _emit(res, as_json, [f"已导出剪辑时间线包 {res['export_dir']} (timeline.xml / timeline.edl)"])
        return 0

    return 0


def main(argv: list[str] | None = None) -> None:
    try:
        code = run_cli(argv)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as exc:
        err_text = getattr(exc, "stderr", None) or str(exc)
        print(f"错误：{err_text}", file=sys.stderr)
        sys.exit(1)
    sys.exit(code)


if __name__ == "__main__":
    main()
