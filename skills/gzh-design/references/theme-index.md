# 主题索引与选择决策表

本表是主题信息的**单一来源**。工作流第 1 步据此向用户展示选项，第 2 步据"组件库文件"列读取对应库，下划线标记时据"正文下划线 CSS"列取值。

每个主题的**英文标识**（用于产物命名 `{中文名}({标识}).html`、Agent 引用）= "组件库文件"列去掉 `theme-` 前缀与 `.md` 后缀。展示给用户仍用中文名。

## 已注册主题

| 主题 | 主色 | 适用场景 | 组件库文件 | 正文下划线 CSS |
|------|------|---------|-----------|---------------|
| 摸鱼绿 | `#059669` emerald | 教程、测评、清单、工具盘点（卡片丰富、信息密度高，默认推荐） | `references/theme-moyu-green.md` | `border-bottom:2px solid #A7F3D0;font-weight:600;` |
| 红白色系 | `#DC2626` 正红 | 深度分析、观点、力量感话题（经典编辑风，编号章节+引言卡+签名区，红色克制点睛） | `references/theme-red-white.md` | `border-bottom:2px solid #FECACA;font-weight:600;` |
| 石墨极简风 | `#52525B` 石墨灰 | 设计、科技评论、专业观点、高端品牌（极简克制、留白理性、全灰阶） | `references/theme-graphite-minimal.md` | `border-bottom:2px solid #52525B;font-weight:600;` |
| 留白禅意风 | `#4A5D52` 墨绿 | 禅意冥想、极简生活、深度随笔、艺术留白（呼吸感最强） | `references/theme-zen-whitespace.md` | `border-bottom:1.5px solid #B5C8BC;font-weight:500;` |
| 摸鱼票据风 | `#059669` emerald | 测评、工具对比、创意评测（票据/门票视觉隐喻，星级评分+编号+硬阴影卡片） | `references/theme-moyu-ticket.md` | `border-bottom:2px solid #A7F3D0;font-weight:600;` |
| 橄榄手记 | `#1e1f23` 墨黑（配橙 `#ed7b2f`） | 内刊手记、深度评测、案例复盘、系统性说明文档（编辑部内刊质感，分节形式多样，信息密度偏高） | `references/theme-olive-journal.md` | `border-bottom:2px solid #ed7b2f;font-weight:600;` |
| 暖橙科技 | `#fc5d1e` 亮橙（配暖米底 `#f7f4f0`、近黑 `#292929`） | 工具测评、活动攻略、系统说明、案例复盘（暖米底 + 亮橙点睛，AutoClaw 官网同款配色） | `references/theme-warm-orange.md` | `border-bottom:2px solid #fc5d1e;font-weight:600;color:#292929;` |
| 亲和 | `#6B5B95` 黛紫 | 教程、职场、面向新手的解释性长文（胶囊标题+圆角 20+灰底圆角引用，气质最软） | `references/theme-qinhe.md` | `border-bottom:2px solid #D9D4E3;font-weight:600;` |
| 资讯 | `#1F6F5F` 墨绿 | 快讯、评测、行业观察（17px 大字+松字距+整句彩色粗体，媒体号语法） | `references/theme-zixun.md` | `border-bottom:2px solid #C5DAD5;font-weight:600;` |
| 书卷 | `#9E3D30` 朱砂 | 人文、读书、历史、深度长文（Georgia 衬线+居中标题+罗马数字，纸书感） | `references/theme-shujuan.md` | `border-bottom:2px solid #E6CDC9;font-weight:600;` |
| 杂志 | `#4A5D6E` 石青 | 品牌故事、人物访谈、生活方式（窄栏+大号章节数字+Didot 小字，配图多时最出彩） | `references/theme-zazhi.md` | `border-bottom:2px solid #D0D5D9;font-weight:600;` |

## 选择建议

- **用户选择制**：用户没指定主题时，把本表全部主题列给用户选（中文名 + 适用场景），不替用户定；最贴合题材的主题可标"（推荐）"放第一位。
- 全自动模式（用户明说"直接排"）才自动选：默认第一行主题，题材明显契合其它主题时选契合项并在交付时说明理由。
- **题材映射（快速对照）**：教培类（教程、职场、新手向解释）→ 亲和；快讯资讯（快讯、评测、行业观察）→ 资讯；人文深度（读书、历史、深度长文）→ 书卷；品牌人物（品牌故事、人物访谈、生活方式）→ 杂志。其余题材按上表"适用场景"列就近匹配。
- 同一篇文章只用一套主题，不混搭。

## 下划线色值的权威性

正文关键词下划线一律用上表"正文下划线 CSS"列的值。组件库里可能有浅色下划线变体，那是可选样式；**正文关键词标记以本表为单一权威来源**，避免双轨。

## 新主题登记流程

1. 把主题组件库写入 `references/theme-{英文标识}.md`（格式要求见 SKILL.md「添加新主题的规范」）。
2. 在上表登记一行；首个/最常用主题放第一行作为默认推荐。
3. 跑 `python3 scripts/component_lint.py .` 确认 0 ERROR。

> 用户想要全新风格时，可走 `references/theme-generator.md` 的自定义主题生成流程：按偏好/参考图生成区块库（预览存 `assets/theme-previews/`），确认后转标准主题库并按上面流程登记。
