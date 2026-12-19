"""Single-entry local loopback desktop workbench HTTP server with live file-sync revision."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from functools import cached_property
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .workbench import build_asset_catalog, build_workbench_state
from .asset_intake import receive_numbered
from .assets import AssetManager
from .batch_handoff import export_render_handoff
from .bridges.blender import inspect_blend, render_asset_base_ref, render_video_clip_preview
from .bridges.comfyui import asset_api_graph
from .exporters.nle import export_nle_pack
from .exporters.renpy import export_renpy_kit
from .file_drop import copy_drop
from .fs import hash_file, project_lock, safe_inside, safe_rmtree
from .handoff import LocalHandoff
from .handoff_store import check_handoff, delete_handoff
from .media import IMAGE_EXTENSIONS
from .production import prepare
from .prompts import PromptComposer
from .storyboard import StoryboardManager
from .video_tasks import VideoTaskManager
from .videos import VideoManager
from .workspace import Workspace, WorkspaceConflict

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
SAFE_MEDIA_SUFFIXES = IMAGE_EXTENSIONS | {
    ".mp4", ".mov", ".webm", ".mkv",
    ".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac",
    ".json", ".md", ".txt", ".html", ".zip", ".xml", ".edl", ".rpy", ".blend",
}


class WorkbenchSession:
    """Shared project state and caches, independent of the window transport."""

    def __init__(self, workspace: Workspace, handoff_profile: Path | None = None, *, offline=False):
        self.handoff = LocalHandoff(workspace, handoff_profile) if handoff_profile else None
        self.offline = offline
        self.workspace = workspace
        self._tools = None
        self._tools_until = 0.0
        self._state_lock = threading.Lock()
        self._snapshot = None
        self._snapshot_until = 0.0
        self._catalog = None
        self._catalog_revision = None
        self._catalog_until = 0.0
        self.intake_previews = {}

    def workbench_state(self) -> dict[str, Any]:
        # Limit cache age for media repaired outside manifest-based operations.
        with self._state_lock:
            revision, _, assets_revision = self.workspace.revision_info()
            now = monotonic()
            if self._snapshot and self._snapshot["revision"] == revision and now < self._snapshot_until:
                return self._snapshot
            if self._tools is None or now >= self._tools_until:
                self._tools = self.workspace.tools_report(offline=self.offline)
                self._tools_until = monotonic() + 15
            ws = Workspace(self.workspace.root)
            if assets_revision != self._catalog_revision or now >= self._catalog_until:
                self._catalog = build_asset_catalog(ws)
                self._catalog_revision = assets_revision
                self._catalog_until = monotonic() + 5
            state = build_workbench_state(ws, tools=self._tools, revision=revision, catalog=self._catalog)
            self._snapshot = {**state, "has_handoff": self.handoff is not None}
            self._snapshot_until = min(self._tools_until, self._catalog_until)
            return self._snapshot


class InkstageHTTPServer(WorkbenchSession, ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], workspace: Workspace, handoff_profile: Path | None = None):
        if handoff_profile and server_address[0] not in ("127.0.0.1", "localhost"):
            raise ValueError("本地交接须绑定到 127.0.0.1 或 localhost。")
        WorkbenchSession.__init__(self, workspace, handoff_profile)
        ThreadingHTTPServer.__init__(self, server_address, InkstageRequestHandler)


class InkstageRequestHandler(BaseHTTPRequestHandler):
    server: InkstageHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("INKSTAGE_QUIET") == "1":
            return
        super().log_message(fmt, *args)

    @cached_property
    def ws(self) -> Workspace:
        # Do not share a mutable project config between HTTP workers.
        return Workspace(self.server.workspace.root)

    def _allowed_host(self) -> bool:
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _allowed_write_origin(self) -> bool:
        if not self._allowed_host():
            return False
        port = self.server.server_port
        origin = self.headers.get("Origin")
        client_hdr = self.headers.get("X-Inkstage-Client")
        allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        if origin is not None and origin not in allowed_origins:
            return False
        return origin in allowed_origins or client_hdr == "inkstage"

    def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if not (1 <= length <= MAX_JSON_BYTES):
            raise ValueError("JSON 请求体为空或超出大小限制")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体须为 JSON 对象")
        return data

    def _read_binary_upload(self) -> tuple[dict[str, Any], Path, Path]:
        """Read header-line JSON + raw file stream into a workspace temp scratch directory."""
        total = int(self.headers.get("Content-Length") or "0")
        if not (2 <= total <= MAX_UPLOAD_BYTES + MAX_JSON_BYTES):
            raise ValueError("上传文件超出 256 MiB 上限，大体积视频请直接放入项目 inbox/ 目录直收")
        meta_line = self.rfile.readline(min(total, MAX_JSON_BYTES))
        if not meta_line.endswith(b"\n"):
            raise ValueError("二进制上传缺少元数据首行")
        meta = json.loads(meta_line.decode("utf-8"))
        remaining = total - len(meta_line)
        if not (1 <= remaining <= MAX_UPLOAD_BYTES):
            raise ValueError("上传文件内容为空或超出上限")
        if not isinstance(meta, dict):
            raise ValueError("上传文件信息不完整。")
        ext = Path(str(meta.get("filename") or "upload.bin")).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,12}", ext):
            raise ValueError("文件扩展名无效。")
        scratch = Path(tempfile.mkdtemp(dir=self.ws.root, prefix=".upload-"))
        staged = scratch / f"payload{ext}"
        try:
            with staged.open("xb") as out:
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("上传传输意外中断")
                    out.write(chunk)
                    remaining -= len(chunk)
        except Exception:
            safe_rmtree(scratch)
            raise
        return meta, staged, scratch

    def _guess_mime(self, path: Path) -> str:
        ext = path.suffix.lower()
        return {
            ".html": "text/html; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".md": "text/markdown; charset=utf-8",
            ".txt": "text/plain; charset=utf-8",
            ".rpy": "text/plain; charset=utf-8",
            ".edl": "text/plain; charset=utf-8",
            ".xml": "application/xml; charset=utf-8",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".jpe": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
            ".tif": "image/tiff",
            ".tiff": "image/tiff",
            ".gif": "image/gif",
            ".avif": "image/avif",
            ".heic": "image/heic",
            ".heif": "image/heif",
            ".mp4": "video/mp4",
            ".mov": "video/quicktime",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".wav": "audio/wav",
            ".mp3": "audio/mpeg",
            ".ogg": "audio/ogg",
            ".flac": "audio/flac",
            ".m4a": "audio/mp4",
            ".aac": "audio/aac",
            ".zip": "application/zip",
        }.get(ext, "application/octet-stream")

    def _serve_media(self, rel_encoded: str) -> None:
        rel_str = unquote(rel_encoded).lstrip("/")
        root = self.server.workspace.root
        try:
            target = safe_inside(root, rel_str)
        except ValueError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        parts = target.relative_to(root).parts
        if (
            not parts
            or any(p.startswith(".") for p in parts)
            or not target.is_file()
            or target.suffix.lower() not in SAFE_MEDIA_SUFFIXES
        ):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        stat = target.stat()
        size = stat.st_size
        version = f"{stat.st_mtime_ns:x}-{size:x}"
        etag = f'W/"{version}"'
        if not self.headers.get("Range") and self.headers.get("If-None-Match") == etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        mime = self._guess_mime(target)
        range_hdr = self.headers.get("Range")
        if range_hdr and target.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv", ".wav", ".mp3", ".ogg", ".m4a"}:
            m = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", range_hdr.strip())
            if not m or not any(m.groups()):
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            g1, g2 = m.groups()
            start = int(g1) if g1 else max(0, size - int(g2))
            end = min(size - 1, int(g2)) if (g1 and g2) else size - 1
            if not (0 <= start <= end < size):
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            length = end - start + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self._send_file(target, start, length)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        versioned = target.suffix.lower() in IMAGE_EXTENSIONS and urlsplit(self.path).query == "v=" + version
        self.send_header("Cache-Control", "private, max-age=86400" if versioned else "private, no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self._send_file(target, 0, size)

    def _send_file(self, target: Path, start: int, length: int) -> None:
        with target.open("rb") as fh:
            fh.seek(start)
            while length > 0:
                buf = fh.read(min(length, 1024 * 1024))
                if not buf:
                    break
                self.wfile.write(buf)
                length -= len(buf)

    def do_GET(self) -> None:
        if not self._allowed_host():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        parsed = urlsplit(self.path)
        route = parsed.path

        if route in ("/", "/index.html"):
            index_file = WEB_DIR / "index.html"
            self._send_bytes(200, "text/html; charset=utf-8", index_file.read_bytes())
            return
        if route.startswith("/web/"):
            sub_name = unquote(route[len("/web/"):]).lstrip("/")
            try:
                web_file = safe_inside(WEB_DIR, sub_name)
            except ValueError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not web_file.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ext_mime = {
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
                ".html": "text/html; charset=utf-8",
            }.get(web_file.suffix.lower(), "application/octet-stream")
            self._send_bytes(200, ext_mime, web_file.read_bytes())
            return
        if route.startswith("/media/"):
            self._serve_media(route[len("/media/"):])
            return
        if route == "/api/revision":
            revision, count, _ = self.server.workspace.revision_info()
            self._send_json(200, {"ok": True, "revision": revision, "inbox_count": count})
            return
        if route == "/api/state":
            self._send_json(200, {"ok": True, "state": self.server.workbench_state()})
            return
        if route == "/api/directive":
            self.ws.reload()
            self._send_json(200, {"ok": True, "global_directive": PromptComposer(self.ws).resolve_global_directive()})
            return
        if route == "/api/handoff":
            handoff = self.server.handoff
            self._send_json(200, {"ok": True, "handoff": handoff.status() if handoff else None})
            return
        if route.startswith("/api/manuscripts/"):
            name = unquote(route[len("/api/manuscripts/"):])
            try:
                content = self.ws.read_manuscript(name)
            except (UnicodeError, PermissionError):
                self._send_json(422, {"ok": False, "error": "原稿无法读取，请检查权限和 UTF-8 编码。"})
                return
            except FileNotFoundError as err:
                self._send_json(404, {"ok": False, "error": str(err)})
                return
            self._send_json(200, {"ok": True, "name": name, "content": content})
            return
        if route.startswith("/api/chapters/") and route.endswith("/markdown"):
            cid = unquote(route[len("/api/chapters/"):-len("/markdown")]).strip("/")
            try:
                storyboard = StoryboardManager(self.ws)
                with project_lock(self.ws.root):
                    revision = hash_file(storyboard.chapter_path(cid))
                    md = storyboard.export_markdown(cid)
            except (FileNotFoundError, ValueError) as err:
                self._send_json(404, {"ok": False, "error": str(err)})
                return
            self._send_json(200, {"ok": True, "chapter_id": cid, "markdown": md, "revision": revision})
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if not self._allowed_write_origin():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        target = urlsplit(self.path)
        route = target.path
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()

        try:
            # The body can contain a local selection manifest. It is never a file
            # path or an edit request. Do not initialize a Workspace or take a
            # write lock just to inspect an existing chapter.
            if route == "/api/rehearsal":
                from .ownership import verify
                from .rehearsal import build_rehearsal
                root = self.server.workspace.root
                verify(root)
                args = self._read_json_body()
                plan = build_rehearsal(root, args.get("chapter"), args.get("screen"), args.get("selection"))
                verify(root)
                self._send_json(200, {"ok": True, "plan": plan})
                return
            with project_lock(self.server.workspace.root):
                result = self._dispatch_post(route, ctype)
        except WorkspaceConflict as err:
            self._send_json(409, {"ok": False, "error": str(err)})
        except FileNotFoundError as err:
            self._send_json(404, {"ok": False, "error": str(err)})
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.CalledProcessError) as err:
            msg = getattr(err, "stderr", None) or str(err)
            self._send_json(422, {"ok": False, "error": str(msg)})
        else:
            if parse_qs(target.query).get("include_state") != ["0"]:
                result["state"] = self.server.workbench_state()
            self._send_json(200, {"ok": True, **result})

    def _dispatch_post(self, route: str, ctype: str) -> dict[str, Any]:
        if route == "/api/handoff":
            handoff = self.server.handoff
            if handoff is None:
                raise ValueError("请在启动工作台时指定交接配置。")
            handoff.invoke(self._read_json_body()["action"])
            return {"handoff": handoff.status()}

        if route == "/api/directive":
            cfg = self.ws.update_directive(self._read_json_body())
            return {"project": cfg, "global_directive": PromptComposer(self.ws).resolve_global_directive()}

        if route == "/api/project/config":
            patch = self._read_json_body()
            return {"project": self.ws.update_config(patch, expected=patch.pop("expected_fields", None))}

        if route == "/api/open-folder":
            from .folders import open_folder
            body = self._read_json_body()
            if set(body) - {"target", "batch"}:
                raise ValueError("不接受外部路径。")
            open_folder(self.ws, body["target"], body.get("batch"))
            return {"opened": True}
        if route == "/api/drop":
            if ctype != "application/octet-stream":
                raise ValueError("请拖入本地文件。")
            meta, staged, scratch = self._read_binary_upload()
            try:
                return {"file": copy_drop(self.ws, staged, meta)}
            finally:
                safe_rmtree(scratch)
        if route == "/api/prepare":
            body = self._read_json_body()
            if set(body) - {"source", "text", "apply", "pack", "expected_revision", "asset_mode"}:
                raise ValueError("自动编排只接受当前项目的原稿和制作选项。")
            return {"production": prepare(self.ws, **body)}
        if route == "/api/manuscripts":
            body = self._read_json_body()
            saved = self.ws.write_manuscript(body["name"], body.get("content", ""))
            return {"path": self.ws.rel(saved)}

        if route == "/api/blender/inspect":
            body = self._read_json_body()
            bfile = self.ws.path(body["scene"])
            return {"blend": inspect_blend(bfile)}

        if route == "/api/assets":
            body = self._read_json_body()
            return {"asset": AssetManager(self.ws).upsert_asset(
                body, revision=body.get("expected_revision"), require_new=bool(body.get("require_new")),
            )}

        m_graph = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/comfyui-graph", route)
        if m_graph:
            body = self._read_json_body()
            return {"graph": asset_api_graph(
                self.ws, m_graph.group(1), checkpoint=body.get("checkpoint", ""),
                input_image=body.get("input_image", ""), positive=body.get("positive"),
                negative=body.get("negative"), seed=body.get("seed"),
            )}

        m_base = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/base-ref", route)
        if m_base:
            aid = m_base.group(1)
            am = AssetManager(self.ws)
            if ctype == "application/octet-stream":
                meta, staged, scratch = self._read_binary_upload()
                try:
                    asset = am.set_base_ref(aid, staged, filename=meta.get("filename"))
                finally:
                    safe_rmtree(scratch)
            else:
                body = self._read_json_body()
                src = self.ws.resolve_inbox_file(body["inbox_file"])
                asset = am.set_base_ref(aid, src, filename=src.name)
            return {"asset": asset}

        m_cands = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/candidates", route)
        if m_cands:
            aid = m_cands.group(1)
            am = AssetManager(self.ws)
            if ctype == "application/octet-stream":
                meta, staged, scratch = self._read_binary_upload()
                try:
                    cand = am.add_candidate(
                        aid,
                        staged,
                        filename=meta.get("filename"),
                        source=meta.get("source") or "工作台上传",
                        model=meta.get("model") or "",
                        prompt_used=meta.get("prompt_used") or "",
                        credits=meta.get("credits"),
                        note=meta.get("note") or "",
                        starred=bool(meta.get("starred", False)),
                        select=meta.get("select") is True,
                        metadata=meta.get("metadata"),
                    )
                finally:
                    safe_rmtree(scratch)
                return {"candidate": cand}
            body = self._read_json_body()
            imported = am.import_from_inbox(
                aid,
                body.get("inbox_files") or ([body["inbox_file"]] if body.get("inbox_file") else []),
                select_latest=body.get("select_latest") is True,
                move=body.get("move") is True,
                source=body.get("source") or "收件箱导入",
                model=body.get("model") or "",
                prompt_used=body.get("prompt_used") or "",
            )
            return {"imported": imported}

        m_sel = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/select", route)
        if m_sel:
            body = self._read_json_body()
            return {"asset": AssetManager(self.ws).select_candidate(
                m_sel.group(1), body.get("candidate_id"), revision=body.get("expected_revision"),
            )}

        m_upd_cand = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/candidates/([a-z0-9_-]+)", route)
        if m_upd_cand:
            body = self._read_json_body()
            cand = AssetManager(self.ws).update_candidate(
                m_upd_cand.group(1),
                m_upd_cand.group(2),
                starred=body.get("starred"),
                note=body.get("note"),
                archived=body.get("archived"),
                prompt_used=body.get("prompt_used"),
            )
            return {"candidate": cand}

        m_render_a = re.fullmatch(r"/api/assets/([a-z0-9_-]+)/render-blender", route)
        if m_render_a:
            return {"asset": render_asset_base_ref(self.ws, m_render_a.group(1))}

        if route == "/api/chapters":
            body = self._read_json_body()
            sm = StoryboardManager(self.ws)
            if "markdown" in body:
                return sm.import_markdown(
                    body["markdown"],
                    chapter_id=body.get("id"),
                    source_manuscript=body.get("source_manuscript"),
                    auto_create_assets=bool(body.get("auto_create_assets", True)),
                    expected_revision=body.get("expected_revision"),
                    require_new=bool(body.get("require_new", False)),
                    replace=body.get("replace", False),
                )
            return {"chapter": sm.upsert_chapter(body)}

        m_scr = re.fullmatch(r"/api/chapters/([a-z0-9_-]+)/screens", route)
        if m_scr:
            body = self._read_json_body()
            after_id = body.pop("after_screen_id", None)
            expected = body.pop("expected_fields", None)
            create = bool(body.pop("create", False))
            return {"chapter": StoryboardManager(self.ws).upsert_screen(
                m_scr.group(1), body, after_screen_id=after_id, expected=expected, create=create,
            )}

        m_del_scr = re.fullmatch(r"/api/chapters/([a-z0-9_-]+)/screens/([a-z0-9_-]+)/delete", route)
        if m_del_scr:
            body = self._read_json_body() if self.headers.get("Content-Length", "0") != "0" else {}
            return {"chapter": StoryboardManager(self.ws).delete_screen(
                m_del_scr.group(1), m_del_scr.group(2), expected=body.get("expected_fields"),
            )}

        if route == "/api/videos":
            body = self._read_json_body()
            return {"video": VideoManager(self.ws).upsert_video(
                body, revision=body.get("expected_revision"), require_new=bool(body.get("require_new")),
            )}

        m_keyframe = re.fullmatch(r"/api/videos/([a-z0-9_-]+)/clips/([a-z0-9_-]+)/keyframes/(start|end)", route)
        if m_keyframe:
            vid, cid, role = m_keyframe.groups()
            body = self._read_json_body()
            if "candidate_id" in body:
                return {"approval": VideoTaskManager(self.ws).adopt_keyframe(
                    vid, cid, role, body["asset_id"], body["candidate_id"],
                )}
            return {"clip": VideoManager(self.ws).bind_keyframe(
                vid, cid, role, body.get("asset_id"), create=bool(body.get("create")),
            )}

        m_tasks = re.fullmatch(r"/api/videos/([a-z0-9_-]+)(?:/clips/([a-z0-9_-]+))?/tasks", route)
        if m_tasks:
            self._read_json_body()
            vid, cid = m_tasks.groups()
            manager = VideoTaskManager(self.ws)
            return {"task": manager.create(vid, cid)} if cid else manager.create_ready(vid)

        m_vcands = re.fullmatch(r"/api/videos/([a-z0-9_-]+)/clips/([a-z0-9_-]+)/candidates", route)
        if m_vcands:
            vid, cid = m_vcands.group(1), m_vcands.group(2)
            vm = VideoManager(self.ws)
            if ctype == "application/octet-stream":
                meta, staged, scratch = self._read_binary_upload()
                try:
                    cand = vm.add_clip_candidate(
                        vid, cid, staged,
                        filename=meta.get("filename"),
                        trim_in=meta.get("trim_in"),
                        strict_duration=bool(meta.get("strict_duration", False)),
                        source=meta.get("source") or "工作台上传",
                        model=meta.get("model") or "",
                        prompt_used=meta.get("prompt_used") or "",
                        credits=meta.get("credits"),
                        note=meta.get("note") or "",
                        select=meta.get("select"),
                        task_id=meta.get("task_id"),
                    )
                finally:
                    safe_rmtree(scratch)
                return {"candidate": cand}
            body = self._read_json_body()
            src = self.ws.resolve_inbox_file(body["inbox_file"])
            cand = vm.add_clip_candidate(
                vid, cid, src,
                filename=src.name,
                trim_in=body.get("trim_in"),
                strict_duration=bool(body.get("strict_duration", False)),
                source=body.get("source") or "收件箱直收",
                model=body.get("model") or "",
                prompt_used=body.get("prompt_used") or "",
                credits=body.get("credits"),
                note=body.get("note") or "",
                select=body.get("select"),
                task_id=body.get("task_id"),
            )
            if body.get("move"):
                try:
                    src.unlink()
                except OSError:
                    pass
            return {"candidate": cand}

        m_vsel = re.fullmatch(r"/api/videos/([a-z0-9_-]+)/clips/([a-z0-9_-]+)/select", route)
        if m_vsel:
            body = self._read_json_body()
            return {"video": VideoManager(self.ws).select_clip_candidate(m_vsel.group(1), m_vsel.group(2), body.get("candidate_id"))}

        m_vblend = re.fullmatch(r"/api/videos/([a-z0-9_-]+)/clips/([a-z0-9_-]+)/render-blender", route)
        if m_vblend:
            return {"candidate": render_video_clip_preview(self.ws, m_vblend.group(1), m_vblend.group(2))}

        if route == "/api/export/renpy":
            body = self._read_json_body()
            return {
                "export": export_renpy_kit(
                    self.ws,
                    chapter_ids=body.get("chapter_ids") or None,
                    export_name=body.get("name"),
                    allow_fallback=bool(body.get("allow_fallback", True)),
                    managed=bool(body.get("managed", False)),
                )
            }

        if route == "/api/export/handoff/delete":
            body = self._read_json_body()
            return {"removed_bytes": delete_handoff(self.ws, body["name"], body.get("expected_revision"))}

        if route == "/api/export/handoff":
            body = self._read_json_body()
            if body.get("replace") and not body.get("expected_revision"):
                raise ValueError("更新前请先读取原批次版本")
            return {
                "export": export_render_handoff(
                    self.ws,
                    asset_ids=body.get("asset_ids"),
                    batch_name=body.get("name") or None,
                    trial_parents=body.get("trial_parents"),
                    replace=body.get("replace", False),
                    expected_revision=body.get("expected_revision"),
                    only_pending=bool(body.get("only_pending", False)),
                    section=str(body.get("section") or "all"),
                    channel=str(body.get("channel") or "conversational"),
                    source=str(body.get("source") or "批量生图交接"),
                    model=str(body.get("model") or ""),
                )
            }

        if route == "/api/intake/numbered":
            body = self._read_json_body()
            rel = str(body.get("manifest_path") or "").strip()
            if not rel:
                raise ValueError("请指定收件清单路径。")
            manifest_file = safe_inside(self.ws.root, rel)
            if not manifest_file.is_file():
                raise FileNotFoundError(f"找不到收件清单：{rel}")
            expected = body.get("expected_revision")
            options = {"apply": body.get("apply", False), "candidates_only": body.get("candidates_only", False),
                       "expected_matches": body.get("expected_matches"), "preview_cache": self.server.intake_previews}
            if expected is None:
                return {"report": receive_numbered(self.ws, manifest_file, **options)}
            # A different version can now occupy the same intake path.
            with project_lock(self.ws.root):
                check_handoff(self.ws, manifest_file.parent.name, expected)
                return {"report": receive_numbered(self.ws, manifest_file, **options)}

        if route == "/api/export/nle":
            body = self._read_json_body()
            return {
                "export": export_nle_pack(
                    self.ws,
                    body["video_id"],
                    export_name=body.get("name"),
                    build_roughcut=bool(body.get("build_roughcut", True)),
                )
            }

        raise ValueError(f"未知的 API 路径：{route}")


def launch_desktop_window(url: str, app_mode: bool = True) -> None:
    """Open URL as a chromeless standalone desktop app window if Edge/Chrome is present."""
    if app_mode:
        candidates: list[str] = []
        for bin_name in ("msedge", "google-chrome", "chrome", "chromium"):
            hit = shutil.which(bin_name)
            if hit:
                candidates.append(hit)
        if sys.platform == "win32":
            for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
                base = os.environ.get(env_key)
                if not base:
                    continue
                for rel in (
                    r"Microsoft\Edge\Application\msedge.exe",
                    r"Google\Chrome\Application\chrome.exe",
                ):
                    exe = Path(base) / rel
                    if exe.is_file():
                        candidates.append(str(exe))
        elif sys.platform == "darwin":
            for mac_bin in (
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ):
                if Path(mac_bin).is_file():
                    candidates.append(mac_bin)

        for exe in candidates:
            try:
                subprocess.Popen(
                    [exe, f"--app={url}"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                continue
    webbrowser.open(url)


def run_server(
    workspace: Workspace,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    app_window: bool = False,
    handoff_profile: Path | None = None,
) -> None:
    with InkstageHTTPServer((host, port), workspace, handoff_profile) as httpd:
        url = f"http://{host}:{httpd.server_port}/"
        print(f"Inkstage 工作台已启动：{url} （项目：{workspace.config['title']} @ {workspace.root}）", flush=True)
        if open_browser or app_window:
            launch_desktop_window(url, app_mode=app_window)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
