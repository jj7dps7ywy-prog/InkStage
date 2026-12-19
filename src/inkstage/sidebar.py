"""MCP Apps entrypoints. Each picker instance receives a separate edit capability."""
from __future__ import annotations

import hashlib
import secrets
from pathlib import Path

from .ownership import Occupied, claim, editing, owner, release
from .production import prepare
from .projects import choose_project, projects
from .workspace import Workspace

# Host caches are keyed by resource URI. Keep the bytes and URI paired for
# the lifetime of the server, including while a new version is installed.
_WEB = Path(__file__).with_name("web")
_PAGE = ((_WEB / "sidebar.html").read_text(encoding="utf-8")
         .replace("/*InkSurfaceStyles*/", (_WEB / "surface.css").read_text(encoding="utf-8"))
         .replace("/*InkSurfaceScript*/", (_WEB / "surface.js").read_text(encoding="utf-8")))
URI = "ui://inkstage/workbench-" + hashlib.sha256(_PAGE.encode()).hexdigest()[:16] + ".html"
RESOURCE = {"uri": URI, "name": "Inkstage", "mimeType": "text/html;profile=mcp-app"}
TOOLS = [
    {"name": "inkstage_panel", "description": "打开 Inkstage 侧栏。每次由用户选择工作内容。",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "_meta": {"ui": {"resourceUri": URI}, "openai/outputTemplate": URI,
               "openai/ui": {"entrypoints": [{"type": "thread"}, {"type": "global"}]}}},
    {"name": "inkstage_panel_action", "description": "仅供用户操作侧栏。",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["list", "browse", "choose", "resolve", "check", "refresh", "window", "folder", "draft", "pack", "release"]},
         "path": {"type": "string"}, "label": {"type": "string"}, "session_key": {"type": "string"},
         "asset_mode": {"type": "string", "enum": ["author", "agent"]},
         "revision": {"type": "string"}, "text": {"type": "string"}},
         "required": ["action"], "additionalProperties": False},
     "_meta": {"ui": {"visibility": ["app"]}, "openai/visibility": "private"}},
]


def resource():
    return {**RESOURCE, "text": _PAGE,
            "_meta": {"ui": {"csp": {"connectDomains": [], "resourceDomains": []}}}}


def confirm_takeover(ws, current, label):
    from .dialogs import ask_transfer
    return ask_transfer(ws, current, label)


class Sidebar:
    def __init__(self):
        self.sessions = {}

    def active(self, key):
        if key not in self.sessions:
            raise Occupied("请先在本会话的 Inkstage 侧栏选择工作内容。")
        return self.sessions[key]

    def action(self, args):
        action = args["action"]
        if action == "list":
            return {"projects": projects()}
        if action == "browse":
            ws = choose_project(browse=True)
            return {"projects": projects(), "picked": str(ws.root) if ws else None}
        if action in ("choose", "resolve"):
            path = args["path"]
            if not any(row["path"] == path for row in projects()):
                raise ValueError("请从工作内容列表选择。")
            ws = Workspace(path)
            label = (args.get("label", "").strip()[:36] or "会话") + " · " + secrets.token_hex(3)
            previous = None
            if action == "resolve":
                current = owner(ws.root)
                if not current or current["revision"] != args.get("revision"):
                    return {"changed": True}
                if not confirm_takeover(ws, current, label):
                    return {"cancelled": True}
                previous = current["revision"]
            entry = claim(ws.root, label, previous)
            if "key" in entry:
                self.sessions[entry["key"]] = ws
            return entry
        key = args["session_key"]
        ws = self.active(key)
        if action == "release":
            release(ws.root, key)
            self.sessions.pop(key, None)
            return {"released": True}
        with editing(ws.root, key):
            if action == "check":
                return {"active": True, "revision": ws.compute_revision()}
            if action == "folder":
                from .folders import open_folder
                from .production import PACK
                open_folder(ws, "batch", PACK)
                return {"opened": True}
            if action == "window":
                from .desktop import open_desktop
                if owner(ws.root).get("window"):
                    raise Occupied("编辑窗口已打开。")
                return {"pid": open_desktop(ws, key)}
            if action not in ("refresh", "draft", "pack"):
                raise ValueError("未知的侧栏操作")
            plan = prepare(ws, text=args.get("text") if action == "draft" else None,
                           asset_mode=args.get("asset_mode"), apply=action != "refresh", pack=action == "pack",
                           expected_revision=args.get("revision"))
            return dict(title=ws.config["title"], revision=plan["revision"],
                        chapters=len(plan["chapters"]), screens=sum(c["screens"] for c in plan["chapters"]),
                        new_chapters=plan["new_chapters"], status=plan["status"], asset_mode=plan["asset_mode"],
                        render=plan["render"], decisions=plan["decisions"], waiting=plan["waiting"],
                        page=plan["handoff"]["page_path"] if plan["handoff"] else None)

    def shutdown(self):
        for key, ws in list(self.sessions.items()):
            release(ws.root, key)
        self.sessions.clear()
