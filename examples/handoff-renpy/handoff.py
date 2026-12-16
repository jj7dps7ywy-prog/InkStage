"""Optional, removable Ren'Py local handoff adapter for Inkstage (zero hardcoded paths).

Usage:
    Set RENPY_SDK to your local Ren'Py 8.x SDK directory, then launch Inkstage with:
        python -X utf8 -B inkstage.py -p <workspace> serve --handoff examples/handoff-renpy/renpy-handoff.json
    Or invoke directly from CLI:
        python -X utf8 -B examples/handoff-renpy/handoff.py --source <workspace> --project <renpy-project> update
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

ADAPTER_DIR = Path(__file__).resolve().parent
REPO_SRC = ADAPTER_DIR.parent.parent / "src"
if REPO_SRC.is_dir() and str(REPO_SRC) not in sys.path:
    sys.path.insert(0, str(REPO_SRC))

from inkstage.exporters.renpy import MANAGED_GAME_DIR, export_renpy_kit
from inkstage.fs import atomic_rename, hash_file, publish_dir, read_json, safe_inside, safe_rmtree, write_json
from inkstage.schema import valid_slug
from inkstage.workspace import Workspace


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


@contextmanager
def _exclusive_lock(project_dir: Path):
    lock = project_dir / ".inkstage-handoff-lock"
    try:
        lock.mkdir(parents=True)
    except FileExistsError as exc:
        raise ValueError("交接任务正在运行，请先关闭试玩窗口或等待上一个动作完成。") from exc
    try:
        yield
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


def _resolve_renpy_cmd(sdk_path: str | None) -> tuple[Path, list[str], str]:
    raw = sdk_path or os.environ.get("RENPY_SDK")
    if not raw:
        raise ValueError("未指定 Ren'Py SDK 路径：请设置环境变量 RENPY_SDK 或传入 --sdk <路径>。")
    sdk = Path(raw).expanduser().resolve()
    entry = sdk / "renpy.py"
    if not entry.is_file():
        raise FileNotFoundError(f"在 {sdk} 中未找到 renpy.py，请确认指向 Ren'Py SDK 根目录。")

    candidates = [
        sdk / "lib" / "py3-windows-x86_64" / "python.exe",
        sdk / "lib" / "py3-linux-x86_64" / "python",
        sdk / "lib" / "py3-mac-universal" / "python",
    ]
    interpreter = next((p for p in candidates if p.is_file()), None)
    if interpreter is None:
        raise FileNotFoundError(f"在 {sdk / 'lib'} 中未找到匹配当前系统的 Ren'Py Python 解释器。")
    cmd = [str(interpreter), "-B", str(entry)]
    version = subprocess.run([*cmd, "--version"], check=True, text=True, encoding="utf-8", capture_output=True).stdout.strip()
    print(f"Ren'Py SDK: {version}", flush=True)
    return sdk, cmd, version


def install_kit(workspace: Workspace, project_dir: Path, kit_name: str) -> dict:
    version = valid_slug(kit_name, "导出版本名")
    kit = workspace.path(Path("exports") / version)
    manifest = read_json(kit / "manifest.json")
    if (manifest.get("kind"), manifest.get("project"), manifest.get("managed_game_dir")) != (
        "renpy", workspace.id, MANAGED_GAME_DIR,
    ):
        raise ValueError("请选择当前作品通过 --managed 导出的 Ren'Py 章节包。")
    if hash_file(kit / "renpy-kit.zip") != manifest.get("archive_sha256"):
        raise ValueError("章节包 ZIP 校验和与 manifest.json 不一致。")

    generated = safe_inside(project_dir, Path("game") / MANAGED_GAME_DIR)
    previous = safe_inside(project_dir, ".inkstage-generated-previous")
    marker = ".inkstage-import.json"
    if previous.exists():
        if not (previous / marker).is_file():
            raise ValueError("历史回滚目录包含未知文件，请手动检查后再执行。")
        if generated.exists():
            safe_rmtree(previous)
        else:
            atomic_rename(previous, generated)

    if generated.exists():
        stamp = generated / marker
        if not stamp.is_file() or read_json(stamp).get("project") != workspace.id:
            raise ValueError("目标 game/inkstage_generated/ 不属于当前 Inkstage 作品，已中止覆盖。")

    prefix = f"game/{MANAGED_GAME_DIR}/"
    project_dir.mkdir(parents=True, exist_ok=True)
    (project_dir / "game").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=project_dir, prefix=".inkstage-import-") as tmp:
        draft = Path(tmp).resolve()
        with ZipFile(kit / "renpy-kit.zip") as zf:
            for item in zf.infolist():
                if item.is_dir() or not item.filename.startswith(prefix):
                    continue
                rel = item.filename.removeprefix(prefix)
                out = (draft / rel).resolve()
                if not out.is_relative_to(draft):
                    raise ValueError("归档成员越出目标目录。")
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(item) as src, out.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        if len(list(draft.glob("*.rpy"))) != 1:
            raise ValueError("托管章节包应包含恰好一份生成的 .rpy 脚本。")
        stamp_info = {
            "version": version,
            "project": workspace.id,
            "entry_label": manifest["entry_label"],
            "archive_sha256": manifest["archive_sha256"],
        }
        write_json(draft / marker, stamp_info)
        if generated.exists():
            atomic_rename(generated, previous)
        try:
            atomic_rename(draft, generated)
        except OSError:
            if previous.exists():
                atomic_rename(previous, generated)
            raise
    if previous.exists():
        safe_rmtree(previous)
    print(f"已装入章节包 {version} -> {generated}（入口 label: {manifest['entry_label']}）", flush=True)
    return stamp_info


def ensure_shell_project(project_dir: Path, title: str, entry_label: str) -> None:
    """Bootstrap a minimal handwritten Ren'Py shell if the target project has no script.rpy yet."""
    game_dir = project_dir / "game"
    game_dir.mkdir(parents=True, exist_ok=True)
    tpl_game = ADAPTER_DIR / "template-project" / "game"
    script_file = game_dir / "script.rpy"
    if not script_file.exists() and (tpl_game / "script.rpy").is_file():
        content = (tpl_game / "script.rpy").read_text(encoding="utf-8")
        content = content.replace("__ENTRY_LABEL__", entry_label)
        script_file.write_text(content, encoding="utf-8")
        print(f"已初始化最小手写入口：{script_file}", flush=True)
    options_file = game_dir / "options.rpy"
    if not options_file.exists() and (tpl_game / "options.rpy").is_file():
        content = (tpl_game / "options.rpy").read_text(encoding="utf-8")
        content = content.replace("__GAME_TITLE__", title.replace('"', '\\"'))
        options_file.write_text(content, encoding="utf-8")
        print(f"已初始化最小配置：{options_file}", flush=True)


def run_sdk_stage(workspace: Workspace, project_dir: Path, stage: str, sdk_path: str | None) -> None:
    installed = read_json(project_dir / "game" / MANAGED_GAME_DIR / ".inkstage-import.json")
    if installed.get("project") != workspace.id:
        raise ValueError("目标 Ren'Py 工程装入的是其他作品，请检查 --project 路径。")
    sdk, cmd, sdk_version = _resolve_renpy_cmd(sdk_path)
    run_id = f"{installed['version']}-{_stamp()}"
    reports = project_dir / "inkstage-reports"
    reports.mkdir(exist_ok=True)
    save_dir = project_dir / "inkstage-saves" / ("manual" if stage == "play" else run_id)
    save_dir.mkdir(parents=True, exist_ok=True)
    cmd += ["--savedir", str(save_dir)]

    if stage == "play":
        subprocess.run([*cmd, str(project_dir), "run"], cwd=project_dir, check=True)
        return

    lint_path = reports / f"{run_id}-lint.txt"
    subprocess.run([*cmd, str(project_dir), "lint", str(lint_path), "--error-code"], cwd=project_dir, check=True)
    print(f"Ren'Py 脚本检查通过：{lint_path}", flush=True)

    if stage == "build":
        release_dir = project_dir / "inkstage-releases" / run_id
        build_log = reports / f"{run_id}-build.txt"
        pkg_target = "win" if sys.platform == "win32" else ("mac" if sys.platform == "darwin" else "pc")
        with publish_dir(release_dir) as draft:
            with build_log.open("w", encoding="utf-8") as handle:
                res = subprocess.run(
                    [*cmd, str(sdk / "launcher"), "distribute", str(project_dir),
                     "--destination", str(draft), "--package", pkg_target, "--no-update"],
                    cwd=project_dir, stdout=handle, stderr=subprocess.STDOUT,
                )
            print(f"构建日志：{build_log}", flush=True)
            res.check_returncode()
            archives = list(draft.glob("*.zip"))
            if archives:
                with ZipFile(archives[0]) as zf:
                    if zf.testzip():
                        raise ValueError("生成的发行 ZIP 压缩包完整性校验失败。")
                write_json(draft / "release.json", {
                    "kit": installed["version"],
                    "sdk": sdk_version,
                    "package": pkg_target,
                    "file": archives[0].name,
                    "sha256": hash_file(archives[0]),
                    "entries": len(list(PurePosixPath(n) for n in ZipFile(archives[0]).namelist())),
                })
                print(f"发行包已输出：{release_dir / archives[0].name}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Inkstage 可选 Ren'Py 本地交接适配器")
    parser.add_argument("--source", type=Path, required=True, help="Inkstage 作品目录")
    parser.add_argument("--project", type=Path, help="目标 Ren'Py 工程目录（默认：<作品目录>/renpy-handoff-project）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_upd = sub.add_parser("update", help="以托管模式导出最新章节并更新目标 Ren'Py 工程")
    p_upd.add_argument("--name", help="自定义导出版本名")
    p_upd.add_argument("--chapter", action="append", help="仅导出指定章节（可重复）")

    p_imp = sub.add_parser("import", help="将历史托管版本重新装入目标 Ren'Py 工程")
    p_imp.add_argument("name", help="exports/ 下的托管版本名")

    for st in ("lint", "play", "build"):
        p_st = sub.add_parser(st, help=f"调用本机 Ren'Py SDK 执行 {st}")
        p_st.add_argument("--sdk", default=os.environ.get("RENPY_SDK"), help="Ren'Py SDK 目录（默认读取 RENPY_SDK）")

    args = parser.parse_args()
    ws = Workspace(args.source)
    project_dir = (args.project or (ws.root / "renpy-handoff-project")).expanduser().resolve()

    with _exclusive_lock(project_dir):
        if args.command == "update":
            manifest = export_renpy_kit(ws, chapter_ids=args.chapter, export_name=args.name, managed=True)
            stamp = install_kit(ws, project_dir, manifest["name"])
            ensure_shell_project(project_dir, ws.config["title"], stamp["entry_label"])
        elif args.command == "import":
            stamp = install_kit(ws, project_dir, args.name)
            ensure_shell_project(project_dir, ws.config["title"], stamp["entry_label"])
        else:
            run_sdk_stage(ws, project_dir, args.command, args.sdk)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
