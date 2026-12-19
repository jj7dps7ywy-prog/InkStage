"""One first-use order for the production queue and the handoff sheet."""


def dependencies(asset):
    if asset.get("parent_asset_id"):
        yield asset["parent_asset_id"]
    if asset["kind"] not in ("diff", "portrait"):
        yield from asset.get("character_ids", [])


def production_order(chapters, by_id):
    ordered, visiting, first, issues = {}, set(), {}, []

    def visit(aid, origin):
        if not aid or aid in ordered:
            return
        first.setdefault(aid, origin)
        if aid in visiting:
            issues.append(dict(type="cycle", asset_id=aid, title=f"请解除循环引用 · {aid}", **origin))
            return
        visiting.add(aid)
        if aid in by_id:
            for dep in dependencies(by_id[aid]):
                visit(dep, origin)
        else:
            issues.append(dict(type="missing", asset_id=aid, title=f"请补全引用 · {aid}", **origin))
        visiting.remove(aid)
        ordered[aid] = None

    for chapter in chapters:
        # Match both the player and the exporter. Screen IDs are chapter-local.
        targets = {s["id"] for s in chapter["screens"]}
        for s in chapter["screens"]:
            origin = dict(chapter_id=chapter["id"], screen_id=s["id"])
            for aid in (s["asset_id"], *s["overlay_ids"], s["speaker_portrait_id"]):
                visit(aid, origin)
            for choice in s["choices"]:
                if choice["jump"] and choice["jump"] not in targets:
                    issues.append(dict(type="jump", title=f"分支缺少落点 · {choice['jump']}", **origin))
    for aid in by_id:
        visit(aid, {})
    return [by_id[k] for k in ordered if k in by_id], first, issues
