"""One active editing session per canonical workspace, across local processes."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import hashlib
from pathlib import Path
import secrets

from .fs import project_lock, read_json, write_json

FILE = ".inkstage-session.json"
_current = ContextVar("inkstage_editor", default="")


class Occupied(ValueError):
    pass


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest() if key else ""


def owner(root):
    path = root / FILE
    if path.is_symlink():
        raise Occupied("会话记录不能是链接。")
    try:
        return read_json(path)
    except FileNotFoundError:
        return {}


def verify(root):
    # Called after taking the same mutex used for changes of ownership.
    key = _current.get()
    if not key and not (root / FILE).exists():
        return
    if owner(root).get("editor", "") != fingerprint(key):
        raise Occupied("工作内容已由其他会话占用或已释放。请回到侧栏重新选择。")


@contextmanager
def editing(root, key):
    token = _current.set(key)
    try:
        with project_lock(root):
            yield
    finally:
        _current.reset(token)


def claim(root, label, replace=None):
    """An opaque revision confirms the exact incumbent shown by the chooser."""
    root = Path(root).resolve()
    if not (root / "vn-project.json").is_file():
        raise ValueError("请选择包含 vn-project.json 的作品目录。")
    with project_lock(root, managing_session=True):
        previous = owner(root)
        if previous and previous["revision"] != replace:
            return {"conflict": {k: previous[k] for k in ("label", "since", "revision")}}
        key = secrets.token_urlsafe(32)
        revision = secrets.token_hex(12)
        record = dict(editor=fingerprint(key), revision=revision, label=label[:80],
                      since=datetime.now().strftime("%m-%d %H:%M"))
        write_json(root / FILE, record)
        return {"key": key, "label": record["label"]}


def release(root, key):
    with project_lock(root, managing_session=True):
        if key and owner(root).get("editor") == fingerprint(key):
            (root / FILE).unlink()
            return True
        return False


def window_claim(root, key):
    with editing(root, key):
        current = owner(root)
        if current.get("window"):
            raise Occupied("本会话已经打开了编辑窗口。请先关闭它。")
        value = secrets.token_hex(16)
        write_json(root / FILE, {**current, "window": value})
        return value


def window_closed(root, key, window):
    with project_lock(root, managing_session=True):
        current = owner(root)
        if current.get("editor") == fingerprint(key) and current.get("window") == window:
            current.pop("window")
            write_json(root / FILE, current)
