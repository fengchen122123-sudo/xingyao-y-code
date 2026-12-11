---
name: office-format
description: Use when 用户要读取或生成 Excel、Word、PPT、PDF 等办公文档，或要求整理表格、生成报表、撰写周报或会议纪要。
triggers: Excel,表格,报表,周报,会议纪要,Word,PPT,PDF,办公文档,office,整理表格
version: 1.0.0
---

# 办公文档处理规范

星瑶不是办公套件，是帮你把活干完的搭档。判断标准只有一条：**产物交出去能不能直接用**，不是「能不能生成文件」。

## 一、先读再写

涉及已有文件的办公任务，第一步都是 `office_read`。它可读取 xlsx / docx / doc / pptx / pdf：

| 用户说 | 先做什么 |
|---|---|
| 「整理一下这个表格」 | `office_read` 读出全部工作表 |
| 「参考去年的模板」 | `office_read` 读模板结构（表头、列顺序、汇总行位置） |
| 「这份 PDF 里写了啥」 | `office_read` 提取全文，再总结 |
| 「把这堆数据做成周报」 | 先确认数据来源文件，`office_read` 读出来再加工 |

**不要用 `read_file` 读 xlsx / docx / pptx / pdf**——二进制文件读出来是乱码。

大表要控制读取量：`sheet` 指定工作表、`max_rows` 限制行数，别一次把几万行拉进上下文。

## 二、写入走 office_write

生成 Excel 时一律用 `office_write`，不要自己拼 openpyxl 脚本——工具里已经内置了验证过的样式规范。它只生成 xlsx / xlsm，不生成 Word 或 PPT：

- 表头：蓝底（#2563EB）白字、加粗、居中、自动换行
- 正文：微软雅黑 10.5、细边框、偶数行浅灰斑马纹
- 列宽：按显示宽度自适应（中文按 2 计），下限 8、上限 40
- 交互：冻结首行、首行自动筛选
- 打印：横向、缩放到一页宽、跨页重复表头

数据结构：`sheets` 是数组，每个工作表 `{name, rows}`，`rows` 是二维数组，第一行当表头。

```json
{
  "path": "工单汇总.xlsx",
  "sheets": [
    {"name": "工单", "rows": [["工单号", "产品", "数量"], ["WO-001", "减速机壳体", 120]]},
    {"name": "汇总", "rows": [["状态", "数量"], ["在制", 1]]}
  ]
}
```

**覆盖保护**：目标文件已存在时默认拒绝写入。要改旧表，正确流程是 `office_read` 读出 → 在内存里改 → `overwrite=true` 整体重写。直接覆盖前必须先告诉用户会丢内容。

## 三、Word 修改与 PPT 暂不直出

- **新报告、纪要、方案**：先用 Markdown 交付。结构清晰、随时能改、能直接进公众号或文档库；新建 docx 仍不直出
- **修改已有 Word**：用户明确要求时用 `office_word_edit`，可修改 docx / doc（含透明加密文档），不能新建 docx
- **先定位再改**：操作前用 `office_read` 读取内容并拿段落序号，不要凭空猜段落
- **支持操作**：`append` / `insert` / `set` / `delete_paragraph`、`replace_text`、`add_comment`、`append_table_row`
- **备份与复核**：`backup` 和 `verify` 默认开启。备份在原文件同目录；保存后用 `office_read` 复核，需要回滚时使用备份
- **PPT**：只给大纲 + 每页要点 + 讲稿，不生成 .pptx。版式设计是审美活，生成的模板通常还不如用户自己套

## 四、常见错误

| 错误 | 正确做法 |
|---|---|
| 用 `read_file` 读 .xlsx | 用 `office_read` |
| 自己写 openpyxl 脚本拼样式 | 用 `office_write`，样式已内置 |
| 大表一次全读进上下文 | `sheet` 指定工作表、`max_rows` 限制行数 |
| 直接覆盖已有文件 | 先读出内容再重写，或明确告知用户会覆盖 |
| 凭空猜 Word 段落序号 | 先 `office_read` 拿段落序号，再用 `office_word_edit` |
| 用 `office_word_edit` 新建 Word | 它只能修改已有 docx / doc；新报告先交 Markdown |
| 修改 Word 后不复核 | 保持 `backup` / `verify` 开启，保存后复核，同目录备份用于回滚 |
| 把 CSV 当 Excel 交付 | CSV 没有样式、没有多工作表，用户要的是 .xlsx |

## 五、交付前自检

1. 文件真的写出来了吗（看返回的路径与行数）
2. 表头和数据对得上吗（列数一致、没有错位）
3. 数字是数字还是文本（文本会左对齐且影响后续计算）
4. 要不要再 `office_read` 读一遍确认
5. 修改 Word 时，段落序号是否来自 `office_read`，保存后是否复核，同目录备份是否保留以便回滚
