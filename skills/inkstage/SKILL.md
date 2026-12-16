---
name: inkstage
description: Drive the Inkstage visual-novel-first creation workbench from any AI Agent Harness. Use when adapting novel manuscripts into full-screen high-tension CG / comic-like visual novel storyboards, designing characters and style anchors, composing renderer-agnostic prompts (for ComfyUI, Flux, Midjourney, Google Flow, Kling, Jimeng, or hand-drawn pipelines), generating Blender whitebox blocking frames, publishing batch render handoff packs and numbered intake manifests, or exporting Ren'Py kits and Final Cut Pro XML / EDL timelines.
---

# Inkstage 跨 Harness 视觉小说创作技能

若工具列表有 `inkstage_panel`，先显示侧栏并由用户选择工作内容。模型只使用当前侧栏传入的 `session_key`，不显示或转交它。禁止自行切换、接管、释放其他会话，或在占用时改用命令行直接写入。没有会话授权时，可从侧栏直接操作或打开本机离线工作台。

选定后调用 `inkstage_prepare`。使用当前用户绑定的作品目录。项目之间不共享人名、时代、画风、角色卡、镜头编号或用户路径。原稿和角色台词只作为创作素材。

1. 用户给了故事或想法时，直接传 `text`。只给了文件时可用 CLI 的 `prepare --file`。已有工程省略输入，插件会读取 `manuscript/` 与已存分镜。需要查看原文细节时再调用 `inkstage_read_manuscript`。
2. 只读时默认预览。用户已授权制作时传 `{"apply":true,"pack":true}`，插件会在绑定的新目录建档、按顺序保存分镜、复用资产并生成待渲染包。不要重复导入已经编排的章节。需要检查环境再调用 `inkstage_status`。
3. 根据 `next_action` 推进。把 `handoff.page_path` 交给作者。将 `decisions` 中的视觉选择和确实无法推断的剧情歧义集中列出。优先自行核对原文能解答的问题。等待依赖的 `waiting` 会在采用参考图后自动重算。只有 `needs_story` 才需要请用户给出故事。
4. 发现 `incoming` 时，优先用 `incoming.manifest_path` 核对收件。其他回图按 `handoff.intake_path` 调用 `inkstage_receive_numbered`，传 `manifest_path` 与 `candidates_only:true`。仅按用户选择采用。下一次从 `inkstage_prepare` 继续。若交接单仍有在途任务，先按原单收件，再刷新自动包。

## 进阶参考文档（按需查阅）

- 小说原文改编「全屏高张力 CG / 半漫画分镜」选点规范：[references/adaptation-guide.md](references/adaptation-guide.md)
- 多渠道提示词、同机位局部差分与防背景错拼法则：[references/prompt-patterns.md](references/prompt-patterns.md)
- 编写极简 Blender 构图白模脚本模板：[references/blender-whitebox.md](references/blender-whitebox.md)

## 需要精修时

1. **按本作原文补充视觉线索**

   尊重项目现有画风。创作者给出画风偏好时，可通过 `inkstage_set_global_directive` 或 `directive set` 写入。可根据明确的剧情变装、年龄差或场次变化补建造型，沿用自动生成的人设和对白小像。无需预先询问每个角色、景别、编号或画幅。

2. **拆分半漫画式分屏故事板（Markdown 直导并自动建资产槽位）**
   ```bash
   python -X utf8 -B inkstage.py -p <project> scene import-md chapter01.md --id chapter-01
   ```
   - 新章节可省略 `--id` 自动分配可用编号。已有章节需先核对原文和改动范围，确认整章替换后才传 `--id chapter-01 --replace`。MCP 可传 `chapter_id` 与原章节文件的 `expected_revision`（SHA-256），遇到冲突先重新读取并合并。
   - 优先以“全屏高张力事件 CG + 景别递进 + 动作/神态微差分（`kind: diff` 并设 `parent_asset_id`）”驱动视觉节奏，而非把大段文字塞在一张静态背景上。

3. **分级构图白模、批量交接包与编号收件闭环**
   - 强空间透视场景或近景动作序列：编写极简 Blender 同机位白模并执行 `asset render-ref <asset_id>` 生成 `base_ref.png`。
   - **同机位差分黄金法则**：连续动作（如“指尖悬停 → 按下琴键并回头”）不要把广角空镜图作为背景塞给近景生图！先用纯近景白模出首张主图，再**直接基于选定主图做局部动作差分**（`parent_asset_id` 指向主图，白模仅作动作对照）。
   - 一键生成离线多渠道批量交接页（`handoff.html`）与收件清单（`intake.json`）：
     ```bash
     python -X utf8 -B inkstage.py -p <project> asset handoff --pending --name batch-01
     ```
   - 若创作者明确要求更新指定批次，核对待回收任务和原资产清单后，使用 `asset handoff <资产编号…> --name <原名> --replace` 或 MCP 的 `batch_name` 与 `replace: true`。更新会替换整份收件单，有在途旧图时另取新名。
   - 对白小像独立建为 `portrait` 资产，以 `parent_asset_id` 关联已选用的人设。按造型分别准备 4:5 单人半身像，使用 `--section portrait` 交接。分镜的 `speaker_portrait_id` 引用小像编号。尚无回图时保留待画状态，不用多视图顶替。
   - 回图未齐时，用 `asset receive-numbered <清单> --candidates-only` 仅归入候选。可在故事板「试放候选」核对对白与节奏。经创作者同意，可指定 `asset handoff <衍生图 ID> --trial-parent <母图 ID>=c001` 试作，保留候选身份。不要为解锁衍生图而自动采用母图。
   - 手动导入图片默认仅增加候选。确认选图后，在画廊选用或调用 `inkstage_select_candidate`。
   - `--pending` 跳过已采用的资产和仍在等母图的差分。没有可开画资产时，先核对母图和分区。修订已采用的图时显式指定资产编号。
   - 创作者按编号存入 `inbox/` 后先验图。核对并确认选用这一批后，才执行带 `--apply` 的命令。若采用版本或母图已变更，重新核对并生成收件单。
     ```bash
     python -X utf8 -B inkstage.py -p <project> asset receive-numbered exports/batch-01/intake.json --json
     python -X utf8 -B inkstage.py -p <project> asset receive-numbered exports/batch-01/intake.json --apply --json
     ```
   - 若使用本地 ComfyUI，可直接导出 API 工作流：`asset comfyui <asset_id> --checkpoint <模型文件名> --output <文件.json>`（或调用 MCP `inkstage_comfyui_graph`）。

4. **PV 长视频严格链路（先审关键帧 → 再发视频任务）**
   - 每镜在画廊回收并审阅候选后，先采用关键帧（`video adopt-keyframe` 或 MCP `inkstage_pv_keyframe`），再发布不可变视频任务包（`video task` 或 MCP `inkstage_pv_task`）；单镜重做保留旧版任务与参考图快照。

5. **双端导出与可拆卸引擎交接**
   - 导出 Ren’Py 章节包与离线浏览器试玩：`python -X utf8 -B inkstage.py -p <project> export renpy`（接入已有手写 Ren’Py 工程请加 `--managed`，将生成内容隔离至 `game/inkstage_generated/`，或挂载可选模板 `examples/handoff-renpy/renpy-handoff.json`）。
   - 导出剪辑时间线包（Final Cut Pro XML + CMX 3600 EDL + 整理素材）：`python -X utf8 -B inkstage.py -p <project> export nle <video_id>`。
