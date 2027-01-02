# 星瑶Code (XingYaoCode) Windows 打包构建指南

本文档说明如何在 Windows 上从源码构建 星瑶Code（XingYaoCode）的官方安装包：一个默认安装图形界面版
(GUI) 的主安装包，用户可以在安装过程中选择是否附带安装命令行版 (CLI)；如果当时选择
不装，安装目录里会留一份独立的 CLI 补装程序，以后随时双击即可补装。

## 一、前置条件

1. Windows 10/11。
2. 项目自带的 Python 虚拟环境 `venv\`，且已安装 `pyinstaller`：
   ```bash
   venv\Scripts\pip install pyinstaller
   ```
   （项目运行时依赖见 `requirements.txt`，同样需要提前 `pip install -r requirements.txt`。）
3. Node.js 20 及以上版本（用于构建 `frontend/` 下的 Vue 3 前端，GUI 版加载的就是它的
   编译产物）。安装后确认 `npm -v` 在命令行可用。
4. **Inno Setup 6**（用于将 `dist/ycode/` 编译为正式 Windows 安装包，与星渊一致）：安装 Inno Setup 6 后，构建脚本会自动探测 `%LOCALAPPDATA%\Programs\Inno\ISCC.exe`、`Program Files\Inno Setup 6\ISCC.exe` 或 `PATH` 中的 `iscc`。
5. 前端依赖已安装：首次构建（或 `frontend/node_modules` 不存在时）需先执行
   ```bash
   cd frontend
   npm install
   cd ..
   ```

### 零基础完整流程（从全新 clone 到拿到安装包）

给第一次接手本项目的人（或 AI 助手）的完整命令序列，在项目根目录依次执行：

```bash
# 1. 创建虚拟环境并安装 Python 依赖（已有 venv 可跳过）
python -m venv venv
venv\Scripts\pip install -r requirements.txt
venv\Scripts\pip install pyinstaller

# 2. 安装前端依赖（已有 frontend\node_modules 可跳过）
cd frontend && npm install && cd ..

# 3. 一条命令构建全部产物
venv\Scripts\python build_release.py

# 4. 确认产物：最终交付用户的是 dist\XingYaoCode-{版本}.exe
dir dist
```

打包所需的一切文件都在版本库内，不依赖任何库外文件：
`build_release.py`（构建入口）、`ycode.spec`（GUI+CLI 双主程序）、
`packaging/ycode_inno.iss`（Inno Setup 6 安装脚本，按 `InstallMode` 区分 full/cli 两种模式）、
`packaging/ChineseSimplified.isl`（内置简体中文语言文件）、
`packaging/runtime_hook_nullstdout.py`（windowed 模式下 stdout 兜底的运行时钩子）、
`assets/`（程序与向导图标，构建期由 Pillow 现场绘制 `packaging/wizard_banner.bmp` 与 `wizard_small.bmp`）、
`config.example.json` 与 `system_prompt*.md`（由 `packaging/prompt_pack.py` 打包为 `prompts.bin`）。
版本号唯一来源是 `core/version.py`，安装包版本号与文件名中的版本号都自动从它读取，不要在别处硬编码。

## 二、一条命令完成构建

在项目根目录下执行：

```bash
venv\Scripts\python build_release.py
```

该脚本会依次完成：前端构建 → 按需组件包与插件包构建 → `prompts.bin` 生成 → 核心双主程序编译（PyInstaller `onedir`）→ 洁净度校验 → Inno Setup 向导位图绘制 → Inno Setup 编译 CLI 独立安装包（`XingYaoCode-CLI-{版本}.exe`）→ Inno Setup 编译主安装包（`XingYaoCode-{版本}.exe`）→ 发布分卷与 SHA256 生成 → 产物校验，并打印每一步的中文进度（✅ 成功 / ❌ 失败）。

> 与旧版 PyInstaller + tkinter 自解压安装器相比，Inno Setup 6 使用 `lzma2/max` 固实压缩，安装包体积更小（约 44MB，无需再对超过 95MB 做分卷），自带高 DPI 自适应界面与标准卸载引擎，并在安装/卸载前自动关闭运行中的 `XingYaoCode-Desktop` / `xingyaocode` / `Y-code` / `ycode` 进程。

### 可选参数

| 参数 | 作用 |
| --- | --- |
| `--skip-frontend` | 跳过前端构建，直接复用现有的 `frontend/dist`（适合只改了 Python 代码时快速重新打包；若 `frontend/dist` 从未构建过，生成的 GUI 版会无法加载界面）。 |
| `--rebuild-frontend` | 强制重新执行 `npm run build`，即使 `frontend/dist/index.html` 已经存在。 |
| `--cli-only` | 只构建 CLI 相关产物（核心程序包与 `XingYaoCode-CLI-{版本}.exe`），跳过主安装包。 |
| `--setup-only` | 只重建两个 Inno Setup 安装包：跳过前端与核心程序包编译，直接复用现有 `dist/ycode` 并重新绘制向导位图与编译 `.iss`。仅改动 `packaging/ycode_inno.iss` 或位图逻辑后快速重建时使用。 |

## 三、构建产物

全部输出在 `dist/` 目录下：

| 路径 | 说明 |
| --- | --- |
| `dist/ycode/XingYaoCode-Desktop.exe` | GUI 窗口版主程序（`console=False`，双击直接打开窗口，无黑框） |
| `dist/ycode/xingyaocode.exe` | CLI 控制台版主程序（同时提供 `ycode.exe` 兼容别名） |
| `dist/ycode/_internal/` | GUI 与 CLI 共享的运行时依赖与数据文件 |
| `dist/XingYaoCode-CLI-{版本}.exe` | CLI 独立安装包（Inno Setup 6，仅包含 `cli` 模式配置） |
| `dist/XingYaoCode-{版本}.exe` | 最终交付给用户的主安装包（Inno Setup 6，双击这个即可） |

> 两个安装包文件名中的 `{版本}` 自动取 `core/version.py` 的版本号；每次构建前会自动清理 `dist/` 里上一版本留下的同名旧产物。

## 四、安装与 CLI 机制（Inno Setup 6）

`packaging/ycode_inno.iss` 根据编译宏 `InstallMode` 区分两种模式：

- `full` 模式（`XingYaoCode-{版本}.exe`，默认）：
  1. 支持双安装范围（`PrivilegesRequired=lowest` + `PrivilegesRequiredOverridesAllowed=dialog`）：用户可在向导选择“仅为我安装”（`%LOCALAPPDATA%\Programs\XingYaoCode`，写 HKCU）或“为所有用户安装”（`%ProgramFiles%\XingYaoCode`，UAC 提权写 HKLM）。
  2. 附加任务勾选框：可独立勾选“创建桌面快捷方式”与“安装命令行版（`xingyaocode` / `ycode` 命令）”；开始菜单快捷方式始终创建。
  3. 命令行任务勾选时：安装 `xingyaocode.exe`（及 `ycode.exe` 兼容别名）并通过 Win32 API 将安装目录写入对应范围的 `PATH` 注册表且广播 `WM_SETTINGCHANGE`。
  4. 安装器不再在安装期预写 `~/.ycode` 或 `~/.xingyaocode`；旧版 `~/.ycode` 到 `~/.xingyaocode` 的事务化自动迁移与校验由当前用户在首次正常启动主程序时自动完成，并清理旧版快捷方式与卸载注册表项。
- `cli` 模式（`XingYaoCode-CLI-{版本}.exe`）：直接安装运行库与 `xingyaocode.exe`（及 `ycode.exe` 兼容别名）并配置 `PATH`，不创建桌面快捷方式也不自动启动 GUI。

## 五、卸载流程

用户可以通过 Windows 设置 → 应用 → 已安装的应用 → 找到 **星瑶Code**（或 **星瑶Code CLI**）→ 卸载，或从开始菜单“卸载 星瑶Code”进入 Inno Setup 标准卸载程序。卸载时自动结束残留进程、按安装清单完整删除文件与快捷方式，并清理本安装器写入的 `PATH` 注册表项（保留 `~/.xingyaocode` 用户数据）。

## 六、常见问题排查

- 提示找不到 npm / `npm run build` 报错退出：
  确认已安装 Node.js 20+，且新开一个命令行窗口执行 `npm -v` 能正常输出版本号
  （刚安装完 Node.js 的旧终端窗口可能还没刷新 PATH）。如果暂时不需要重新构建
  前端，可以加 `--skip-frontend` 先跳过。

- 提示找不到 PyInstaller：
  激活虚拟环境后执行 `venv\Scripts\pip install pyinstaller`，或确认
  `venv\Scripts\pyinstaller.exe` 确实存在。

- GUI 版打开后界面空白 / 提示找不到前端入口：
  说明 `frontend/dist/index.html` 不存在或是旧产物。执行
  `venv\Scripts\python build_release.py --rebuild-frontend` 强制重新构建前端后
  再打包。

- 杀毒软件误报（提示安装包/主程序是病毒或木马）：
  这是 PyInstaller 打包的可执行文件的通病（尤其是未做代码签名的 exe），并非
  真的中毒。项目里所有 spec 都已设置 `upx=False`（不做二次压缩），可以降低但
  不能完全消除误报概率。可以在被拦截时将 `dist/` 目录或安装目录加入杀毒软件的
  信任/白名单，或者上传到 VirusTotal 之类的多引擎查杀站点自行核实。长期方案是
  给发布的 exe 做代码签名（本项目目前未配置签名证书，不在本文档范围内）。
