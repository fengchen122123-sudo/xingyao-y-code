# 其他运行时图像后端

仅在当前运行时不是星瑶，或用户明确选择其他后端时加载本文件。后端仍须输出位图；不得用 SVG、HTML、canvas 等代码化渲染替代，也不得用程序覆盖或修补已生成图片中的文字。

## 后端选择

- **Codex（`imagegen`）** —— 首先检查你可用的技能 / 工具清单。如果列出了名为 `imagegen` 的技能，说明你正运行在 Codex 内，必须使用它：通过 `Skill` 工具以 `skill: "imagegen"` 调用，传入已保存的 prompt 文件内容（外加输出路径与宽高比，遵循 Codex `imagegen` 自身的参数）。在该运行时中，Codex `imagegen` 是官方栅格图后端，其优先级高于任何非原生技能（例如 `baoyu-image-gen`），除非用户已显式指定了不同的 `preferred_image_backend`。
- **经由 `codex exec` 的 Codex（`codex-imagegen`）** —— 如果当前运行时没有暴露原生 `imagegen` 技能，但 `PATH` 上存在 `codex` CLI 且已有激活的 `codex login`，则经由 `baoyu-image-gen --provider codex-cli` 路由（首选）；或者 —— 如果 baoyu-image-gen 不可用 —— 直接调用捆绑的 wrapper。细节、参数与运行时探测流程见 [references/codex-imagegen.md](codex-imagegen.md) —— 仅当选中此分支时才加载该文件。
- **Cursor（`GenerateImage`）** —— 如果运行时暴露了原生 `GenerateImage` 工具，说明你正运行在 Cursor 内，它与 Codex `imagegen` 一样优先于任何非原生技能。两个硬性注意事项：(a) 它没有宽高比参数 —— 需在作为 `description` 传入的 prompt 文本中明确写出目标宽高比 / 尺寸；(b) 它不接受输出目录 —— 它会保存到由工具管理的位置，因此生成后需把文件复制/移动到本技能预期的输出路径（例如 `outputs/.../NN-xxx.png`）。参考图放在 `reference_image_paths` 中。
- **其他运行时原生工具** —— 如果运行时暴露了其他原生图像工具（例如 Hermes `image_generate`），以同样方式使用它。
- 否则，如果恰好安装了唯一一个非原生后端（例如 `baoyu-image-gen`），则使用它。
- 否则（存在多个非原生后端且没有运行时原生工具），询问用户一次 —— 与其他初始问题合并批量提问。
- 如果都不可用，告知用户并询问如何继续。

上述具体工具名仅为示例，请在相同规则下替换为本地等价物。

## 封面图工作流补充

- **`codex-imagegen`**：调用契约见 [references/codex-imagegen.md](codex-imagegen.md)（首选的 `baoyu-image-gen --provider codex-cli` 路径、运行时 wrapper 探测、参数说明、stdout schema、批量语义）。
- **Codex `imagegen`（原生）** 或其他运行时原生工具 / `baoyu-image-gen` 技能：遵循主技能 `## 图像生成工具` 的通用回退规则与本文件的后端选择说明。
