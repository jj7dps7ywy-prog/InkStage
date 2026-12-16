# Ren'Py 可选本地交接适配器模板（可随时卸载或替换为其他引擎）

本目录是 **Inkstage 可拆卸本地交接机制（`--handoff`）** 的官方示例模板。它**不写死任何本机路径**，也不污染 Inkstage 核心代码；若你改用 Godot、Unity 或纯浏览器发布，直接忽略或删除本目录即可。

## 快速挂载到工作台

1. 设置本机 Ren'Py 8.x SDK 根目录环境变量（Windows PowerShell 示例）：
   ```powershell
   $env:RENPY_SDK = "C:\path\to\renpy-8.x-sdk"
   ```
   （macOS / Linux：`export RENPY_SDK="/path/to/renpy-8.x-sdk"`）
2. 启动 Inkstage 时挂载配置文件：
   ```bash
   python -X utf8 -B inkstage.py -p ../your-vn-project serve --handoff examples/handoff-renpy/renpy-handoff.json
   ```
3. 打开工作台「导出中心 → 本地交接」，即可一键执行 **导出并更新工程 / 检查脚本 (lint) / 启动试玩 / 打包发行版**，也可随时点击「卸下」断开。

## 目录隔离与安全保证

- 生成脚本与去重素材全部装入目标工程的 `game/inkstage_generated/`，并附带 `.inkstage-import.json` 归属印记；
- 你的手写 `game/script.rpy`、`game/options.rpy`、自定义 UI 与中文字体**永远不会被覆盖**；
- 如需接入自己已有的 Ren'Py 工程目录，复制 `renpy-handoff.json` 并给每个动作的 `argv` 追加 `"--project", "/path/to/your-renpy-project"` 即可；
- 需要回退旧章节包时，可执行：`python -X utf8 -B examples/handoff-renpy/handoff.py --source <作品目录> import <旧导出名>`。
