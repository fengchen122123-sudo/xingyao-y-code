---
name: ai-annual-report
description: Use when 用户要求生成 AI 年度报告、年度使用总结或跨 Agent 用量年鉴，如「生成我的年度报告」「帮我做个 AI 年度报告」「统计我今年用了多少 Token」「做一份今年的编程年度总结」。
triggers: 生成我的年度报告,年度报告,AI年度报告,年度总结,年度使用报告,年度账单,年度编程报告,今年用了多少token
---

# 星瑶 · AI 年度报告生成器（进程内插件 + 极速混合版）

把用户在今年（从当年首次使用记录起至今天）使用星瑶Code 及本机其他所有 AI 编程 Agent 的真实记录，整理成一份**带星瑶视觉元素、暖纸墨蓝·围巾红编辑志风、完全离线单文件 HTML** 的年度报告。

**核心架构：优先直调星瑶进程内 `annual_report` 工具（零系统 Python 依赖，8 秒并发采集 34 款实战 Agent 并直接返回紧凑汇总）+ AI 仅对未覆盖的陌生目录精准补差 + 直传叙事渲染 HTML（全程 3 次工具调用，目标 20~60 秒完成）。**

---

## ⚠️ 三条铁律（无任何例外）

### 铁律 1：无论当前是什么权限模式，必须先询问用户是否允许扫描其他 Agent

即使当前会话处于 `full`、`accept_edits`、`auto_decision`、`confirm` 或 `plan` 任何权限档位，**在调用 `annual_report(action="collect", scope="all")` 或执行任何磁盘侦察之前，都必须先调用 `ask_user` 显式询问用户**：

- **问题**：`生成年度报告前请确认：是否允许星瑶读取你电脑上其他 AI Agent（如 Claude Code、Codex、Cursor、Antigravity、ZCode、Kimi CLI、WorkBuddy、Trae、Qoder、Kiro、Copilot、Cline 等及本机已安装的其他 AI 工具）的本地使用记录？（仅本地只读统计，绝不读取 API Key / 凭据或上传数据）`
- **选项**：
  1. `允许扫描本机全部 AI Agent 使用记录（推荐，年度报告更完整）` → `scope="all", user_approved_other_agents=true`
  2. `仅统计星瑶Code 本身的使用记录` → `scope="xingyao-only"`

**绝对禁止**跳过此询问直接把 `user_approved_other_agents` 设为 `true`（代码层同样有硬门禁）。

### 铁律 2：严禁 `plan_write`、严禁拆大子代理、严禁重复造轮子

- 本流程**严格只有 3 步（≤3 步）**，由当前主对话直接顺序执行即可，**禁止调用 `plan_write`、禁止为已知 Agent 派发子代理、禁止编写几十个试探脚本、禁止联网 `pip install`**。
- 内置 `annual_report` 工具已用多线程高速适配器完整覆盖 **34 款主流与实战 Agent**（星瑶Code、Codex CLI `.jsonl`/`.jsonl.zst`/`state_*.sqlite`、ZCode `db.sqlite`、Antigravity `transcript_full.jsonl`、Cursor `cursorDiskKV`、Kimi CLI `wire.jsonl`、WorkBuddy、CodeBuddy、Qoder 含桌面版、Trae/Trae CN、Kiro、Grok、StepCode、OpenSquilla、Bohrium、QwenWork CN、Claude Code、Gemini CLI、VS Code Copilot、Cline/Roo/Kilo/Continue、Windsurf、OpenCode、Aider、Zed、Goose、Amp、OpenClaw、通义灵码、Magpie、Antigravity Tools、QuickWork），**严禁重查已成功检出的 Agent**。
- **只读与隐私底线**：绝不读取 `.env`、`auth.json`、`credentials*`、`secrets*`、`*.key`、`*.pem`、Cookies 等任何凭据文件。

### 铁律 3：输出报告后必须明确提醒用户「数据并非绝对准确」

完成报告生成后，在最终回复里**必须明确告知用户**：
- 本报告基于本机留存的数据库与对话日志统计生成；
- 部分 IDE/Agent 不落盘服务端真实 Token（仅按文本估算），且受日志清理、本地加密、换机或多设备未同步等因素影响，**统计结果仅供参考，并非绝对准确的官方账单**。

---

## 三步极速执行流水线（无需 `plan_write`，优先使用 `annual_report` 插件工具）

### 第 1 步：询问用户授权范围

按「铁律 1」调用 `ask_user`，确定 `SCOPE`（`all` 或 `xingyao-only`）与年份 `YEAR`（未指定则默认当年）。

---

### 第 2 步：一键进程内采集（+ 仅对陌生目录精准补差）

1. **直接调用进程内工具 `annual_report`**（不依赖用户电脑是否安装 Python）：
   ```json
   {
     "action": "collect",
     "year": 2026,
     "scope": "all",
     "user_approved_other_agents": true
   }
   ```
   （若用户选择「仅统计星瑶Code」，传 `scope="xingyao-only"` 即可。）

   工具会在 5~15 秒内直接返回紧凑 JSON（含 `stats_path`、`agents_dir`、`meta`、`overview`、`agents`、`milestones`、`projects`、`models`、`execution`、`unmatched_disk_suspects`），**无需再运行命令读取 `annual_stats.json`**。

2. **检查返回的 `unmatched_disk_suspects` 字段**：
   - **为空（或 `scope == "xingyao-only"`）**：**直接跳到第 3 步渲染！**
   - **非空**（仅包含内置适配器未覆盖且盘上有明显体量的陌生/异常目录）：
     - 先用你的判断排除纯 Electron 外壳/缓存目录（例如只有 `main.log`、`Session Storage` 而无对话库或 Token 记录的桌面壳）；
     - 仅对**真正可能存有其他 AI 对话或用量的陌生目录**做简短只读探查（每个目录最多 1~2 次检查），整理成标准 Agent 对象数组，调用 `annual_report` 1 秒增量合并：
       ```json
       {
         "action": "merge",
         "year": 2026,
         "scope": "all",
         "agents_dir": "<上一步返回的 agents_dir>",
         "stats_path": "<上一步返回的 stats_path>",
         "extra_agents": [
           {
             "agent_id": "new_agent_id",
             "display_name": "展示名",
             "role": "工具定位",
             "accuracy": "exact | estimated | hybrid | metadata_only",
             "exact_total_tokens": 0,
             "estimated_tokens": 0,
             "requests": 0,
             "user_messages": 0,
             "sessions": 0,
             "daily": {"2026-08-10": {"exact_tokens": 0, "est_tokens": 0, "messages": 1, "requests": 1}},
             "note": "数据来源与统计口径说明"
           }
         ]
       }
       ```

> **兜底回退**：仅当 `annual_report` 工具不可用（例如用户在「星匣·插件」手动禁用了 `annual_report` 插件）时，再回退用命令行运行 `<SKILL_DIR>/scripts/collect_agent_usage.py`、`build_stats.py` 和 `render_report.py`。

---

### 第 3 步：撰写专属叙事并直接渲染离线单文件 HTML

1. 基于第 2 步返回的**真实统计数字**（严禁编造数字），直接把 `narrative` 对象传给 `annual_report(action="render")`（连写 `narrative.json` 的步骤都可省略），`output_path` 优先放到用户指定路径或 AI 生成内容目录（如 `星瑶-<YYYY>-AI年度报告.html`）：

   ```json
   {
     "action": "render",
     "year": 2026,
     "stats_path": "<第 2 步返回的 stats_path>",
     "output_path": "<OUT_DIR>/星瑶-2026-AI年度报告.html",
     "narrative": {
       "annual_title": "4~12字专属年度称号，例如：百亿级星轨架构师 · 夜航领航员",
       "hero_lead": "2~3句温润有温度的开篇导语，提及今年启程日期与主要协作方式",
       "late_night_note": "结合最晚熄灯时间与日期写一句有画面感的点评",
       "peak_day_note": "结合单日峰值 Token 与日期写一句点评",
       "streak_note": "结合最长连续打卡天数写一句鼓励",
       "project_summaries": {
         "项目名或路径": "结合该项目的 sample_titles、活跃天数与协作 Agent，用 1~2 句凝练总结今年在这个项目里做了什么"
       },
       "closing_letter": "星瑶以第一人称写给用户的 120~220 字年度寄语（自然真诚、融入今年真实里程碑，不要空话套话）"
     }
   }
   ```

2. **自动打开报告预览**：
   - 渲染成功后，若当前处于 GUI 环境（具备 `browser_pane` 工具），直接调用 `browser_pane(action="open", url="<render 返回的 file_url>")` 在右侧内置浏览器中打开年度报告页面让用户立刻看到。
3. **交付回复**：
   - 给出最终 HTML 的完整路径；
   - 呈现清晰的核心摘要：今年启程日期、总 Token（精确/估算拆分与缓存命中率）、协作项目数，以及本次检出的主要 Agent 明细与数据口径；
   - 说明报告完全离线，支持顶部一键切换「暖纸日间 ⇄ 星夜暗色」、「隐私打码」以及「打印 / 存 PDF」；
   - **严格落实铁律 3**：明确提醒用户，本报告基于本机留存记录与部分文本估算，结果仅供参考，**并非绝对准确**。
