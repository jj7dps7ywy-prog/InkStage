"""Per-user recent projects. Selection is always explicit."""
import os
from pathlib import Path
import secrets

from .fs import project_lock, read_json, write_json
from .ownership import claim
from .workspace import Workspace, PROJECT_FILENAME


def library():
    base = os.environ.get("INKSTAGE_HOME")
    if base:
        return Path(base).expanduser().resolve()
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "Inkstage"


def projects():
    try:
        recents = read_json(library() / "projects.json")
    except FileNotFoundError:
        return []
    results = []
    for entry in recents:
        folder = Path(entry)
        try:
            cfg = read_json(folder / PROJECT_FILENAME)
            results.append(dict(path=str(folder), title=cfg["title"]))
        except (OSError, ValueError, KeyError):
            continue
    return results


def remember(ws):
    folder = library()
    folder.mkdir(parents=True, exist_ok=True)
    with project_lock(folder):
        rest = [row["path"] for row in projects() if Path(row["path"]) != ws.root]
        write_json(folder / "projects.json", [str(ws.root), *rest[:19]])


def choose_project(browse=False):
    from .dialogs import supported, choose
    if supported():
        return choose(projects(), remember, browse=browse)
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    root = tk.Tk()
    root.withdraw()
    root.title("Inkstage · 选择工作内容")
    root.attributes("-topmost", True)
    chosen = []

    def select(path):
        if not path:
            return
        try:
            folder = Path(path).resolve()
            if (folder / PROJECT_FILENAME).is_file():
                ws = Workspace(folder)
            elif not any(folder.iterdir()) and messagebox.askyesno("新建作品", f"在空目录中建立作品「{folder.name}」？", parent=root):
                ws = Workspace.init(folder, title=folder.name)
            else:
                messagebox.showinfo("选择作品", "请选择含 vn-project.json 的作品目录或空文件夹。", parent=root)
                return
            remember(ws)
            chosen.append(ws)
            root.quit()
        except (ValueError, OSError) as exc:
            messagebox.showerror("无法打开", str(exc), parent=root)

    def pick():
        select(filedialog.askdirectory(parent=root, title="打开作品目录，或选择空文件夹新建"))

    if browse:
        pick()
    else:
        root.geometry("590x370")
        box = ttk.Frame(root, padding=22)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="选择工作内容", font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        ttk.Label(box, text="离线工作台   ·   每个作品同时只允许一个会话编辑").pack(anchor="w", pady=8)
        rows = projects()
        items = tk.Listbox(box, relief="flat", activestyle="none", font=("Microsoft YaHei UI", 11))
        items.pack(fill="both", expand=True, pady=8)
        for row in rows:
            items.insert("end", row["title"] + "    /    " + row["path"])
        def launch(*_):
            if items.curselection():
                select(rows[items.curselection()[0]]["path"])
        items.bind("<Double-Button-1>", launch)
        items.bind("<Return>", launch)
        ttk.Button(box, text="打开其他目录或新建", command=pick).pack(side="left")
        ttk.Button(box, text="打开所选作品", command=launch).pack(side="right")
        root.deiconify()
        root.mainloop()
    try:
        root.destroy()
    except tk.TclError:
        pass
    return chosen[0] if chosen else None


def select_editor(ws):
    label = "独立工作台 · " + secrets.token_hex(3)
    result = claim(ws.root, label)
    if "conflict" in result:
        from .dialogs import ask_transfer
        current = result["conflict"]
        if not ask_transfer(ws, current, label):
            return None
        result = claim(ws.root, label, current["revision"])
        if "conflict" in result:
            raise ValueError("原会话已变化，请重新选择。")
    return result["key"]
