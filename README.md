
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![Version 1.4.5](https://img.shields.io/badge/Version-1.4.5-green.svg)](core/version.py)

# 星瑶 (Y-code)

[English](README.en.md) | 中文

> 一个国产桌面 + 终端双形态 AI 编程助手，代号「星瑶」。支持 GUI 窗口与 TUI 控制台、多模型切换、子代理编排、计划与工作流执行、长期记忆、MCP 扩展、可插拔技能与插件、星轨自动化任务、桌面宠物，以及手机局域网远程访问。

> **使用须知**：本项目是运行在你本地设备上的 AI 编程辅助工具，自身不提供模型服务，模型需你自行配置并直接与其通信。AI 生成内容可能不准确、需你自行审查验证；软件具备文件读写与命令执行能力，请在使用前阅读下方「免责条款」——安装向导与首次启动都会提示确认。

## ✨ 功能亮点

### 对话与界面

- **终端交互界面**：基于 `prompt_toolkit` 的 Claude Code 风格输入框，支持斜杠命令、Tab 补全、`@文件` 快速挂载、多行粘贴
- **GUI 窗口版**：基于 `pywebview` + Vue 3 + TypeScript 的图形界面，与 CLI 共享同一套核心引擎
- **GUI 拖拽附件**：拖入文件即上屏占位并自动补全真实路径，PDF 等二进制文件注入路径提示供模型用工具解析
- **文件树面板**：懒加载子目录，支持手动刷新与页签激活/窗口聚焦自动刷新，展开状态可恢复；点击图片（png/jpg/gif/webp/bmp/ico/svg）可直接弹窗预览
- **GUI 面板宽度自定义**：侧栏 / 右面板分界线可拖拽调整宽度（双击恢复默认），宽度记忆到本地重启仍生效
- **9 种终端主题**：cyan / matrix / nord / cyberpunk / dracula / lava / sunset / amber / white，`/theme` 一键切换
- **终端 Markdown 渲染**：代码块语法高亮、表格、列表等富文本展示
- **思考流显示**：实时呈现模型推理过程（`<thinking>` 标签解析 + 句子边界缓冲）
- **极简界面**：无边框窗口 + 统一设计 token，会话头面包屑与工作区标签、工具执行轨道行、设置子页单列行式列表；窗口控件与全站图标统一为矢量描边
- **回合指标**：执行中实时显示瞬时输出速度，结束后显示整段任务墙钟总时长（写回该回合、保留到下一轮），悬浮可看任务总时长与模型耗时的区分
- **右侧文档页签**：PDF / Word / Excel / PPT 在面板内直接预览，可就地加批注（高亮、方框、箭头、便签等）、白块遮盖改写、删页 / 旋转 / 插页，保存生成新 PDF
- **小说工作台**：右栏「小说」页签按书看进度——章节列表点开即读即改，设定库汇总伏笔 / 角色 / 卷纲，附字数趋势、一键只读体检与全书导出
- **桌面宠物**：星瑶常驻桌面小窗，任务执行时冒气泡播报状态；支持自建宠物包换肤（设置页卡片切换，重启生效），空闲闲聊阈值与模型可配

### 模型与工具

- **多模型管理**：通过 `/models` 打开全屏模型选择器，支持 OpenAI / Anthropic / DeepSeek / 阶跃等多种协议，由自研 HTTPX 引擎（`core/llm_native_transport.py`）统一调用；预置厂商目录只带厂商信息，模型交由「拉取可用模型」按需选择——端点自动拼接、404 换拼法重试、多 Key 逐个尝试，上下文窗口 / 最大输出 / 多模态能力按各厂商字段提取，未提供时按本地规格表回填
- **副模型机制**：可配置副模型承担视觉识别、记忆压缩、子代理调用等任务，主副分工
- **94 个默认注册工具**（启用电脑操控后另附 `computer_action`，iMOM 定位插件另附 5 个专用工具）：文件读写与批量原子编辑、跨文件代码搜索与符号大纲 / 引用、命令执行与后台任务、网页抓取与免费新闻搜索、图片与视频生成、天气查询、计划编排、子代理派发与秘书跨项目检索、会话 / 模型 / 技能 / 插件 / Hook 管理、办公文档读写、小说创作工具链、电脑操控与 Windows 系统工具
- **免费网页搜索**：360 搜索优先、必应 RSS 兜底，不再依赖第三方包（超时也只降速不失效）
- **工具结果缓存**：只读工具的相同搜索 / 读取走进程内缓存，节省 token 与时间

### 核心内核（Harness）

- **固定主代理内核**：严格状态机（Turn 8 态 / Step 10 态），非法状态转移显式失败；内核非插件化、不可动态替换
- **SQLite Journal**：owner 租约 + 心跳防多进程冲突，事件序列单调分配，消息与事件同事务原子提交
- **崩溃恢复**：未完成回合仅标记为 `interrupted`，绝不自动重放模型请求、命令或文件写入等副作用
- **请求指纹**：对最终 Provider 请求生成不可变指纹，配合 byte-golden 回归防止缓存漂移
- **工具管线**：同签名重复调用抑制（RepeatCallGuard），相邻只读工具并发批量执行
- **断点续跑判定**：被中断的回合按判定表决定从哪一步接续，工具事件以脱敏事实写入 journal 作为依据（只记事件与回放标记，不新增状态迁移）
- **上下文缓存**：稳定前缀（跨轮不变内容全部并进系统提示词）+ 四级水位线（省略 / 折叠 / 摘要），插入式压缩复用主请求字节完成，长会话缓存命中率不随轮次崩跌

### 高级编排

- **子代理系统**：5 种内置类型（explore / implement / test / review / general）+ 自定义子代理，支持依赖感知并行调度与嵌套（最深 3 层）
- **计划执行模式**：多步任务（拆解后子任务超过 3 条）先用 `plan_write` 建立可执行计划，按依赖图逐项派发子代理，支持暂停 / 恢复 / 重试 / 取消
- **后台任务管理**：长周期命令后台执行，`/tasks` 查看状态、`/tasks tail` 看日志、`/tasks kill` 终结
- **权限系统**：五种模式（confirm 变更前确认 / accept_edits 自动编辑 / auto_decision 自动决策 / plan 计划模式 / full 完全访问），沙盒控制工作目录访问边界
- **星轨自动化任务**：把一段提示词绑定到定时 / 周期 / 启动 / 延时一次性触发器，到点自动向指定会话发起完整回合；可选用「每次新建会话」或「沿用固定会话」，错过触发默认补跑；无人值守权限只支持确认与自动编辑两档
- **工作流编排**：`.dwf.ts` 脚本按阶段声明子代理、命令与汇报，保存后自动生成同名技能，`/workflow` 或 `workflow_run` 执行；每步事件实时可见
- **秘书派活台账**：每次派活落一条记录（排队 / 执行中 / 完成 / 失败 / 取消 / 依赖未满足），回合结束回写结果摘要并通知发起会话，最多一批 8 条、可声明批次内依赖
- **任务决策钩子**：循环止损、子代理验收等控制点可接入 JEV 决策模型，支持按场景开关、阈值与失败回落配置

### 记忆与上下文

- **SQLite 会话记忆**：多会话切换；撤销不改写历史，聊天完整保留
- **按回合撤销**：每个回合的受控文件修改持久化快照，`/undo` 整轮预检后一键撤销；冲突零写入、崩溃可恢复，模型通过上下文得知文件结果已失效
- **长期记忆系统**：四类记忆（user / feedback / project / reference）+ 每日日志 + Dream 整理线程，支持「记住 XXX」指令
- **智能记忆压缩**：四级水位线——历史 token 占窗口 60% 先做工具结果移除 / 折叠，80% 升级省略，95% 触发模型摘要；空闲 240 秒另跑本地水位维护与预压缩，触发判断优先用上一轮真实 API 用量基线
- **会话导出**：`/share` 一键导出为 Markdown / HTML / JSON
- **项目画像**：按项目目录记录技术栈 / 架构决策 / 硬约束 / 踩坑记录 / 偏好，每轮对话自动注入当前项目那几节；写入只落星瑶自己的记忆目录
- **自我演化**：回合结束后静默学习，逐步形成用户档案与自我认知，设置页可查看或关闭
- **摘要回溯**：每次压缩归档一代摘要，`recall_history` 可按边界回查被压缩掉的原始消息，细节不必靠猜

### 扩展生态

- **技能系统（Skills）**：扫描 `SKILL.md` 并动态注入系统提示词，支持项目级与用户级
- **插件系统（Plugins）**：进程内插件扩展工具能力，零核心侵入，单插件异常不影响启动；内置 6 个插件，支持用户级插件热加载
- **MCP 客户端**：全屏 CLI 配置器 + 10+ 预设模板（飞书 / 高德 / B 站 / SQLite / Postgres 等），AI 可自配置 MCP
- **Git Worktree**：`/worktree` 管理多分支并行工作区
- **Git 工作台**：GUI「源代码管理」页签 + CLI `/git` 命令（状态/Diff/暂存/提交/分支/同步/Stash/历史/冲突），支持外部变化自动刷新、仓库信任确认与高风险操作二次确认；AI 在对话中的 Git 操作仍走原有权限流程
- **技能 / 插件可删除**：页面行尾垃圾桶二次确认后物理删除目录；内置源与内置插件拒绝删除，符号链接与越界路径一律拒绝（手机远程接口同步封禁）
- **内置技能与插件**：仓库自带 15 个技能包（宝玉系列公众号 / 小红书配图、提示词扩写与优化、公众号排版、讲解视频、办公文档、插件开发等）与 6 个插件（混元生图、基元律动生图 / 生视频、办公文档、小说工作台、Windows 系统工具）
- **GUI 主题系统**：内置皮肤 + 自定义主题，可复制 / 重命名 / 导入导出 ZIP、读取主题内图片资源
- **手机远程访问**：中转服务把桌面会话接到局域网 / 外网，手机浏览器打开完整桌面界面（设备注册 + 独立令牌），事件广播异步化，手机断网不阻塞桌面

## 🚀 快速开始

### 1. 克隆仓库

```bash
git clone https://github.com/fengchen122123-sudo/xingyao-y-code.git
cd xingyao-y-code
```

### 2. 创建虚拟环境并安装依赖

```bash
python -m venv venv

# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -e .
```

> 会自动安装全部运行依赖：`rich`、`prompt_toolkit`、`pyfiglet`、`ddgs`、`mcp`、`psutil`、`pillow`。

### 3. 配置 API 密钥

**⚠️ 安全提醒：仓库内不会提交真实密钥。**

推荐方式：启动后在 GUI 模型页「添加厂商」（或 CLI `/models`）从预置厂商目录选择厂商并填写 API Key，无需手动编辑文件。

也可手动复制示例配置后编辑：

```bash
cp config.example.json config.json
```

编辑 `config.json`，填入你的真实 API 密钥：

```json
{
  "active_model_id": "model_1",
  "providers": [
    {
      "id": "provider_1",
      "name": "Agnes AI",
      "base_url": "https://apihub.agnes-ai.cn/v1",
      "api_key": "sk-your-real-api-key-here",
      "protocol": "openai",
      "models": [
        {
          "id": "model_1",
          "name": "agnes-3.0-flash",
          "litellm_model": "openai/agnes-3.0-flash",
          "context_window": 512000,
          "supports_vision": true,
          "supports_function_calling": true,
          "max_tokens": 65535
        },
        {
          "id": "model_2",
          "name": "agnes-2.5-flash",
          "litellm_model": "openai/agnes-2.5-flash",
          "context_window": 128000,
          "supports_vision": true
        }
      ]
    }
  ]
}
```

### 4.（可选）接入飞书：在飞书里和星瑶对话

配好后在飞书里给机器人发一句话即可驱动一轮任务；执行完成卡、权限审批卡、提问卡、
待拍板收件箱、卡住提醒与指令集都在飞书闭环。

**飞书侧（一次性，三步）**

1. 在[飞书开放平台](https://open.feishu.cn/)建一个**企业自建应用**，拿到 App ID 与 App Secret。
2. 给应用开通权限：`im:message`（读消息）、`im:message:send_as_bot`（发消息）；
   需要在群里 @ 机器人时再加 `im:message.group_at_msg`。
3. 在「事件与回调」里把订阅方式切到**使用长连接接收事件**，然后**两块都要加**：
   - **事件订阅**：`im.message.receive_v1`（收消息）
   - **回调 / 卡片回调**：`card.action.trigger`（卡片按钮回传）

   > 第二块最容易漏。只配事件不配回调时，消息能收到、机器人也能回话，但卡片上的
   > 按钮（批准 / 拒绝 / 面板 / 翻页）点了没有任何反应。改完订阅记得**重新发布版本**。

> 长连接由星瑶主动连飞书，**不需要公网 IP、也不需要内网穿透**，更不用配回调地址与校验密钥。

**星瑶侧**：打开 GUI → **设置 → 飞书集成**，填入 App ID / App Secret，
可选填「审批白名单」（open_id 列表）与「固定推送会话 ID」，点「测试连接」校验后保存即生效。

- **审批白名单**决定谁能在飞书点「批准 / 拒绝」。留空时飞书侧**不可审批**（卡片只做提醒，
  仍需回桌面端处理）——这是有意的 fail-closed 设计。
  **不知道自己的 open_id？** 在飞书里给机器人发 `/whoami`，它会回你的 open_id，复制进白名单即可
  （open_id 按应用区分，必须用星瑶看到的这个值）。
- 设置页内置飞书侧**六步配置说明**与**配置检查清单**；连不上时先看说明里的排查顺序
  （事件订阅是否选了长连接、应用是否已发布、权限是否已开通）。
- 也可以手改 `config.json`：`feishu_enabled` / `feishu_app_id` / `feishu_app_secret` /
  `feishu_approvers` / `feishu_notify_chat_id`；密钥建议在界面里填（会自动加密存储）。
- 默认关闭；关闭或未配置时星瑶行为与未接入前完全一致。
- 在飞书里发 `/help` 看全部指令（`/panel` `/status` `/new` `/list` `/switch` `/model` `/inbox` `/stop`）。

### 5. 启动星瑶

```bash
# CLI 控制台版（推荐）
python main.py

# 或安装后使用命令
ycode
```

### 6.（可选）启动 GUI 窗口版

GUI 模式基于 `pywebview` + Vue 3 前端。前端构建产物 `frontend/dist/` 不随仓库提交，首次使用需先构建：

```bash
pip install pywebview

cd frontend
npm install
npm run build
cd ..

python gui_main.py
```

> 前端开发调试时也可改为在 `frontend/` 下运行 `npm run dev`（Vite 开发服务器，端口 5173），`gui_main.py` 会优先加载它。两者都不可用时 GUI 无法启动，CLI 模式不受影响。

### 7.（可选）构建 Windows 安装包

```bash
# 完整构建（GUI 主安装包 + 可选 CLI 组件）
venv\Scripts\python build_release.py

# 仅构建 CLI 相关产物
venv\Scripts\python build_release.py --cli-only

# 跳过前端构建（复用现有 frontend/dist）
venv\Scripts\python build_release.py --skip-frontend

# 强制重新构建前端
venv\Scripts\python build_release.py --rebuild-frontend

# 只重建两个 Inno Setup 安装包（复用现有 dist/ycode 载荷）
venv\Scripts\python build_release.py --setup-only
```

产出物位于 `dist/` 下：`Y-code.exe`（GUI）、`ycode.exe`（CLI）、`XingYaoCode-{版本}.exe`（主安装包，Inno Setup 6 构建且文件名自动带版本号）与 `Y-code-cli-{版本}.exe`（CLI 独立安装包）。详见 [docs/BUILD.md](docs/BUILD.md)。

## 📦 安装与卸载（Windows）

发布产物使用 **Inno Setup 6**（`lzma2/max` 固实压缩）构建，提供高 DPI 自适应的现代标准 Windows 安装向导。

### 安装向导（`XingYaoCode-{版本}.exe`）

- **安装范围选择**：

| 选项 | 安装位置 | 权限 | 卸载注册表 | PATH | 快捷方式 |
|------|---------|------|-----------|------|---------|
| 仅为我安装（推荐） | `%LOCALAPPDATA%\Programs\Y-code` | 无需管理员 | HKCU | 用户 PATH | 个人桌面与开始菜单 |
| 为所有人安装 | `%ProgramFiles%\Y-code` | 需管理员（自动 UAC 提权） | HKLM | 系统 PATH | 公共桌面与开始菜单 |

- **可选任务**：安装命令行版（`ycode` 命令）、创建桌面快捷方式；开始菜单入口始终创建
- **升级兼容**：安装/卸载前自动温和关闭正在运行的 `Y-code` / `ycode` 进程；安装后原子播种干净的 `~/.ycode/config.json`（不覆盖已有配置），并自动清理旧版 tkinter 安装器遗留的快捷方式与卸载注册表项

### 卸载

从「Windows 设置 → 应用 → 已安装的应用 → 星瑶Code」（或开始菜单「卸载 星瑶Code」）发起标准卸载：

- 按安装清单完整删除程序文件、快捷方式及本安装器写入的 `PATH` 注册表项
- 默认保留 `~/.ycode` 用户配置与历史会话，重装后可继续使用

## ⌨️ 斜杠命令（CLI）

在 CLI 输入框中输入以下命令（支持 Tab 补全）。桌面版（GUI）只提供按钮无法替代的 13 条命令，见下方《桌面版斜杠命令》。

### 会话与历史

| 命令 | 说明 |
|------|------|
| `/help` | 查看所有命令帮助 |
| `/session` | 打开全屏会话管理器（回车切换，Del 删除，R/F2 改名） |
| `/session all` | 列出所有目录下的历史会话 |
| `/session rename <新名称>` | 重命名当前会话 |
| `/session delete <名称>` | 物理删除指定会话 |
| `/new` | 创建并切换到全新会话 |
| `/undo` | 按回合撤销文件修改（`list` / `preview` / `status` / `recover <操作ID>`；默认确认 N） |
| `/checkpoint` | 检查点管理（`list` 查看 / `restore <turn_id>` 整轮回滚） |
| `/share [md\|html\|json]` | 导出当前会话（默认 md） |

### 模型与外观

| 命令 | 说明 |
|------|------|
| `/models` | 打开全屏模型管理器 |
| `/effort` | 切换当前模型推理强度（low / high / max / default） |
| `/usage [日期 [截止日期]]` | Token 用量统计（按模型：今日 / 近7天 / 近30天，支持指定日期或区间） |
| `/theme [主题名]` | 列出 / 切换终端配色主题（9 种） |

### 工具与扩展

| 命令 | 说明 |
|------|------|
| `/skills` | 打开技能选择器（空格勾选） |
| `/skills list` | 终端列出所有技能及启用状态 |
| `/skills enable <短ID>` | 启用指定技能 |
| `/skills disable <短ID>` | 禁用指定技能 |
| `/<短ID> [提问内容]` | 主动且强制调用指定技能执行任务 |
| `/plugins` | 查看已安装的进程内插件 |
| `/plugins enable\|disable <name>` / `reload` | 启用 / 禁用指定插件，重新扫描插件目录 |
| `/mcp` | MCP 服务管理（open / status / tools / enable / disable / reconnect / edit） |

### 任务与计划

| 命令 | 说明 |
|------|------|
| `/tasks` | 查看后台任务列表 |
| `/tasks tail <ID>` | 查看任务日志输出 |
| `/tasks kill <ID>` | 终结指定后台任务 |
| `/plan` | 查看当前任务计划与逐项状态 |
| `/plan pause` / `resume` / `cancel` | 暂停 / 恢复 / 取消计划 |
| `/plan retry <ID>` | 重试指定计划项 |
| `/worktree [list\|create\|remove\|prune]` | Git worktree 管理 |

### 记忆与绘制

| 命令 | 说明 |
|------|------|
| `/remember` | 手动追加一条规则 / 偏好 / 事实到记忆日志 |
| `/dream` | 后台触发梦境总结，提炼归纳记忆日志 |
| `/memory` | 查阅长期记忆索引（MEMORY.md）内容 |
| `/compress [force]` | 手动触发会话记忆压缩（force 强制保留更少条） |
| `/diagram open <序号>\|list` | 在浏览器打开 / 列出导出的 Mermaid 流程图网页 |

### 系统控制

| 命令 | 说明 |
|------|------|
| `/permission <confirm\|accept_edits\|auto_decision\|plan\|full>` | 切换权限级别 |
| `/sandbox <on\|off>` | 沙盒开关（on=允许访问工作目录外文件） |
| `/turns <10-1000>` | 设置单任务最大模型轮次（默认 100） |
| `/clear` | 清屏 |
| `/exit` | 退出程序 |

> 工具执行反馈默认采用精简进度模式：CLI 与 GUI 会合并连续读取和搜索；
> 命令、文件修改、子代理和失败操作单独留痕；普通工具失败会返回模型继续分析，
> 不会被静默隐藏。GUI 可展开完整工具结果和对应文件 Diff。

> 已启用的技能会自动作为 `/<skill_short_id>` 命令加入补全菜单。

### 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Enter` | 发送消息 |
| `Alt + Enter` | 输入框内换行 |
| `Ctrl + C` | 清空输入框 |
| `Ctrl + D` | 退出程序 |
| `Tab` | 命令 / 文件名补全 |

## 🖥️ 桌面版斜杠命令

桌面版不为 GUI 已有按钮的功能做命令（模型切换、主题、权限、会话管理等都走界面），只保留需要自由文本参数、按钮表达不了的 13 条。输入框输入 `/` 会弹出候选；未命中命令表的 `/` 开头文本按普通消息发送，例如 `/usr/bin 是什么` 不会被当成命令。

| 命令 | 说明 |
|------|------|
| `/goal <目标> [--check 命令] [--rounds N]` | 目标模式：自主迭代直到达成。`/goal status` 查看、`/goal stop` 停止、`/goal resume` 恢复 |
| `/agent <类型> <任务>` | 派一个子代理执行任务 |
| `/skill <名称> [要求]` | 查询已启用技能并直接把技能正文注入本轮任务 |
| `/remember <内容>` | 追加一条规则或偏好到长期记忆 |
| `/forget <关键词>` | 统计当日日志与 MEMORY.md 中命中的行并给样例；确认后执行 `/forget --yes <关键词>` 真实删除，范围仅限这两处 |
| `/fix <报错>` | 定位根因并修复，改完跑验证 |
| `/review [范围]` | 代码审查 |
| `/init` | 扫描项目生成 AGENTS.md |
| `/test [目标]` | 运行测试、失败修复、重跑 |
| `/explain <文件:行>` | 解释指定代码 |
| `/compact [保留指令]` | 后台触发会话压缩，压缩进度会以提示卡片回显 |
| `/commit [说明]` | 暂存全部改动并显示待提交文件；确认后执行 `/commit --yes [说明]` 完成提交，不传说明时自动生成「更新 N 个文件」 |
| `/workflow <名称> [JSON参数]` | 运行工作流 |

`/goal` 的完成判定按优先级三档：给了 `--check` 时以命令退出码判定（可信）；没给时由模型在回复末尾输出 `<goal-status>achieved</goal-status>` 自评，需要人工确认；达到 `--rounds` 上限仍未达成则转为「已达上限」并输出各轮摘要。目标状态落盘后可跨会话恢复，`/goal stop` 会同时中断当前回合。

`/agent` 与 `/workflow` 目前仍以提示词方式交由模型调用对应工具，不是直接调用：命令本身不启动子代理、也不执行工作流，只把类型、名称与参数写进本轮提示词，由模型据此调用对应工具。

## 🛠️ 内置工具

Y-code 默认注册 94 个工具（开启电脑操控后另附 `computer_action`，不含 iMOM 项目定位插件栈的 5 个专用工具），按用途分为九组：

### 文件与代码（只读）

| 工具 | 功能 |
|------|------|
| `read_file` | 读取文件（支持 offset/limit/行号显示/压缩；大文件自动截断） |
| `list_directory` | 列出目录内容（支持 depth=2..4 目录树） |
| `glob_files` | 按 glob 模式查找文件 |
| `search_code` | 跨文件代码搜索（基于 ripgrep，坏正则自动降级字面量） |
| `get_outline` | 提取源码文件结构大纲（类 / 函数签名与行号区间） |
| `find_definition` | 查找符号定义位置（Python/JS/TS/Go/Rust/Java/C/C++/C#） |
| `find_references` | 跨文件查找符号全部引用（整词边界，改签名前评估影响面） |
| `tool_result_read` | 按句柄取回被折叠（snip/elide）的工具结果原文 |

### 文件变更与命令

| 工具 | 功能 |
|------|------|
| `write_file` | 创建新文件或完整重写小文件（拒绝覆盖 >500 行的已有文件） |
| `edit_file` | 局部修改已有文件（字符串匹配 / 行号两条路径，含相似度兜底） |
| `multi_edit` | 同一文件原子性批量修改（单次加锁、单次写盘，任一失败整批回滚） |
| `execute_command` | 执行本地命令（默认 30s 超时，支持后台执行与子进程环境保护） |
| `undo_turn` | 撤销某回合的全部受控文件修改（先预检，被外部改动过则整轮拒绝） |

### 网络与媒体

| 工具 | 功能 |
|------|------|
| `fetch_url` | 获取网页或 JSON（含 SSRF 防护） |
| `fetch_image` | 把网页图片安全下载到本地（仅 http/https、png/jpg/gif/webp 白名单，10MB 上限） |
| `search_news` | 联网新闻 / 网页搜索（360 优先、必应 RSS 兜底） |
| `get_weather` | 查询城市实时天气 |
| `hunyuan_generate_image` | 腾讯混元文生图（多种尺寸、支持垫图与自定义水印） |
| `tokenrhythm_generate_image` | 基元律动文生图：qwen-image-2.0 / wan2.7-image，一次 1~4 张 |
| `tokenrhythm_edit_image` | 基元律动图生图：上传 1 张原图 + 文字指令改图 |
| `tokenrhythm_generate_video` | 基元律动文生 / 图生视频：2~30 秒，480P / 720P / 1080P，按秒计费 |

> 基元律动三件套需在插件页启用 `tokenrhythm_image` / `tokenrhythm_video` 插件并配置对应提供商 Key，默认关闭。

### 会话与记忆

| 工具 | 功能 |
|------|------|
| `session_manage` | 会话运维（列出 / 新建 / 改名 / 删除 / 归档 / 迁移目录 / 清空 / 压缩 / 检查点 / 撤销记录） |
| `session_export` | 把指定会话导出为 md / html / json |
| `search_sessions` | 跨会话全文检索历史消息（含已压缩归档的早期消息） |
| `search_conversations` | 按会话名 / 内容检索会话 |
| `recall_history` | 回溯当前会话更早被压缩归档的原始消息 |
| `read_project_profile` | 读取项目画像（技术栈 / 架构决策 / 硬约束 / 踩坑 / 偏好 / 任务流水） |
| `remember_decision` | 把一条项目级结论写进项目画像指定分节 |

### 计划与派发

| 工具 | 功能 |
|------|------|
| `ask_user` | 向用户提出澄清问题（1-3 个选项） |
| `plan_write` / `plan_read` / `plan_update` | 建立、读取、更新任务计划 |
| `plan_retry` | 重置失败项为 pending 后重新派发 |
| `plan_finish` | 完成主 Agent 接管的计划项（并真实执行验证命令） |
| `plan_resume_takeover` | 恢复因超时移交主 Agent 的计划项 |
| `run_subagent` | 启动辅助 Agent（5 种内置类型 + 自定义子代理） |
| `manage_task` | 查看 / 等待 / 终止后台任务与后台子代理 |
| `dispatch_task` / `dispatch_batch` | 秘书派活（单条 / 批量，支持批次内依赖） |
| `list_dispatches` / `get_dispatch_result` | 查看派活台账与结果 |
| `list_projects` / `list_sessions` / `read_session` | 秘书跨项目浏览历史会话与分页回读对话 |
| `manage_memory` | 秘书跨项目个人长期记忆读写（仅限 `~/.ycode/memory/`） |
| `open_session` | 打开（切换）指定会话 |
| `create_project` | 在指定目录创建项目（含 AGENTS.md 等脚手架） |

### 工作流与自动化

| 工具 | 功能 |
|------|------|
| `workflow_list` / `workflow_save` / `workflow_run` / `workflow_finish` | 工作流的查看、保存、执行与收尾回写 |
| `automation_list` / `automation_create` / `automation_update` / `automation_delete` / `automation_run_now` | 星轨自动化任务管理（定时 / 周期 / 启动 / 一次性触发器） |

### 管理与运维

| 工具 | 功能 |
|------|------|
| `model_manage` | 提供商 / 模型增删改、激活切换、思考档位、真实连通性测试、拉取厂商模型列表 |
| `skill_manage` | 技能列表、启用 / 停用、重新扫描、恢复内置版本 |
| `plugin_manage` | 插件列表、启用 / 停用、插件设置页动作 |
| `hook_manage` | Hook 列表、新增 / 编辑 / 删除 / 停用（不含信任授权） |
| `usage_stats` | Token 用量统计（1 / 7 / 30 / 365 天，按模型与缓存命中率） |
| `update_manage` | 自更新检查、下载、安装与缓存清理 |
| `system_settings` | 非安全设置项读写（默认解释器、轮次上限、搜索排除目录、AI 输出目录） |
| `doctor_run` | 聚合自检（环境 / 配置 / 凭据 / 数据库 / MCP / 模型端点） |
| `diagram_manage` | Mermaid 图表导出本地 HTML、列出与打开 |
| `theme_manage` | 界面主题查看、切换、复制、导入导出 |
| `persona_manage` | 人设（智能体名称、正文、称呼）读写 |
| `decision_manage` | JEV 决策模型配置、探针与四个业务场景开关 |
| `feishu_manage` | 飞书通道配置、凭据校验与连接状态 |
| `lan_manage` | 局域网手机远程服务状态、启停 |
| `mcp_add_server` / `mcp_remove_server` / `mcp_set_enabled` / `mcp_list_servers` | MCP server 增删、启停与列表（API Key 掩码） |

### 电脑操控与系统（仅 Windows 部分）

| 工具 | 功能 |
|------|------|
| `computer_control` | 电脑操控运行控制（状态 / 暂停 / 恢复 / 紧急停止 / 浏览器选项） |
| `computer_action` | 浏览器或桌面单步动作与观察（元素引用优先，支持 sequence 打包与条件等待；电脑操控开启后才注册） |
| `browser_pane` | GUI 内嵌浏览器面板打开 / 导航 / 前后退 / 状态 |
| `browser_set_viewport` | 设置项目浏览器分辨率（移动页 375×667，桌面页 1440×900） |
| `screenshot_capture` | 截屏（全屏 / 指定区域）保存为本地文件 |
| `clipboard_image` | 读取剪贴板图片并落盘 |
| `pty_manage` | 常驻 shell 伪终端（保持 cwd / REPL 交互） |
| `windows_process_list` / `windows_process_kill` | 列进程 / 结束进程（内置系统进程保护） |
| `windows_clipboard_get` / `windows_clipboard_set` | 读 / 写剪贴板文本 |
| `windows_registry` | 只读注册表（项与值查询，不提供写入） |
| `windows_notify` | 弹 Windows 系统提示框 |

### 办公与小说

| 工具 | 功能 |
|------|------|
| `office_read` | 读取 xlsx / xlsm / docx / pptx / pdf 内容并转结构化 Markdown |
| `office_write` | 按统一规范生成 Excel（表头样式、斑马纹、冻结首行、自动筛选、打印排版） |
| `novel_init` | 初始化小说项目（目录树、项目标记、7 个写作子 Agent 与参考资料） |
| `novel_status` | 小说项目进度（已写章数、总字数、今日字数、下一章、伏笔数） |
| `novel_outline` | 按单元 / 作用域读取卷纲片段（排纲档 / 写作档 / 目录） |
| `novel_track` | 提交逐章追踪事务（伏笔、角色状态、时间线、上下文渲染） |
| `novel_wordcount` | 按统一口径统计正文可见字数 |
| `novel_audit` | 小说项目确定性体检（追踪断链、伏笔超期、字数不足、细纲缺口、AI 痕迹） |

> 内置「iMOM 智能制造系统定位」插件另行提供 `imom_register_project` / `imom_list_projects` /
> `imom_use_project` / `imom_build_index` / `imom_locate` 五个工具，用于 iMOM/MES 项目代码的
> 页面→Controller→SqlMapping 四层定位，适合在 iMOM 相关项目中使用。

## 🧠 子代理与计划系统

### 子代理（Subagent）

通过 `run_subagent` 工具启动辅助 Agent，支持 6 种内置类型：

| 类型 | 用途 | 默认超时 |
|------|------|---------|
| `explore` | 只读探索代码与文件，没有命令 | 300s |
| `operate` | 本机命令、技能脚本、内网取证，不改代码 | 900s |
| `implement` | 改代码 | 900s |
| `test` | 跑测试与定位失败 | 900s |
| `review` | 只读评审，不执行命令 | 420s |
| `general` | 综合任务，工具面最全（含 MCP） | 900s |

需要本机命令、技能脚本或内网接口时用 `operate`。`explore` 做不了这些，也不要把本机缓存当成实时数据。计划项没指定类型时，`stage=plan` 派 `operate`，`stage=build` 派 `implement`，`stage=review` 派 `review`；计划内确实需要 `general` 的全部工具（含 MCP）时传 `force_general=true`。子代理始终沿用主会话当前的权限档位（`plan` 阶段默认派 `operate`，不含写文件工具）。

**自定义子代理**：在 `~/.ycode/agents/*.md`（用户级）或 `<cwd>/.ycode/agents/*.md`（项目级）创建 Markdown 文件，含 frontmatter 字段：`name` / `description` / `when_to_use` / `base_type` / `model` / `allowed_tools`。

**特性**：
- 嵌套深度硬限制 3 层，防止无限递归
- 互不依赖的子任务一次性并行派发
- 失败 / 超时 / 取消时主 Agent 用自己的工具兜底
- 同一子任务最多重试 1 次

### 计划模式（Plan Mode）

多步任务（拆解后子任务超过 3 条）先用 `plan_write` 建立可执行计划：

1. `plan_write` 建立计划（含依赖图、阶段、验证方式）
2. 主 Agent 通用工具被限制，只能用 `run_subagent` / `ask_user` / `plan_read` / `plan_retry` / `plan_update`
3. 按依赖顺序对每个执行项 `run_subagent` 派发
4. 失败先 `plan_retry` 重置再重新派发，同一项失败 2 次必须先分析根因
5. 只有子代理真实返回成功且无工具失败才能标 `completed`

**计划项字段**：`id` / `subject` / `status` / `depends_on` / `owner` / `files` / `verification` / `stage`（plan/build/review）/ `kind`（execution/input_preparation）

## 🔒 权限与安全

### 五种权限模式

| 模式 | 说明 |
|------|------|
| `confirm`（默认） | 查询自动放行；任何修改、删除或执行类变更都先询问 |
| `accept_edits` | 查询与普通编辑、构建自动放行；删除、依赖安装、进程终止、Git 提交/推送及其他敏感操作仍询问 |
| `auto_decision` | 需要确认的操作与澄清提问交由决策模型（JEV）自动裁决；未启用或需本人拍板时自动回退人工确认 |
| `plan` | 只允许读取、只读查询、计划元数据与用户澄清；直接拒绝修改和删除，不弹授权绕过 |
| `full` | 沙盒内所有非灾难性操作自动放行；沙盒外是否询问由沙盒开关决定 |

### 沙盒模式

`/sandbox off`（默认）：访问当前工作目录外需要确认；`/sandbox on`：非凭据路径的沙盒外访问自动放行。沙盒确认支持“允许本次”“拒绝”“本任务内放行沙盒外访问”。任务授权绑定任务 ID，切换界面不会失效，并行任务互不共享；删除任务或重启应用后清除。

### 项目白名单

CLI 与 GUI 共用 `permissions.json` 中的项目白名单。设置页可手动新增、逐条删除或清空；CLI 使用：

```text
/whitelist list
/whitelist add command git status
/whitelist remove command git status
/whitelist add write path/to/file.txt
/whitelist remove write path/to/file.txt
/whitelist clear confirm
```

命令规则按 token 前缀匹配，文件规则只匹配规范化后的精确路径，不递归授权目录。普通权限询问可选择“允许本次”“拒绝”“本任务同类操作放行”或“加入项目白名单”。项目白名单不能越过沙盒边界、计划模式和灾难命令拒绝规则。

### 安全措施
- 灾难性命令硬拒绝（`rm -rf /`、fork bomb、覆写磁盘、`mkfs`、`format` 等），任何模式、授权或白名单均不能放行
- `fetch_url` 内置 SSRF 防护（默认拦截云元数据接口，严格模式开启全 IP 校验）
- 路径穿越防护（任务 ID 格式限制、记忆文件名校验）
- 配置文件原子写 + `.bak` 备份 + 自愈

## 📝 记忆系统

### 短期记忆
- **SQLite 持久化**：聊天记录按会话隔离存储
- **按回合撤销**：回合内 write/edit/download 的原始字节在写入前快照到内容寻址仓库；`/undo` 预检（指纹冲突零写入）→ 一次性令牌 → 逐文件原子恢复；中断事务冻结影响路径并支持继续/取消恢复
- **会话级检查点**：每轮对话前自动创建持久化检查点，`/checkpoint restore <turn_id>` 整轮回滚

### 长期记忆（`~/.ycode/memory/`）

四类记忆，参考 Claude 的 memory 模式：

| 类型 | 用途 |
|------|------|
| `user` | 用户角色、目标、偏好 |
| `feedback` | 用户给出的指导 / 纠正 |
| `project` | 进行中的工作、决策、事件 |
| `reference` | 外部系统资源指针 |

**两种保存方式**：
- Option A：`<memory>...</memory>` 标签（快速笔记，自动提取到每日日志）
- Option B：直接写 `.md` 文件（含 frontmatter）

**Dream 整理**：后台归纳整理线程，收集最近日志 + MEMORY.md 索引，用大模型生成整理策略，更新分类记忆文件。

### 记忆压缩
- 四级水位线：占窗口 60% 移除 / 折叠工具结果 → 80% 升级为省略 → 95% 触发模型摘要（LLM 压缩）
- 插入式压缩：复用会话最后一次主请求的字节，在尾部追加压缩指令；快照缺失或路由不支持时静默回退分段路径
- 空闲维护：用户空闲 240 秒（`memory_compression.idle_maintenance_seconds`，0 关闭）后跑本地水位维护与预压缩
- 工具结果预截断（超长结果保留开头 + 末尾 + 占位符）；每条消息字节最多被改写两次且改写后永久冻结，保缓存前缀稳定
- token 估算优先 tiktoken（cl100k_base），失败按字符数近似

## 🔌 MCP 集成

### MCP 客户端
- 配置文件：`~/.ycode/mcp.json`
- 惰性连接：首次使用时才启动，独立 asyncio 事件循环在 daemon 线程
- 超时保护：连接 10s、调用工具 60s

### 全屏 CLI 配置器
`/mcp` 打开配置器，内置 10+ 预设模板，用户选中后按提示输入字段即可，无需手动编辑 JSON：

- **国内官方**：高德地图、飞书、微信公众号
- **社区**：B 站搜索
- **数据库**：SQLite、PostgreSQL
- **网页抓取 / 搜索**：Firecrawl、Wigolo
- **通用工具**：Sequential Thinking、Filesystem

### AI 自配置
通过 `mcp_add_server` / `mcp_remove_server` / `mcp_set_enabled` / `mcp_list_servers` 四个工具，AI 能帮用户配置 MCP，env 中 API Key 会掩码处理。

## 🎨 技能与插件

### 技能系统（Skills）
基于 `SKILL.md` 文件，注入系统提示词，影响 LLM 行为。

**扫描目录**（按优先级）：
1. 用户级：`~/.ycode/skills/`
2. 兼容全局：`~/.agents/skills/`（仅已存在时扫描）
3. 项目级：通过 `config.json` 的 `skill_search_paths` 显式配置

**内置技能随安装包发布**：安装包内置的 `skills/` 会在首次启动时释放到 `~/.ycode/skills/`
并默认启用；**已释放且内容未被用户改动过的内置技能，会随新版本自动升级**；
用户改动过的一律保留，用户主动删除的也不会复活。

**删除**：技能页行尾垃圾桶二次确认后物理删除技能目录，同时从激活列表移除并清指纹缓存；
安装包内的内置技能源拒绝删除，符号链接与越界路径一并拒绝。

**技能文件格式**：
```markdown
---
name: my-skill
description: 一个示例技能
---

这里是技能的详细说明，会被注入到系统提示词中。
```

### 插件系统（Plugins）
基于 `plugin.py` 代码，注册新工具，扩展工具能力。

**目录结构**：
```
plugins/<plugin_name>/          # 内置插件（随仓库发布）
  plugin.json                    # {"name","version","description","entry","enabled"}
  plugin.py                      # 必须暴露 register(registry) 函数
~/.ycode/plugins/<plugin_name>/  # 用户级插件（同名覆盖内置）
```

**特性**：
- 加载器由 `core/tool_registry.py:build_default_registry()` 末尾自动调用
- 运行中新安装的插件即时可见（增量扫盘热加载，无需重启）
- 单插件异常只记录日志并跳过，绝不影响 ycode 启动
- 插件工具通过 `ToolSpec` 元数据自动获得权限拦截、schema 参数过滤与结果截断
- `/plugins` 命令查看已安装插件

**已内置 / 随附插件**：

| 插件 | 位置 | 功能 |
|------|------|------|
| 混元文生图 | 仓库 `plugins/hunyuan_image/` | 腾讯混元文本生图，数据随包编译进 PYZ；Key 仅从环境变量 `HUNYUAN_API_KEY` 读取，代码中不存储 Key，未配置时工具明确报错 |
| 基元律动生图 / 生视频 | 仓库 `plugins/tokenrhythm_image/`、`plugins/tokenrhythm_video/` | 文生图（qwen-image-2.0 / wan2.7-image）、整图改图、文生 / 图生视频（wan3.0-video，按秒计费）；需在插件页启用并配置对应提供商 Key，默认关闭 |
| 办公文档 | 仓库 `plugins/office/` | `office_read` / `office_write`：读取 xlsx / docx / pptx / pdf，生成带统一排版的 Excel |
| 小说工作台 | 仓库 `plugins/novel_workspace/` | `novel_init` / `status` / `outline` / `track` / `wordcount` / `audit` 六个工具 |
| Windows 系统工具 | 仓库 `plugins/windows_tools/` | 列进程 / 结束进程、读 / 写剪贴板文本、只读注册表、弹系统通知（仅 Windows） |
| iMOM 定位器 | `~/.ycode/plugins/imom_locator/`（用户级） | iMOM/MES 多项目代码定位：动态发现 publish、系统识别、页面索引构建与毫秒级定位 |

> 用户级插件放在 `~/.ycode/plugins/<插件名>/`，同名插件会覆盖内置/仓库版本。
> 插件页行尾垃圾桶可物理删除用户级插件，或软移除内置插件（记入移除名单、不删随包文件，可在「已移除」列表或 `/plugins restore` 恢复）；手机远程接口已同步封禁增删与恢复动作。

## 📁 项目结构

```
xingyao-y-code/
├── main.py                  # CLI 主入口
├── gui_main.py              # GUI 主入口（pywebview）
├── gui_bridge.py            # GUI JS-API 桥接层（按领域拆为 browser / git / pet / snip 等 mixin）
├── config.py                # 配置加载（原子写 + 自愈）
├── config.example.json      # 配置模板
├── system_prompt.md         # 系统提示词（CLI）
├── system_prompt_gui.md     # 系统提示词（GUI）
├── system_prompt_secretary_gui.md  # 系统提示词（秘书会话）
├── core/                    # 核心模块（144 个 Python 模块）
│   ├── version.py           # 版本号（单一来源）
│   ├── agent_service.py     # 对话服务（CLI/GUI 共源）
│   ├── harness/             # 固定主代理内核（严格状态机 / SQLite Journal / 工具管线 / 断点续跑判定）
│   ├── computer/            # 电脑操控（浏览器通道 / 桌面 UIA / 元素定位 / 设置）
│   ├── cloud_relay/         # 云端中转客户端与门户
│   ├── serve/               # 局域网服务与指标
│   ├── workflows/           # 工作流解析、执行与台账
│   ├── automation/          # 星轨自动化任务与触发器
│   ├── hooks/               # 生命周期 Hook
│   ├── git/                 # Git 工作台桥
│   ├── feishu/              # 飞书通道
│   ├── slash_commands/      # 桌面版斜杠命令
│   ├── turn_undo/           # 按回合撤销快照
│   ├── llm.py               # 模型请求入口与工具编排
│   ├── llm_native_transport.py  # 自研 HTTPX 原生传输（HTTP/2、流式中断）
│   ├── model_discovery.py   # 厂商模型列表拉取（CLI / GUI 共用）
│   ├── model_selector.py    # 全屏模型选择器（含拉取可用模型列表）
│   ├── model_manager.py     # 多模型配置管理
│   ├── tools.py             # 本地工具实现
│   ├── tool_registry.py     # 工具注册表
│   ├── tool_protocol.py     # 工具协议（ToolSpec 元数据）
│   ├── tool_result_maintenance.py  # 工具结果 snip / elide 维护
│   ├── memory.py            # SQLite 会话记忆 + 检查点
│   ├── memory_compressor.py # 记忆压缩（分段 / 插入式）
│   ├── memory_kairos.py     # 长期记忆 + Dream 整理
│   ├── memory_compression.py # 压缩策略配置
│   ├── cache_keepalive.py   # 前缀缓存保活
│   ├── idle_maintenance.py  # 空闲水位维护与预压缩
│   ├── project_profile.py   # 项目画像
│   ├── novel_service.py     # 小说项目服务（字数 / 追踪 / 体检）
│   ├── pet_skins.py         # 桌宠形象包（帧序列）
│   ├── decision_service.py  # JEV 决策模型接入
│   ├── plan.py              # 计划管理
│   ├── task_manager.py      # 后台任务管理
│   ├── task_scheduler.py    # 依赖感知执行调度器
│   ├── subagent_registry.py # 子代理注册中心
│   ├── permission_broker.py # 权限中介
│   ├── command_policy.py    # 命令风险分级与子进程环境变量策略
│   ├── mcp_client.py        # MCP 客户端
│   ├── mcp_selector.py      # MCP 全屏配置器
│   ├── skills.py            # SKILL.md 扫描、注入与删除
│   ├── skill_selector.py    # 技能选择器
│   ├── plugin_loader.py     # 插件加载器（热加载 / 移除恢复 / 删除）
│   ├── lsp.py               # LSP-lite 符号查找
│   ├── worktree.py          # Git worktree
│   ├── session_selector.py  # 全屏会话选择器
│   ├── thinking_stream.py   # 思考流缓冲
│   ├── reasoning_stream.py  # 推理流解析
│   ├── terminal_markdown.py # 终端 Markdown 渲染
│   ├── diff_viewer.py       # Diff 渲染
│   ├── turn_renderer.py     # 轮次渲染
│   ├── history_renderer.py  # 历史渲染
│   ├── tool_presenter.py    # 工具展示
│   ├── tool_cache.py        # 只读工具结果进程内缓存
│   ├── context_builder.py   # 上下文构建
│   ├── turn_controller.py   # 轮次控制
│   ├── input_parser.py      # 用户输入解析
│   ├── paste_placeholders.py# 粘贴占位符
│   ├── process_io.py        # 进程输出解码
│   ├── share.py             # 会话导出
│   ├── themes.py            # 终端配色主题
│   ├── ask_user.py          # 用户澄清
│   ├── runtime_warnings.py  # 运行时警告
│   ├── ui_markers.py        # UI 标记
│   └── app_context.py       # 应用上下文
├── frontend/               # GUI 前端（Vue 3 + TypeScript + Vite，75 个 Vue 组件）
│   ├── src/
│   │   ├── components/      # Vue 组件
│   │   ├── composables/     # 组合式函数（面板拖拽、视口判断等）
│   │   ├── stores/          # Pinia 状态管理
│   │   └── utils/
│   ├── package.json
│   └── vite.config.ts
├── frontend-mobile/        # 手机端页面（随中转服务分发）
├── relay_server/           # 中转服务器（设备注册 / 独立令牌 / 静态资源）
├── pets/                   # 内置桌宠形象包（帧序列宠物包）
├── site_admin/             # 官网后台（站点信息与下载包管理）
├── website/                # 官网静态页
├── skills/                 # 内置技能（15 个技能包）
├── plugins/                # 内置插件（混元生图 / 基元律动生图·视频 / 办公文档 / 小说工作台 / Windows 工具）
├── vendor/ripgrep/         # 内置 ripgrep
├── vendor/mermaid/         # 内置 Mermaid 渲染资源
├── assets/                 # CHANGELOG、图标等打包资源
├── packaging/              # 打包辅助
├── scripts/                # 维护脚本
├── tests/                  # pytest 测试用例（394 个文件）
├── docs/                   # 文档
│   ├── BUILD.md            # 构建文档
│   ├── all_features.md     # 全功能文档
│   ├── module_map.md       # 模块地图
│   └── superpowers/        # 设计与计划文档
├── build_release.py        # Windows 发布打包流水线
├── publish_release.py      # 发布上传脚本
├── ycode.spec              # PyInstaller 双主程序打包 spec
├── packaging/              # Inno Setup 6 安装包配置与许可条款
│   ├── ycode_inno.iss      # Inno Setup 6 安装脚本（GUI + CLI）
│   └── LICENSE_DISCLAIMER.txt # 安装向导展示的完整免责条款
├── ycode_uninstall.py      # Windows 卸载向导（经典样式 GUI）
├── ycode_uninstall.spec    # 卸载向导打包 spec
└── README.md               # 本文件（英文版 README.en.md）
```

## ⚙️ 配置详解

配置文件位置：`~/.ycode/config.json`。全新安装默认得到干净空配置，用户通过 GUI 模型页「添加厂商」或 CLI `/models` 从预置厂商目录选择并填写 API Key；源码开发也可手动 `cp config.example.json config.json` 后编辑。

### 完整配置项

```json
{
  "active_model_id": "model_1",
  "secondary_model_id": null,
  "secondary_model_roles": {
    "vision": true,
    "compression": true,
    "subagent": true
  },
  "image_compression": {
    "max_edge": 1536,
    "quality": 90,
    "max_output_bytes": 1048576
  },
  "search_exclude_dirs": ["target", "out", "bin", "obj"],
  "subagent_enabled": true,
  "memory_compression": {
    "retain_count": 8,
    "retain_count_force": 4,
    "tool_result_truncate_threshold_chars": 2000,
    "tool_result_preview_limit_chars": 800,
    "tool_result_token_limit": 600,
    "summary_length_first": 250,
    "summary_length_merge": 350,
    "insert_mode": true,
    "precompress_ratio": 0.85,
    "idle_maintenance_seconds": 240
  },
  "providers": [...],
  "theme": "cyan",
  "permission_mode": "confirm",
  "allow_outside_workspace": false,
  "command_shell": "auto",
  "skill_search_paths": [],
  "prompt_cache_keepalive_seconds": 120,
  "shell_env_policy": {
    "exclude_sensitive": true,
    "inherit": "all"
  },
  "expose_mcp_admin_tools": false,
  "resume": { "enabled": false },
  "pet_skin_id": "xingyao",
  "route_request_overrides": []
}
```

### 配置项说明

| 配置项 | 说明 |
|--------|------|
| `active_model_id` | 当前激活的主模型 ID |
| `secondary_model_id` | 副模型 ID（用于视觉 / 压缩 / 子代理） |
| `secondary_model_roles` | 副模型角色开关（vision / compression / subagent） |
| `image_compression` | 图片压缩参数（默认长边 1536、质量 90、目标 1MiB） |
| `search_exclude_dirs` | 代码搜索排除目录 |
| `subagent_enabled` | 全局子代理开关：设为 `false` 时不派发子代理，计划编排工具（plan_write/plan_update）一并不可用，所有子任务由主 Agent 直接完成（默认 `true`） |
| `memory_compression` | 记忆压缩参数（`insert_mode` 插入式压缩、`idle_maintenance_seconds` 空闲维护触发秒数（0 关闭）、`precompress_ratio` 预压缩水位） |
| `providers` | 模型供应商列表 |
| `theme` | 终端配色主题（9 种） |
| `permission_mode` | 权限模式（confirm / accept_edits / auto_decision / plan / full） |
| `allow_outside_workspace` | 沙盒开关 |
| `command_shell` | 默认命令解释器（auto / pwsh / powershell / cmd；GUI「系统设置」会按实际安装情况限制选择） |
| `skill_search_paths` | 技能搜索路径（项目级） |
| `prompt_cache_keepalive_seconds` | DeepSeek / Kimi / GLM / Qwen 前缀缓存保活间隔（默认 120；0 关闭；最小 60） |
| `shell_env_policy` | 子进程环境变量策略：`exclude_sensitive` 默认剔除 `*KEY*` / `*SECRET*` / `*TOKEN*` / `*PASSWORD*`（设为 `false` 恢复整份透传）；另支持 `inherit` / `exclude` / `include_only` / `set` |
| `expose_mcp_admin_tools` | 是否把 MCP 管理类工具 schema 发给模型（默认 `false`，每轮省约 500 token） |
| `resume` | 断点续跑开关（默认 `{"enabled": false}`） |
| `pet_skin_id` | 当前桌宠形象包 ID（切换后需重启桌宠进程生效） |
| `route_request_overrides` | 按域名匹配改写请求头 / body（适配要求特定 header 或 thinking 字段的网关） |

### config.toml 只读覆盖层（可选）

除 `config.json` 外，星瑶还支持读取 `~/.ycode/config.toml` 作为**只读覆盖层**，
方便沿用 Codex / Kimi CLI 等工具的 TOML 配置习惯或迁移部分配置片段：

- **读取生效**：`config.toml` 与 `config.json` 深合并后生效，TOML 键优先级高于 JSON
  （最终优先级：命令行参数 > config.toml > config.json > 内置默认）。
- **写回永远落 JSON**：GUI / `/config` 等保存路径只写 `config.json`，绝不生成或改写 TOML；
  若保存的键同时被 TOML 覆盖，会提示"保存成功但实际生效值仍以 TOML 为准"。
- **容错**：TOML 语法错误或读取失败仅警告并回退纯 JSON，绝不影响启动；Python < 3.11 自动忽略。
- **注意取舍**：TOML 值经一次写操作会固化进 `config.json`，此后删除 TOML 不会回退
  （可手动改回 JSON 或删除对应键后重新设置）。

示例 `config.toml`：

```toml
theme = "nord"
permission_mode = "accept_edits"

[memory_compression]
retain_count = 12
```

图片附件最大允许 20MiB，解码后最多 4000 万像素。PNG（含透明通道）保持 PNG，
JPEG/WebP 在必要时逐级降低质量，GIF 保持原始动画；发送给视觉模型时使用与实际编码
一致的 Base64 Data URL。GUI 中的处理结果会固定显示在对应用户消息下方。

### 用户数据目录

`~/.ycode/` 下的文件结构：

| 路径 | 用途 |
|------|------|
| `config.json` | 用户级配置 |
| `config.toml` | 可选只读覆盖层（优先级高于 config.json，见「配置详解」） |
| `ycode.db` | CLI 会话数据库 |
| `ycode_gui.db` | GUI 会话数据库（与 CLI 互不可见） |
| `active_skills.json` | 已启用技能列表 |
| `mcp.json` | MCP 服务配置 |
| `system_prompt.md` | 用户级系统提示词覆盖 |
| `memory/` | 长期记忆（logs / user / feedback / project / reference） |
| `self/` | 自我模型（自我演化形成的自我认知） |
| `skills/` | 用户级技能 |
| `plugins/` | 用户级插件 |
| `agents/` | 自定义子代理定义 |
| `pets/` | 用户自建桌宠形象包 |
| `hooks/` 与 `hooks.json` | 生命周期 Hook 配置与信任记录 |
| `gui-themes/` | 自定义界面主题 |
| `persona.json` | 人设（智能体名称 / 正文 / 称呼） |
| `decision.json` 与 `decision_audit/` | 决策模型配置与决策审计记录 |
| `exports/` / `media/` / `tmp/` | 会话导出、媒体附件、AI 生成内容临时目录 |
| `undo_blobs/` / `undo_transactions/` | 按回合撤销的文件快照与事务日志 |

## 🧪 运行测试

```bash
pytest
```

测试覆盖 394 个模块文件，包括 agent_turn_e2e、harness（models/journal/runtime/请求指纹/工具管线）、cancellation、config、memory_kairos、permission_broker、plan、task_scheduler、subagent_registry、tools、setup_engine、uninstall_engine 等。

### 电脑操控人工烟测（绝不进 pytest）

`scripts/smoke_computer_control.py` 只由人工显式运行（会打开可见系统浏览器窗口或产生真实键鼠/截屏动作），自动化测试只验证其代码路径（fake 注入）：

```powershell
# 浏览器通道探针（系统 Edge / Chrome，about:blank，不下载浏览器）
venv\Scripts\python.exe scripts\smoke_computer_control.py --probe-browser edge
venv\Scripts\python.exe scripts\smoke_computer_control.py --browser-observe chrome

# 桌面观察（预检 + 截图一次，不输入）
venv\Scripts\python.exe scripts\smoke_computer_control.py --desktop-observe

# 真实键鼠（固定一次 move/click/type，每步打印脱敏动作并要求单次 Enter 确认；
# 需先打开无敏感数据的测试窗口）
venv\Scripts\python.exe scripts\smoke_computer_control.py --desktop-input --confirm-real-input I_UNDERSTAND
```

人工验收矩阵：Edge/Chrome 专用 profile 首次登录与重启保留、浏览器关闭明确失败、多屏/缩放、pause 后无新动作、resume 首动作 observe、GUI stop / CLI `/computer stop` / Ctrl+C / Ctrl+Alt+Esc 紧急停止、锁屏与 UAC fail-closed、退出后无残留 Playwright 子进程与临时 PNG。

## 🔒 安全与隐私

- `config.json`、`ycode.db`、`active_skills.json`、`mcp.json` 已加入 `.gitignore`，不会被提交
- 永远不要把真实 API 密钥写进源码或 README
- 如果意外把密钥提交到仓库，请立即到对应平台重置密钥
- 卸载向导（GUI）会按安装范围清理桌面快捷方式、用户/系统 PATH、HKCU/HKLM 注册表卸载入口（兼容新旧命名），可选保留或删除 `~/.ycode` 用户配置

## 🤝 贡献

欢迎提交 Issue 或 Pull Request：

- 提交 Issue：<https://github.com/fengchen122123-sudo/xingyao-y-code/issues>
- 提交 PR 前请先本地跑通 `pytest`，并遵循 `AGENTS.md` 中的开发规范
- 如果你发现代码里有敏感信息泄露，请第一时间通过 Issue 提醒维护者

## ⚖️ 免责条款

使用本软件即表示你已阅读并同意以下要点（完整条款共 10 章，可在软件内「设置 → 法律 → 免责条款」查看；安装向导与首次启动均会提示确认）：

- **软件性质**：本软件是在你本地设备运行的 AI 编程辅助工具，自身不提供、不运营也不控制任何生成式人工智能模型服务；模型服务由你自行选择、配置并直接与其通信。软件内如提供第三方服务商的官方快捷登录入口，仅用于方便自动配置 API Key 与查询额度，相关账号、计费与服务仍由该第三方独立负责。
- **AI 生成内容**：人工智能模型（含大语言模型、多模态及图像生成模型等）基于概率机制生成内容，可能不准确、不完整或已过时；本软件不对其真实性、准确性、完整性、合法性或适用性作任何保证，生成内容亦不构成任何专业领域意见。
- **你的责任**：采纳、执行或分发生成内容前，你应自行审查、验证与测试，并对最终结果负全部责任；软件具备文件读写、命令执行、网页操作与电脑操控能力，请自行确认影响范围、做好数据备份，并确保自定义素材合法合规。
- **数据与隐私**：配置、会话记录与记忆数据默认存储在你的本地设备；除主动配置的外部集成、联网检索及版本更新检查等必要请求外，不主动向开发者上传。会话内容及电脑操控截屏画面将发送至你所选的模型服务提供者，请自行遮蔽敏感信息，勿在公共或不信任设备保存密钥。
- **远程访问、扩展与自动化**：开启飞书、云中转或局域网远程访问，安装第三方插件/MCP/Skills/Hooks（含间接提示词注入风险），以及启用自动审批、定时任务或子代理并发产生的操作风险与 API 费用消耗，均由你自行承担与监控。
- **合规使用与禁止场景**：你不得利用本软件从事违反法律法规的活动，亦不得将其用于医疗生命支持、核设施、航空航天、交通控制、金融高频交易、工业核心控制等高风险关键系统。
- **责任限制与适用法律**：**在法律允许的最大范围内**，本软件的著作权人及贡献者不对因使用或无法使用本软件造成的任何损失承担责任（包括但不限于数据丢失、设备损坏、业务中断、API 费用损失、利润损失及第三方索赔等直接或间接损失）；本软件按「现状」提供，不作任何明示或默示担保。本条款适用中华人民共和国法律，不影响依据适用法律不得排除的法定责任。

## 📄 License

本项目基于 [MIT License](LICENSE) 开源，可自由使用、修改与分发。
