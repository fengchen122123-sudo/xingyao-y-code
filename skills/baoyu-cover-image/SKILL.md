---
name: baoyu-cover-image
description: Use when 用户要为文章、公众号或小红书生成封面图，如「生成封面图」「制作文章封面」「做封面」「公众号封面」。正文插图用 baoyu-article-illustrator。
triggers: 封面图,文章封面,公众号封面,小红书封面,生成封面,做封面
version: 1.117.5
metadata:
  openclaw:
    homepage: https://github.com/JimLiu/baoyu-skills#baoyu-cover-image
---

# 封面图生成器

为文章生成优雅的封面图，支持 5 维自定义。

## 用户输入工具

当本技能需要向用户提问时，请遵循以下工具选择规则（按优先级顺序）：

1. **优先使用当前 agent 运行时提供的内置用户输入工具** —— 例如 `AskUserQuestion`、`request_user_input`、`clarify`、`ask_user` 或任何等价工具。
2. **回退方案**：如果不存在此类工具，则输出一条带编号的纯文本消息，请用户针对每个问题回复所选编号/答案。
3. **批量处理**：如果该工具支持单次调用提交多个问题，则把所有适用问题合并为一次调用；如果只支持单问题，则按优先级顺序逐个提问。

下方具体引用的 `AskUserQuestion` 仅为示例 —— 在其他运行时中请替换为本地等价工具。

> **星瑶适配**
>
> - 在星瑶里用 `ask_user` 替代 `AskUserQuestion`。
> - `ask_user` 一次只问 1 个问题，原文“一次问 N 个问题”的地方（如“单次 `AskUserQuestion` 调用中最多呈现 4 个问题”）改为按顺序逐个问：先问必填项，已选预设或配置文件已给出答案的项跳过。
> - 每个问题 options 最多 3 个：候选超过 3 个时，把最常用的 2~3 个放进 options，完整候选列表写在 question 文字里，用户可直接文字回复其他项；或先问类别再问具体项。
> - 不要因为拆成逐个提问就省略原文要求确认的内容。

## 图像生成工具

当本技能需要渲染图像时，按以下顺序解析后端：

1. **当前请求覆盖** —— 如果用户在当前消息中点名了特定后端，则使用它。
2. **已保存的偏好** —— 如果 `EXTEND.md` 将 `preferred_image_backend` 设为当前可用的某个后端，则使用它。
3. **自动选择**（当偏好为 `auto`、未设置，或所指定的后端当前不可用时）：
   - **星瑶后端** —— 工具清单暴露 `hunyuan_generate_image` 或 `tokenrhythm_generate_image` 时，必须使用星瑶原生栅格图后端，优先于非原生技能。默认用 `hunyuan_generate_image`；用户点名基元、需要更接近 3:4 的竖版尺寸或一次要 2-4 个候选时，改用 `tokenrhythm_generate_image`。生成时传入已保存的完整 `prompt` 和预期 `save_dir`。
     - **直接改图**：工具清单暴露 `tokenrhythm_edit_image`，且用户要求修改已生成图片、只改局部／背景／文字风格时，优先垫图改图，不重新生成整套。`image` 只传 1 张本地 jpg/jpeg/png，大小 ≤10MB；`prompt` 写明确的改图指令。成功后用 `![](本地图片路径)` 展示本地图片。
     - **参考图 ≠ 直接改图**：参考图用于引导新图的风格、配色、构图或主体，允许重新构图；直接改图以传入图片为底图，尽量保留未要求修改的内容。只改一张时，不重新生成其他已成功图片。
     - 参数、尺寸、锚定图链与批量规则见 [references/ycode-imagegen.md](references/ycode-imagegen.md)，首次渲染前必须加载。
   - **其他运行时原生工具** —— 若暴露了其他原生图像工具，按其参数约定使用，优先级高于非原生技能。
   - 若只有一个可用的非原生后端（例如 `baoyu-image-gen`），则使用它；若有多个且无原生工具，向用户询问一次，可与其他初始问题合并。
   - Codex、Codex CLI、Cursor、Hermes 等运行时详见 [references/other-image-backends.md](references/other-image-backends.md)，仅选中相应分支时加载。
4. **如果都不可用**，告知用户并询问如何继续。

**⛔ 绝不要用 SVG、HTML、canvas 或其他基于代码的渲染来替代栅格图生成。** 如果无法通过第 3 步解析出栅格图后端，请落到第 4 步并询问用户 —— **不要**默默产出 SVG、写入内联 `<svg>` 标记，或用 HTML/CSS 画作作为替代。即便文章/小节看起来「像图表」，此规则同样适用：调用本规则的消费方技能已经确定它需要的就是栅格图。

**⛔ 绝不要通过覆盖绘制来修复已渲染的文本。** 不要使用 ImageMagick、Pillow、Canvas、SVG、HTML/CSS、OCR 脚本或任何其他程序化叠加手段，去覆盖、改写、擦除、描边或替换已生成封面图内的标题/副标题文本。如果文本有误或不清，请用修正后的 prompt 重新生成、切换到文字更少或无标题的变体，或询问用户保留哪一个不完美的候选图。

将 `preferred_image_backend: ask` 设为固定值，会强制每次运行都执行第 3 步的询问，无论有哪些可用后端。用户可通过下方 `## 更改偏好` 小节更改所固定的后端。

**Prompt 文件要求（硬性）**：在调用任何后端之前，必须先把每张图完整、最终的 prompt 写入 `prompts/` 下的独立文件（命名：`NN-{type}-[slug].md`）。后端接收的是该 prompt 文件（或其内容）；该文件是复现记录，让你无需重新生成 prompt 即可切换后端。

## 失败重试与续跑

- 保留所有已成功文件；仅重试失败项，最多重试 1 次，不重新生成已成功项。
- 再次失败时列出失败编号与缺失文件；下次续跑只补齐缺失文件，已成功项不得重新生成。

## 确认策略

默认行为：**生成前先确认**。

- 将显式调用技能、文件路径、匹配到的关键词/预设、`EXTEND.md` 默认值，以及任何有文档记载的自动选择，都仅视为**推荐输入**。其中任何一项都不授权跳过确认。
- 在用户确认维度 / 宽高比 / 语言 / 后端选择之前，**不要**开始第 3 步或第 4 步。
- 仅当当前请求明确表示可以跳过时才跳过确认，例如：`--quick`、「直接生成」、「不用确认」、「跳过确认」、「按默认出图」或等价措辞。`EXTEND.md` 中的 `quick_mode: true` 视为长期显式放弃确认 —— 仅当你希望每次运行都跳过第 2 步时才设置它。
- 如果已显式跳过确认，则在生成前，于下一次面向用户的更新中说明所假设的维度 / 宽高比 / 语言 / 后端。

## 选项

| 选项 | 说明 |
|--------|-------------|
| `--type <name>` | hero, conceptual, typography, metaphor, scene, minimal |
| `--palette <name>` | warm, elegant, cool, dark, earth, vivid, pastel, mono, retro, duotone, macaron |
| `--rendering <name>` | flat-vector, hand-drawn, painterly, digital, pixel, chalk, screen-print |
| `--style <name>` | 预设简写（见 [样式预设](references/style-presets.md)） |
| `--text <level>` | none, title-only, title-subtitle, text-rich |
| `--mood <level>` | subtle, balanced, bold |
| `--font <name>` | clean, handwritten, serif, display |
| `--aspect <ratio>` | 16:9（默认）, 2.35:1, 4:3, 3:2, 1:1, 3:4 |
| `--lang <code>` | 标题语言（en、zh、ja 等） |
| `--no-title` | `--text none` 的别名 |
| `--quick` | 跳过确认，使用自动选择 |
| `--ref <files...>` | 用于风格/构图参考的参考图 |

## 尺寸选择

| 用途 | 构图比例 | 工具尺寸与要求 |
|------|----------|----------------|
| 公众号头条封面 | 2.35:1 | 按 2.35:1 构图；工具无该尺寸时先用 `1280x720`，并在 prompt 中要求主体居中、预留上下裁切安全区 |
| 宽屏 | 16:9 | `1280x720` |
| 方形 | 1:1 | `1024x1024` |
| 小红书竖版 | 竖版 | 优先 `720x1280`，或工具支持的 3:4 近似尺寸；不得虚构精确 3:4 参数 |

## 五个维度

| 维度 | 取值 | 默认 |
|-----------|--------|---------|
| **类型** | hero, conceptual, typography, metaphor, scene, minimal | auto |
| **配色** | warm, elegant, cool, dark, earth, vivid, pastel, mono, retro, duotone, macaron | auto |
| **渲染** | flat-vector, hand-drawn, painterly, digital, pixel, chalk, screen-print | auto |
| **文字** | none, title-only, title-subtitle, text-rich | title-only |
| **氛围** | subtle, balanced, bold | balanced |
| **字体** | clean, handwritten, serif, display | clean |

自动选择规则：[references/auto-selection.md](references/auto-selection.md)

## 图库

**类型**：hero, conceptual, typography, metaphor, scene, minimal
→ 详情：[references/types.md](references/types.md)

**配色**：warm, elegant, cool, dark, earth, vivid, pastel, mono, retro, duotone, macaron
→ 详情：[references/palettes/](references/palettes/)

**渲染**：flat-vector, hand-drawn, painterly, digital, pixel, chalk, screen-print
→ 详情：[references/renderings/](references/renderings/)

**文字层级**：none（纯视觉） | title-only（默认） | title-subtitle | text-rich（带标签）
→ 详情：[references/dimensions/text.md](references/dimensions/text.md)

**氛围层级**：subtle（低对比度） | balanced（默认） | bold（高对比度）
→ 详情：[references/dimensions/mood.md](references/dimensions/mood.md)

**字体**：clean（无衬线） | handwritten | serif | display（粗体装饰性）
→ 详情：[references/dimensions/font.md](references/dimensions/font.md)

## 文件结构

输出目录取决于 `default_output_dir` 偏好：
- `same-dir`: `{article-dir}/`
- `imgs-subdir`: `{article-dir}/imgs/`
- `independent`（默认）：`cover-image/{topic-slug}/`

```
<output-dir>/
├── source-{slug}.{ext}    # Source files
├── refs/                  # Reference images (if provided)
│   ├── ref-01-{slug}.{ext}
│   └── ref-01-{slug}.md   # Description file
├── prompts/cover.md       # Generation prompt
└── cover.png              # Output image
```

**Slug**：2-4 个单词，kebab-case。冲突时：追加 `-YYYYMMDD-HHMMSS`

## 工作流

### 进度清单

```
Cover Image Progress:
- [ ] Step 0: Check preferences (EXTEND.md) ⛔ BLOCKING
- [ ] Step 1: Analyze content + save refs + determine output dir
- [ ] Step 2: Confirm options (6 dimensions) ⚠️ unless --quick
- [ ] Step 3: Create prompt
- [ ] Step 4: Generate image
- [ ] Step 5: Completion report
```

### 流程

```
Input → [Step 0: Preferences] ─┬─ Found → Continue
                               └─ Not found → First-Time Setup ⛔ BLOCKING → Save EXTEND.md → Continue
        ↓
Analyze + Save Refs → [Output Dir] → [Confirm: 6 Dimensions] → Prompt → Generate → Complete
                                              ↓
                                     (skip if --quick or all specified)
```

### 第 0 步：加载偏好 ⛔ 阻塞

按优先级顺序检查 EXTEND.md —— 最先找到的那个生效：

| 优先级 | 路径 | 范围 |
|----------|------|-------|
| 1 | `.baoyu-skills/baoyu-cover-image/EXTEND.md` | 项目 |
| 2 | `${XDG_CONFIG_HOME:-$HOME/.config}/baoyu-skills/baoyu-cover-image/EXTEND.md` | XDG |
| 3 | `$HOME/.baoyu-skills/baoyu-cover-image/EXTEND.md` | 用户主目录 |

| 结果 | 操作 |
|--------|--------|
| 找到 | 加载、显示摘要 → 继续 |
| 未找到 | ⛔ 运行首次配置（[references/config/first-time-setup.md](references/config/first-time-setup.md)）→ 保存 → 继续 |

**关键**：如果未找到，必须在任何其他步骤或提问之前完成配置。

### 第 1 步：分析内容

1. **保存参考图**（如已提供）→ [references/workflow/reference-images.md](references/workflow/reference-images.md)
2. **保存源内容**（若为粘贴内容，保存到 `source.md`）
3. **分析内容**：主题、语气、关键词、视觉隐喻
4. **深度分析参考图** ⚠️：提取具体、确切的元素（见 reference-images.md）
5. **检测语言**：比较源内容、用户输入、EXTEND.md 偏好
6. **确定输出目录**：遵循文件结构规则

**⚠️ 参考图中的人物：**

如果参考图中包含应出现在封面上的**人物**：

- **模型支持 `--ref`**（默认）：把图像复制到 `refs/`，生成时通过 `--ref` 传入。无需描述文件 —— 模型可直接看到人脸。
- **模型不支持 `--ref`**（Jimeng、Seedream 3.0）：创建 `refs/ref-NN-{slug}.md`，为每个角色写明描述（发型、眼镜、肤色、服装）。将其作为 MUST/REQUIRED 指令嵌入 prompt 文本中。

完整决策表见 [reference-images.md](references/workflow/reference-images.md)。

### 第 2 步：确认选项 ⚠️

**硬性关卡**：根据[确认策略](#confirmation-policy)，本步骤为强制步骤 —— 在用户于此处确认之前，第 3–4 步不得开始（或用户通过 `--quick` / `quick_mode: true` / 当前请求中的等价措辞显式放弃）。

**必须使用 `AskUserQuestion` 工具**，以交互式选择（而非纯文本表格）呈现选项。在单次 `AskUserQuestion` 调用中最多呈现 4 个问题（类型、配色、渲染、字体 + 设置）。每个问题先展示推荐选项及其理由，再列出备选项。

完整的确认流程与问题格式：[references/workflow/confirm-options.md](references/workflow/confirm-options.md)

| 条件 | 跳过 | 仍会询问 |
|-----------|---------|-------------|
| `--quick` 或 `quick_mode: true` | 6 个维度 | 宽高比（除非指定 `--aspect`） |
| 已指定全部 6 项 + `--aspect` | 全部 | 无 |

### 第 3 步：创建 Prompt

保存到 `prompts/cover.md`。模板：[references/workflow/prompt-template.md](references/workflow/prompt-template.md)

**关键 —— frontmatter 中的 references**：
- 保存到 `refs/` 的文件 → 加入 frontmatter 的 `references` 列表
- 仅以文字提取的风格（无文件）→ 省略 `references`，在正文中描述
- 写入之前 → 校验：`test -f refs/ref-NN-{slug}.{ext}`

**正文中的参考元素**必须详细，以 "MUST"/"REQUIRED" 为前缀，并说明融合方式。

### 第 4 步：生成图像

1. 如果重新生成，**先备份现有的** `cover.png`
2. **选择后端**：依据开头的 `## 图像生成工具` 规则：使用任何可用的后端；若有多个，询问用户一次。每次会话在任何生成之前执行一次。
3. 在调用后端**之前**，将完整、最终的 prompt 写入 `prompts/01-cover-[slug].md`（硬性要求）。
4. **处理 prompt frontmatter 中的 references**：
   - `direct` 用法 → 通过 `--ref` 传入（使用支持 ref 的后端）
   - `style`/`palette` → 提取特征，追加到 prompt
5. **生成**：以 prompt 文件、输出路径、宽高比调用所选后端。
6. 按 `## 失败重试与续跑` 处理失败项，保留所有已成功文件

### 第 5 步：完成报告

```
Cover Generated!

Topic: [topic]
Type: [type] | Palette: [palette] | Rendering: [rendering]
Text: [text] | Mood: [mood] | Font: [font] | Aspect: [ratio]
Title: [title or "visual only"]
Language: [lang] | Watermark: [enabled/disabled]
References: [N images or "extracted style" or "none"]
Location: [directory path]

Files:
✓ source-{slug}.{ext}
✓ prompts/cover.md
✓ cover.png
```

## 图像修改

| 操作 | 步骤 |
|--------|-------|
| **局部改图** | 备份 → 先更新 prompt；星瑶优先用 `tokenrhythm_edit_image` 修改局部／背景／文字风格，不重新生成其他候选 |
| **重新生成** | 备份 → 先更新 prompt 文件 → 重新生成 |
| **更改维度** | 备份 → 确认新值 → 更新 prompt → 重新生成 |

文本修正策略：

- 如果标题/副标题拼写错误、乱码、难以辨认或视觉上薄弱，不要用代码修补位图。
- 对于文本修正类重新生成，请写入新的 prompt 文件和新的输出路径，以便保留有缺陷的候选图用于对比。
- 后处理仅限于不改变文本或主体构图的裁剪、缩放、压缩或格式转换。

## 构图原则

- **留白**：40-60% 的呼吸空间
- **视觉锚点**：主元素居中或偏左
- **人物**：简化的剪影；不要写实人物
- **标题**：使用来自用户/源内容的准确标题；绝不臆造

## 更改偏好

EXTEND.md 位于**第 0 步**中指出的路径。有三种修改方式：

- **直接编辑** —— 打开 EXTEND.md 并修改字段。完整 schema：[references/config/preferences-schema.md](references/config/preferences-schema.md)。
- **交互式重新配置** —— 删除 EXTEND.md（或说 "reconfigure baoyu-cover-image preferences" / "重新配置"）。下次运行会重新触发首次配置。
- **常见单行修改**：
  - `preferred_image_backend: auto` —— 默认；运行时原生工具优先，回退到唯一已安装的后端，仅当存在多个非原生后端时才询问。
  - `preferred_image_backend: codex-imagegen` —— 固定使用 Codex 内置后端。
  - `preferred_image_backend: baoyu-image-gen` —— 固定使用 baoyu-image-gen 技能。
  - `preferred_image_backend: ask` —— 每次运行都确认后端。
  - `watermark.enabled: true`、`preferred_type`、`preferred_palette`、`preferred_rendering`、`default_aspect`、`quick_mode: true`、`language` —— 调整自动选择的默认值与确认流程。

## 参考

**维度**：[text.md](references/dimensions/text.md) | [mood.md](references/dimensions/mood.md) | [font.md](references/dimensions/font.md)
**配色**：[references/palettes/](references/palettes/)
**渲染**：[references/renderings/](references/renderings/)
**类型**：[references/types.md](references/types.md)
**自动选择**：[references/auto-selection.md](references/auto-selection.md)
**样式预设**：[references/style-presets.md](references/style-presets.md)
**兼容性**：[references/compatibility.md](references/compatibility.md)
**视觉元素**：[references/visual-elements.md](references/visual-elements.md)
**其他后端**：[references/other-image-backends.md](references/other-image-backends.md)
**工作流**：[confirm-options.md](references/workflow/confirm-options.md) | [prompt-template.md](references/workflow/prompt-template.md) | [reference-images.md](references/workflow/reference-images.md)
**配置**：[preferences-schema.md](references/config/preferences-schema.md) | [first-time-setup.md](references/config/first-time-setup.md) | [watermark-guide.md](references/config/watermark-guide.md)
