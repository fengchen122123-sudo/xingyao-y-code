# 星瑶Code 三个专项验收记录与迁移修复提示词

2026-12-14 · Windows · dev@5d87bab6 加当日工作区未提交改动

## 验收结论

本次仅检查 LAN、品牌与迁移、历史测试三个专项。正常升级流程已跑通。自动清理存在可复现的数据丢失风险，建议先修复下列三个场景再向用户发布。无需重做 Harness 或界面。

| 验证 | 实测结果 |
|---|---|
| LAN 两项远程禁用、本地桌面操作、历史测试、品牌和迁移等选定测试 | 209 项全部通过，详见 suite.txt |
| 新旧 CLI 与安装器 | 通过双入口和临时安装测试。安装器用模拟载荷、独立 AppId 和 /CURRENTUSER，不能替代正式包覆盖升级及 UAC 验收 |
| 独立迁移测试 | 正常迁移且二次启动通过，另外三项失败。均使用临时用户目录和合成 SQLite 数据，不操作真实用户数据 |

## 只需交给反重力的指令

请阅读 AGENTS.md，保留当前工作区的改动。仅针对 core/data_migration.py 中以下三个能独立复现的问题进行小范围修复，并将回归场景纳入 tests/test_data_migration.py。先在仓库根目录运行scripts/check_migration.py，确认当前版本的失败现象。不改动已经通过的 LAN、品牌、历史测试、聊天样式和 Harness。不使用真实数据，不发布或提交。

### 1. 防止校验后新增的 SQLite 事务丢失

在 STAGE_VALIDATED 后，独立进程向旧库新增一条消息并提交，退出时尚未把 WAL 合入主文件。源库可读两条消息。现有逻辑返回 migrated，目标只有第一条，旧库和 WAL 都被删除。参见 core/data_migration.py 的 _cleanup_manifest_items 约第 1020–1050 行和验证、切换逻辑约第 1490–1535 行。

必须保证从取得一致快照到切换和清理期间不会漏掉其他写入者。迁移进程锁只能协调遵循该协议的程序。将主库和关联 WAL、SHM、journal 作为一组保护，不得仅凭主文件大小和修改时间决定删除。验证后出现新提交时，阻止过时副本成为可写数据源，保留包含最新记录的完整源库，安全重试或重新获取一致快照。不能确认写入者已经退出时暂停，禁止强杀进程。禁止绕过校验或只调整测试时序。

### 2. 恢复清理前核对目标完整性

在 COMMITTED 已落盘、旧文件尚未清理时模拟中断。把临时新库移至同一测试目录下的备用路径，保留新目录。再次启动返回 migrated，仍删掉了唯一留在应用路径里的旧库。参见 _run_migration_locked 约第 1198–1215 行。

恢复 COMMITTED 和 CLEANUP_PENDING 时，在删除任何源文件前核实目标身份、已迁移文件和数据库仍存在且可读。目标库丢失、损坏或无法确认归属时保留剩余源数据并阻止不安全写入，明确提示恢复，不创建空库。允许新库在提交后继续合法更新，不要求其永远保持初始字节。覆盖重试清理时目标丢失、损坏、目标已有正常新增消息等情况。

### 3. 提交状态写失败时仍可恢复

在写入 COMMITTED 时注入一次 OSError。当前顺序先删除候选标记，后落盘提交状态，失败后磁盘仍是 SWITCHING，重启已无法核对候选身份，报 dual_dir_conflict。见约第 1568–1577 行。这个场景未观测到数据丢失。

将提交状态安全落盘后再清除候选标记。处理写盘失败和中断，未提交时保证原数据可用且能回滚，已经提交时只安全重试清理。对真实的两份独立数据继续保留冲突保护。检查首次落盘失败、替换完成后中断、提交完成但标记尚未去除等边界。

## 复测与交付

在项目根目录执行以下 PowerShell 命令。脚本位于项目的 scripts 目录。脚本直接调用仓库中的迁移模块。

```powershell
venv\Scripts\python.exe -I -B .\scripts\check_migration.py
venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider -rs --tb=short tests/test_data_migration.py tests/test_brand_unification.py tests/test_injection_markers.py tests/test_learning_throttle.py tests/test_terminal_markdown.py tests/test_llm_events_fixes.py::test_sandbox_guard_toggle_on_auto_approves_outside_paths tests/test_llm_events_fixes.py::test_plan_mode_still_asks_sandbox_outside_read_access tests/test_llm_events_fixes.py::test_external_missing_edit_requests_sandbox_access_before_existence_probe tests/test_lan_server.py
```

修复后三个异常用例和正常用例均须通过。保留正常迁移成功立即清理的约定，不新增七天备份。只有在新旧数据完整性无法确认时才暂停清理。提供修复前后证据、专项回归结果及正式候选包验证状态。真实安装包和用户数据上的迁移不在本次测试范围。
