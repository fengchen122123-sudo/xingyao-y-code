---
name: baoyu-article-illustrator
description: Use when 用户要为已有文章或正文配插图、判断文中哪里需要配图，如「为文章配图」「给文章加图」「为文章生成图片」「公众号配图」「illustrate article」。只做封面时用 baoyu-cover-image。
triggers: 文章配图,文章插图,正文配图,公众号配图,给文章加图
version: 1.117.4
metadata:
  openclaw:
    homepage: https://github.com/JimLiu/baoyu-skills#baoyu-article-illustrator
---

# 文章配图

分析文章，判定插图位置，以 Type × Style × Palette 一致的方式生成图片。

## 用户输入工具

当本技能需要向用户提问时，遵循以下工具选择规则（按优先级排序）：

1. **优先使用内置的用户输入工具** —— 即当前 agent 运行时暴露的工具，例如 `AskUserQuestion`、`request_user_input`、`clarify`、`ask_user` 或任何等价工具。
2. **回退方案**：若不存在此类工具，则输出带编号的纯文本消息，并要求用户针对每个问题回复所选编号/答案。
3. **批量提问**：若该工具支持一次调用提交多个问题，则把所有适用问题合并为一次调用；若仅支持单问题，则按优先级顺序逐个提问。

下文出现的具体 `AskUserQuestion` 只是示例 —— 在其他运行时中请替换为本地等价工具。

> **星瑶适配**
>
> - 在星瑶里用 `ask_user` 替代 `AskUserQuestion`。
> - `ask_user` 一次只问 1 个问题，原文“一次问 N 个问题”的地方（如第 3 步“一次 AskUserQuestion，最多 4 个问题”）改为按顺序逐个问：先问必填项，已选预设或配置文件已给出答案的项跳过。
> - 每个问题 options 最多 3 个：候选超过 3 个时，把最常用的 2~3 个放进 options，完整候选列表写在 question 文字里，用户可直接文字回复其他项；或先问类别再问具体项。
> - 不要因为拆成逐个提问就省略原文要求确认的内容。

## 图像生成工具

当本技能需要渲染图片时，按以下顺序解析后端：

1. **当前请求覆盖** —— 若用户在当前消息中点名了特定后端，则使用它。
2. **已保存的偏好** —— 若 `EXTEND.md` 把 `preferred_image_backend` 设为一个当前可用的后端，则使用它。
3. **自动选择**（当偏好为 `auto`、未设置，或所固定的后端不可用时）：
   - **星瑶后端** —— 工具清单暴露 `hunyuan_generate_image` 或 `tokenrhythm_generate_image` 时，必须使用星瑶原生位图后端，优先于非原生技能。默认用 `hunyuan_generate_image`；用户点名基元、需要更接近 3:4 的竖版尺寸或一次要 2-4 个候选时，改用 `tokenrhythm_generate_image`。生成时传入已保存的完整 `prompt` 和预期 `save_dir`。
     - **直接改图**：工具清单暴露 `tokenrhythm_edit_image`，且用户要求修改已生成图片、只改局部／背景／文字风格时，优先垫图改图，不重新生成整套。`image` 只传 1 张本地 jpg/jpeg/png，大小 ≤10MB；`prompt` 写明确的改图指令。成功后用 `![](本地图片路径)` 展示本地图片。
     - **参考图 ≠ 直接改图**：参考图用于引导新图的风格、配色、构图或主体，允许重新构图；直接改图以传入图片为底图，尽量保留未要求修改的内容。只改一张时，不重新生成其他已成功图片。
     - 参数、尺寸、锚点图链路与批量规则见 [references/ycode-imagegen.md](references/ycode-imagegen.md)，首次渲染前必须加载。
   - **其他运行时原生工具** —— 若暴露了其他原生图像工具，按其参数约定使用，优先级高于非原生技能。
   - 若只有一个可用的非原生后端（例如 `baoyu-image-gen`），则使用它；若有多个且无原生工具，向用户询问一次，可与其他初始问题合并。
   - Codex、Codex CLI、Cursor、Hermes 等运行时详见 [references/other-image-backends.md](references/other-image-backends.md)，仅选中相应分支时加载。
4. **若都不可用**，告知用户并询问如何继续。

**⛔ 绝不可用 SVG、HTML、canvas 或其他基于代码的渲染来替代位图图像生成。** 若无法通过步骤 3 解析出位图后端，请进入步骤 4 并向用户询问 —— **不要**默默输出 SVG、写入内联 `<svg>` 标记，或用 HTML/CSS 画图作为替代。即便某篇文章/章节看上去“像示意图”也一样：调用本规则的消费方技能已经确定它需要的就是位图。

**⛔ 绝不可通过在已生成的位图上涂抹来修复渲染出的文字。** 不要使用 ImageMagick、Pillow、Canvas、SVG、HTML/CSS、OCR 脚本或任何其他程序化叠加手段，去覆盖、改写、擦除、描边或替换已生成插图内部的标签、说明文字或任何其他文字。若文字有误或不清晰，请用修正后的 prompt 重新生成、改用更少或完全不在图上放文字的绘制方式，或询问用户保留哪张不完美的候选图。

设置 `preferred_image_backend: ask` 会在每次运行时强制执行步骤 3 的询问，无论有哪些可用后端。用户可通过下方 `## Changing Preferences` 小节更改所固定的后端。

**Prompt 文件要求（硬性）**：在调用任何后端之前，把每张图的完整最终 prompt 写入 `prompts/` 下的独立文件（命名：`NN-{type}-[slug].md`）。后端接收的是该 prompt 文件（或其内容）；该文件是可复现记录，也让你在切换后端时无需重新生成 prompt。

## 批量生成策略

本次运行的所有 prompt 文件都保存并校验完成后，默认以批量方式生成图片。

优先级顺序：

1. 若所选后端有原生批量 / 多任务接口，则使用它。每个任务必须保留各自的 prompt 文件、输出路径、宽高比和直接参考图。
2. 若无原生批量接口，但运行时可以发起并行工具调用，则一次最多派发 `generation_batch_size` 张图。默认值：`4`。当前消息中用户的明确要求，例如 `--batch-size 4` 或“并行4张一起生成”，会覆盖 EXTEND.md。
3. 若既无原生批量、也不支持并行工具调用，则串行生成。

规则：

- 在该批次的所有 prompt 文件都已落盘之前，绝不开始第一批。
- 保留所有已成功文件；仅重试失败项，最多重试 1 次，不重新生成已成功项。
- 再次失败时列出失败编号与缺失文件；下次续跑只补齐缺失文件，已成功项不得重新生成。
- 不要仅仅为了并行渲染图片而使用子代理。子代理只用于独立的 prompt 迭代或创意探索。

## 确认策略

默认行为：**生成前先确认**。

- 显式调用技能、提供文件路径、命中的信号/预设，以及 `EXTEND.md` 默认值，都只应视为**推荐输入**。它们中的任何一个都不构成跳过确认的授权。
- 在用户完成步骤 3 之前，**不要**开始步骤 4 及之后的内容。
- 仅当当前请求明确表示可以跳过时才跳过确认，例如：“直接生成”“不用确认”“跳过确认”“按默认出图”或等价措辞。
- 若确认被明确跳过，则在生成前于下一次面向用户的更新中说明所假定的 type / density / style / palette / language / backend。

## 参考图

用户可以通过 `--ref <files...>` 提供参考图，也可以在对话中给出文件路径 / 粘贴图片。参考图用于指导特定插图的风格、配色、构图或主体。

完整的检测、存储与处理规则见 [references/workflow.md](references/workflow.md)（步骤 1.0 保存到 `references/NN-ref-{slug}.{ext}`；步骤 5.3 按插图处理用法 `direct | style | palette`）。当所选后端支持批量输入时，每个 prompt 文件 `references:` frontmatter 中用法为 `direct` 的条目应写入其批量载荷，以便后端透传（例如 `baoyu-image-gen` 支持每个任务传入 `ref`）。

## 三个维度

| 维度 | 控制项 | 示例 |
|-----------|----------|----------|
| **Type** | 信息结构 | infographic, scene, flowchart, comparison, framework, timeline |
| **Style** | 渲染方式 | notion, warm, minimal, blueprint, watercolor, elegant |
| **Palette** | 配色方案（可选） | macaron, warm, neon —— 覆盖 style 的默认配色 |

可自由组合：`--type infographic --style vector-illustration --palette macaron`

或使用预设：`--preset edu-visual` 一个参数即同时指定 type + style + palette。参见 [Style Presets](references/style-presets.md)。

## 类型

| Type | 适用场景 |
|------|----------|
| `infographic` | 数据、指标、技术 |
| `scene` | 叙事、情感 |
| `flowchart` | 流程、工作流 |
| `comparison` | 并列对比、方案选择 |
| `framework` | 模型、架构 |
| `timeline` | 历史、演进 |

## 风格

核心风格、完整风格库以及 Type × Style 兼容性见 [references/styles.md](references/styles.md)。

## 工作流程

```
- [ ] Step 1: Pre-check (EXTEND.md, references, config)
- [ ] Step 2: Analyze content
- [ ] Step 3: Confirm settings (AskUserQuestion)
- [ ] Step 4: Generate outline
- [ ] Step 5: Generate images
- [ ] Step 6: Finalize
```

### 步骤 1：预检查

**1.5 加载偏好设置（EXTEND.md）⛔ 阻塞**

按优先级顺序检查 EXTEND.md —— 找到的第一个即生效：

| 优先级 | 路径 | 作用域 |
|----------|------|-------|
| 1 | `.baoyu-skills/baoyu-article-illustrator/EXTEND.md` | 项目 |
| 2 | `${XDG_CONFIG_HOME:-$HOME/.config}/baoyu-skills/baoyu-article-illustrator/EXTEND.md` | XDG |
| 3 | `$HOME/.baoyu-skills/baoyu-article-illustrator/EXTEND.md` | 用户主目录 |

| 结果 | 操作 |
|--------|--------|
| 找到 | 读取、解析、展示摘要 |
| 未找到 | ⛔ 执行 [first-time-setup](references/config/first-time-setup.md) |

完整流程：[references/workflow.md](references/workflow.md#step-1-pre-check)

### 步骤 2：分析

| 分析 | 输出 |
|----------|--------|
| 内容类型 | Technical / Tutorial / Methodology / Narrative |
| 目的 | information / visualization / imagination |
| 核心论点 | 2-5 个要点 |
| 位置 | 插图能带来价值的地方 |

**关键**：隐喻 → 可视化其背后的概念，而非字面图像。

完整流程：[references/workflow.md](references/workflow.md#step-2-setup--analyze)

### 步骤 3：确认设置 ⚠️

**硬性关卡**：依据[确认策略](#confirmation-policy)，本步骤为强制步骤 —— 在用户于此处确认（或在当前请求中明确以“直接生成”/等价措辞选择跳过）之前，不能开始步骤 4 及之后的内容。

**一次 AskUserQuestion，最多 4 个问题。Q1-Q2 必填。Q3 必填，除非已选择预设。**

| 问题 | 选项 |
|---|---------|
| **Q1：预设或 Type** | [推荐预设]、[备选预设]，或手动指定：infographic, scene, flowchart, comparison, framework, timeline, mixed |
| **Q2：密度** | minimal (1-2)、balanced (3-5)、per-section（推荐）、rich (6+) |
| **Q3：风格** | [推荐]、minimal-flat, sci-fi, hand-drawn, editorial, scene, poster、其他 —— **若已选择预设则跳过** |
| Q4：配色 | Default（style 配色）、macaron、warm、neon —— **若预设已包含 palette，或已设置 preferred_palette，则跳过** |
| Q5：语言 | 当文章语言 ≠ EXTEND.md 设置时 |

完整流程：[references/workflow.md](references/workflow.md#step-3-confirm-settings-)

### 步骤 4：生成大纲

保存 `outline.md`，包含 frontmatter（type, density, style, palette, image_count）与各条目：

```yaml
## Illustration 1
**Position**: [section/paragraph]
**Purpose**: [why]
**Visual Content**: [what]
**Filename**: 01-infographic-concept-name.png
```

完整模板：[references/workflow.md](references/workflow.md#step-4-generate-outline)

### 步骤 5：生成图片

⛔ **阻塞：在任何图像生成之前都必须先保存 prompt 文件。** 无论选择哪个后端，这都是硬性要求 —— prompt 文件是可复现记录。

1. 为每张插图，按 [references/prompt-construction.md](references/prompt-construction.md) 创建 prompt 文件
2. 保存到 `prompts/NN-{type}-{slug}.md`，并带 YAML frontmatter
3. Prompt **必须**使用类型专属模板，包含结构化分节（ZONES / LABELS / COLORS / STYLE / ASPECT）
4. LABELS **必须**包含文章特有的数据：真实数字、术语、指标、引文
5. 未先保存 prompt 文件时，**不要**把临时内联 prompt 直接传给 `--prompt`
6. 通过文首的 `## Image Generation Tools` 规则选择后端：有什么就用什么；若有多个，向用户询问一次。每次会话在任何生成之前执行一次。
7. **执行策略**：按 `## Batch Generation Policy` 分批生成：优先后端原生批量，其次运行时并行工具调用，仅在都不可用时才串行。默认批量大小为 4，除非 EXTEND.md 或当前请求另行指定。
8. 按每个 prompt 的 frontmatter 处理参考图（`direct`/`style`/`palette`）
9. 若 EXTEND.md 启用了水印，则应用水印
10. 基于已保存的 prompt 文件生成；按 `## 批量生成策略` 处理失败重试与续跑

完整流程：[references/workflow.md](references/workflow.md#step-5-generate-images)

### 步骤 6：收尾

在段落之后插入 `![description]({relative-path}/NN-{type}-{slug}.png)`。路径根据输出目录设置，相对于文章文件计算。

```
Article Illustration Complete!
Article: [path] | Type: [type] | Density: [level] | Style: [style] | Palette: [palette or default]
Images: X/N generated
```

## 输出目录

输出目录由 EXTEND.md 中的 `default_output_dir` 决定（在首次设置时设定）：

| `default_output_dir` | 输出路径 | Markdown 插入路径 |
|----------------------|-------------|----------------------|
| `imgs-subdir`（默认） | `{article-dir}/imgs/` | `imgs/NN-{type}-{slug}.png` |
| `same-dir` | `{article-dir}/` | `NN-{type}-{slug}.png` |
| `illustrations-subdir` | `{article-dir}/illustrations/` | `illustrations/NN-{type}-{slug}.png` |
| `independent` | `illustrations/{topic-slug}/` | `illustrations/{topic-slug}/NN-{type}-{slug}.png`（相对于 cwd） |

所有辅助文件（outline、prompts）都保存在输出目录内：

```
{output-dir}/
├── outline.md
├── prompts/
│   └── NN-{type}-{slug}.md
└── NN-{type}-{slug}.png
```

当输入是**粘贴内容**（无文件路径）时，始终使用 `illustrations/{topic-slug}/`，并将 `source-{slug}.{ext}` 一并保存。

**Slug**：2-4 个单词，kebab-case。**冲突**：追加 `-YYYYMMDD-HHMMSS`。

## 修改

| 操作 | 步骤 |
|--------|-------|
| 编辑 | 先更新 prompt；局部／背景／文字风格修改在星瑶优先用 `tokenrhythm_edit_image` 垫图改图，整体重绘才重新生成 → 更新引用 |
| 新增 | 确定位置 → 编写 Prompt → 生成 → 更新 outline → 插入 |
| 删除 | 删除文件 → 移除引用 → 更新 outline |

文字纠正策略：

- 若渲染出的任何文字（标签、说明文字等）拼写错误、乱码、难以辨认或视觉上不理想，不要用代码修补位图。
- 为纠正文字而重新生成时，写入新的 prompt 文件并使用新的输出路径，以便保留有缺陷的候选图用于对比。
- 后处理仅限裁剪、缩放、压缩或格式转换，且不得改变文字或主体构图。

## 参考文件

| 文件 | 内容 |
|------|---------|
| [references/workflow.md](references/workflow.md) | 详细流程 |
| [references/usage.md](references/usage.md) | 命令语法 |
| [references/styles.md](references/styles.md) | 风格库 + 配色库 |
| [references/style-presets.md](references/style-presets.md) | 预设快捷方式（type + style + palette） |
| [references/prompt-construction.md](references/prompt-construction.md) | Prompt 模板 |
| [references/other-image-backends.md](references/other-image-backends.md) | Codex、Codex CLI、Cursor、Hermes 等其他运行时后端 |
| [references/config/first-time-setup.md](references/config/first-time-setup.md) | 首次设置 |

## 更改偏好设置

EXTEND.md 位于步骤 1.5 中列出的第一个匹配路径。有三种修改方式：

- **直接编辑** —— 打开 EXTEND.md 修改字段。完整 schema：`references/config/preferences-schema.md`。
- **交互式重新配置** —— 删除 EXTEND.md（或输入 “reconfigure baoyu-article-illustrator preferences” / “重新配置”）。下次运行会重新触发首次设置。
- **常见的一行改动**：
  - `preferred_image_backend: auto` —— 默认值；运行时原生工具优先，否则回退到唯一已安装的后端，仅当存在多个非原生后端时才会询问。
  - `preferred_image_backend: codex-imagegen` —— 固定使用 Codex 的内置后端。
  - `preferred_image_backend: baoyu-image-gen` —— 固定使用 baoyu-image-gen 技能。
  - `preferred_image_backend: ask` —— 每次运行都确认后端。
  - `generation_batch_size: 4` —— 当运行时支持并行生成调用时，默认并发渲染的图片数量。
  - `preferred_type: infographic`, `preferred_style: notion`, `preferred_palette: macaron`, `language: zh`。
  - `default_output_dir: imgs-subdir` —— 生成图片相对于文章的写入位置。
