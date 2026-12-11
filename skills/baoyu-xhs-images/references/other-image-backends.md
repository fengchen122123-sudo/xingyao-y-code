# 其他运行时图像后端

仅在当前运行时不是星瑶，或用户明确选择其他后端时加载本文件。后端仍须输出位图；不得用 SVG、HTML、canvas 等代码化渲染替代，也不得用程序覆盖或修补已生成图片中的文字。

## 后端选择

- **Codex（`imagegen`）** —— 先检查你可用的技能／工具清单。如果清单中列出了名为 `imagegen` 的技能，说明你正运行在 Codex 内，必须使用它：通过 `Skill` 工具以 `skill: "imagegen"` 调用，并传入已保存的 prompt 文件内容（外加输出路径与宽高比，具体参数以 Codex `imagegen` 自身的定义为准）。Codex `imagegen` 是那个运行时的官方位图后端，优先于任何非原生技能（例如 `baoyu-image-gen`），除非用户已明确固定了另一个 `preferred_image_backend`。
- **通过 `codex exec` 使用 Codex（`codex-imagegen`）** —— 若当前运行时未暴露原生 `imagegen` 技能，但 `codex` CLI 已在 `PATH` 上且已执行有效的 `codex login`，则经由 `baoyu-image-gen --provider codex-cli` 路由（首选），或者 —— 若 baoyu-image-gen 不可用 —— 直接调用随附的包装脚本。详情、参数与运行时探测流程见 [references/codex-imagegen.md](codex-imagegen.md) —— 仅当选中该分支时才加载该文件。
- **Cursor（`GenerateImage`）** —— 若运行时暴露了原生 `GenerateImage` 工具，说明你正运行在 Cursor 内，它和 Codex `imagegen` 一样优先于任何非原生技能。有两个硬性注意点：(a) 它没有宽高比参数 —— 必须在作为 `description` 传入的 prompt 文本中明确写出目标宽高比／尺寸；(b) 它不接受输出目录 —— 它会保存到工具自管的位置，因此生成后要把文件复制／移动到本技能期望的输出路径（例如 `outputs/.../NN-xxx.png`）。参考图放在 `reference_image_paths` 中。
- **其他运行时原生工具** —— 若运行时暴露了别的原生图片工具（例如 Hermes `image_generate`），同样按上述方式使用它。
- 否则，若恰好只安装了一个非原生后端（例如 `baoyu-image-gen`），就用它。
- 否则（存在多个非原生后端且没有运行时原生工具），向用户询问一次 —— 可与其他初始问题合并。
- 若一个都不可用，告知用户并询问如何继续。

上述具体工具名均为示例，请按同一规则替换为本地等价物。

## 图片卡片工作流补充

**`codex-imagegen` 调用**：当规则判定为 `codex-imagegen` 时，见 [references/codex-imagegen.md](codex-imagegen.md) 了解调用契约（首选的 `baoyu-image-gen --provider codex-cli` 路径、运行时包装脚本探测、参数说明、stdout schema、批处理语义 —— 每次调用 n=1，因此卡片批次必须每张卡片派发一次包装脚本调用；包装脚本不接受 `--sessionId`，所以链路一致性必须来自主技能第 3 步的 `--ref`）。
