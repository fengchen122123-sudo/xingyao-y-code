# 其他运行时图像后端

仅在当前运行时不是星瑶，或用户明确选择其他后端时加载本文件。后端仍须输出位图；不得用 SVG、HTML、canvas 等代码化渲染替代，也不得用程序覆盖或修补已生成图片中的文字。

## 后端选择

- **Codex（`imagegen`）** —— 首先检查你的可用技能 / 工具清单。若其中列有名为 `imagegen` 的技能，说明你正运行在 Codex 中，必须使用它：通过 `Skill` 工具以 `skill: "imagegen"` 调用，并传入已保存的 prompt 文件内容（以及输出路径和宽高比，遵循 Codex `imagegen` 自身的参数）。Codex `imagegen` 是该运行时的官方位图后端，优先于任何非原生技能（例如 `baoyu-image-gen`），除非用户明确固定了另一个 `preferred_image_backend`。
- **通过 `codex exec` 使用 Codex（`codex-imagegen`）** —— 若当前运行时没有原生 `imagegen` 技能，但 `codex` CLI 已在 `PATH` 上且 `codex login` 处于有效状态，则经由 `baoyu-image-gen --provider codex-cli` 路由（首选），或者——若 baoyu-image-gen 不可用——直接调用内置 wrapper。细节、参数与运行时发现流程见 [references/codex-imagegen.md](codex-imagegen.md) —— 仅当选中该分支时才加载该文件。
- **Cursor（`GenerateImage`）** —— 若运行时暴露了原生 `GenerateImage` 工具，说明你正运行在 Cursor 中，它与 Codex `imagegen` 一样优先于任何非原生技能。有两个硬性注意点：(a) 它没有宽高比参数 —— 需在作为 `description` 传入的 prompt 文本中明确写出目标宽高比 / 尺寸；(b) 它不接受输出目录 —— 会保存到工具管理的位置，因此生成后要把文件复制/移动到技能预期的输出路径（例如 `outputs/.../NN-xxx.png`）。参考图放在 `reference_image_paths`。
- **其他运行时原生工具** —— 若运行时暴露了不同的原生图像工具（例如 Hermes `image_generate`），按同样方式使用。
- 否则，若恰好只安装了一个非原生后端（例如 `baoyu-image-gen`），则使用它。
- 否则（存在多个非原生后端且没有运行时原生工具），向用户询问一次 —— 与其他初始问题一并批量提问。
- 若都不可用，告知用户并询问如何继续。

上述具体工具名只是示例，请在同一规则下替换为本地等价工具。

## 文章配图工作流补充

当规则解析为 `codex-imagegen` 时，参见 [references/codex-imagegen.md](codex-imagegen.md) 了解调用契约（首选的 `baoyu-image-gen --provider codex-cli` 路径、运行时 wrapper 发现、参数说明、stdout schema、批量语义）。
