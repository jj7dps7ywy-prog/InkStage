"""Only accept known locations in the active project."""
import os
import subprocess
import sys

from .schema import valid_slug


def open_folder(ws, target, batch=None):
    if target in ("inbox", "manuscript", "exports") and batch is None:
        folder = ws.root / target
    elif target in ("batch", "whitebox"):
        folder = ws.root / "exports" / valid_slug(batch, "导出包名")
        if target == "whitebox":
            folder /= "whitebox_all"
    else:
        raise ValueError("请选择当前作品内的原稿、收件箱或导出目录。")
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError("目录已移动或指向其他位置，请刷新后重试。")
    if sys.platform == "win32":
        os.startfile(str(folder))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
