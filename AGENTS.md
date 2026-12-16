# AGENTS.md — Inkstage 协同开发与使用约定

## 会话启动目录

请从本仓库根目录运行开发命令。若当前工作区另有其他项目，先确认目标目录，仅处理本仓库和用户授权的作品。

本仓库是一个**零内置大模型、面向跨 AI Agent Harness 开源**的视觉小说创作台与插件。任何在此仓库协作的 Agent 请遵守以下准则：

1. **零第三方重依赖**：`src/inkstage/` 核心保持纯 Python 3.10+ 标准库实现；外部媒体工具通过 `ffmpeg` / `ffprobe` 调用，`Blender` 与 `ComfyUI` 作为可选探测桥接（未安装时核心画廊、剧本与导出依然完整可用）。
2. **严禁硬编码个人路径或混入私有作品**：所有路径探测必须跨平台（环境变量优先 → `PATH` → 标准系统安装目录）；测试一律在 `tempfile` 隔离目录中运行并自动清理。
3. **文件不可变与原子写入**：落盘 JSON 与候选媒体目录统一使用 `inkstage.fs` 中的 `write_json`、`publish_dir`、`atomic_rename` 与 `safe_rmtree`（内置 Windows 瞬态句柄退避防 `[WinError 5]`）。
4. **前后端热同步**：前端通过轮询 `GET /api/revision` 感知 Agent 在磁盘或 CLI/MCP 侧做的任何剧本、资产或收件箱变更，无需生成静态快照文件。
5. **测试必跑**：改动任何后端、导出器或接口后，运行 `python -X utf8 -B tests/run_all.py` 确保全套单元测试通过。
