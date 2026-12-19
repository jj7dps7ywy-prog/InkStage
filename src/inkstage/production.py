"""Project-local, resumable pre-production shared by CLI, MCP and the workbench."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from .assets import AssetManager
from .asset_intake import index_returns
from .batch_handoff import export_render_handoff
from .fs import hash_file, project_lock, publish_dir, read_json, safe_rmtree, write_json
from .handoff_store import check_handoff, handoff_path
from .schema import asset_mode as validate_mode
from .production_order import dependencies, production_order
from .story_draft import QUOTED, digest, draft_source
from .storyboard import StoryboardManager
from .workspace import PROJECT_FILENAME, Workspace, WorkspaceConflict, manuscript_order

PACK = "production-ready"


def _sources(root, source, text):
    if source is not None and text is not None:
        raise ValueError("请只传 source 或 text 的其中一项。")
    folder = root / "manuscript"
    if folder.resolve() != folder:
        raise ValueError("原稿目录不能重定向到其他位置。")
    if text is not None:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("故事正文不能为空。")
        content = text.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff")
        name = f"story-{digest(content)[:12]}.md"
        if not (folder / name).exists():
            return {name: content}, name, []
        source = name
    if source is not None and (not isinstance(source, str) or Path(source).name != source):
        raise ValueError("source 只接受 manuscript 内的一个文件名。")

    items, problems = {}, []
    for p in sorted(folder.iterdir() if folder.is_dir() else [], key=manuscript_order):
        if (source is not None and source != p.name) or p.name.startswith("."):
            continue
        if p.suffix.lower() not in (".md", ".txt") or not p.is_file() or p.resolve() != p:
            continue
        try:
            items[p.name] = p.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            problems.append(dict(type="source", title=f"{p.name} 无法读取，请检查权限和 UTF-8 编码。"))
    if source is not None and problems:
        raise ValueError(problems[0]["title"])
    if source is not None and source not in items:
        raise ValueError("未找到指定的 UTF-8 原稿，请使用 manuscript 中的 .md 或 .txt 文件名。")
    if text is not None and items[source] != content:
        raise WorkspaceConflict("同名原稿已经修改，未覆盖。请先核对原稿。")
    return items, None, problems


def _build(ws, sources, source_selected, mode):
    board = StoryboardManager(ws)
    chapters = board.list_chapters()
    known = {a["id"]: a for a in AssetManager(ws).list_assets()}
    added, drafts, decisions = {}, [], []
    processed = {ch["id"] for ch in chapters}
    linked = {}
    for ch in chapters:
        if ch["source_manuscript"]:
            name = ch["source_manuscript"].replace("\\", "/").split("/")[-1]
            linked.setdefault(name, []).append(ch.get("source_sha256"))
    versions_seen = {key for values in linked.values() for key in values if key}
    has_unlinked = bool(chapters) and not linked
    for name, text in sources.items():
        key = digest(text)
        if name in linked:
            if any(old and old != key for old in linked[name]):
                decisions.append(dict(type="changed_source", title=f"{name} 原稿有更新，已保留旧分镜，请核对修订。"))
            continue
        if key in versions_seen:
            continue
        if has_unlinked and not source_selected:
            decisions.append(dict(type="unlinked", title=f"已有分镜未标注来源。确认 {name} 是新稿后再单独编排。"))
            continue
        try:
            new, assets = draft_source(board, name, text, known | added, mode)
        except ValueError as exc:
            decisions.append(dict(type="source", title=f"{name} · {exc}"))
            continue
        if not new:
            decisions.append(dict(type="empty_source", title=f"{name} 缺少正文"))
            continue
        if any(c["id"] in processed for c in new):
            decisions.append(dict(type="collision", title=f"{name} 与已有章节编号冲突，未写入。"))
            continue
        processed.update(c["id"] for c in new)
        drafts.extend(new)
        added.update(assets)
        versions_seen.add(key)
    return chapters, drafts, known, added, decisions


def _save(ws, save_name, sources, drafts, added, mode):
    board, am = StoryboardManager(ws), AssetManager(ws)
    created_files, created_dirs = [], []
    try:
        if save_name:
            created_files.append(ws.write_manuscript(save_name, sources[save_name]))
        for aid, asset in added.items():
            folder = am.asset_dir(aid)
            with publish_dir(folder) as draft:
                write_json(draft / "asset.json", asset)
            created_dirs.append(folder)
        order = [c["id"] for c in board.list_chapters()]
        for ch in drafts:
            target = board.chapter_path(ch["id"])
            if target.exists():
                raise WorkspaceConflict(f"章节 {ch['id']} 已存在，请刷新。")
            write_json(target, ch)
            created_files.append(target)
            order.append(ch["id"])
        ws.update_config({"chapter_order": order, "asset_mode": mode})
    except BaseException:
        for p in reversed(created_files):
            p.unlink(missing_ok=True)
        for folder in reversed(created_dirs):
            safe_rmtree(folder)
        raise


def _queues(ws, chapters, by_id, decisions, mode):
    order, first, issues = production_order(chapters, by_id)
    decisions.extend(issues)
    ready, waiting = [], []
    am = AssetManager(ws)
    selected = {a["id"] for a in order if a["selected_candidate_id"] and
                am.resolve_active_image(a["id"], asset=a)[1] == "selected"}
    for a in order:
        aid = a["id"]
        if aid in selected or a["kind"] == "style_anchor":
            continue
        item = dict(asset_id=aid, title=a["title"], kind=a["kind"], **first[aid])
        if a["candidates"]:
            candidates = [dict(id=c["id"], file=c.get("original_name", ""), note=c.get("note", ""))
                          for c in a["candidates"] if am.resolve_candidate_image(aid, c["id"], asset=a)[0]]
            decisions.append(dict(type="choose" if candidates else "missing_file", candidates=candidates, **item))
            continue
        if a["kind"] == "diff" and not a["parent_asset_id"]:
            decisions.append(dict(type="parent", **item))
            continue
        missing = [dep for dep in dependencies(a) if dep not in selected]
        if missing:
            waiting.append(dict(requires=missing, **item))
        else:
            if mode == "author" and a["kind"] in ("character", "prop"):
                item["author_supplied"] = True
            ready.append(item)
    casts, portraits = {}, {}
    for asset in by_id.values():
        if asset["kind"] == "character":
            casts.setdefault(asset["title"], []).append(asset["id"])
        if asset["kind"] == "portrait":
            portraits.setdefault(asset["parent_asset_id"], []).append(asset["id"])
    for ch in chapters:
        if not ch.get("source_sha256"):
            continue
        for s in ch["screens"]:
            if not s["speaker"] and QUOTED.match(s["text"]):
                decisions.append(dict(type="speaker", chapter_id=ch["id"], screen_id=s["id"],
                                      title="确认说话人 · " + s["text"][:48]))
            if s["speaker"] and not s["speaker_portrait_id"]:
                ids = casts.get(s["speaker"], [])
                if len(ids) > 1 or (ids and len(portraits.get(ids[0], [])) > 1):
                    decisions.append(dict(type="speaker", chapter_id=ch["id"], screen_id=s["id"],
                                          title=f"{s['speaker']} 有多份角色或小像，保留空位，请确认。"))
    return ready, waiting


def _current_batch(ws):
    """Validate the same batch once for resume, preview and publishing."""
    folder = handoff_path(ws, PACK)
    if not folder.exists():
        return None
    revision = check_handoff(ws, PACK)["handoff_revision"]
    manifest = read_json(folder / "manifest.json")
    if not manifest.get("production_key"):
        return None
    return manifest, revision


def _incoming(ws, batch, by_id):
    """Resume even after a partial delivery. Ignore copies already staged."""
    if not batch:
        return None
    records = batch[0]["asset_ids"]
    names = (Path(row["name"]) for row in ws.scan_inbox() if row["kind"] == "image")
    files = []
    for aid, (matches, near, variants) in index_returns(names, records).items():
        asset = by_id.get(aid)
        if not asset or asset["selected_candidate_id"]:
            continue
        known = {c["original_sha256"] for c in asset["candidates"] if c.get("original_sha256")}
        for file in matches + variants + near:
            if known and hash_file(ws.resolve_inbox_file(file.name)) in known:
                continue
            files.append(file.name)
    if files:
        return dict(manifest_path=str(handoff_path(ws, PACK) / "intake.json"), candidates_only=True, files=files)
    return None


def _pack(ws, ready, chapters, by_id, batch, publish):
    if not batch and not publish:
        return None
    ids = [item["asset_id"] for item in ready]
    key = digest(json.dumps(["handoff-v2", ids, ws.config, chapters, by_id], ensure_ascii=False, sort_keys=True))
    folder = handoff_path(ws, PACK)
    expected = None
    if batch:
        original, expected = batch
        if original["production_key"] == key and original["asset_ids"] == ids:
            return dict(name=PACK, reused=True, asset_count=len(ids), export_dir=ws.rel(folder),
                        page_path=str(folder / "handoff.html"), intake_path=str(folder / "intake.json"))
    if not publish:
        return None
    if not batch and folder.exists():
        raise WorkspaceConflict("同名交接包由手工建立，未覆盖。请从交接包面板另行导出。")
    result = export_render_handoff(ws, asset_ids=ids, batch_name=PACK, replace=bool(expected),
                                   expected_revision=expected, production_key=key, source="自动编排")
    return dict(reused=False, **result)


def prepare(ws, *, asset_mode=None, source=None, text=None, apply=False, pack=False, expected_revision=None, _inputs=None):
    """Read the complete project, append only new drafts, and compute actionable queues."""
    if type(apply) is not bool or type(pack) is not bool or (pack and not apply):
        raise ValueError("apply 和 pack 须为布尔值，生成交接包须启用 apply。")
    with project_lock(ws.root):
        ws.reload()
        revision = ws.compute_revision()
        if expected_revision is not None and expected_revision != revision:
            raise WorkspaceConflict("项目有更新，请重新预览编排。")
        sources, save_name, problems = _inputs or _sources(ws.root, source, text)
        mode = validate_mode(asset_mode) or ws.config.get("asset_mode")
        if not mode and (sources or (pack and ws.config["chapter_order"])):
            question = "人物设定和物品由你自己准备，还是让 Agent 按原文补全外形提示词？"
            return dict(status="needs_asset_mode", asset_mode=None, applied=False, revision=revision,
                        next_action=question + " 请先询问作者，再用相同输入传 asset_mode=author 或 agent。两种都不自动生图。",
                        sources=list(sources), new_chapters=0, new_assets=0, outline=[], render=[], waiting=[],
                        chapters=[dict(id=c["id"], title=c["title"], screens=len(c["screens"]),
                                       source=c["source_manuscript"]) for c in StoryboardManager(ws).list_chapters()],
                        decisions=[dict(type="asset_mode", title=question)], incoming=None, handoff=None)
        existing, drafts, known, added, decisions = _build(ws, sources, source is not None or text is not None, mode)
        decisions.extend(problems)
        chapters = existing + drafts
        by_id = known | added
        ready, waiting = _queues(ws, chapters, by_id, decisions, mode)
        batch, incoming = None, None
        try:
            batch = _current_batch(ws)
            incoming = _incoming(ws, batch, by_id)
        except (ValueError, KeyError, OSError, TypeError) as error:
            if pack and ready:
                raise WorkspaceConflict(f"请先核对原包和收件目录。{error}") from error
            decisions.append(dict(type="handoff", title=f"请核对原包和收件目录。{error}"))
            batch = None
        if pack and ready and not batch and handoff_path(ws, PACK).exists():
            raise WorkspaceConflict("同名交接包由手工建立，未覆盖。请从交接包面板另行导出。")
        if apply and drafts:
            _save(ws, save_name, sources, drafts, added, mode)
        elif apply and mode != ws.config.get("asset_mode") and chapters:
            ws.update_config({"asset_mode": mode})
        handoff = None
        if ready and not incoming and (pack or not drafts) and mode == ws.config.get("asset_mode"):
            handoff = _pack(ws, ready, chapters, by_id, batch, pack)
        if not chapters and not decisions and not ready:
            status, action = "needs_story", "请提供故事、想法或剧本，也可放入 manuscript 文件夹。"
        elif drafts and not apply:
            status, action = "preview", "使用同一份输入并启用 apply 保存分镜，启用 pack 同时生成交接包。"
        elif incoming:
            status, action = "receive", "先按 incoming.manifest_path 校验收件箱，仅收有效候选。重名或编号异常请先核对。"
        elif ready and all(x.get("author_supplied") for x in ready):
            status = "supply"
            action = "只交付编号和收件位置，等待作者提供人设多视图或物品。不要写这些提示词或生图。"
        elif ready:
            status = "render"
            action = "交付 handoff.page_path，回图后按 intake_path 仅收候选。" if handoff else "用 apply 和 pack 生成待渲染交接包。"
        elif decisions:
            status, action = "decide", "只提交 decisions 中的选择，确认后重新检查制作清单。"
        elif waiting:
            status, action = "waiting", "先补齐 waiting 中的前置资产。"
        else:
            status, action = "review", "画面清单已处理，可进入故事板检查节奏。"
        return dict(status=status, asset_mode=mode, next_action=action, revision=ws.compute_revision(), applied=apply,
                    sources=list(sources), new_chapters=len(drafts), new_assets=len(added),
                    chapters=[dict(id=c["id"], title=c["title"], screens=len(c["screens"]),
                                   source=c["source_manuscript"]) for c in chapters],
                    outline=[dict(chapter_id=c["id"], screen_id=s["id"], speaker=s["speaker"],
                                  text=s["text"][:60], asset_id=s["asset_id"]) for c in drafts for s in c["screens"]],
                    render=ready, decisions=decisions, waiting=waiting, handoff=handoff, incoming=incoming)


def prepare_project(root, *, asset_mode=None, source=None, text=None, apply=False, pack=False, expected_revision=None):
    """A host can bind an empty project directory, without a separate initialization interview."""
    root = Path(root).expanduser().resolve()
    options = dict(asset_mode=asset_mode, source=source, text=text, apply=apply, pack=pack, expected_revision=expected_revision)
    if (root / PROJECT_FILENAME).is_file():
        return prepare(Workspace(root), **options)
    if type(apply) is not bool or type(pack) is not bool or (pack and not apply):
        raise ValueError("请使用布尔值，生成交接包须启用 apply。")
    if root.exists() and any(p.name not in ("manuscript", ".inkstage.lock") for p in root.iterdir()):
        raise ValueError("请绑定已有 Inkstage 工程或空目录，新目录可以预先放入 manuscript。")
    inputs = _sources(root, source, text)
    revision = "new-" + digest(json.dumps(inputs, ensure_ascii=False))
    if expected_revision is not None and expected_revision != revision:
        raise WorkspaceConflict("原稿有更新，请重新预览。")
    with tempfile.TemporaryDirectory() as temp:
        preview = prepare(Workspace.init(temp), asset_mode=asset_mode, source=source, text=text, _inputs=inputs)
    preview["revision"] = revision
    if not apply or not preview["new_chapters"]:
        return preview
    ws = Workspace.init(root, title=preview["chapters"][0]["title"],
                        default_style_prompt="视觉小说插画，按故事的时代与环境安排衣着和光线，保持同一人物外观一致")
    return prepare(ws, asset_mode=asset_mode, source=source, text=text, apply=True, pack=pack)
