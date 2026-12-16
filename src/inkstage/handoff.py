"""Run a locally registered downstream adapter without blocking the workbench."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from .fs import read_json
from .schema import valid_slug
from .workspace import Workspace


class LocalHandoff:
    def __init__(self, workspace: Workspace, profile: Path):
        self.workspace = workspace
        self.profile = profile.resolve()
        data = read_json(self.profile)
        if (not isinstance(data, dict) or data.get("schema") != 1
                or not isinstance(data.get("actions"), dict) or not data["actions"]):
            raise ValueError("交接配置须声明 schema 1 和至少一个操作。")
        self.label = str(data["label"])
        self.actions = data["actions"]
        for key, action in self.actions.items():
            valid_slug(key, "交接操作 ID")
            if key in ("attach", "detach") or not isinstance(action, dict):
                raise ValueError(f"无效的交接操作：{key}")
            argv = action.get("argv")
            if not isinstance(action.get("label"), str) or not isinstance(argv, list) or not argv or not all(
                isinstance(arg, str) and arg for arg in argv
            ):
                raise ValueError(f"交接操作 {key} 须声明标签和命令参数数组。")
        self.attached = True
        self.process = None
        self.job = None
        self.lock = Lock()

    def _running(self) -> bool:
        if self.process is None:
            return False
        code = self.process.poll()
        if code is None:
            return True
        self.job["exit_code"] = code
        self.process = None
        return False

    def status(self) -> dict:
        with self.lock:
            running = self._running()
            return {"label": self.label, "attached": self.attached, "running": running,
                    "actions": {key: item["label"] for key, item in self.actions.items()},
                    "job": dict(self.job) if self.job else None}

    def invoke(self, action: str) -> None:
        with self.lock:
            if self._running():
                raise ValueError("交接正在运行。请完成当前操作，试玩时先关闭游戏窗口。")
            if action in ("attach", "detach"):
                self.attached = action == "attach"
                return
            if not self.attached or action not in self.actions:
                raise ValueError("请挂接本地交接并选择已配置的操作。")
            values = {"{python}": sys.executable, "{workspace}": str(self.workspace.root),
                      "{profile_dir}": str(self.profile.parent)}
            argv = [values.get(arg, arg) for arg in self.actions[action]["argv"]]
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
            log = self.workspace.path(f"handoff-logs/{action}-{stamp}.txt")
            log.parent.mkdir(exist_ok=True)
            try:
                with log.open("xb") as output:
                    self.process = subprocess.Popen(
                        argv, shell=False, cwd=self.profile.parent, stdin=subprocess.DEVNULL,
                        stdout=output, stderr=subprocess.STDOUT,
                        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
            except OSError as exc:
                raise ValueError(f"本地交接启动失败：{exc}") from exc
            self.job = {"action": action, "log": self.workspace.rel(log), "exit_code": None}
