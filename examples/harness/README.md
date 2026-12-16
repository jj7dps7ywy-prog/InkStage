# 三大重点 AI Agent Harness 开箱挂载模板

`inkstage` 通过标准 **JSON-RPC 2.0 stdio MCP**（原生自适应 NDJSON 与 `Content-Length` 双帧协议）+ 跨 Harness **`skills/inkstage/SKILL.md`**，零侵入适配主流 Agent Harness。本目录提供三大重点客户端的直接可用模板（将 `/path/to/...` 替换为本机绝对路径，Windows 路径可直接用正斜杠）：

| Harness | 模板文件 | 技能目录 (`SKILL.md`) 挂载 |
| --- | --- | --- |
| **Codex** | [codex.mcp.toml](codex.mcp.toml) | 放入 `.agents/skills/inkstage/` 或直接让 Codex 阅读仓库根目录 `AGENTS.md` 与 `skills/inkstage/SKILL.md` |
| **Antigravity** | [antigravity.mcp_config.json](antigravity.mcp_config.json) | 放入工作区 `.agents/skills/inkstage/`（MCP 配置文件合入 `.agents/mcp_config.json` 或在 IDE 的 Manage MCP Servers 中粘贴） |
| **DeepSeek Harness (`dsh`)** | [deepseek-harness.patch.yml](deepseek-harness.patch.yml) | 复制 `skills/inkstage/` 到 `~/.dsh/skills/inkstage/`，并以 `dsh --profile tui --patch deepseek-harness.patch.yml` 启动（工具映射为 `mcp__inkstage__inkstage_*`） |

## Codex 本地侧栏

仓库根目录执行 `python -X utf8 -B tools/install_codex.py`。本地插件通过 `mcp --sidebar` 同时声明全局入口和会话入口，只有用户从侧栏选定作品后模型才获得本次编辑凭据。旧的手工 stdio 配置面向已绑定目录的客户端，无需对同一插件重复挂载两套入口。

## 普通 stdio 客户端的第一次调用

把模板中的作品路径绑定到用户自己的工程或空目录。服务初始化会给出操作说明，注册工具本身不会读取或改写故事。客户端未显示初始化说明时，直接从工具列表中调用 `inkstage_prepare`。

```json
{"name":"inkstage_prepare","arguments":{"text":"夜班列车在没有站台的地方停了。","apply":true,"pack":true}}
```

已有原稿时省略 `text`。只读时去掉 `apply` 和 `pack`。命令行等价入口为 `inkstage -p <作品目录> prepare --apply --pack --json`。插件自行读取原稿和项目进度，按依赖生成 `render`、`decisions`、`waiting`。把 `handoff.page_path` 和待决定项交给作者。已发现同编号回图时按 `incoming.manifest_path` 仅收候选，其他回图可用原包 `handoff.intake_path`，再重新检查清单。新客户端不用携带上一个客户端的聊天记录。

## 推荐生态联动（可选）

- **Blender MCP 实时白模搭建**：可与 [`ahujasid/mcp-for-blender`](https://github.com/ahujasid/mcp-for-blender) 在同一 Harness 中并行挂载——由 Blender MCP 交互式搭场景与摆相机并保存 `.blend` 至作品 `blender/`，再由 `inkstage` 调用 `inkstage_render_blender_ref` 渲染标准白模底图并生成批量生图交接包。
- **多引擎导出拓展**：除内置的 Ren’Py 托管包与离线 `preview.html` 外，`inkstage` 导出的结构化 `scene.json` 与素材清单同样便于对接 [`OpenWebGAL/WebGAL`](https://github.com/OpenWebGAL/WebGAL) 等现代网页视觉小说引擎。
