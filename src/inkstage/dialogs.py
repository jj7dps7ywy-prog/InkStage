"""Local dialogs run in a separate, restricted WebView2 process, never in the agent."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from .workspace import PROJECT_FILENAME, Workspace
from .desktop import ORIGIN, desktop_components, run_host, _exchange


def supported():
    if sys.platform == "win32":
        try:
            desktop_components()
            return True
        except (KeyError, RuntimeError, OSError):
            pass
    return False


def _local_path(raw):
    p = Path(raw).expanduser()
    if not p.is_absolute() or p.drive.startswith("\\\\"):
        raise ValueError("请填写本地文件夹的完整路径。")
    p = p.resolve(strict=True)
    if not p.is_dir() or p.drive.startswith("\\\\"):
        raise ValueError("请选择本机的文件夹。")
    return p


def _directory(path):
    folder = _local_path(path)
    children, empty = [], True
    for p in folder.iterdir():
        empty = False
        if p.name.startswith(".") or not p.is_dir():
            continue
        children.append({"name": p.name, "path": str(p), "book": (p / PROJECT_FILENAME).is_file()})
    children.sort(key=lambda x: (not x["book"], x["name"].casefold()))
    return {"path": str(folder), "parent": str(folder.parent), "empty": empty,
            "book": (folder / PROJECT_FILENAME).is_file(), "folders": children}


class Dialog:
    def __init__(self, state):
        self.state = state
        self.value = None

    def page(self):
        web = Path(__file__).with_name("web")
        html = (web / "picker.html").read_text(encoding="utf-8")
        for name in ("surface.css", "surface.js"):
            html = html.replace("/*" + name + "*/", (web / name).read_text(encoding="utf-8"), 1)
        return html.replace("/*initial*/", json.dumps(self.state, ensure_ascii=False).replace("<", r"\u003c"), 1)

    def handle(self, msg, body):
        if msg["method"] == "GET" and msg["path"] == "/":
            return {"status": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}}, self.page().encode()
        headers = msg["headers"]
        if (msg["method"] != "POST" or msg["path"] != "/dialog" or
                headers.get("Origin", ORIGIN) != ORIGIN or headers.get("X-Inkstage-Client") != "inkstage"):
            return {"status": 403, "headers": {}}, b""
        req = json.load(body)
        action = req.get("action")
        try:
            if action == "cancel":
                self.value = None
            elif self.state["mode"] == "transfer":
                if action != "accept":
                    raise ValueError("请选择保留的会话。")
                self.value = True
            elif action == "list":
                data = _directory(req["path"])
                return {"status": 200, "headers": {"Content-Type": "application/json"}}, json.dumps(data).encode()
            elif action in ("open", "create"):
                path = _local_path(req["path"])
                if action == "create":
                    if any(path.iterdir()) or not path.name:
                        raise ValueError("新建作品需要一个空目录。")
                    self.value = Workspace.init(path, title=req.get("title", "").strip() or path.name)
                else:
                    self.value = Workspace(path)
            else:
                raise ValueError("无效操作。")
        except (ValueError, OSError, KeyError) as exc:
            return {"status": 422, "headers": {"Content-Type": "application/json"}}, json.dumps({"error": str(exc)}).encode()
        return {"status": 205, "headers": {}}, b""

    def show(self, title):
        run_host(title, lambda incoming, outgoing: _exchange(incoming, outgoing, self.handle), self.state["mode"])
        return self.value


def choose(recent, remember, *, browse):
    home = Path.home()
    pins = [("个人目录", str(home))]
    pins.extend((name, str(home / folder)) for name, folder in (("桌面","Desktop"), ("文档","Documents"))
                if (home / folder).is_dir())
    if os.name == "nt":
        import ctypes
        for drive in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = drive + ":\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                pins.append((drive + " 盘", root))
    ws = Dialog(dict(mode="picker", recent=recent, pins=pins, browse=browse)).show("选择工作内容")
    if ws:
        remember(ws)
    return ws


def ask_transfer(ws, current, label):
    if supported():
        return bool(Dialog(dict(mode="transfer", title=ws.config["title"], incoming=label,
                                current=current["label"], since=current["since"])).show("选择保留的会话"))
    from tkinter import messagebox
    return messagebox.askyesno("Inkstage · 保留哪个会话", f"「{ws.config['title']}」由 {current['label']} 占用。\n"
        f"是否改由 {label} 接管？原窗口会停用，未保存的改动可能丢失。\n\n选“否”保留原会话。", default="no")
