"""Draft screens and reusable visual assets from local prose, scripts or Inkstage Markdown."""
from __future__ import annotations

import hashlib
import re

from .schema import normalize_asset, normalize_chapter

CHAPTER = re.compile(r"^(?:#\s+(.+)|(第[零一二三四五六七八九十百千万两\d]+[章回卷篇].{0,60}|chapter\s+\d+.*))$", re.I)
TAGGED = re.compile(r"^##\s+(?:s\d+[a-z]?(?=\s|\||$)|(?:screen|id|asset):|.*\|\s*(?:asset|kind|speaker|transition):)", re.I)
SCENE = re.compile(r"^(?:#{2,}\s+|(?:场景|地点|镜头|转场|时间|scene|shot)\s*[：:]\s*|"
                   r"[【\[](?:场景|镜头|转场)[】\]]\s*|(?=(?:INT\.|EXT\.|内景[ ·，]|外景[ ·，]|第[\d一二三四五六七八九十]+[幕场镜])))(.+)", re.I)
CHANGE = re.compile(r"^(?:(?:差分|局部|表情)[：:]|[【\[](?:差分|局部|表情)[】\]])\s*(.+)")
CUE = re.compile(r"^(?:[【\[]([^】\]]{1,24})[】\]]\s*[：:]?|([\w· .-]{1,24})[：:](?!//))\s*(.*)$")
TURN = re.compile(r"^(?:翌日|次日|第二天|几天后|多年后|与此同时|另一边|当晚|天亮时|入夜后|清晨|黄昏|深夜)(?=[，。 、]|$)")
NARRATOR = {"旁白", "叙述", "独白", "动作", "画面", "音效", "字幕", "环境", "narrator", "sfx"}
QUOTED = re.compile(r'^(?:“.*”|「.*」|『.*』|".*")$')
STAGE_CUE = re.compile(r"([\w· .-]{1,16})\s*[（(]([^()（）]{1,44})[）)]\s*[：:]\s*(.+)$")
SPEECH = r"(?:低声|轻声|小声|大声|笑着|缓缓)?(?:说道|问道|答道|说|问|喊|答)"
INLINE_NAME = re.compile(r"\s*([一-鿿]{2,6})[：:](?!//)")
NEXT_BEAT = re.compile(
    r'\s*(?=(?:[一-鿿]{1,8}' + SPEECH + r'[：:]|[“「『"]|'
    r'次日|翌日|第二天|几天后|与此同时|当晚|多年后|另一边|天亮时|入夜后))'
)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sections(text, fallback):
    title, lines = fallback, []
    for raw in text.removeprefix("\ufeff").splitlines():
        m = CHAPTER.match(re.sub(r"^#{2,}\s+(?=第|chapter\b)", "", raw.strip(), flags=re.I))
        if m:
            if any(line.strip() for line in lines):
                yield title, lines
            lines = []
            title = m[1] or m[2]
        else:
            lines.append(raw)
    if any(line.strip() for line in lines):
        yield title, lines


def beats(text, limit=88):
    """Prefer complete sentences, never drop text at an unusually long clause."""
    start = 0
    while len(text) - start > limit:
        # Work on the bounded prefix. A closing quote or an ellipsis must not
        # be left as a separate screen when it straddles the length limit.
        end = start + limit
        for punct in ("。！？…!?", "，、；,; ", "：:"):
            pos = max(text.rfind(c, start + limit // 3, end) for c in punct)
            if pos >= 0:
                end = pos + 1
                break
        while end < len(text) and text[end] in '”」』）…':
            end += 1
        yield text[start:end].rstrip()
        start = end
        while start < len(text) and text[start].isspace():
            start += 1
    if start < len(text):
        yield text[start:]


def script_lines(lines):
    """Separate cues embedded in a paragraph without guessing unnamed speakers."""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        # A labelled script line is already one speech, even with punctuation.
        if SCENE.match(line) or CHANGE.match(line) or (
            (CUE.match(line) or STAGE_CUE.match(line)) and not re.search(r'[：:】\]]\s*[“「『"]', line)
        ):
            yield line
            continue
        # Split outside balanced quotes only. A time word or a quoted name
        # inside a speech does not start a new scene or change the speaker.
        pairs = {"“": "”", "「": "」", "『": "』", '"': '"'}
        closers = []
        start = 0
        for i, char in enumerate(line):
            if not closers and i and line[i-1] in "。！？!?" and (
                NEXT_BEAT.match(line, i) or STAGE_CUE.match(line, i)
                or ((cue := INLINE_NAME.match(line, i)) and cue[1] in line[start:i] and dialogue(cue[1] + "：…")[0])
            ):
                if line[start:i].strip():
                    yield line[start:i].strip()
                start = i
            if closers and char == closers[-1]:
                closers.pop()
                if (not closers and i+1 < len(line) and line[i+1] not in "，。！？、；,.:：!?…"
                        and (line[start:i+1].lstrip().startswith(tuple(pairs))
                             or re.search(r'[：:】\]]\s*[“「『"]', line[start:i+1]))):
                    yield line[start:i+1].strip()
                    start = i+1
            elif char in pairs:
                closers.append(pairs[char])
        part = line[start:]
        if part.strip():
            yield part.strip()


def dialogue(line):
    match = CUE.match(line)
    if not match:
        return "", line
    name, text = (match[1] or match[2]).strip(), match[3]
    if name.lower() in NARRATOR:
        return "", text or line
    if not text or not name or name[0].isdigit() or name.lower() in {
        "http", "https", "注", "说明", "标题", "人物", "角色", "登场人物", "背景", "设定", "道具", "剧情", "故事", "梗概",
        "冲突", "画风", "主题", "旁白音", "视角", "title", "characters", "cast", "cut to", "fade in", "setting",
    }:
        return "", line
    if not match[1]:
        name = re.sub(SPEECH + "$", "", name)
        if not name or name in {"他", "她", "它", "有人"} or len(name) > 16 or re.search(r"[的在向把从对]|想起|写着|看见|发现|告诉|例如", name):
            return "", line
    return name, text


def plain_screens(cid, title, lines, hints):
    screens, scene, note = [], [], title
    master = current = None
    shot_no = diff_no = 0
    pending = False

    def finish():
        if not scene:
            return
        cast = list(dict.fromkeys(s["speaker"] for s in scene if s["speaker"]))
        moment = next((s["text"] for s in scene if not s["speaker"] and s["asset_id"] == master
                       and not QUOTED.match(s["text"])), "")
        names = "、".join(cast)
        setting = note if note != title or not moment else ""
        parts = [moment] if moment.startswith(setting) and moment else [setting, moment]
        summary = "。".join(part.rstrip("。.") for part in parts if part)
        if names:
            summary += f"。以{names}的视线与相对位置交代关系"
        safe_area = "画面下方留出对白空间，" if names else ""
        hints[master] = dict(id=master, kind="cg", title=f"{shot_no:02} · {note[:42]}",
                             render_brief=f"单幅场景，{summary}。{safe_area}不画文字。",
                             leave_dialogue_space=bool(names))
        scene.clear()

    for line in script_lines(lines):
        heading = SCENE.match(line)
        change = CHANGE.match(line)
        if heading:
            finish()
            note = (note + " · " if pending else "") + heading[1].strip()
            pending = True
            continue
        if change and scene:
            diff_no += 1
            current = f"diff-{cid}-{diff_no:03d}"
            hints[current] = dict(id=current, kind="diff", title=change[1][:42],
                                  parent_asset_id=master, render_brief=change[1])
            line = change[1]
        direction = STAGE_CUE.match(line) if not change else None
        speaker, text = dialogue(line) if not change else ("", line)
        if direction:
            actor, words = dialogue(direction[1].strip() + "：" + direction[3])
            if actor:
                speaker, text = actor, words
        for beat in beats(text):
            if scene and not change and not speaker and (TURN.match(beat) or len(scene) >= 6):
                finish()
                note = beat[:42]
            if not scene:
                shot_no += 1
                master = current = f"cg-{cid}-{shot_no:03d}"
                pending = False
            scr = dict(id=f"s{len(screens)+1:03d}", speaker=speaker, text=beat, asset_id=current,
                       transition="dissolve" if screens and not scene else None)
            if direction and speaker:
                scr["tension_note"] = direction[2].strip()
            scene.append(scr)
            screens.append(scr)
    if pending:
        # A standalone scene description also works as a one-line idea.
        shot_no += 1
        master = f"cg-{cid}-{shot_no:03d}"
        scr = dict(id=f"s{len(screens)+1:03d}", speaker="", text=note, asset_id=master)
        scene.append(scr)
        screens.append(scr)
    finish()
    return screens


# Keep narrative actions out of character turnarounds.
APPEARANCE = re.compile(
    r"[黑白红蓝绿灰棕黄紫金银青褐深浅暗米藏靛粉橙绯墨长短直卷旧素厚薄细粗宽窄色的纹格条羊毛皮布棉丝绒呢麻制圆方框边金属双排扣]{0,12}"
    r"(?:头发|发髻|辫子|短发|长发|卷发|瞳孔|眼镜|围巾|外套|风衣|制服|长裙|短裙|帽子|皮鞋|靴子|衬衫|长裤|手套|大衣)"
)


def draft_source(manager, name, text, known, mode):
    """Keep explicit cuts, IDs, voices and choices. Fill only absent asset records."""
    signature = digest(text)
    chapters, hints = [], {}
    names = {}
    portraits = {}
    for asset in known.values():
        if asset["kind"] == "character":
            names.setdefault(asset["title"], []).append(asset["id"])
        if asset["kind"] == "portrait":
            portraits.setdefault(asset["parent_asset_id"], []).append(asset["id"])
    fallback = name.rsplit(".", 1)[0]
    if re.fullmatch(r"story-[a-f0-9]{12}", fallback):
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if dialogue(first)[0] or first.startswith(("“", "「")):
            fallback = "开场"
        else:
            fallback = re.split(r"[。！？]", first, maxsplit=1)[0][:24] or "新故事"
    for index, (title, lines) in enumerate(sections(text, fallback), 1):
        cid = f"story-{signature[:10]}-{index:02d}"
        tagged = next((i for i, line in enumerate(lines) if TAGGED.match(line.strip())), None)
        if tagged is not None:
            if any(x.strip() and not x.strip().startswith(">") for x in lines[:tagged]):
                raise ValueError(f"「{title}」第一处分镜前有未归属的正文，请将它移入首幕。")
            ch, found = manager.parse_markdown("# " + title + "\n" + "\n".join(lines), chapter_id=cid)
            for key, value in found.items():
                hints.setdefault(key, value)
        else:
            ch = normalize_chapter(dict(id=cid, title=title, screens=plain_screens(cid, title, lines, hints)))
        ch.update(source_manuscript="manuscript/" + name, source_sha256=signature)
        chapters.append(ch)
        previous = None
        # Collect only details present in this story. Do not invent costumes or ages.
        narration = [fragment for s in ch["screens"] if not s["speaker"]
                     for fragment in re.split(r"[。！？]", s["text"]) if fragment]
        for screen in ch["screens"]:
            aid = screen["asset_id"]
            if aid and aid in hints and hints[aid]["kind"] == "diff" and previous:
                hints[aid].setdefault("parent_asset_id", previous)
            if aid and (known.get(aid) or hints[aid])["kind"] in ("cg", "bg"):
                previous = aid
            speaker = screen["speaker"]
            if not speaker or speaker.lower() in NARRATOR:
                continue
            matches = names.get(speaker, [])
            if len(matches) > 1:
                # Only an explicitly bound portrait can disambiguate two looks.
                bound = known.get(screen["speaker_portrait_id"], {}).get("parent_asset_id")
                if bound not in matches:
                    continue
                matches = [bound]
            cast = matches[0] if len(matches) == 1 else "cast-" + digest(speaker)[:10]
            if cast not in known and cast not in hints:
                card = dict(id=cast, kind="character", title=speaker)
                if mode == "agent":
                    cues = [cue for line in narration if speaker in line
                            for part in re.split(r"[，,；;]", line) if speaker in part
                            and not re.search(r"没有|没戴|没穿|不戴|不穿|脱下|摘下|取下|忘带", part)
                            for cue in APPEARANCE.findall(part.split(speaker, 1)[1])]
                    card["appearance"] = "；".join(dict.fromkeys(cues))[:160]
                hints[cast] = card
            choices = portraits.get(cast, [])
            if aid in hints and hints[aid]["kind"] == "cg":
                refs = hints[aid].setdefault("character_ids", [])
                if cast not in refs:
                    refs.append(cast)
            if len(choices) > 1 and not screen["speaker_portrait_id"]:
                continue
            portrait = screen["speaker_portrait_id"] or (choices[0] if len(choices) == 1 else "portrait-" + (cast if len(cast) <= 55 else digest(cast)[:12]))
            screen["speaker_portrait_id"] = portrait
            hints.setdefault(portrait, dict(id=portrait, kind="portrait", parent_asset_id=cast,
                                             title=f"{speaker} · 对白半身像", render_brief=f"{speaker}，自然的说话神态。"))
    for hint in hints.values():
        if mode == "author" and hint.get("kind") in ("character", "prop"):
            for key in ("render_brief", "prompt_brief", "appearance", "composition_note", "negative_brief"):
                hint.pop(key, None)
        elif hint.get("kind") == "character":
            detail = hint.get("appearance", "")
            hint["render_brief"] = f"{hint['title']}，" + (f"造型线索：{detail}。仅取外形。" if detail else "") + "发型、五官、衣着和配饰跨视角一致。"
    return chapters, {k: normalize_asset(v) for k, v in hints.items() if k not in known}
