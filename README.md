# Inkstage（墨台）

[English](#english) · [版本记录](CHANGELOG.md) · [参与开发](CONTRIBUTING.md) · [本地数据与安全](SECURITY.md)

**墨台 v3.3 · Inkstage 0.3.0 · MIT**

从一份故事开始，依次生成分镜、筛选候选图、交付插画任务，再导出可离线试玩的 HTML 和可接入 Ren’Py 的章节。仓库只带公开示例。Windows 独立窗口、浏览器工作台和本地 Agent 共用作品目录。

```sh
python -X utf8 -B inkstage.py -p ../my-vn prepare --asset-mode author --text "停电那晚，整座城市只剩最后一盏灯。" --apply --pack
python -X utf8 -B inkstage.py -p ../my-vn serve --open
```

首次使用请准备 Python 3.10+。素材导入与媒体导出需 ffmpeg、ffprobe。Windows 独立窗口的额外组件见下文。

### 只读排演

在故事板上选一句，点击「从这句排演」。在右侧试换候选、母图或本章其他镜头，再点「连看前后」。排演使用已保存章节，原有草稿留在故事板。试换只保留一处，切换模式或退出即还原。需要精确对照历史选图时，用「载入选图」选择带本章 `scene_sha256` 和各资产 `candidate`、`sha256` 的 JSON 清单。点「选图差异」可逐处比较试读与当前采用优先预览。此处只比较选图和可用性，不比较台词或裁切。

- 方向键逐幕查看，`/` 搜索，`P` 连放或停止，`B` 在试换幕切换原图与试图，`H` 隐藏文字和头像，`M` 静音。按 Esc 先收起面板、停止连放，再返回故事板。
- 有选项时停止连放。未确定来路的后续内容仅支持逐幕检查。定位显示过场结束态，连放才会进入音效、语音和本章内沿用的配乐。未指定时长的句子按字数估时。
- 如需在不创建任何作品文件的情况下查看旧章，可以在 Windows 使用独立排演窗口。下方的项目、章节、幕号是示例。可省略 `--chapter` 和 `--screen` 从首章首幕开始，已有试读选图时可追加 `--selection ../selection.json`。作品正被其他会话占用时，在该会话的故事板内排演即可。

```sh
python -X utf8 -B inkstage.py rehearse -p ../my-vn --chapter chapter-01 --screen s001
python -X utf8 -B inkstage.py rehearse -p ../my-vn --json
```

第二条命令可跨平台读取本章排演数据。输出含作品文字和相对媒体引用，请仅交给有权读取该作品的工具。独立窗口仅允许读取本章引用的媒体，关闭窗口即结束。打开前会核验清单与原件，缺件显示原因。该功能用于排演，不会自动采用、补画或导出。

`inkstage` 是一款面向独立创作者的**视觉小说（VN）本地创作工作台与跨 AI Agent Harness 开源插件**。用画廊管理 CG、背景和差分，在故事板上编排剧本分屏，也可以筹备 PV 并交接剪辑时间线。

---

## 创作流程

- 把 UTF-8 原文拖入「自动编排」并预览。可以单独修订对白、镜头、声音与画面依赖。
- 交接页支持清透玻璃、液态暗室与经典画室。与工作台同源时共享主题。独立文件也可切换外观。系统设置减少动态效果时，选中条和切镜动效会停用。
- 使用任意画师、手绘或生成工具完成插画。按编号回收原图，保留不同版本，在故事板试放后决定采用。
- 通过 CLI 或本地 MCP 推进协作。未内置模型，不需要提供模型密钥。Blender、ComfyUI 和 Ren’Py SDK 按流程选用。
- 把私有作品放在仓库外。导出时使用严格模式检查缺图。生成的 Ren’Py 章节需要接入游戏工程，HTML 可独立试玩。

## 离线窗口和 Codex 侧栏

Windows 版可双击 `src/inkstage/window.pyw`，每次从最近作品中选择，或打开含 `vn-project.json` 的目录。选择空目录可新建。命令行已知目录时可运行 `python -X utf8 -B inkstage.py -p ../my-vn desktop`。窗口用匿名管道通信，无需启动 Web 服务，也不会探测 ComfyUI 端口。原有 `serve` 仅供手动选择浏览器模式。

独立窗口需要 Windows x64、Python 3.10+（备用选择器使用 Tk）、.NET Framework 4.8、WebView2 Runtime 和 Microsoft.Web.WebView2 的 .NET SDK。优先使用 `INKSTAGE_WEBVIEW2_SDK` 指定的 SDK 解包目录，也会检查本机 NuGet 缓存和已有的兼容组件。只在临时目录编译窗口，不自动下载依赖。其他系统可使用 CLI、MCP 和浏览器模式。

已安装 Codex CLI 时从仓库执行 `python -X utf8 -B tools/install_codex.py`，将本地目录 `inkstage-local` 和插件 `inkstage@inkstage-local` 注册给当前用户。安装器会为 Codex 生成兼容清单，并在本机解析 Python 与插件目录。更换电脑或 Python 安装路径后请重新运行安装器。安装只收录运行文件、技能、许可与插件清单。最近作品记录保存在用户本机的 Inkstage 目录，未随插件分发。

1. 在支持 MCP Apps 入口的客户端打开会话侧栏的 Inkstage，或调用 `inkstage_panel`。每个面板从选作品开始。可以填写会话备注，便于识别占用方。
2. 选定后可在侧栏编排新稿、查看清单、生成交接包或打开完整离线工作台。没有向模型传递侧栏上下文的宿主仍可用面板按钮。插件通过本地 stdio 运行，模型对话是否需要联网取决于宿主。
3. 同一作品只允许一个编辑会话。发生冲突时可保留原会话。若选择接管，还需在本机确认，原会话的后续请求会被拒绝。先保存草稿再交接。正常切换用「释放并切换作品」。意外退出后若仍有占用记录，请通过选择器确认接管。不要手动删除 `.inkstage-session.json`。这项协调适用于使用 Inkstage 的本机进程，无法阻止外部编辑器直接改文件。

## 从自己的故事开始

工作台里打开「创作 → 自动编排」，粘贴一句想法，或从桌面拖入 UTF-8 的 `.txt`、`.md`。预览分镜后，选择「保存分镜」或「保存并生成待渲染包」。已有章节保留原顺序。新章按文件名的自然顺序追加，重复稿跳过。同一原稿修改后会提示核对，不会覆盖手工编辑的分镜。

停笔后会自动预览。多级 Markdown 章标题、引号内的对白和姓名后的括号提示按原稿识别。说话人或小像有多种可能时，请从「待决定」回到对应位置核对。当前章的跳转目标只在本章查找。批量读取时，无法解码的文件单独列出，其余原稿仍可预览。

已有自动交接包且制作输入未变时，重新打开自动编排即可直接进入原包。自动包在「自动编排」中更新，手工包只匹配其他手工包。拖回图片后，收件箱会核对所选批次。多批命中同一编号时请先选批次。「仅收匹配项为候选」不会采用。整批采用前再次核对文件，发现变更请重新检查。手动归位仍可展开使用。

也可以直接指定一个新目录。下面的命令把原文件复制为项目中的独立原稿，自动初始化项目并准备第一批可画任务。

```bash
python -X utf8 -B inkstage.py -p ../my-vn prepare --file ../story.txt --asset-mode author --apply --pack --json
python -X utf8 -B inkstage.py -p ../my-vn serve
```

- 首次提供原稿时先确认人设与物品分工。未确认会返回 `needs_asset_mode`，不写入分镜。以上示例假设作者选了 `author`（自备，只有编号和收件，不写人设与物品提示词）。`agent` 表示宿主 Agent 按原文补全外形提示词，推定项另行说明。两种都不自动生图。选择随作品保存，可在自动编排内更改。
- 每人只需一张中性全身正、侧、背多视图。动作、神情和临时状态归分镜。对白小像单独引用已采用人设。
- 从本机工作台打开目录可调用系统文件管理器，独立 HTML 页使用相对目录链接，另保留路径复制。
- 省略 `--apply --pack` 只做预览。已有原稿时可省略输入。可用 `--text` 直接传正文，或把多篇原文放进项目的 `manuscript/` 后运行 `prepare`。用 `--source 02.md` 单独处理一篇。绑定新目录时请用空目录或只放有 `manuscript/` 的目录。
- 普通叙述按段落、标点、换景词拆分。可用 `# 章名`、`场景：地点`、`姓名：对白`、`【姓名】对白`、`差分：动作变化` 提高准确度。结构化分屏支持 `## s001 | asset: sky | kind: cg`、分支和音轨。短想法只会生成初稿，复杂的视角、指代和潜台词需复核。
- 先画人设，采用后解锁对应场景和对白半身像。衍生图等母图。已有候选的项目进入待决定清单。重新运行 `prepare --apply --pack` 会复用或更新自动包 `production-ready`，手工包独立保留。若收件箱已有对应回图，会先提示核对编号，避免刷新时丢失收件单。多批并行、有在途旧单时，可另建具名手工包。
- 可把文件拖到侧栏、原稿面板或收件箱。工作台打开的交接页支持拖入当前镜头的回图，按编号复制进 `inbox/`。同名同内容跳过，原稿冲突会提示换名，不同回图保留多版。画廊和视频片段的拖放区直接收候选。拖放单文件上限 256 MiB。文件夹入口与手工归位仍可用。离线打开的 HTML 可查看草稿、参考图与文件位置，向项目写入时请从工作台打开交接页。

## 快速体验（零安装直跑）

确保系统 `PATH` 中有 Python 3.10+、`ffmpeg` 和 `ffprobe`。在 Inkstage 源码目录运行下列示例，将演示项目建在仓库外侧。演示自带合成占位图和声音。

```bash
# 1. 初始化一个带原创演示章节《雨夜琴房》的项目
python -X utf8 -B inkstage.py init ../my-demo-vn --title "雨夜琴房" --demo

# 2. 查看工作区状态与健康自检
python -X utf8 -B inkstage.py -p ../my-demo-vn status

# 3. 查看某张高张力 CG 的多渠道提示词（同时含 ComfyUI 参数版与对话式智能体版）
python -X utf8 -B inkstage.py -p ../my-demo-vn asset prompt cg-linxi-turnback --json

# 4. 启动本地桌面化工作台（加 --app 可用无地址栏独立应用窗口打开）
python -X utf8 -B inkstage.py -p ../my-demo-vn serve --app

# 5. 一键导出 Ren'Py 章节工程包与浏览器离线试玩版
python -X utf8 -B inkstage.py -p ../my-demo-vn export renpy --name demo-release
```

也可以在当前 Python 环境运行 `python -m pip install -e .`，使用已注册的 `inkstage` 与 `inkstage-mcp` 命令。双击导出目录的 `preview.html` 即可在浏览器推进分屏和体验选项。

接入已有 Ren’Py 工程时，给 `export renpy` 加 `--managed`。包内脚本和素材都在 `game/inkstage_generated/`，便于独立更新。手写入口调用该包 `manifest.json` 中的 `entry_label`。叠加立绘使用采用候选的原图导出，浏览器试玩和 Ren’Py 都保留透明度。

### 从分镜到试玩

| 在哪里 | 常用操作 |
| --- | --- |
| 剧本故事板 | 按 `/` 搜幕号、说话人或台词，回车打开第一项。左右方向键切幕，`H` 隐藏或恢复对白，`Ctrl+S` 或 `⌘S` 保存本幕。 |
| 资产画廊 | 按 `/` 搜名称、编号、人物、幕号或标签。用空格组合关键词，Esc 清除筛选。共用画面可选对应章节和台词返回故事板。「本张交接页」优先打开审看批次，否则打开最近含这张图的交接包。 |
| 收件箱 | 核对缩略图和文件名，复制缺图文件名。仅收候选后点「逐张查看」，左右键切图，采用需另行操作。 |
| 交接页 | 按 `/` 搜编号、名称、参考人物或首次使用的幕号。左右键切任务，`[` 和 `]` 切参考图。在允许本地存储时按收件单记住上次查看的任务，指定镜头链接优先。 |
| 长视频 / PV | 在筹备单里逐镜调序、编辑时长和描述，也可批量粘贴镜头。 |
| 导出与试玩 | 点「查看首个待补画面」跳回故事板。缺小像或叠加图的分屏也算待补。用 `export renpy --strict` 禁止画面回退。 |

分幕草稿在当前页面里保留，切幕时看「未存」标记。关闭、刷新或交给其他人前请先保存。整章编辑会检查读取时的版本。若另一位协作者已改了相同内容，先复制自己的草稿，同步后再合并。旁白、对白、过场、配乐、语音和音效都可在故事板编辑。配乐留空表示延续，填 `stop` 表示停止。

导入新章可运行 `scene import-md chapter.md` 自动分配未使用的 ID。指定的 ID 已存在时，确认要替换整章才用 `scene import-md chapter.md --id chapter-01 --replace`。通过 MCP 调用 `inkstage_import_markdown_chapter` 时，可传 `chapter_id` 和读取时的文件 SHA-256（`expected_revision`）防止覆盖并发修改。

工作台、CLI 和 MCP 共用项目目录。工作台会轮询变更，也可点左下角同步按钮。首次写入后，项目内会保留空文件 `.inkstage.lock`。它用于协调这些入口的写入，进程关闭时系统会释放锁，无需手动删除。

### 用候选先试放，再做衍生图

1. 有几张就先收几张。图片按资产 ID 命名并保留真实后缀，放入 `inbox/`。在收件箱选原批次，点「仅收匹配项为候选」。缺图、重名、失效项会留在报告中，相同图片可复用。CLI 用 `asset receive-numbered <清单> --candidates-only`，MCP 用 `candidates_only: true`。
2. 在故事板点「试放候选」。未定稿幕优先使用最新可见候选。衍生图还没回来时，可借用母图看节奏，画面会标明来源。退出试放即可返回。试放不改变采用项、就绪数量或正式导出。
3. 为需要变化的镜头建「局部差分」资产，绑定母图。在母图画廊选中一个版本，点「用这张做衍生」，或从批量交接包点「做衍生图」逐项选版本。离线页可筛「可做衍生」，每项有一张母图和一段编辑指令。缺母图时显示草稿，白模不会冒充编辑底图。
4. 试作回图先收为候选，核对所用的母图版本后再正式选用。若父图改版，请重新交接衍生图。命令行示例为 `asset handoff diff-look --trial-parent cg-door=c001 --name look-test`。MCP `inkstage_build_handoff` 对应 `trial_parents` 字段，如 `{"cg-door":"c001"}`。缺省仅使用正式采用的母图。

### 为对白单独制作半身像

在「资产 → 人物」选中一张已采用的人设，点「制作对白半身像」。填入这次说话的神情，按不同年龄、造型或表情分别建项。在「批量交接包」点「对白半身像」可只发这一组。也可以从半身像资产页点「交接这张半身像」。

- 交接页只把对应人设当作身份参考。要求一张 4:5 竖幅单人像，发顶和两肩完整，优先透明 PNG。导入时按 1024 × 1280 适配并保留透明通道，原图不变。底色由画师或生成工具处理，软件不会自动抠图。
- 在分镜的「对话侧边小像」选择半身像，或在 Markdown 分屏头写 `portrait: portrait-lead`。回图先收为候选，故事板的「试放候选」可看实际大小。正式采用前普通对白框不显示占位图，严格导出仍会报告缺图。
- 命令行和 MCP 使用资产类型 `portrait`，以 `parent_asset_id` 关联 `character`。可用 `asset handoff --section portrait --pending` 单独交接。旧工程仍可读取原有角色引用。

### 画风和单镜如何分开

「全局指令」约定共同的用色、光线和画法。开始一个对话时发一次，后面每张只复制「单镜提示词」。新会话没有上文时选「单独生成」。只改眼神或动作时，把指定母图和编辑指令一起交给支持图片编辑的工具。先确认整张图的构图和人物随对白框出现后仍然成立，再制作更多版本。

「编辑设定」中的出图短稿（`render_brief`、CLI `--render-brief`）只写这一帧需要画出的情景，衍生图只写要变化的部分。短稿会替代自动合成的长设定和机位段落，保留原字段。清空短稿即可恢复自动合成。人物图用于确认长相与衣着，画风图只作笔触与配色参考，机位不清楚时再补白模。

### 批量生图交接包与编号收件（任意渲染渠道）

**手动导入图片默认只增加候选，第一张也一样。** 在画廊点「设为采用」后，故事板和依赖母图的差分才使用这张图。若已有自动化依赖第一张自动采用，请在确认选图后给 `asset import` 或 `asset import-inbox` 加 `--select`（多张时采用最后一张），或在 MCP 的 `inkstage_import_candidate` 中传 `select: true`。

在「制作 → 批量交接包」中选择待画或需修订的资产。生成的 `handoff.html` 供创作者查看，`intake.json` 用于按编号收件。以下示例为演示项目中已经采用的 CG 做一次修订。

```bash
python -X utf8 -B inkstage.py -p ../my-demo-vn asset handoff cg-linxi-turnback --name batch-01

# 把新图放进作品的 inbox/，文件名为 cg-linxi-turnback 加真实扩展名
python -X utf8 -B inkstage.py -p ../my-demo-vn asset receive-numbered ../my-demo-vn/exports/batch-01/intake.json

# 核对收件报告和图像后再采用
python -X utf8 -B inkstage.py -p ../my-demo-vn asset receive-numbered ../my-demo-vn/exports/batch-01/intake.json --apply
```

新作品可以用 `asset handoff --pending --section scene` 先做剧情母图。另有 `character`、`prop` 和 `diff` 分区。`--pending` 和界面的「可开画」会跳过已采用的资产和仍在等母图的差分。没有符合条件的资产时会提示原因。选好母图后重新生成差分交接包。

在「导出与试玩 → 交接包」查看各批次和总占用。点「更新本包」会带入原先的勾选项和提示词格式，确认后替换整个包，原链接仍可用。新建时若名称留空，工作台会按资产编号集合和提示词格式查找最近的匹配包，更新前仍需确认。要同时保留两版，填一个新名称。

- 正在等旧批次回图时请保留旧包。更新会替换原提示词、参考图副本和收件单。已经打开的交接页需重新载入。
- 选择「删除」并确认会永久移除该交接包。作品资产、收件箱原件与其他导出仍保留。额外文件请先移出交接包。
- CLI 更新示例为 `asset handoff cg-linxi-turnback --name batch-01 --replace`。MCP 的 `inkstage_build_handoff` 可传 `batch_name` 和 `replace: true`。两个入口都需要重新指定本次要交接的资产，默认拒绝覆盖同名目录。
- 同一批次内重复引用的图片共享一份 `refs/` 副本。将整个交接包目录一起传递，各卡片下载时仍使用相应的镜头文件名。

收件时若有缺图、重名、旧图，或清单记录的采用版本已被替换，请先核对报告。编号收件会保留原文件。整批采用过程中如发生可捕获的错误，会尝试恢复原清单并清理本次新增的候选。断电或强制终止后请先核对画廊和收件单，再继续操作。

### 挂接本地交接工具（含可选 Ren’Py 适配器模板）

启动命令追加 `serve --handoff <本机信任的配置.json>`，在「导出中心 → 本地交接」挂接、卸下或执行已登记的操作。仓库在 [examples/handoff-renpy/](examples/handoff-renpy/README.md) 随附了一份**零硬编码路径、可随时删除或替换的可选 Ren’Py 交接模板**：

```powershell
$env:RENPY_SDK = "C:\path\to\renpy-8.x-sdk"
python -X utf8 -B inkstage.py -p ../my-demo-vn serve --handoff examples/handoff-renpy/renpy-handoff.json
```

动作在独立进程运行，输出保存在当前作品的 `handoff-logs/`。卸下只停用操作入口，导出包与目标工程照常保留。配置格式使用 `{"schema":1,"label":"工具名","actions":{"update":{"label":"交接章节","argv":["{python}","adapter.py","{workspace}"]}}}`。换用 Godot / Unity 等其他下游引擎时，只需替换该配置文件或直接删去模板目录即可。

---

## 挂载到任意 AI Agent Harness（MCP 配置示例）

`inkstage` 以本机 stdio 进程提供 MCP 工具。示例从源码启动，`-p` 指向该用户自己的作品目录，可由 `inkstage_prepare` 初始化。客户端若找不到 `python`，在 `command` 填 Python 可执行文件的绝对路径。Windows 路径可用正斜杠，如 `C:/work/inkstage/inkstage.py`，macOS 和 Linux 也使用各自的绝对路径。

```json
{
  "mcpServers": {
    "inkstage": {
      "command": "python",
      "args": ["-X", "utf8", "-B", "/path/to/inkstage/inkstage.py", "mcp", "-p", "/path/to/your-vn-project"]
    }
  }
}
```

| 客户端 | 本地挂载位置 |
| --- | --- |
| **Codex** | 执行下方 `codex mcp add`，或合入 [examples/harness/codex.mcp.toml](examples/harness/codex.mcp.toml) 到 `~/.codex/config.toml` / `.codex/config.toml`。 [官方说明](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| **Antigravity** | 合入 [examples/harness/antigravity.mcp_config.json](examples/harness/antigravity.mcp_config.json) 到 `.agents/mcp_config.json`，或在 IDE「MCP Servers → Manage MCP Servers → View raw config」编辑。 [官方说明](https://antigravity.google/docs/mcp/) |
| **DeepSeek Harness (`dsh`)** | 使用 `@deepseek-ai/dsh-mcp-client` 插件，直接以 `dsh --profile tui --patch examples/harness/deepseek-harness.patch.yml` 加载（工具注册为 `mcp__inkstage__inkstage_*`），并将 `skills/inkstage/` 放入 `~/.dsh/skills/inkstage/`。 |
| Claude Code | 项目根目录的 `.mcp.json` 可用上面的 JSON，或执行下面的命令。 [官方说明](https://code.claude.com/docs/en/mcp) |
| Cursor | 将 `mcpServers` 条目合入 `.cursor/mcp.json`，在本地 Agent 会话使用。 [官方说明](https://cursor.com/guides/coding-agent-mcp) |
| Gemini CLI | 将条目合入项目的 `.gemini/settings.json`。用 `gemini mcp list` 或会话中的 `/mcp` 核对。 [官方说明](https://geminicli.com/docs/tools/mcp-server/) |

三大重点 Harness（Codex / Antigravity / DeepSeek Harness）的开箱配置模板与生态联动（如与 [`ahujasid/mcp-for-blender`](https://github.com/ahujasid/mcp-for-blender) 双 MCP 协同搭白模、对接 [`OpenWebGAL/WebGAL`](https://github.com/OpenWebGAL/WebGAL)）详见 [examples/harness/README.md](examples/harness/README.md)。

```text
codex mcp add inkstage -- python -X utf8 -B "/path/to/inkstage/inkstage.py" mcp -p "/path/to/your-vn-project"
claude mcp add --transport stdio --scope project inkstage -- python -X utf8 -B "/path/to/inkstage/inkstage.py" mcp -p "/path/to/your-vn-project"
```

挂载后先调用 `inkstage_prepare` 获取当前用户的制作清单。`inkstage_status` 可另行查看健康状态。创作 Agent 可直接阅读 [SKILL.md](skills/inkstage/SKILL.md) 与配套参考文档。个人 MCP 配置保留在本机。

## 导出 ComfyUI 工作流

新建视觉资产默认按完整插画生成。个别分屏需要让构图适应固定对白区域时，可在资产设置中开启对白留白。

按编号收件时，文件名保留下载时的扩展名。这条命令支持识别和归档本机可解码的常见静态图片。浏览器试玩可按 H 切换赏图模式。

在画廊切换到「ComfyUI / 节点与参数式」，展开「导出 ComfyUI API 工作流」，填入本机 ComfyUI 实际列出的 checkpoint。需要图生图时，先把一张参考图加到 ComfyUI 的输入目录，再填对应文件名。在「制作 → 全局指令」保存共用画风。正向和负向可分别设置，未改动的通道会保留独立的全局节点。手动修改某一通道时，导出采用该通道的完整编辑结果。命令行默认使用合成提示词。

```bash
python -X utf8 -B inkstage.py -p ../my-demo-vn asset comfyui cg-linxi-turnback --checkpoint "model.safetensors" --input-image "reference.png" --seed 42 --output "turnback-api.json"
```

节点图使用 ComfyUI 的 API 格式。通过本地 API 调用时，节点图对应请求体的 `prompt` 字段。使用兼容基础 checkpoint、CLIP、VAE 和 KSampler 的模型。 [ComfyUI Server API](https://docs.comfy.org/development/comfyui-server/comms_routes)

## PV 关键帧与视频交接

新建 PV 筹备单时，每镜自动创建首帧资产。尾帧按需绑定。可到画廊导入回来审阅的图片，或复用画廊里已有的候选图。在对应镜头里采用候选后，点「生成视频任务」。构图白模和未采用的候选不会开放任务出口。

任务包附提示词、首尾帧 PNG、候选编号和散列。与其他镜头共用资产时，各镜仍各自采用版本。点「仅为该镜生成新版」会保留旧版，也可用「生成就绪镜头的任务」补齐尚无当前任务的镜头。回收成片时可选归属的任务版本。手上已有视频可直接导入，随后导出剪辑时间线。

## 交接剪辑

导出目录中的 `timeline.xml` 是 Final Cut Pro XML（xmeml v4），记录视频切点与音轨位置。`timeline.edl` 记录 CMX 3600 视频切点。包移到其他目录后，可从 `footage/` 和 `audio/` 重新链接素材。 [Apple 格式说明](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html)

Premiere Pro 文档提供 Final Cut Pro XML 的导入入口。使用剪映时，可导入包内素材或 `roughcut.mp4`，需要逐镜调整时按 `timeline.json` 复现剪辑点。 [Premiere Pro 导入说明](https://helpx.adobe.com/lt/premiere-pro/how-to/migrate-from-final-cut-pro.html)

---

## 运行测试套件

```bash
python -X utf8 -B tests/run_all.py
```

## 开源许可

MIT License

## English

Inkstage is a local workspace for visual novels. Lay out a chapter, compare illustration candidates with dialogue, and choose the art to use. Reuse approved images as references for optional PV clips. Export a browser-playable chapter preview or a Final Cut Pro XML and EDL editing pack with its media.

Use Python 3.10 or newer with FFmpeg and ffprobe on your PATH. Blender and ComfyUI are optional. Run these commands from the source directory.

```bash
python -X utf8 -B inkstage.py init ../my-demo-vn --demo
python -X utf8 -B inkstage.py -p ../my-demo-vn serve
python -X utf8 -B tests/run_all.py
```

To start with your own story, run `inkstage -p ../my-vn prepare --file ../story.txt --asset-mode author --apply --pack --json` or call `inkstage_prepare` with the story in `text`. Leave out both flags to preview. The draft, render queue, pending choices and dependencies are scoped to the bound workspace.

Open the loopback URL printed by `serve`. Add `--app` to request a standalone window. Keep manuscripts and project assets in a separate workspace outside the source checkout. A local assistant can read [the Inkstage skill](skills/inkstage/SKILL.md) and use the CLI or stdio MCP configuration above.
