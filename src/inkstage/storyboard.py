"""Storyboard chapters, screens, and bidirectional Markdown script parsing."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .assets import AssetManager
from .fs import hash_file, now_iso, read_json, safe_inside, write_json
from .schema import ASSET_KINDS, normalize_chapter, slugify, valid_slug
from .workspace import Workspace, WorkspaceConflict, locked_edit

DIALOGUE_BRACKET_RE = re.compile(r"^【([^】]+)】\s*(.*)$")
DIALOGUE_SQUARE_RE = re.compile(r"^\[([^\]]+)\]\s*(.*)$")
DIALOGUE_COLON_RE = re.compile(r"^([^：:\s]{1,16})[：:]\s*[“\"「]?(.*?)[”\"」]?$")
CHOICE_LINE_RE = re.compile(r"^-\s*\[(.+?)(?:->|→)\s*([a-z0-9_-]*)\s*\]\s*$")


class StoryboardConflict(WorkspaceConflict):
    """An edit was based on a saved version that has since changed."""


class StoryboardManager:
    def __init__(self, workspace: Workspace):
        self.ws = workspace
        self.scenes_root = self.ws.root / "scenes"
        self.scenes_root.mkdir(parents=True, exist_ok=True)

    def chapter_path(self, chapter_id: str) -> Path:
        cid = valid_slug(chapter_id, "章节 ID")
        return safe_inside(self.scenes_root, f"{cid}.json")

    def exists(self, chapter_id: str) -> bool:
        return self.chapter_path(chapter_id).is_file()

    def get_chapter(self, chapter_id: str) -> dict[str, Any]:
        p = self.chapter_path(chapter_id)
        if not p.is_file():
            raise FileNotFoundError(f"找不到剧本章节：{chapter_id}")
        return normalize_chapter(read_json(p))

    def list_chapters(self) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for fpath in sorted(self.scenes_root.glob("*.json"), key=lambda p: p.name):
            if fpath.name.startswith("."):
                continue
            ch = normalize_chapter(read_json(fpath))
            by_id[ch["id"]] = ch
        ordered: list[dict[str, Any]] = []
        for cid in self.ws.config.get("chapter_order", []):
            if cid in by_id:
                ordered.append(by_id.pop(cid))
        for cid in sorted(by_id):
            ordered.append(by_id[cid])
        return ordered

    @locked_edit
    def upsert_chapter(self, payload: dict[str, Any]) -> dict[str, Any]:
        cid = valid_slug(payload["id"], "章节 ID")
        p = self.chapter_path(cid)
        if p.is_file():
            existing = normalize_chapter(read_json(p))
            merged = {**existing, **payload, "id": cid, "created_at": existing["created_at"], "updated_at": now_iso()}
        else:
            merged = {**payload, "id": cid, "created_at": now_iso(), "updated_at": now_iso()}
        chapter = normalize_chapter(merged)
        write_json(p, chapter)
        order = list(self.ws.config.get("chapter_order", []))
        if cid not in order:
            order.append(cid)
            self.ws.update_config({"chapter_order": order})
        return chapter

    @locked_edit
    def upsert_screen(
        self, chapter_id: str, screen_payload: dict[str, Any],
        after_screen_id: str | None = None, *, expected: dict[str, Any] | None = None,
        create: bool = False,
    ) -> dict[str, Any]:
        chapter = self.get_chapter(chapter_id)
        screens = list(chapter["screens"])
        number = len(screens) + 1
        known = {screen["id"] for screen in screens}
        while f"s{number:03d}" in known:
            number += 1
        sid = valid_slug(screen_payload.get("id") or f"s{number:03d}", "分屏 ID")
        screen_payload = {**screen_payload, "id": sid}
        idx = next((i for i, s in enumerate(screens) if s["id"] == sid), None)
        if create and idx is not None:
            raise StoryboardConflict(f"分屏 {sid} 已存在，请同步后再新增")
        if expected is not None:
            if not isinstance(expected, dict):
                raise ValueError("预期的分屏字段须为对象")
            if idx is None:
                raise StoryboardConflict(f"分屏 {sid} 已被移除，当前草稿仍可复制")
            conflicts = [field for field, previous in expected.items()
                         if screens[idx].get(field) not in (previous, screen_payload.get(field))]
            if conflicts:
                raise StoryboardConflict(f"分屏 {sid} 的同一字段已由其他编辑修改，草稿已保留")
        if idx is not None:
            screens[idx] = {**screens[idx], **screen_payload}
        elif after_screen_id:
            pos = next((i for i, s in enumerate(screens) if s["id"] == after_screen_id), None)
            if pos is None:
                raise StoryboardConflict(f"插入位置 {after_screen_id} 已被移除，请同步后再新增")
            screens.insert(pos + 1, screen_payload)
        else:
            screens.append(screen_payload)
        chapter["screens"] = screens
        return self.upsert_chapter(chapter)

    @locked_edit
    def delete_screen(
        self, chapter_id: str, screen_id: str, *, expected: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        chapter = self.get_chapter(chapter_id)
        if expected is not None:
            screen = next((s for s in chapter["screens"] if s["id"] == screen_id), None)
            if not isinstance(expected, dict) or not screen or any(screen.get(k) != v for k, v in expected.items()):
                raise StoryboardConflict(f"分屏 {screen_id} 已发生变更，请核对后再删除")
        remaining = [s for s in chapter["screens"] if s["id"] != screen_id]
        if len(remaining) == len(chapter["screens"]):
            raise ValueError(f"章节 {chapter_id} 中不存在分屏 {screen_id}")
        for source in remaining:
            if any(choice["jump"] == screen_id for choice in source["choices"]):
                raise StoryboardConflict(f"分屏 {source['id']} 仍跳转到 {screen_id}，请先修改选项")
        chapter["screens"] = remaining
        return self.upsert_chapter(chapter)

    # --- Human & AI Agent Friendly Markdown Storyboard Format ---

    def parse_markdown(self, markdown_text: str, chapter_id: str | None = None) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """
        Parse a structured Markdown storyboard into a normalized chapter dict and discovered asset hints.

        Syntax:
        # 第一章：雨夜琴房
        > 章节概要（可选）

        ## s001 | asset: bg-piano-dark | kind: bg | bgm: audio/rain.wav
        > 张力/构图：空旷幽暗的琴房，月光斜切琴键
        琴房里没有开灯，只有雨声敲在窗玻璃上。

        ## s002 | asset: cg-turn-back | kind: cg | sfx: audio/chord.wav
        > 张力/构图：高张力主 CG，少女回眸按住高音键
        【林汐】你比约定的时间晚了整整七分钟。
        - [解释迟到的原因 -> s003]
        """
        title = ""
        summary_lines: list[str] = []
        screens: list[dict[str, Any]] = []
        discovered_assets: dict[str, dict[str, Any]] = {}

        current_meta: dict[str, Any] | None = None
        current_notes: list[str] = []
        current_lines: list[str] = []
        current_choices: list[dict[str, Any]] = []

        def flush_screen() -> None:
            nonlocal current_meta, current_notes, current_lines, current_choices
            if current_meta is None:
                return
            body = "\n".join(current_lines).strip()
            speaker = current_meta.pop("_explicit_speaker", "")
            text = body
            literal = current_meta.pop("_literal", False)
            if not speaker and body and "\n" not in body and not literal:
                m1 = DIALOGUE_BRACKET_RE.match(body)
                m2 = DIALOGUE_SQUARE_RE.match(body) if not m1 else None
                m3 = DIALOGUE_COLON_RE.match(body) if (not m1 and not m2) else None
                if m1:
                    speaker, text = m1.group(1).strip(), m1.group(2).strip()
                elif m2:
                    speaker, text = m2.group(1).strip(), m2.group(2).strip()
                elif m3 and not m3.group(1).lower().startswith(("http", "asset", "bgm", "sfx")):
                    speaker, text = m3.group(1).strip(), m3.group(2).strip()

            tension = "\n".join(current_notes).strip()
            asset_id = current_meta.get("asset_id")
            hint_kind = current_meta.pop("_asset_kind", None)
            if asset_id:
                if hint_kind in ASSET_KINDS:
                    inferred_kind = hint_kind
                elif asset_id.startswith("bg"):
                    inferred_kind = "bg"
                elif asset_id.startswith("prop"):
                    inferred_kind = "prop"
                else:
                    inferred_kind = "cg"
                hint = discovered_assets.setdefault(asset_id, {
                    "id": asset_id,
                    "kind": inferred_kind,
                    "title": asset_id,
                    "prompt_brief": tension,
                })
                if tension and not hint.get("prompt_brief"):
                    hint["prompt_brief"] = tension

            screens.append({
                **current_meta,
                "id": current_meta.get("id") or f"s{len(screens) + 1:03d}",
                "speaker": speaker,
                "text": text,
                "tension_note": tension,
                "choices": list(current_choices),
            })
            current_meta = None
            current_notes = []
            current_lines = []
            current_choices = []

        for raw_line in markdown_text.removeprefix("\ufeff").splitlines():
            stripped = raw_line.strip()
            if current_meta is not None and stripped.startswith("\\"):
                current_meta["_literal"] = True
                current_lines.append(stripped[1:])
                continue
            if stripped.startswith("# ") and not stripped.startswith("## "):
                if title or current_meta is not None:
                    raise ValueError("每次只可导入一章。正文中的 # 标题请在行首加反斜杠。")
                title = stripped[2:].strip()
                continue
            if stripped.startswith("## "):
                flush_screen()
                header = stripped[3:].strip()
                parts = [p.strip() for p in header.split("|") if p.strip()]
                meta: dict[str, Any] = {}
                for idx, part in enumerate(parts):
                    if ":" in part:
                        k, _, v = part.partition(":")
                        k = k.strip().lower()
                        v = v.strip()
                        if k in ("screen", "id"):
                            meta["id"] = slugify(v, fallback=f"s{len(screens) + 1:03d}")
                        elif k == "asset":
                            meta["asset_id"] = slugify(v, fallback="cg-scene")
                        elif k == "kind":
                            meta["_asset_kind"] = v.lower()
                        elif k in ("bgm", "sfx", "voice", "transition"):
                            meta[k] = v
                        elif k in ("portrait", "speaker_portrait", "speaker_portrait_id"):
                            meta["speaker_portrait_id"] = slugify(v, fallback="char")
                        elif k == "overlays":
                            meta["overlay_ids"] = [part.strip() for part in v.split(",") if part.strip()]
                        elif k == "speaker":
                            meta["_explicit_speaker"] = v
                    elif idx == 0:
                        meta["id"] = slugify(part, fallback=f"s{len(screens) + 1:03d}")
                current_meta = meta
                continue

            if current_meta is None:
                if stripped.startswith(">"):
                    summary_lines.append(stripped[1:].strip())
                continue

            if stripped.startswith(">"):
                note_body = stripped[1:].strip()
                for prefix in ("构图张力：", "张力/构图：", "张力：", "构图：", "tension:", "prompt:"):
                    if note_body.lower().startswith(prefix.lower()):
                        note_body = note_body[len(prefix):].strip()
                        break
                current_notes.append(note_body)
                continue

            choice_match = CHOICE_LINE_RE.match(stripped)
            if choice_match:
                jump = choice_match.group(2).strip()
                current_choices.append({
                    "text": choice_match.group(1).strip(),
                    "jump": jump or None,
                })
                continue

            current_lines.append(stripped)

        flush_screen()
        cid = valid_slug(chapter_id, "章节 ID") if chapter_id else slugify(title or "chapter-01", fallback="chapter-01")
        chapter = normalize_chapter({
            "id": cid,
            "title": title or cid,
            "summary": "\n".join(summary_lines).strip(),
            "screens": screens,
        })
        return chapter, discovered_assets

    @locked_edit
    def import_markdown(
        self,
        markdown_text: str,
        *,
        chapter_id: str | None = None,
        source_manuscript: str | None = None,
        auto_create_assets: bool = True,
        expected_revision: str | None = None,
        require_new: bool = False,
        replace: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(markdown_text, str):
            raise ValueError("Markdown 剧本须为文本")
        if type(replace) is not bool or ((replace or expected_revision is not None) and (not chapter_id or require_new)):
            raise ValueError("替换章节须指定章节 ID，不能同时要求新建")
        chapter, discovered_assets = self.parse_markdown(markdown_text, chapter_id=chapter_id)
        if not chapter["screens"]:
            raise ValueError("没有识别到分屏，请以 ## s001 开始第一幕。原有章节未更改。")
        if not chapter_id:
            base = chapter["id"]
            n = 1
            while self.exists(chapter["id"]):
                n += 1
                suffix = f"-{n:02d}"
                prefix = "chapter" if base == "chapter-01" else base
                chapter["id"] = prefix[:64 - len(suffix)] + suffix
            if chapter["title"] == base:
                chapter["title"] = chapter["id"]
        path = self.chapter_path(chapter["id"])
        if path.is_file() and expected_revision is None and not replace:
            raise StoryboardConflict(f"章节 {chapter['id']} 已存在，请使用新 ID 或明确指定替换（--replace）")
        if replace and not path.is_file():
            raise StoryboardConflict(f"待替换章节 {chapter['id']} 不存在，请核对章节 ID")
        if expected_revision is not None and (not path.is_file() or hash_file(path) != expected_revision):
            raise StoryboardConflict(f"章节 {chapter['id']} 已在本地变更，当前 Markdown 草稿仍可复制")
        if source_manuscript:
            chapter["source_manuscript"] = source_manuscript
        else:
            chapter.pop("source_manuscript", None)
        saved = self.upsert_chapter(chapter)
        created_assets: list[str] = []
        if auto_create_assets and discovered_assets:
            assets_mgr = AssetManager(self.ws)
            for aid, hint in discovered_assets.items():
                if not assets_mgr.exists(aid):
                    assets_mgr.upsert_asset(hint)
                    created_assets.append(aid)
        return {"chapter": saved, "created_assets": created_assets, "revision": hash_file(path)}

    def export_markdown(self, chapter_id: str) -> str:
        chapter = self.get_chapter(chapter_id)
        lines = [f"# {chapter['title']}"]
        if chapter.get("summary"):
            lines.extend(f"> {line}" for line in chapter["summary"].split("\n"))
        lines.append("")
        for scr in chapter["screens"]:
            tags = [scr["id"]]
            if scr.get("asset_id"):
                tags.append(f"asset: {scr['asset_id']}")
            if scr.get("speaker_portrait_id"):
                tags.append(f"portrait: {scr['speaker_portrait_id']}")
            for k in ("bgm", "sfx", "voice", "transition"):
                if scr.get(k):
                    tags.append(f"{k}: {scr[k]}")
            if scr["overlay_ids"]:
                tags.append("overlays: " + ", ".join(scr["overlay_ids"]))
            explicit_speaker = scr.get("speaker") and "\n" in scr["text"]
            if explicit_speaker:
                tags.append(f"speaker: {scr['speaker']}")
            lines.append("## " + " | ".join(tags))
            if scr.get("tension_note"):
                lines.extend(f"> 构图张力：{line}" for line in scr["tension_note"].split("\n"))
            if scr.get("speaker") and not explicit_speaker:
                lines.append(f"【{scr['speaker']}】{scr['text']}")
            elif scr.get("text"):
                for line in scr["text"].split("\n"):
                    # Mark literal Markdown syntax and narration that looks like a speaker.
                    raw = line.strip()
                    literal = raw.startswith(("# ", "## ", ">", "\\")) or CHOICE_LINE_RE.match(raw)
                    if not scr.get("speaker") and "\n" not in scr["text"]:
                        literal = literal or any(rx.match(raw) for rx in (
                            DIALOGUE_BRACKET_RE, DIALOGUE_SQUARE_RE, DIALOGUE_COLON_RE,
                        ))
                    lines.append(("\\" if literal else "") + raw)
            for ch in scr.get("choices", []):
                jump = ch.get("jump") or ""
                lines.append(f"- [{ch['text']} -> {jump}]")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"
