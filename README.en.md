[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![Version 1.4.13](https://img.shields.io/badge/Version-1.4.13-green.svg)](core/version.py)

# 星瑶Code (XingYaoCode)

English | [中文](README.md)

Xingyao is a locally run AI coding assistant with a Windows desktop app and a terminal interface. It searches and edits project files, runs commands and tests, and carries out tasks through subagents, plans, and workflows. The desktop app supports a background tray host, scheduled automations, and remote access from phones and web browsers.

> **Before you start**: This project is an AI coding assistant that runs on your local machine. It does not provide model services itself — you configure your own models and the software talks to them directly. AI-generated content may be inaccurate and requires your own review and verification. The software can read and write files and execute commands, so please read the "Disclaimer" section below before use — both the installer and the first launch will prompt you to confirm.

## ✨ Highlights

### Conversation and interface

- **Terminal UI**: A Claude Code–style input box built on `prompt_toolkit`, with slash commands, Tab completion, `@file` quick attachment, and multi-line paste.
- **Desktop app and tray**. The `pywebview`, Vue 3, and TypeScript interface shares its core with the CLI. A local gateway connects the window to the background host by default. Scheduled tasks can continue after you close the window. Use the tray to reopen it or quit the app.
- **Attachments and screenshots**. Add files by dragging, browsing, or pasting. The app preserves original paths when available and displays previewable attachments in the conversation. On Windows, annotate a native screenshot with pen strokes, shapes, arrows, text, or pixelation before sending it.
- **File tree and previews**. Subdirectories load on demand. Preview images, audio, video, text, XLSX / CSV / TSV tables without Office, and filter the contents of ZIP / TAR.GZ archives.
- **Customizable GUI panel widths**: Drag the divider between the sidebar and right panel to resize (double-click to reset). Widths persist across restarts.
- **10 terminal themes**. Use `/theme` to choose cyan, matrix, nord, cyberpunk, dracula, lava, sunset, amber, white, or starlight.
- **Terminal Markdown rendering**: Syntax-highlighted code blocks, tables, lists, and other rich text.
- **Thinking stream display**: Shows the model's reasoning in real time (parses `<thinking>` tags with sentence-boundary buffering).
- **Minimal interface**: Frameless window with unified design tokens — breadcrumb in the session header, workspace chip, tool-execution rail rows, and single-column row lists on settings subpages. Window controls and all icons are vector strokes.
- **Turn metrics**: Live output speed while a turn runs; once it finishes, the whole-task wall-clock duration is shown (stamped onto that turn and kept for the next one), with a tooltip separating task duration from model time.
- **Document tab in the right panel**. View PDF and DOCX directly. Installed Office or WPS can convert Excel and PowerPoint documents to PDF for preview. Annotate PDFs, overlay text, delete or rotate pages, insert blank pages, and save a PDF copy.
- **Sessions and workspaces**. New regular and project chats inherit the current model and permission mode. Archive or export existing sessions, copy their stable session IDs, and send follow-up suggestions shown after desktop turns.
- **Novel workspace**: The right-panel "Novel" tab tracks each book — open a chapter to read or revise it, with foreshadowing / characters / volume outlines collected in setting tables, plus word-count trends, a read-only health check, and full-book export.
- **Desktop pet**: A small always-on-top pet window that comments on task progress; custom pet packs can be swapped from the settings page (takes effect after restarting the pet), and idle chatter thresholds and model are configurable.

### Models and tools

- **Multi-model management**. Use the desktop model page or CLI `/models` to configure providers, fetch available models, switch models, and configure multiple API keys. The native HTTPX transport supports OpenAI Chat Completions, OpenAI Responses, Anthropic Messages, Gemini Native, and compatible gateways. Model capabilities come from provider metadata and local specifications.
- **Secondary model support**: Configure a secondary model to handle vision recognition, memory compression, and subagent calls, splitting work between primary and secondary.
- **Development and office tools**. Tools cover file changes, code search, symbol outlines and references, commands, web fetching, plans, subagents, office documents, and image and video generation. Availability depends on the runtime profile, platform capabilities, and enabled extensions.
- **Web search**. `search_news` tries Baidu, 360 Search, and Bing RSS in order, then combines and deduplicates the results it receives. It can fall back to DDGS news when none return results.
- **Browser and computer control**. Use the embedded browser or a system Edge / Chrome browser channel with DOM or screenshot-based interaction as available. Windows desktop control also supports UI Automation, screen capture, and keyboard and mouse input.
- **Tool result caching**: Identical searches and reads from read-only tools hit an in-process cache, saving tokens and time.

### Core harness

- **Fixed main-agent kernel**: Strict state machines (8 turn states / 10 step states) with explicit failure on illegal transitions. The kernel is not pluggable and cannot be swapped dynamically.
- **SQLite journal**: Owner leases plus heartbeats prevent multi-process conflicts. Event sequences are allocated monotonically, and messages and events commit atomically in the same transaction.
- **Crash recovery**: Incomplete turns are only marked `interrupted` and are never automatically replayed — no model requests, commands, or file writes are re-executed.
- **Request fingerprinting**: An immutable fingerprint is generated for the final provider request, paired with byte-golden regression tests to prevent cache drift.
- **Tool pipeline**: Same-signature repeat-call suppression (RepeatCallGuard) and batched concurrent execution of adjacent read-only tools.
- **Resume decisions**. Enable `resume.enabled` to request a resume explicitly. The planner uses recorded tool events to decide when to reuse results, require confirmation, or block continuation. Operations with uncertain outcomes block automatic continuation.
- **Context caching**. A stable prompt prefix carries across turns. Context watermarks trigger tool-result maintenance and summaries. Insert-mode compression reuses the last compatible request snapshot when it fits, with segmented compression as a fallback.

### Advanced orchestration

- **Subagent system**. Built-in roles include `explore`, `operate`, `implement`, `test`, `review`, `browser`, and `general`. Custom roles, dependency-aware parallel scheduling, and up to three levels of nesting are supported. Subagents inherit the originating session's permission mode.
- **Plan execution mode**: For multi-step tasks (more than 3 subtasks after decomposition), a `plan_write` plan is created first and subtasks are dispatched along the dependency graph, with pause / resume / retry / cancel support.
- **Background task management**. Run long commands in the background. Use `/tasks` for status, `/tasks tail` for recent logs, and `/tasks kill` to stop a task.
- **Permission system**: Five modes (confirm before changes / accept_edits for automatic edits / auto_decision for JEV-assisted approval / plan mode / full access), with a sandbox controlling working-directory access boundaries.
- **Scheduled automation tasks**: Bind a prompt to interval / daily / weekly / startup / one-off triggers; the task starts a full agent turn in the chosen session on schedule. Choose a fresh session each run or reuse a fixed one, missed runs catch up by default, and unattended permission is limited to confirm / accept-edits.
- **Workflow orchestration**: A `.dwf.ts` script declares phases with subagents, commands, and reports; saving it also generates a skill of the same name, and it runs via `/workflow` or `workflow_run` with live step events.
- **Secretary dispatch ledger**: Every dispatch is recorded (queued / running / done / failed / cancelled / dependency unmet), the result summary is written back to the originating session, and a batch can hold up to 8 tasks with intra-batch dependencies.
- **Task decision hooks**. The JEV decision model can evaluate points such as repeated tool loops and subagent acceptance. Each scenario has its own settings and thresholds, with a fallback to the normal decision path.

### Memory and context

- **SQLite session memory**: Switch between multiple sessions; undo never rewrites history, so conversations stay intact.
- **Per-turn undo**: Controlled file modifications in each turn are snapshotted persistently. `/undo` runs a full pre-check before a one-click revert — zero writes on conflict, recoverable after crashes — and the model learns through context that the file results are invalid.
- **Long-term memory system**: Four memory types (user / feedback / project / reference) plus daily logs and a Dream consolidation thread. Supports "remember XXX" instructions.
- **Intelligent memory compression**: Four-level watermarks — at 60% of the window tool results are snipped / folded, at 80% elided, at 95% a model summary runs. After 240s idle a local watermark pass and pre-compression also run; trigger decisions use the previous turn's real API usage as the baseline.
- **Session export**: `/share` exports to Markdown / HTML / JSON in one command.
- **Project profile**: Records tech stack / architecture decisions / hard constraints / pitfalls / preferences per project directory and injects the relevant sections automatically each turn; writes only touch Xingyao's own memory directory.
- **Self-evolution**: Learns quietly after each turn to build a user profile and self model, viewable or switchable off in settings.
- **Summary recall**: Each compression archives a generation; `recall_history` can pull back the original messages behind a summary boundary, so details never have to be guessed.

### Extension ecosystem

- **Skill system (Skills)**: Scans `SKILL.md` files and injects them into the system prompt, supporting both project-level and user-level skills.
- **Plugin system (Plugins)**: In-process plugins extend tool capabilities with zero core intrusion; a failing plugin never blocks startup. Ships with 6 built-in plugins and supports hot-loading of user-level plugins.
- **MCP client**: A full-screen CLI configurator with 10+ preset templates (Feishu / Amap / Bilibili / SQLite / Postgres, etc.). The AI can configure MCP itself.
- **Git worktree**: `/worktree` manages parallel multi-branch workspaces.
- **Git workbench**: A GUI "Source Control" tab plus the CLI `/git` command (status / diff / stage / commit / branch / sync / stash / history / conflicts), with automatic refresh on external changes, repository trust confirmation, and double confirmation for high-risk operations. AI-initiated Git operations in conversations still follow the normal permission flow.
- **Deletable skills and plugins**: A trash button at the end of each row deletes the directory after double confirmation. Bundled sources and built-in plugins are refused, and symlinks or out-of-root paths are rejected (the phone remote API is blocked from these actions too).
- **Bundled skills and plugins**: 15 skill packs ship in the repo (Baoyu-series WeChat / Xiaohongshu illustration, prompt expansion and optimization, WeChat layout, explainer video, office documents, plugin authoring) along with 5 bundled plugins (Hunyuan image, TokenRhythm image / video, office documents, Windows system tools); the novel workspace is now an on-demand downloadable plugin.
- **GUI theme system**: Built-in skins plus custom themes — copy / rename / import-export ZIP / read image assets inside a theme.
- **Phone and web access**. Open Phone Access in the desktop sidebar and scan a pairing QR code for the mobile view or the desktop-style remote web view. Devices on the same LAN can connect directly. Internet access requires a configured cloud relay and a running host.
- **LAN collaboration and MCP bridge**. Pair nodes in Settings → LAN Collaboration to browse remote directories, sessions, and models, dispatch tasks, and handle permission requests. The optional cloud relay MCP bridge gives external MCP clients access to the online desktop's remote tools. See the [relay deployment guide](relay_server/deploy/README.md).

## 🚀 Quick Start

To use the Windows installer, run `XingYaoCode-{version}.exe`, open the app, and add a provider on the model page. The steps below are for running from source.

### 1. Clone the repository

```bash
git clone https://github.com/fengchen122123-sudo/xingyao-y-code.git
cd xingyao-y-code
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv venv

# Windows PowerShell
.\venv\Scripts\Activate.ps1
# macOS / Linux
source venv/bin/activate

python -m pip install -r requirements.txt
python -m pip install -e .
```

`requirements.txt` includes Python dependencies for the desktop app, optional tools, and tests. The editable install also provides the interactive `ycode` command.

### 3. Configure your API key

**⚠️ Security note: real keys are never committed to the repository.**

Recommended approach: after launching, use the GUI model page's "Add provider" (or CLI `/models`) to pick a provider from the preset catalog and enter your API key — no manual file editing required.

For manual setup, copy [config.example.json](config.example.json) into your user data directory as `config.json` and fill in the model configuration. The directory defaults to `~/.xingyaocode/` (legacy `~/.ycode/` is transactionally auto-migrated on first launch) and can be overridden with `XINGYAOCODE_DATA_DIR` / `YCODE_DATA_DIR`. Here is an example model configuration.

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

### 4. (Optional) Integrate Feishu: talk to Xingyao inside Feishu

Once configured, a single message to the bot in Feishu drives a full task turn. Completion cards, permission approval cards, question cards, a pending-decision inbox, stuck-task reminders, and the command set all work end-to-end inside Feishu.

**Feishu side (one-time, three steps)**

1. Create an **enterprise self-built app** on the [Feishu Open Platform](https://open.feishu.cn/) and note the App ID and App Secret.
2. Grant the app permissions: `im:message` (read messages) and `im:message:send_as_bot` (send messages). If you need to @ the bot in group chats, also add `im:message.group_at_msg`.
3. Under "Events and Callbacks", switch the subscription mode to **receive events via long connection**, then **add both blocks**:
   - **Event subscription**: `im.message.receive_v1` (receive messages)
   - **Callback / card callback**: `card.action.trigger` (card button callbacks)

   > The second block is the one people most often miss. With only event subscriptions configured, messages arrive and the bot replies, but buttons on cards (approve / reject / panel / pagination) do nothing when clicked. Remember to **republish the app version** after changing subscriptions.

> The long connection is initiated by Xingyao connecting out to Feishu. **No public IP, no tunneling, and no callback URL or verification token required.**

In the desktop app, open Settings → Feishu Integration. Enter the App ID and App Secret and optionally set the approval allowlist and notification chat ID. Test the connection, enable the Feishu channel, and save. Keep the Xingyao host running.

- **The approval allowlist** determines who can click "Approve / Reject" in Feishu. When left empty, **approvals are disabled on the Feishu side** (cards become reminders only and still require handling on the desktop) — this is an intentional fail-closed design.
  **Don't know your open_id?** Send `/whoami` to the bot in Feishu and it replies with your open_id; copy that into the allowlist (open_ids are scoped per app, so uses the value Xingyao sees).
- The settings page includes a **six-step Feishu setup guide** and a **configuration checklist**. If the connection fails, follow the troubleshooting order in the guide first (whether the event subscription uses long connection, whether the app is published, whether permissions are granted).
- You can also edit `config.json` manually: `feishu_enabled` / `feishu_app_id` / `feishu_app_secret` / `feishu_approvers` / `feishu_notify_chat_id`. Filling secrets in the UI is recommended (they are encrypted at rest).
- Disabled by default; when off or unconfigured, Xingyao behaves exactly as before integration.
- Send `/help` in Feishu to see all commands (`/panel` `/status` `/new` `/list` `/switch` `/model` `/inbox` `/stop`).

### 5. Launch Xingyao

```bash
# CLI console (recommended)
python main.py

# Or the installed command
ycode
```

Use `main.py` to run one-off tasks or start a background service from source:

```bash
python main.py -p "Summarize the project structure in the current directory"
python main.py serve
# Attach to the service from another terminal
python main.py --attach
python main.py --stop-daemon
```

Use `--prompt -` to read a one-off task from standard input and `--session <name>` to select the session. Run `python main.py --help` for all options.

### 6. (Optional) Launch the GUI

The Windows desktop app uses WebView2. Use Node.js 22.13+ (22.x) or 24+ to build the Vue frontend into `frontend/dist/`, then start the app from the repository root:

```bash
cd frontend
npm ci
npm run build
cd ..

python gui_main.py
```

For frontend development, run `npm run dev` in `frontend/`. `gui_main.py` prefers the Vite dev server on port 5173 when it is running. The app uses the background tray host by default. Run `python gui_main.py --single-process` for single-process debugging.

To serve the dedicated mobile view from source, also run `npm ci` and `npm run build` in `frontend-mobile/`.

### 7. (Optional) Build the Windows installer

Building requires PyInstaller and Inno Setup 6. After installing the Python dependencies, run `python -m pip install pyinstaller`.

```bash
# Full build (GUI main installer + optional CLI components)
venv\Scripts\python build_release.py

# CLI artifacts only
venv\Scripts\python build_release.py --cli-only

# Skip the frontend build (reuse existing frontend/dist)
venv\Scripts\python build_release.py --skip-frontend

# Force a frontend rebuild
venv\Scripts\python build_release.py --rebuild-frontend

# Rebuild only the Inno Setup installers (reuses existing dist/ycode payload)
venv\Scripts\python build_release.py --setup-only
```

The executables are `dist/ycode/XingYaoCode-Desktop.exe` (GUI), `dist/ycode/xingyaocode.exe` (CLI), and `dist/ycode/ycode.exe` (CLI compatibility alias). The installers are `XingYaoCode-{version}.exe` and `XingYaoCode-CLI-{version}.exe` under `dist/`. See the [Windows build guide](docs/BUILD.md).

## 📦 Install and Uninstall (Windows)

The release artifacts are built with **Inno Setup 6** (`lzma2/max` solid compression) and provide a DPI-aware modern Windows installation wizard.

### Installer (`XingYaoCode-{version}.exe`)

- **Install-scope selection**:

| Option | Install location | Privileges | Uninstall registry | PATH | Shortcuts |
|------|---------|------|-----------|------|---------|
| Install for me only (recommended) | `%LOCALAPPDATA%\Programs\XingYaoCode` | No admin required | HKCU | User PATH | Personal desktop & Start Menu |
| Install for all users | `%ProgramFiles%\XingYaoCode` | Admin required (auto UAC elevation) | HKLM | System PATH | Public desktop & Start Menu |

- **Optional tasks**: Install the CLI (`xingyaocode` / `ycode` commands) and create a desktop shortcut; Start Menu shortcuts are always created.
- **Upgrade & migration**: Gracefully closes running `XingYaoCode-Desktop` / `xingyaocode` / `Y-code` / `ycode` processes before install or uninstall, does not pre-seed user directories during installation, automatically migrates `~/.ycode` to `~/.xingyaocode` transactionally on the current user's first normal launch, and cleans up legacy shortcuts and uninstall registry entries left by earlier installers.

### Uninstall

Uninstall from "Windows Settings → Apps → Installed apps → 星瑶Code" (or the Start Menu "卸载 星瑶Code" entry):

- Cleanly removes installed files, shortcuts, and installer-managed `PATH` entries using the Inno Setup uninstall manifest.
- Keeps `~/.xingyaocode` user configuration and session history intact so a reinstall can resume.

## ⌨️ Slash Commands (CLI)

Enter these commands in the CLI input box. Use Tab for completion. See Desktop Slash Commands for the commands available in the desktop app.

### Sessions and history

| Command | Description |
|------|------|
| `/help` | Show help for all commands |
| `/session` | Open the full-screen session manager (Enter to switch, Del to delete, R/F2 to rename) |
| `/session all` | List historical sessions across all directories |
| `/session archive <name>` / `/session unarchive <name>` / `/session archived` | Archive or restore a session, or list archived sessions |
| `/session rename <new_name>` | Rename the current session |
| `/session delete <name>` | Permanently delete the specified session |
| `/new` | Create and switch to a brand-new session |
| `/undo` | Per-turn undo of file modifications (`list` / `preview` / `status` / `recover <operation_id>`; defaults to confirm N) |
| `/checkpoint` | Checkpoint management (`list` to view, `restore <turn_id>` for a full-turn rollback) |
| `/share [md\|html\|json]` | Export the current session (md by default) |
| `/clear-history y` | Confirm clearing the current session's message history |
| `/changes [N]` | Summarize file changes from the latest N turns (default 3) |

### Models and appearance

| Command | Description |
|------|------|
| `/models` | Open the full-screen model manager |
| `/effort [level]` | Show or set reasoning levels supported by the current model |
| `/usage [date [end_date]]` | Token usage statistics (per model: today / last 7 days / last 30 days; accepts a date or range) |
| `/theme [theme_name]` | List or switch terminal color themes |

### Tools and extensions

| Command | Description |
|------|------|
| `/skills` | Open the skill selector (Space to toggle) |
| `/skills list` | List all skills and their enabled state in the terminal |
| `/skills refresh` | Rescan skill directories |
| `/skills enable <short_id>` | Enable the specified skill |
| `/skills disable <short_id>` | Disable the specified skill |
| `/<short_id> [prompt]` | Explicitly force a specific skill to run a task |
| `/plugins` | List installed in-process plugins |
| `/plugins enable\|disable <name>` / `reload` | Enable / disable a plugin, or rescan the plugin directory |
| `/plugins restore <name>` | Restore a removed built-in plugin |
| `/mcp` | MCP service management (open / status / tools / enable / disable / reconnect / edit) |
| `/hooks` | View and manage lifecycle hooks |
| `/git` | Open the Git workbench |

### Tasks and plans

| Command | Description |
|------|------|
| `/tasks` | List background tasks |
| `/tasks tail <ID>` | Show the latest log lines or subagent status |
| `/tasks kill <ID>` | Terminate the specified background task |
| `/plan` | Show the current task plan and per-item status |
| `/plan pause` / `resume` / `cancel` | Pause / resume / cancel the plan |
| `/plan retry <ID>` | Retry the specified plan item |
| `/goal <goal> [--check command] [--rounds N]` | Start goal mode. Supports `status`, `stop`, `resume`, and `confirm` |
| `/resume` | Check and resume the latest interrupted turn. Requires `resume.enabled` |
| `/queue` | List, cancel, or clear queued messages |
| `/worktree [list\|create\|remove\|prune]` | Git worktree management |

### Memory and diagrams

| Command | Description |
|------|------|
| `/remember` | Manually append a rule / preference / fact to the memory log |
| `/dream` | Trigger background dream consolidation to distill the memory log |
| `/memory` | View the long-term memory index (MEMORY.md) |
| `/compress [force]` | Manually trigger session memory compression (force keeps fewer entries) |
| `/diagram open <index>\|list` | Open or list exported Mermaid diagram pages in the browser |

### System control

| Command | Description |
|------|------|
| `/permission <confirm\|accept_edits\|auto_decision\|plan\|full>` | Switch permission level |
| `/sandbox` | Show how permission modes affect workspace access |
| `/whitelist` | Manage the project permission allowlist |
| `/doctor [--json]` / `/doctor export` | Run diagnostics or export a diagnostic bundle |
| `/turns <10-1000>` | Set the maximum model turns per task (default 200) |
| `/persona` / `/shell` | Configure the persona or command shell |
| `/open [path]` / `/paste-image [note]` | Open a path in the system or send a clipboard image |
| `/update` | Check for, download, or install updates |
| `/clear` | Clear the screen |
| `/exit` | Quit |

> Tool execution feedback defaults to a compact progress mode: the CLI and GUI merge consecutive reads and searches; commands, file modifications, subagents, and failed operations leave their own traces; ordinary tool failures are returned to the model for further analysis and never silently hidden. The GUI can expand full tool results and the corresponding file diffs.

> Enabled skills are automatically added to the completion menu as `/<skill_short_id>` commands.

### Keyboard shortcuts

| Shortcut | Function |
|--------|------|
| `Enter` | Send message |
| `Ctrl + N` | Insert a newline in the input box |
| `Ctrl + C` | Clear idle input or interrupt the running turn |
| `Ctrl + T` | Toggle the memory and task panel |
| `Shift + Tab` | Cycle permission modes |
| `Ctrl + D` | Quit |
| `Tab` | Command / filename completion |

## 🖥️ Desktop Slash Commands

Type `/` in the input box to see the 13 built-in commands. Paired LAN nodes add commands such as `/<node>状态` (status) and `/<node>目录` (directories). Unmatched text is sent as a normal message.

| Command | Description |
|------|------|
| `/goal <goal> [--check command] [--rounds N]` | Start goal mode. Supports `status`, `stop`, `resume`, and `confirm` |
| `/agent <type> <task>` | Dispatch a subagent to run a task |
| `/skill <name> [requirements]` | Look up an enabled skill and inject its body into the current turn |
| `/remember <content>` | Append a rule or preference to long-term memory |
| `/forget <keyword>` | Count matching lines in today's log and MEMORY.md and show samples; after confirmation run `/forget --yes <keyword>` to actually delete, scoped to those two places only |
| `/fix <error>` | Locate the root cause and fix it, then run verification |
| `/review [scope]` | Code review |
| `/init` | Scan the project and generate AGENTS.md |
| `/test [target]` | Run tests, fix failures, rerun |
| `/explain <file:line>` | Explain the specified code |
| `/compact [retain instructions]` | Trigger background session compression; progress is echoed as a notice card |
| `/commit [message]` | Stage all changes and show pending files; after confirmation run `/commit --yes [message]` to commit. Without a message it auto-generates "update N files" |
| `/workflow <name> [JSON args]` | Run a workflow |

`/goal` determines completion in three prioritized tiers: with `--check`, the command's exit code decides (trusted); without it, the model self-assesses by emitting `<goal-status>achieved</goal-status>` at the end of its reply, which requires human confirmation; if the `--rounds` limit is reached without success, the goal becomes "limit reached" and per-round summaries are printed. Goal state is saved with the session and can be resumed there after a restart. `/goal stop` also interrupts the current turn.

`/agent` and `/workflow` currently hand off to the model via prompt rather than calling tools directly: the command itself neither starts a subagent nor executes a workflow — it only writes the type, name, and arguments into the current turn's prompt so the model can invoke the corresponding tool.

## 🛠️ Built-in Tools
The following tools are grouped by purpose. Availability depends on `YCODE_TOOL_PROFILE`, the runtime environment, model capabilities, permissions, and enabled extensions.

### Files and code (read-only)

| Tool | Function |
|------|----------|
| `read_file` | Read a file (offset/limit/line numbers/compression; large files are auto-truncated) |
| `list_directory` | List directory contents (supports depth=2..4 trees) |
| `glob_files` | Find files by glob pattern |
| `search_code` | Cross-file code search (ripgrep-based, bad regex falls back to literal) |
| `get_outline` | Extract a source file's structure outline (classes / function signatures with line ranges) |
| `find_definition` | Locate a symbol definition (Python/JS/TS/Go/Rust/Java/C/C++/C#) |
| `find_references` | Find all references to a symbol across files (word-boundary, for impact analysis) |
| `tool_result_read` | Retrieve the original text behind a folded (snip/elide) tool result |

### File changes and commands

| Tool | Function |
|------|----------|
| `write_file` | Create a new file or fully rewrite a small one (refuses to overwrite existing files over 500 lines) |
| `edit_file` | Patch an existing file locally (string-match / line-range paths, with similarity fallback) |
| `multi_edit` | Atomic batch edits within one file (single lock, single write; any failure aborts the whole batch) |
| `execute_command` | Run local commands (30s default timeout, background mode, child-process env protection) |
| `undo_turn` | Revert all controlled file changes in a turn (pre-checks first; refuses if files changed afterwards) |

### Network and media

| Tool | Function |
|------|----------|
| `fetch_url` | Fetch a web page or JSON (with SSRF protection) |
| `fetch_image` | Safely download a web image (http/https only; png/jpg/gif/webp whitelist, 10MB cap) |
| `search_news` | Web and news search (Baidu, 360 Search, Bing RSS, and optional DDGS fallback) |
| `get_weather` | Current weather and short-term forecast for a city |
| `hunyuan_generate_image` | Tencent Hunyuan text-to-image (multiple sizes, image-to-image, custom watermark) |
| `tokenrhythm_generate_image` | TokenRhythm text-to-image with qwen-image-2.0 / wan2.7-image, 1–4 images per call |
| `tokenrhythm_edit_image` | TokenRhythm image-to-image: one source image plus an instruction |
| `tokenrhythm_generate_video` | TokenRhythm text-to-video / image-to-video: 2–30s, 480P / 720P / 1080P, billed per second |

The `tokenrhythm_image` and `tokenrhythm_video` plugins supply these tools. Calls require a configured provider API key.

### Sessions and memory

| Tool | Function |
|------|----------|
| `session_manage` | Session maintenance (list / create / rename / delete / archive / move workdir / clear / compress / checkpoints / undo records) |
| `session_export` | Export a session to md / html / json |
| `search_sessions` | Full-text search across sessions, including compressed-away early messages |
| `read_session_by_id` | Read paginated history by stable session ID |
| `search_conversations` | Search sessions by name or content |
| `recall_history` | Pull back earlier messages that were compressed out of the current session |
| `read_project_profile` | Read a project profile (stack / decisions / constraints / pitfalls / preferences / task log) |
| `remember_decision` | Record a project-level conclusion into a specific profile section |

### Planning and dispatch

| Tool | Function |
|------|----------|
| `ask_user` | Ask the user a clarifying question (1–3 options) |
| `plan_write` / `plan_read` / `plan_update` | Create, read, and update a task plan |
| `plan_retry` | Reset a failed item to pending and dispatch it again |
| `plan_finish` | Finish a plan item taken over by the main agent (actually runs its verification command) |
| `plan_resume_takeover` | Resume a plan item that timed out and moved to the main agent |
| `run_subagent` | Start a built-in or custom subagent |
| `manage_task` | Inspect / wait on / kill background tasks and background subagents |
| `dispatch_task` / `dispatch_batch` | Secretary dispatch (single / batch, with intra-batch dependencies) |
| `list_dispatches` / `get_dispatch_result` | Review the dispatch ledger and results |
| `list_running_tasks` | Show live progress of tasks across sessions |
| `guide_task` / `stop_task` | Steer / stop a dispatched task mid-run |
| `organize_session` | Rename, archive or move a session (no deletion) |
| `list_projects` / `list_sessions` / `read_session` | Secretary cross-project session listing and paginated history reading |
| `manage_memory` | Secretary personal long-term memory management (`~/.xingyaocode/memory/` only) |
| `open_session` | Open (switch to) a session |
| `create_project` | Create a project in a directory (including AGENTS.md scaffolding) |

### Workflows and automation

| Tool | Function |
|------|----------|
| `workflow_list` / `workflow_save` / `workflow_run` / `workflow_finish` | Inspect, save, run, and close out workflows |
| `automation_list` / `automation_create` / `automation_update` / `automation_delete` / `automation_run_now` | Manage scheduled automation tasks (interval / daily / weekly / startup / one-off triggers) |

### Administration and operations

| Tool | Function |
|------|----------|
| `model_manage` | Add/remove providers and models, switch the active model, set reasoning effort, test connectivity, fetch a vendor's model list |
| `skill_manage` | List, enable/disable, rescan skills, or restore a built-in version |
| `plugin_manage` | List plugins, enable/disable, run plugin settings actions |
| `hook_manage` | List, add/edit, delete, and disable hooks (no trust granting) |
| `usage_stats` | Token usage over 1 / 7 / 30 / 365 days, by model and cache hit rate |
| `update_manage` | Self-update check, download, install, and cache cleanup |
| `system_settings` | Read/write non-security settings (default shell, step limit, search excludes, AI output dir) |
| `doctor_run` | Aggregated self-check (environment / config / credentials / database / MCP / model endpoints) |
| `diagram_manage` | Export Mermaid diagrams to local HTML, list and open them |
| `theme_manage` | View, activate, copy, import/export themes |
| `persona_manage` | Read/write persona (agent name, persona body, how it addresses you) |
| `decision_manage` | Configure the JEV decision model, probe keys, set the four business scenes |
| `feishu_manage` | Configure the Feishu channel, validate credentials, check connection status |
| `lan_manage` | LAN phone-remote service status, start/stop |
| `mcp_add_server` / `mcp_remove_server` / `mcp_set_enabled` / `mcp_list_servers` | Add/remove MCP servers, enable/disable, list (keys masked) |
| `lan_peer_list` / `lan_peer_inspect` / `lan_peer_manage` | List, inspect, and manage paired LAN nodes |
| `lan_peer_send` / `lan_peer_poll` / `lan_peer_approve` | Dispatch remote tasks, check status, and handle approvals |

### Computer control and system (Windows-only parts noted)

| Tool | Function |
|------|----------|
| `computer_control` | Computer-control run control (status / pause / resume / emergency stop / browser options) |
| `computer_action` | Browser or desktop observation and interaction, with element references, `sequence` batching, and conditional waits. Availability is determined per turn |
| `browser_pane` | Open / navigate / back-forward / reload the embedded browser pane |
| `browser_set_viewport` | Set the project browser resolution (375×667 for mobile pages, 1440×900 for desktop) |
| `screenshot_capture` | Capture the screen (full or region) to a local file |
| `clipboard_image` | Read an image from the clipboard and save it |
| `pty_manage` | Persistent shell pseudo-terminal (keeps cwd / REPL state) |
| `windows_process_list` / `windows_process_kill` | List / kill processes (protected system processes refused) |
| `windows_clipboard_get` / `windows_clipboard_set` | Read / write clipboard text |
| `windows_registry` | Read-only registry access (keys and values; no writes) |
| `windows_notify` | Show a Windows message box |

### Office and novels

| Tool | Function |
|------|----------|
| `office_read` | Read XLSX / XLSM / DOCX / PPTX / PDF as structured Markdown. Legacy DOC requires Microsoft Word on Windows |
| `office_write` | Generate a standard Excel file (header styling, zebra rows, frozen header, autofilter, print layout) |
| `office_word_edit` | Edit text, paragraphs, comments, or table rows in existing DOC / DOCX files using Microsoft Word on Windows. Backup and verification are enabled by default |
| `novel_init` | Initialize a novel project (directory tree, project marker, 7 writing subagents, reference material) |
| `novel_status` | Novel project status (chapters written, total words, today's words, next chapter, foreshadow count) |
| `novel_outline` | Read volume-outline sections by unit / scope (outline stage / writing stage / table of contents) |
| `novel_track` | Commit a per-chapter tracking transaction (foreshadowing, character state, timeline, context rendering) |
| `novel_wordcount` | Count visible body words with the shared measurement |
| `novel_audit` | Deterministic novel health check (tracking gaps, overdue foreshadowing, short chapters, missing outlines, AI patterns) |

## 🧠 Subagents and the Plan System

### Subagents

Use `run_subagent` to start a subagent. The table shows base timeouts. Plan stages, background runs, and explicit settings can adjust the effective budget.

| Type | Purpose | Default timeout |
|------|------|---------|
| `explore` | Read-only code and file exploration | 300s |
| `operate` | Local commands, skill scripts, and evidence gathering | 900s |
| `implement` | Modify code | 900s |
| `test` | Run tests and locate failures | 900s |
| `review` | Read-only review | 420s |
| `browser` | Browser and web tasks with the parent session's model | 300s |
| `general` | General-purpose tasks, including MCP tools | 900s |

When a plan item omits its role, `plan` picks `operate`, `build` picks `implement`, and `review` picks `review`. Use `force_general=true` when the plan item needs the general role's tools. Subagents inherit the originating session's permission mode.

**Custom subagents**: Create a Markdown file under `~/.xingyaocode/agents/*.md` (user level) or `<cwd>/.ycode/agents/*.md` (project level) with frontmatter fields: `name` / `description` / `when_to_use` / `base_type` / `model` / `allowed_tools`.

**Characteristics**:
- Nesting depth is hard-limited to 3 levels to prevent infinite recursion.
- Independent subtasks are dispatched in parallel at once.
- On failure / timeout / cancellation, the main agent falls back to its own tools.
- A subtask is retried at most once.

### Plan mode

For multi-step tasks (more than 3 subtasks after decomposition), create an executable plan with `plan_write` first:

1. `plan_write` creates the plan (with dependency graph, stages, and verification methods).
2. The main agent's general tools become restricted; it may only use `run_subagent` / `ask_user` / `plan_read` / `plan_retry` / `plan_update`.
3. Dispatch each execution item via `run_subagent` in dependency order.
4. On failure, `plan_retry` resets the item before re-dispatch; after 2 failures on the same item, the root cause must be analyzed first.
5. An item may only be marked `completed` when the subagent truly reports success with no failed tools.

**Plan item fields**: `id` / `subject` / `status` / `depends_on` / `owner` / `files` / `verification` / `stage` (plan/build/review) / `kind` (execution/input_preparation)

## 🔒 Permissions and Security

### Five permission modes

| Mode | Description |
|------|------|
| `confirm` (default) | Queries pass automatically; any modification, deletion, or execution change is asked first |
| `accept_edits` | Queries plus ordinary edits and builds pass automatically; deletions, dependency installs, process termination, Git commit/push, and other sensitive operations are still asked |
| `auto_decision` | Permission requests and clarifying questions are evaluated automatically by the decision model (JEV); falls back to user confirmation when unconfigured or high-risk |
| `plan` | Allows read-only operations across workspace boundaries, plan metadata updates, and clarifying questions. Writes, deletions, and other changes are rejected |
| `full` | Allows ordinary operations inside and outside the workspace. Installation directory protections, credential protections, and hard denials still apply |

### Sandbox mode

Workspace access in the desktop app and CLI follows the current permission mode. `confirm`, `accept_edits`, and `auto_decision` restrict access to the workspace by default and may prompt for one-time or task-scoped access outside it. `plan` can read across directories, while `full` allows ordinary operations across directories. New regular and project chats in the desktop app inherit the current mode. Existing sessions restore their saved modes.

### Project allowlist

The CLI and GUI share the project allowlist in `permissions.json`. The settings page allows adding entries manually, deleting them individually, or clearing the list. In the CLI:

```text
/whitelist list
/whitelist add command git status
/whitelist remove command git status
/whitelist add write path/to/file.txt
/whitelist remove write path/to/file.txt
/whitelist clear confirm
```

Command rules match by token prefix; file rules match only the exact normalized path and never grant recursive directory access. Ordinary permission prompts offer "Allow this time", "Reject", "Allow similar operations for this task", or "Add to project allowlist". The project allowlist cannot override sandbox boundaries, plan mode, or catastrophic-command rejections.

### Security measures
- Catastrophic commands are hard-rejected (`rm -rf /`, fork bombs, disk overwrites, `mkfs`, `format`, etc.) — no mode, authorization, or allowlist can let them through.
- `fetch_url` has built-in SSRF protection (blocks cloud metadata endpoints by default; strict mode enables full IP validation).
- Path traversal protection (task ID format constraints, memory filename validation).
- Atomic config writes with `.bak` backups and self-healing.

## 📝 Memory System

### Short-term memory
- **SQLite persistence**: Chat history is stored per session in isolation.
- **Per-turn undo**: Original bytes of writes/edits/downloads during a turn are snapshotted into a content-addressed store before the write. `/undo` pre-checks (zero writes on fingerprint conflict) → one-time token → per-file atomic restore. Interrupted transactions freeze the affected paths and support continuing or cancelling recovery.
- **Session-level checkpoints**: A persistent checkpoint is created before each turn; `/checkpoint restore <turn_id>` rolls back a whole turn.

### Long-term memory (`~/.xingyaocode/memory/`)

Four memory types, modeled on Claude's memory pattern:

| Type | Purpose |
|------|------|
| `user` | User role, goals, preferences |
| `feedback` | Guidance / corrections given by the user |
| `project` | Ongoing work, decisions, incidents |
| `reference` | Pointers to external system resources |

**Two ways to save**:
- Option A: `<memory>...</memory>` tags (quick notes, auto-extracted into the daily log)
- Option B: Write a `.md` file directly (with frontmatter)

**Dream consolidation**: A background thread collects recent logs plus the MEMORY.md index, uses a large model to generate a consolidation strategy, and updates the categorized memory files.

### Memory compression
- Four-level watermarks: at 60% of the window tool results are snipped / folded → at 80% elided → at 95% a model summary (LLM compression) runs
- Insert-mode compression reuses the bytes of the session's last main request and appends the compression instruction; if the snapshot is missing or the route does not support it, it silently falls back to the segmented path
- Idle maintenance: after 240s of user idleness (`memory_compression.idle_maintenance_seconds`, 0 disables) a local watermark pass and pre-compression run
- Tool results are pre-truncated (long results keep the head, the tail, and a placeholder); each message's bytes can be rewritten at most twice and freeze permanently afterwards, keeping the cached prefix stable
- Token estimation prefers tiktoken (cl100k_base), falling back to character-count approximation

## 🔌 MCP Integration

### MCP client
- Config file: `~/.xingyaocode/mcp.json`
- Lazy connection: started on first use, with an independent asyncio event loop on a daemon thread
- Timeouts: 10s to connect, 60s per tool call
- Manage local stdio servers in the desktop MCP sidebar. LAN and cloud relay MCP are separate remote entry points with their own access tokens. See the [relay deployment guide](relay_server/deploy/README.md).

### Full-screen CLI configurator
`/mcp` opens the configurator with 10+ preset templates. Pick one and fill in the fields as prompted — no manual JSON editing:

- **Official Chinese services**: Amap, Feishu, WeChat Official Accounts
- **Community**: Bilibili search
- **Databases**: SQLite, PostgreSQL
- **Web scraping / search**: Firecrawl, Wigolo
- **General utilities**: Sequential Thinking, Filesystem

### AI self-configuration
Through the `mcp_add_server` / `mcp_remove_server` / `mcp_set_enabled` / `mcp_list_servers` tools, the AI can configure MCP on your behalf; API keys in `env` are masked.

## 🎨 Skills and Plugins

### Skill system
Built on `SKILL.md` files that are injected into the system prompt and influence LLM behavior.

**Scanned directories** (by priority):
1. User level: `~/.xingyaocode/skills/`
2. Global compatibility: `~/.agents/skills/` (scanned only if it already exists)
3. Project level: explicitly configured via `skill_search_paths` in `config.json`

The installer extracts bundled `skills/` to the user skills directory on first launch. `tokenrhythm-image`, `tokenrhythm-account`, and `tokenrhythm-image-api` start disabled. Other bundled skills are enabled on first extraction. Upgrades refresh unmodified bundled skills and preserve user edits and deletions.

**Deletion**: the trash button at the end of each row deletes the skill directory after double confirmation, removes it from the active list, and clears its fingerprint cache. Sources inside the installer are refused, as are symlinked or out-of-root paths.

**Skill file format**:
```markdown
---
name: my-skill
description: An example skill
---

Detailed instructions for the skill, injected into the system prompt.
```

### Plugin system
Built on `plugin.py` code that registers new tools and extends tool capabilities.

**Directory structure**:
```
plugins/<plugin_name>/          # Built-in plugins (shipped with the repo)
  plugin.json                    # {"name","version","description","entry","enabled"}
  plugin.py                      # Must expose a register(registry) function
~/.xingyaocode/plugins/<plugin_name>/  # User-level plugins (same name overrides built-in)
```

**Characteristics**:
- The loader is invoked automatically at the end of `core/tool_registry.py:build_default_registry()`.
- Plugins installed during runtime become visible immediately (incremental hot rescan, no restart needed).
- A failing plugin only logs and is skipped — it never blocks ycode from starting.
- Plugin tools automatically inherit permission interception, schema argument filtering, and result truncation through `ToolSpec` metadata.
- The `/plugins` command lists installed plugins.

**Bundled plugins**:

| Plugin | Location | Function |
|------|------|------|
| Hunyuan text-to-image | Repo `plugins/hunyuan_image/` | Tencent Hunyuan text-to-image; data is compiled into the PYZ. The key is read only from the `HUNYUAN_API_KEY` environment variable and never stored in code; the tool reports a clear error when unconfigured |
| TokenRhythm image / video | Repo `plugins/tokenrhythm_image/`, `plugins/tokenrhythm_video/` | Text-to-image (qwen-image-2.0 / wan2.7-image), image editing, and text/image-to-video (wan3.0-video, billed per second). Calls require a configured provider API key |
| Office documents | Repo `plugins/office/` | `office_read` reads common office formats, `office_write` creates Excel files, and `office_word_edit` edits existing Word files on Windows, including transparently encrypted documents that Microsoft Word can open directly. Encryption after saving depends on the local encryption environment |
| Novel workspace (on-demand download) | Repo `plugin_packages/novel_workspace/`, not bundled with the installer; download from Settings → Advanced → Plugins and install into `~/.xingyaocode/plugins/novel_workspace/` | Six tools: `novel_init` / `status` / `outline` / `track` / `wordcount` / `audit` |
| Windows system tools | Repo `plugins/windows_tools/` | List / kill processes, read / write clipboard text, read-only registry, system notification (Windows only) |

> User-level plugins live in `~/.xingyaocode/plugins/<plugin_name>/`; a plugin with the same name overrides the built-in/repository version.
> The trash button on the plugins page physically deletes user-level plugins, or soft-removes built-in plugins (recorded in the removed list without deleting bundled files; restorable from the "Removed" view or via `/plugins restore`). The phone remote API blocks deletion, toggling, and restoration.

## 📁 Project Structure

```
xingyao-y-code/
├── main.py                  # CLI entry point
├── gui_main.py              # GUI entry point (pywebview)
├── gui_bridge.py            # GUI JS-API bridge (split into browser / git / pet / snip mixins)
├── config.py                # Config loading (atomic writes + self-healing)
├── config.example.json      # Config template
├── system_prompt.md         # System prompt (CLI)
├── system_prompt_gui.md     # System prompt (GUI)
├── system_prompt_secretary_gui.md  # System prompt (secretary sessions)
├── core/                    # Core shared by the CLI, desktop app, and services
│   ├── version.py           # Version number (single source of truth)
│   ├── agent_service.py     # Conversation service (shared by CLI/GUI)
│   ├── harness/             # Main-agent kernel (state machine / journal / tool pipeline / resume policy)
│   ├── computer/            # Computer control (browser channel / desktop UIA / element locating / settings)
│   ├── cloud_relay/         # Cloud relay client and portal
│   ├── serve/               # Background daemon and CLI attachment
│   ├── gateway_server.py   # Local gateway
│   ├── ui_shell.py          # Desktop window and tray lifecycle
│   ├── lan_peers.py         # LAN peer collaboration
│   ├── a2a_bridge.py        # A2A task bridge
│   ├── workflows/           # Workflow parsing, execution, and ledger
│   ├── automation/          # Scheduled automation tasks and triggers
│   ├── hooks/               # Lifecycle hooks
│   ├── git/                 # Git workbench bridge
│   ├── feishu/              # Feishu channel
│   ├── slash_commands/      # Desktop slash commands
│   ├── turn_undo/           # Per-turn undo snapshots
│   ├── llm.py               # Model request entry and tool orchestration
│   ├── llm_native_transport.py  # Custom HTTPX transport (HTTP/2, in-flight abort)
│   ├── model_discovery.py   # Vendor model-list fetching (shared by CLI / GUI)
│   ├── model_selector.py    # Full-screen model selector (with model-list picking)
│   ├── model_manager.py     # Multi-model configuration management
│   ├── tools.py             # Local tool implementations
│   ├── tool_registry.py     # Tool registry
│   ├── tool_protocol.py     # Tool protocol (ToolSpec metadata)
│   ├── tool_result_maintenance.py  # Tool-result snip / elide maintenance
│   ├── memory.py            # SQLite session memory + checkpoints
│   ├── memory_compressor.py # Memory compression (segmented / insert mode)
│   ├── memory_kairos.py     # Long-term memory + dream consolidation
│   ├── cache_keepalive.py   # Prompt-cache keepalive
│   ├── idle_maintenance.py  # Idle watermark maintenance and pre-compression
│   ├── project_profile.py   # Project profile
│   ├── novel_service.py     # Novel project service (word count / tracking / audit)
│   ├── pet_skins.py         # Desktop pet packs (frame sequences)
│   ├── decision_service.py  # JEV decision-model integration
│   ├── plan.py              # Plan management
│   ├── task_manager.py      # Background task management
│   ├── task_scheduler.py    # Dependency-aware execution scheduler
│   ├── subagent_registry.py # Subagent registry
│   ├── permission_broker.py # Permission broker
│   ├── command_policy.py    # Command risk tiers and child env policy
│   ├── mcp_client.py        # MCP client
│   ├── mcp_selector.py      # MCP full-screen configurator
│   ├── skills.py            # SKILL.md scanning, injection, and deletion
│   ├── skill_selector.py    # Skill selector
│   ├── plugin_loader.py     # Plugin loader (hot-load / soft-remove & restore / deletion)
│   ├── lsp.py               # LSP-lite symbol lookup
│   ├── worktree.py          # Git worktree
│   ├── session_selector.py  # Full-screen session selector
│   ├── thinking_stream.py   # Thinking stream buffering
│   ├── reasoning_stream.py  # Reasoning stream parsing
│   ├── terminal_markdown.py # Terminal Markdown rendering
│   ├── diff_viewer.py       # Diff rendering
│   ├── turn_renderer.py     # Turn rendering
│   ├── history_renderer.py  # History rendering
│   ├── tool_presenter.py    # Tool presentation
│   ├── tool_cache.py        # In-process read-only tool result cache
│   ├── context_builder.py   # Context building
│   ├── turn_controller.py   # Turn control
│   ├── input_parser.py      # User input parsing
│   ├── paste_placeholders.py# Paste placeholders
│   ├── process_io.py        # Process output decoding
│   ├── share.py             # Session export
│   ├── themes.py            # Terminal color themes
│   ├── ask_user.py          # User clarification
│   ├── runtime_warnings.py  # Runtime warnings
│   ├── ui_markers.py        # UI markers
│   └── app_context.py       # Application context
├── frontend/               # GUI frontend (Vue 3 + TypeScript + Vite, 75 Vue components)
│   ├── src/
│   │   ├── components/      # Vue components
│   │   ├── composables/     # Composables (panel drag, viewport detection, etc.)
│   │   ├── stores/          # Pinia state management
│   │   └── utils/
│   ├── package.json
│   └── vite.config.ts
├── frontend-mobile/        # Mobile browser UI for LAN and cloud relay
├── relay_server/           # Relay server (device registration / own tokens / static assets)
├── pets/                   # Bundled desktop pet packs (frame sequences)
├── site_admin/             # Website admin (site info and download package management)
├── website/                # Static website
├── skills/                 # Built-in skills (15 skill packs)
├── plugins/                # Built-in plugins (Hunyuan image / TokenRhythm image & video / office / novel workspace / Windows tools)
├── vendor/ripgrep/         # Bundled ripgrep
├── vendor/mermaid/         # Bundled Mermaid rendering assets
├── assets/                 # CHANGELOG, icons, and other packaging assets
├── scripts/                # Maintenance scripts
├── tests/                  # Python backend, integration, and regression tests
├── docs/                   # Documentation
│   ├── BUILD.md            # Build documentation
│   ├── all_features.md     # Full feature documentation
│   └── module_map.md       # Module map
├── build_release.py        # Windows release build pipeline
├── publish_release.py      # Release upload script
├── ycode.spec              # PyInstaller spec for both entry points
├── packaging/              # Inno Setup 6 installer config & license
│   ├── ycode_inno.iss      # Inno Setup 6 installer script (GUI + CLI)
│   └── LICENSE_DISCLAIMER.txt # Full disclaimer shown in the installer wizard
├── ycode_uninstall.py      # Windows uninstall wizard (classic-style GUI)
├── ycode_uninstall.spec    # Uninstall wizard build spec
└── README.md               # Chinese version (this is README.en.md)
```

## ⚙️ Configuration Reference

`config.json` lives in the user data directory (`~/.xingyaocode/` by default, or `XINGYAOCODE_DATA_DIR` / `YCODE_DATA_DIR` when set). Add providers through the desktop model page or CLI `/models`. See [config.example.json](config.example.json) for manual setup.

### Example configuration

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
  "providers": [],
  "theme": "cyan",
  "permission_mode": "confirm",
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

### Configuration fields

| Field | Description |
|--------|------|
| `active_model_id` | ID of the currently active primary model |
| `secondary_model_id` | Secondary model ID (for vision / compression / subagents) |
| `secondary_model_roles` | Secondary model role switches (vision / compression / subagent) |
| `image_compression` | Image compression parameters (default: long edge 1536, quality 90, target 1MiB) |
| `search_exclude_dirs` | Directories excluded from code search |
| `subagent_enabled` | Global subagent switch: `false` disables subagent dispatch and plan orchestration tools (plan_write/plan_update); all subtasks are done directly by the main agent (default `true`) |
| `memory_compression` | Memory compression parameters (`insert_mode` insert-mode compression, `idle_maintenance_seconds` idle-maintenance trigger seconds (0 disables), `precompress_ratio` pre-compression watermark) |
| `providers` | List of model providers |
| `theme` | Terminal color theme |
| `permission_mode` | Permission mode (confirm / accept_edits / auto_decision / plan / full) |
| `command_shell` | Default command interpreter (auto / pwsh / powershell / cmd; the GUI "System settings" page restricts choices to what is installed) |
| `skill_search_paths` | Skill search paths (project level) |
| `prompt_cache_keepalive_seconds` | DeepSeek / Kimi / GLM / Qwen prefix cache keep-alive interval (default 120; 0 disables; minimum 60) |
| `resume.enabled` | Enables manual resumption of interrupted turns. Disabled by default |
| `shell_env_policy` | Child-process environment policy: `exclude_sensitive` strips `*KEY*` / `*SECRET*` / `*TOKEN*` / `*PASSWORD*` by default (set `false` to pass everything through); also supports `inherit` / `exclude` / `include_only` / `set` |
| `expose_mcp_admin_tools` | Whether to send MCP admin tool schemas to the model (default `false`, saves ~500 tokens per turn) |
| `pet_skin_id` | Active desktop pet pack ID (restart the pet process to apply) |
| `route_request_overrides` | Rewrite request headers / body per host (for gateways that require specific headers or thinking fields) |

### config.toml read-only overlay (optional)

Besides `config.json`, XingYaoCode can read `~/.xingyaocode/config.toml` as a **read-only overlay**, making it easy to follow the TOML conventions of tools like Codex / Kimi CLI or migrate config fragments:

- At read time, `config.toml` is deep-merged over `config.json`. TOML takes priority for matching keys. Managed policy then constrains managed settings where configured.
- Settings are saved to `config.json`. A key also defined in TOML continues to take its value from TOML on the next read.
- **Fault tolerance**: TOML syntax errors or read failures only warn and fall back to plain JSON — they never block startup; automatically ignored on Python < 3.11.
- **Trade-off to note**: TOML values solidify into `config.json` after one write operation, so deleting the TOML afterward will not roll them back (edit the JSON back manually or delete the keys and reconfigure).

Example `config.toml`:

```toml
theme = "nord"
permission_mode = "accept_edits"

[memory_compression]
retain_count = 12
```

Image attachments allow up to 20MiB and at most 40 million pixels after decoding. PNG (including alpha) stays PNG; JPEG/WebP progressively lowers quality when necessary; GIF keeps its original animation. When sent to a vision model, a Base64 data URL matching the actual encoding is used. Processing results in the GUI are pinned below the corresponding user message.

### User data directory

Files under `~/.xingyaocode/`:

| Path | Purpose |
|------|------|
| `config.json` | User-level configuration |
| `config.toml` | Optional read-only overlay (higher priority than config.json; see "Configuration Reference") |
| `ycode.db` | CLI session database |
| `ycode_gui.db` | GUI session database (invisible to the CLI) |
| `active_skills.json` | List of enabled skills |
| `mcp.json` | MCP service configuration |
| `memory/` | Long-term memory (logs / user / feedback / project / reference) |
| `self/` | Self model built by self-evolution |
| `skills/` | User-level skills |
| `plugins/` | User-level plugins |
| `agents/` | Custom subagent definitions |
| `pets/` | User-built desktop pet packs |
| `hooks/` and `hooks.json` | Lifecycle hook definitions and trust records |
| `gui-themes/` | Custom interface themes |
| `persona.json` | Persona (agent name / body / how it addresses you) |
| `decision.json` and `decision_audit/` | Decision-model config and decision audit records |
| `exports/` / `media/` / `tmp/` | Session exports, media attachments, AI-generated content tmp |
| `undo_blobs/` / `undo_transactions/` | Per-turn undo file snapshots and transaction logs |

## 🧪 Running Tests

```bash
python -m pytest
```

Run `npm test` separately in `frontend/` and `frontend-mobile/` for their test suites. Python tests cover the harness, model requests, sessions and memory, permissions, the desktop bridge, remote connections, extensions, and installation.

### Manual smoke tests for computer control (never part of pytest)

`scripts/smoke_computer_control.py` is run manually and explicitly only (it opens visible system browser windows or produces real keyboard/mouse/screen-capture actions); automated tests only validate its code paths with fake injection:

```powershell
# Browser channel probe (system Edge / Chrome, about:blank, no browser download)
venv\Scripts\python.exe scripts\smoke_computer_control.py --probe-browser edge
venv\Scripts\python.exe scripts\smoke_computer_control.py --browser-observe chrome

# Desktop observation (pre-check + one screenshot, no input)
venv\Scripts\python.exe scripts\smoke_computer_control.py --desktop-observe

# Real keyboard and mouse (one fixed move/click/type, prints a redacted action per step
# and requires a single Enter confirmation; open a test window with no sensitive data first)
venv\Scripts\python.exe scripts\smoke_computer_control.py --desktop-input --confirm-real-input I_UNDERSTAND
```

Manual acceptance matrix: first login and restart persistence with a dedicated Edge/Chrome profile, clear failure when the browser is closed, multi-monitor/scaling, no new actions after pause, first action after resume is an observe, emergency stop via GUI stop / CLI `/computer stop` / Ctrl+C / Ctrl+Alt+Esc, fail-closed on lock screen and UAC, and no leftover Playwright child processes or temporary PNGs after exit.

## 🔒 Security and Privacy

- `config.json`, `ycode.db`, `active_skills.json`, and `mcp.json` are listed in `.gitignore` and will not be committed.
- Never write real API keys into source code or the README.
- The credential layer protects model keys saved through settings. Windows uses DPAPI. Other platforms prefer a system keyring and can fall back to local Fernet encryption when no keyring backend is available.
- If you accidentally commit a key, reset it on the corresponding platform immediately.
- The uninstall wizard (GUI) cleans desktop shortcuts, user/system PATH entries, and HKCU/HKLM uninstall registry entries according to the install scope (supporting both new and legacy names), and can optionally keep or delete the `~/.xingyaocode` user configuration.

## 🤝 Contributing

Issues and pull requests are welcome:

- Submit an issue: <https://github.com/fengchen122123-sudo/xingyao-y-code/issues>
- Before opening a PR, make sure `pytest` passes locally and follow the development conventions in `AGENTS.md`.
- If you find sensitive information leaked in the code, please notify the maintainers via an issue right away.

## ⚖️ Disclaimer

By using this software you confirm that you have read and agree to the following points (the full terms consist of 10 chapters, viewable in the app under "Settings → Legal → Disclaimer"; both the installer and the first launch prompt for confirmation):

- **Nature of the software**: This software is an AI coding assistant that runs on your local device. It does not provide, operate, or control any generative AI model service; you choose, configure, and communicate directly with model services yourself. Where built-in official quick-login entries for third-party providers are offered, they only serve as a convenience to configure your API Key and check your personal quota — accounts, billing, and services remain solely operated by and the responsibility of those third parties.
- **AI-generated content**: AI models (including LLMs, multimodal, and image generation models) generate content probabilistically and output may be inaccurate, incomplete, or outdated. This software makes no guarantee regarding its truthfulness, accuracy, completeness, legality, or fitness, and generated content does not constitute professional advice of any kind.
- **Your responsibility**: Before adopting, executing, or distributing generated content, you should review, verify, and test it yourself and bear full responsibility for the outcome. The software can read and write files, execute commands, operate web pages, and control your computer — confirm the scope of impact yourself, back up your data, and ensure any custom assets you import do not infringe third-party rights.
- **Data and privacy**: Configuration, session records, and memory data are stored on your local device by default, and are not proactively uploaded to the developer except for necessary requests to your configured services, web search, or update checks. Session content and screenshots captured by computer control are sent to the model provider you select; mask sensitive data beforehand and do not save credentials on public or untrusted devices.
- **Remote access, extensions & automation**: Enabling Feishu, Cloud Relay, or LAN collaboration, loading third-party Plugins / MCP servers / Skills / Hooks (including indirect prompt injection risks), and using auto-approval, scheduled tasks, or concurrent subagents—along with all resulting operational risks and third-party API fees—are solely at your own risk and cost.
- **Compliant use & prohibited scenarios**: You may not use this software for illegal activities, nor in high-risk critical systems (such as medical life support, nuclear facilities, aerospace, traffic control, high-frequency financial trading, or core industrial control).
- **Limitation of liability & governing law**: **To the maximum extent permitted by law**, the copyright holders and contributors of this software are not liable for any damages arising from the use of or inability to use this software (including but not limited to direct or indirect losses such as data loss, device damage, business interruption, API cost loss, lost profits, and third-party claims). The software is provided "as is", without warranty of any kind, express or implied, without prejudice to statutory liabilities that cannot be excluded under applicable law. These terms are governed by the laws of the People's Republic of China.

## 📄 License

This project is open source under the [MIT License](LICENSE) and may be freely used, modified, and distributed.
