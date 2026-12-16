# 渠道中立（Renderer-Agnostic）高质插画与同机位差分提示词范式

`inkstage` 的提示词与交接包**绝不绑定任何单一图像或视频生成服务**。`PromptComposer` 会同时生成两类通用结构，适配创作者自选的任意渲染渠道。

## 1. 实战铁律：防止跨景别“背景错拼”与实现高一致动作差分

经过实测验证（多模态对话式生图与图生图模型均常见此现象）：
1. **切近景时不要把广角空镜图原封不动塞进参考图**：若广角空镜里有一扇显眼的双窗，而你的近景机位里双窗已在画外，强行附带广角空镜会让模型把广角背景生硬贴到近景人物身后，造成严重空间透视割裂。
   - **正确做法**：先用 Blender 同一场景摆好近景相机渲染白模 `base_ref.png`（明确画内只见侧墙与地板，双窗在画外），再仅以**近景白模 + 风格/角色文字锚点**（或裁剪后的局部材质参考）生成近景主图。
2. **连续动作的下一拍，改走“主图直改局部差分”而非重新白模直出**：
   - 如“食指悬停（主图）→ 食指按下同一白键并回眸（差分图）”：先在画廊审定第一张主图，令差分资产设置 `parent_asset_id` 指向该主图；
   - 在对话式工具中直接对已定稿主图发起图像编辑，仅声明要改变的 1–2 个动作/表情点，白模仅用于核对动作幅度；
   - 在本地 ComfyUI 中使用 Inpaint 蒙版或低幅度图生图（`suggested_denoise: 0.28–0.40`），确保背景、光影、衣褶零漂移；回传后使用画廊的 **「A/B 卷帘对比」** 拿差分图直接与母图刮擦核验！

## 2. 节点式 / 参数化渲染渠道（ComfyUI / SD WebUI / Flux / Midjourney）

读取 `composed_prompt["channels"]["node_or_webui"]`：
- **无底图文生图（`mode: "txt2img"`）**：适合纯情绪特写或概念定调，`suggested_denoise: 1.0`。
- **白模构图控制（`mode: "control_or_img2img"`）**：当资产已有 Blender 导出的 `base_ref.png` 时，推荐挂载 **ControlNet Depth / Canny / Lineart**（权重 `0.65–0.85`）或图生图（`denoise: 0.65–0.72`）。
- **主图局部差分（`mode: "img2img_diff"`）**：以父主图（`parent_asset`）为底图，低重绘幅度（`denoise: 0.28–0.40`）或局部重绘。
- 可通过 CLI `inkstage asset comfyui <asset_id> --checkpoint ...`、MCP `inkstage_comfyui_graph` 或工作台画廊一键导出标准 ComfyUI API JSON。

## 3. 对话式多模态生图渠道（Google Flow / Gemini / ChatGPT / 即梦等）

读取 `composed_prompt["channels"]["conversational"]`：
- 有全局上下文时复制 `shot_only_prompt`，单独生成用 `prompt`。用 `render_brief` 写可见的前后关系、一个动作和一处视觉重点。把原始长设定保留在 `prompt_brief`。先核对文字与构图草图中的左右、视线与入画范围，再决定是否发送白模。
- 衍生编辑只附相应版本的母图。动作幅度大时，说明允许重画的人物和受影响区域。缺少母图的项只作草稿。用 `trial_parents` 明确传入候选版本后可以试作，回图用 `candidates_only` 保留审阅机会。
- **批量外发交接与按单回流**　用 `inkstage asset handoff --pending` 导出 `handoff.html` 和 `intake.json`。先确定母图，再导出差分。按编号把图放入 `inbox/` 并保留实际扩展名。先运行 `inkstage asset receive-numbered <intake.json>` 核对报告，确认选图后追加 `--apply` 整批采用。

## 4. 动态视频片段渠道（ComfyUI WanVideo/LTXVideo / 可灵 / 即梦 / Flow / Runway）

- 遵循**先审定关键帧 → 再发布版本化视频任务包**的严格链路，保证动态片段与 VN 高质插画完全同画风、可追溯、可单镜无损重做。
