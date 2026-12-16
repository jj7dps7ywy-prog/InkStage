"""Cross-platform safe path sandboxing and atomic file operations."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


_held_locks = threading.local()


@contextmanager
def project_lock(root: Path, timeout: float = 30.0, *, managing_session: bool = False) -> Iterator[None]:
    """Serialize cooperating writers across threads and processes, including nested edits.

    Keep the empty file in place. Closing the handle releases the OS lock even
    if a worker exits unexpectedly. Unlinking it could split concurrent writers.
    """
    held = _held_locks.__dict__.setdefault("roots", set())
    if root in held:
        yield
        return
    deadline = time.monotonic() + timeout
    with (root / ".inkstage.lock").open("a+b") as handle:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise RuntimeError("项目正在由其他任务写入，请稍后重试。") from exc
                time.sleep(0.04)
        held.add(root)
        try:
            if not managing_session:
                from .ownership import verify
                verify(root)
            yield
        finally:
            held.remove(root)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_inside(root: Path | str, relative: Path | str) -> Path:
    """Resolve a path and strictly enforce containment inside root."""
    return inside_resolved(Path(root).resolve(), relative)


def inside_resolved(base: Path, relative: Path | str) -> Path:
    """Same containment check for a root already resolved by Workspace."""
    raw = Path(relative)
    if raw.is_absolute():
        target = raw.resolve()
    else:
        target = (base / raw).resolve()
    if not target.is_relative_to(base):
        raise ValueError(f"路径越出当前项目安全边界：{relative}")
    return target


def resolve_local_input(path: Path | str, fallback_root: Path | str | None = None) -> Path:
    """Resolve an explicit CLI/MCP input file from CWD or fallback_root."""
    raw = Path(path).expanduser()
    if raw.is_absolute():
        candidate = raw.resolve()
    else:
        cwd_candidate = (Path.cwd() / raw).resolve()
        if cwd_candidate.exists() or fallback_root is None:
            candidate = cwd_candidate
        else:
            candidate = (Path(fallback_root).resolve() / raw).resolve()
    if not candidate.is_file():
        raise FileNotFoundError(f"找不到输入文件：{path}")
    return candidate


def atomic_rename(source: Path | str, destination: Path | str, retries: int = 15, delay: float = 0.03) -> None:
    """Rename directory or file with brief backoff for Windows transient file handles."""
    src = Path(source)
    dst = Path(destination)
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(retries):
        if dst.exists():
            raise FileExistsError(f"目标已存在，拒绝覆盖：{dst.name}")
        try:
            src.rename(dst)
            return
        except PermissionError:
            if dst.exists():
                raise FileExistsError(f"目标已被并发操作创建：{dst.name}")
            if attempt == retries - 1:
                raise
            time.sleep(delay * (attempt + 1))


def atomic_replace_file(source: Path | str, destination: Path | str, retries: int = 12, delay: float = 0.03) -> None:
    src = Path(source)
    dst = Path(destination)
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay * (attempt + 1))


def safe_rmtree(folder: Path | str, retries: int = 10, delay: float = 0.03) -> None:
    target = Path(folder)
    for attempt in range(retries):
        if not target.exists():
            return
        try:
            shutil.rmtree(target)
            return
        except OSError:
            if attempt == retries - 1:
                shutil.rmtree(target, ignore_errors=True)
                return
            time.sleep(delay * (attempt + 1))


def atomic_write_text(destination: Path | str, content: str) -> Path:
    dst = Path(destination)
    dst.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=dst.parent, prefix=".tmp-write-"))
    try:
        draft = scratch / dst.name
        draft.write_text(content, encoding="utf-8")
        atomic_replace_file(draft, dst)
    finally:
        safe_rmtree(scratch)
    return dst


def write_json(destination: Path | str, payload: Any) -> Path:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return atomic_write_text(destination, text)


def read_json(source: Path | str) -> Any:
    return json.loads(Path(source).read_text(encoding="utf-8"))


@contextmanager
def publish_dir(destination: Path | str) -> Iterator[Path]:
    """Stage writes inside a sibling temporary directory and publish atomically."""
    dst = Path(destination)
    if dst.exists():
        raise FileExistsError(f"目录已存在：{dst.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(dir=dst.parent, prefix=".staging-"))
    try:
        draft = scratch / "draft"
        draft.mkdir()
        yield draft
        atomic_rename(draft, dst)
    finally:
        safe_rmtree(scratch)
