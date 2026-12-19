"""Windows desktop transport. Only private child-process pipes, no HTTP listener."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

from .server import InkstageRequestHandler, MAX_JSON_BYTES, MAX_UPLOAD_BYTES, WorkbenchSession
from .workspace import Workspace
from .ownership import Occupied, editing, release, window_claim, window_closed

NATIVE = Path(__file__).with_name("native")
ORIGIN = "https://inkstage.invalid"


class DesktopRequest(InkstageRequestHandler):
    """Use the same routes, file checks and write guards as the browser UI."""

    def __init__(self, session, message, body):
        self.server = session
        self.command = message["method"]
        self.path = message["path"]
        self.rfile = body
        self.wfile = io.BytesIO()
        self.headers = message["headers"]
        self.headers["Content-Length"] = str(message["length"])
        self.result = {"status": 500, "headers": {}, "file": None, "offset": 0}
        if not self.path.startswith("/") or urlsplit(self.path).netloc:
            raise ValueError("Invalid desktop path")
        if self.command == "GET":
            self.do_GET()
        elif self.command == "POST":
            self.do_POST()
        else:
            self.send_error(405)

    def _allowed_host(self):
        return True  # Native host permits only the virtual origin.

    def _allowed_write_origin(self):
        return (self.headers.get("Origin", ORIGIN) == ORIGIN
                and self.headers.get("X-Inkstage-Client") == "inkstage")

    def send_response(self, code, message=None):
        self.result["status"] = int(code)

    def send_header(self, keyword, value):
        self.result["headers"][keyword] = value

    def end_headers(self):
        pass

    def send_error(self, code, message=None, explain=None):
        self._send_json(code, {"ok": False, "error": message or self.responses[code][0]})

    def _send_file(self, target, start, length):
        # Paths never cross into the document. The host streams media with delete sharing.
        self.result.update(file=str(target), offset=start)


class RehearsalRequest(DesktopRequest):
    """Detached viewer. No editor routes, arbitrary project files, or mutations."""

    def do_POST(self):
        self.send_error(405)

    def do_GET(self):
        from .ownership import verify
        from .rehearsal import AUDIO, IMAGE_EXTENSIONS, media_link
        root = self.server.workspace.root
        verify(root)
        if self.path == "/api/rehearsal":
            self._send_json(200, {"ok": True, "plan": self.server.plan})
            return
        if self.path == "/api/rehearsal/status":
            self._send_json(200, {"ok": True})
            return
        if self.path == "/":
            self.path = "/web/rehearsal.html"
        elif self.path in self.server.allowed:
            rel = unquote(urlsplit(self.path).path.removeprefix("/media/"))
            if self.path != media_link(root, rel, AUDIO | IMAGE_EXTENSIONS):
                self.send_error(409, "文件已变化，请重新打开排演")
                return
        elif self.path not in {
            "/web/rehearsal.js", "/web/rehearsal_model.js", "/web/rehearsal.css", "/web/app.css",
            "/web/surface.js", "/web/workbench.css", "/web/theme-ios.css",
        }:
            self.send_error(404)
            return
        super().do_GET()


def serve_rehearsal(root, plan, incoming, outgoing):
    from .rehearsal import media_allowlist
    # Match the canonical project root used to construct the plan.
    root = Path(root).resolve()
    session = SimpleNamespace(workspace=SimpleNamespace(root=root), plan=plan,
                              allowed=set(media_allowlist(plan)))

    def handle(msg, body):
        req = RehearsalRequest(session, msg, body)
        return req.result, req.wfile.getvalue()

    _exchange(incoming, outgoing, handle)


def run_rehearsal(root, plan):
    run_host(plan["project"] + " · 只读排演",
             lambda incoming, outgoing: serve_rehearsal(root, plan, incoming, outgoing))


def serve_window(ws, incoming, outgoing, key=""):
    session = WorkbenchSession(ws, offline=True)

    def handle(msg, body):
        with editing(ws.root, key):
            req = DesktopRequest(session, msg, body)
            return req.result, req.wfile.getvalue()

    _exchange(incoming, outgoing, handle)


def _exchange(incoming, outgoing, handle):
    while line := incoming.readline(65536):
        msg = json.loads(line)
        length = msg["length"]
        if not 0 <= length <= MAX_UPLOAD_BYTES + MAX_JSON_BYTES:
            raise ValueError("无效的文件长度")
        with tempfile.SpooledTemporaryFile(max_size=2**20) as body:
            while length:
                chunk = incoming.read(min(length, 2**20))
                if not chunk:
                    return
                body.write(chunk)
                length -= len(chunk)
            body.seek(0)
            try:
                meta, data = handle(msg, body)
            except Occupied:
                meta, data = {"status": 423, "headers": {}}, b""
            except Exception as exc:
                if sys.stderr:
                    traceback.print_exc()
                meta = {"status": 500, "headers": {"Content-Type": "application/json"}}
                data = json.dumps({"ok": False, "error": str(exc)}).encode()
            meta["length"] = len(data)
            outgoing.write(json.dumps(meta, ensure_ascii=False).encode() + b"\n")
            outgoing.write(data)
            outgoing.flush()


def desktop_components():
    if sys.platform != "win32":
        raise RuntimeError("独立窗口目前支持 Windows。其他系统可用 serve --app。")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    candidates = []
    if path := os.environ.get("INKSTAGE_WEBVIEW2_SDK"):
        candidates.append(Path(path).expanduser().resolve())
    cache = Path(os.environ.get("NUGET_PACKAGES") or Path.home() / ".nuget/packages")
    candidates.extend(sorted((cache / "microsoft.web.webview2").glob("*"), reverse=True))
    # Some Windows installations already include the managed SDK alongside Office.
    for key in ("ProgramW6432", "ProgramFiles"):
        if base := os.environ.get(key):
            candidates.append(Path(base) / "Microsoft Office/root/Office16/ADDINS/Microsoft Power Query for Excel Integrated/bin")
    for root in candidates:
        managed = root / "lib/net462" if (root / "lib/net462").is_dir() else root
        loader = root / "runtimes/win-x64/native"
        if not loader.is_dir():
            loader = root
        refs = [managed / f"Microsoft.Web.WebView2.{name}.dll" for name in ("Core", "WinForms")]
        if compiler.is_file() and (loader / "WebView2Loader.dll").is_file() and all(f.is_file() for f in refs):
            return compiler, refs, loader
    raise RuntimeError("缺少 .NET Framework 或 WebView2 SDK。请安装 Microsoft.Web.WebView2 并设置 INKSTAGE_WEBVIEW2_SDK 指向解压目录。")


def run_desktop(ws: Workspace, key=None):
    if key is None:
        from .projects import select_editor
        key = select_editor(ws)
        if not key:
            return
        try:
            _window(ws, key)
        finally:
            release(ws.root, key)
    else:
        window = window_claim(ws.root, key)
        try:
            _window(ws, key)
        finally:
            window_closed(ws.root, key, window)


def _window(ws, key):
    run_host(ws.config["title"], lambda incoming, outgoing: serve_window(ws, incoming, outgoing, key))


def run_host(caption, serve, mode="editor"):
    compiler, refs, loader = desktop_components()
    with tempfile.TemporaryDirectory(prefix="inkstage-window-") as tmp:
        exe = Path(tmp) / "Inkstage.exe"
        cmd = [str(compiler), "/nologo", "/target:exe", "/platform:x64", "/optimize+",
               "/codepage:65001", "/reference:System.Web.Extensions.dll",
               *(f"/reference:{p}" for p in refs), f"/out:{exe}", str(NATIVE / "Window.cs")]
        flags = subprocess.CREATE_NO_WINDOW
        build = subprocess.run(cmd, cwd=tmp, capture_output=True, creationflags=flags)
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("mbcs", errors="replace"))
        profile = Path(os.environ["LOCALAPPDATA"]) / "Inkstage/WebView2"
        with subprocess.Popen([exe, refs[0].parent, loader, profile, caption, mode], cwd=tmp,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=flags) as child:
            try:
                serve(child.stdout, child.stdin)
            except BrokenPipeError:
                pass
            finally:
                child.stdin.close()
            if child.wait():
                raise RuntimeError("Inkstage 窗口异常退出，请核对 WebView2 Runtime。")


def open_desktop(ws: Workspace, key: str):
    """Spawn independently of the lifetime of an MCP connection."""
    desktop_components()
    python = Path(sys.executable)
    if python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")
    return subprocess.Popen([python, "-X", "utf8", "-B", str(Path(__file__).with_name("window.pyw")), ws.root],
                            env={**os.environ, "INKSTAGE_WINDOW_KEY": key},
                            cwd=ws.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).pid
