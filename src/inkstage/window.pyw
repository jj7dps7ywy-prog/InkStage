"""Window launcher shared by shortcuts and the local agent plugin."""
import ctypes
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    if sys.argv[1:2] == ["--rehearse"]:
        from inkstage.cli import run_cli
        sys.exit(run_cli(["rehearse", *sys.argv[2:]]))
    from inkstage.desktop import run_desktop
    from inkstage.workspace import Workspace
    from inkstage.projects import choose_project
    ws = Workspace(sys.argv[1]) if len(sys.argv) > 1 else choose_project()
    if ws:
        run_desktop(ws, os.environ.pop("INKSTAGE_WINDOW_KEY", None))
except Exception as exc:
    ctypes.windll.user32.MessageBoxW(None, str(exc), "Inkstage", 0x10)
    sys.exit(1)
