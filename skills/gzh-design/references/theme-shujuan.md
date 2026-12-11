# 公众号排版组件库 —— 书卷

> **使用说明**：本组件库为「书卷」主题，共 14 个组件，全部是**内联样式**的成品片段，可整段复制粘贴进微信公众号后台编辑器。使用方式：按下方装配顺序拼接，只替换示例文字，HTML 结构与数值一律不改。
>
> **设计风格**：纸书感——Georgia／Baskerville 衬线西文打底，章节标题居中、上方压一枚罗马数字与一道短色条，正文段距收紧（20px）、行高放到 1.95，加粗用 900 黑字，配图上下各一道双线做画框，章节之间以三枚花点分隔，文末一句"— 完 —"收束。读起来像一本装订好的小书，节奏慢、留白厚。适合人文、读书、历史与深度长文；不适合工程文档与数据密集的评测——衬线体在手机上读代码和数字会吃力，也不适合追求现代感、年轻化的账号。
>
> **公众号平台限制须知**：
> - ❌ 不支持 `<style>`／`<script>`、CSS class 与 id、`position:fixed/absolute`、`float`、`@media`／`@keyframes`、`display:grid`
> - ✅ 支持内联 `style`、`display:flex`、`border-top`／`border-bottom`、`text-align`、`letter-spacing`、`writing-mode`（横排场景不用）、`<svg>` 内联图标、`<section>/<p>/<span>/<strong>/<em>/<h2>/<h3>/<h4>/<ul>/<li>/<img>/` 等基础标签
> - ⚠️ 复制时必须带上最外层 `<section>`，微信编辑器靠它保住内边距与外边距
>
> **WeChat 兼容铁律**（下方组件已全部按此写好，二次改动时不得破坏）：
> - 不用 `class`／`id`／`<style>`，所有样式写在 `style` 属性里
> - 每一个可见文字节点都包在 `<span leaf="">` 里，包括纯数字与标点——微信会重排裸文字节点
> - 衬线字体只写在 `font-family` 里、必须带 serif 兜底：`Baskerville, Georgia, 'Times New Roman', serif`，中文自动回落到平台默认宋楷，不做强制指定
> - 双线画框用两层 `<section>` 各带一条 `border-top`／`border-bottom` 叠出来，不用伪元素、不用 `::before/::after`
> - 装饰符号（`✦`／`&ldquo;`／`&mdash;`／`II`）一律用 HTML 实体或纯字符 + `letter-spacing`，不引入图片
> - 左右并排一律 `display:flex`，栏间距靠中间一个定宽的 `<section>` 撑开
> - 行内代码用 `<span>` 模拟（`font-family:Menlo, Consolas, monospace`），不用 `<code>` 标签
> - 图片只保留 `src`／`alt`／`style`，不带 `class`／`data-ratio`／`data-w` 等编辑器内部属性
> - 列表项 `<li>` 内的文字用 `<section>` 或 `<span>` 包一层，`list-style` 走行内写法（本主题用 `circle` 空心圆点）

---

## 设计变量速查表

```
配色（默认档：朱砂）
主色 · 编号／罗马数字／引号／加粗：      #9E3D30   ← primary-color
主色文字 · em／h3 小标题：             #9E3D30   ← primary-ink
主色实底 · 步骤序号圆点／文末短条：      #9E3D30   ← primary-fill
浅底一档 · 大面积浅色块：               #FBF7F7   ← bg-accent-soft
浅底二档 · 结构分层卡／对比右栏：        #F7EFEE   ← bg-accent-color
荧光笔 · 引语细线／强调线：             #E6CDC9   ← highlight-pen
荧光笔浅档 · 浅强调底：                #EFE0DE   ← highlight-soft
中性浅灰底 · 对比左栏／代码底：          #F4F5F7
正文色（衬线正文字）：                  #222222
标题黑（h1／h2／加粗标题）：            #111111   ← 纸书感的黑字骨架
次要文字 · 图注／署名／标签：             #8A8F98   ← text-muted
引语文字：                            #555555
内层细线／表格行线：                    #D9DDE1 ／ #E6E8EB
链接下划线：                          #B9BEC4
未选项圆圈（checklist）：               #C9CED3

排版
正文字号：            15.5px（p，衬线）
正文行高：            1.95
正文字距：            0.3px
段落下间距：          20px（纸书感：段距收紧，靠行高撑开呼吸）
h1（文章主标题）：      24px / 行高 1.5 / 字重 700 / 居中 / 下间距 28px
h2（章节标题）：       20px / 行高 1.55 / 字重 700 / 字距 1px / 居中 / 上间距 14px 下间距 22px（上方配组件 12 的罗马数字 + 28px 色线）
h3（文中子标题）：      16px / 字重 700 / 字距 1.5px / 主色 / 居中 / 上间距 36px 下间距 12px
li（列表项）：          15.5px / 行高 1.85 / 空心圆点
字体栈（正文）：        Baskerville, Georgia, 'Times New Roman', serif
字体栈（中文回落）：     平台默认（-apple-system, 'PingFang SC', 'Microsoft YaHei'）
等宽字体（代码）：      Menlo, Consolas, monospace
最大宽度：             677px（公众号正文容器标准宽度）
容器内边距：           16px 0（正文左右不留额外缩进，行宽交给平台；需要缩进的组件在自身样式里写 padding）
圆角档位：             本主题几乎不用圆角——只有步骤序号（26px 正圆）与对比栏（12px）两处，其余一律直角
线条规格：             外层画框 1px #111111；内层细线 1px #D9DDE1；表格表头 2px #111111
段落间距：             正文 20px；金句卡上下 48px；分隔花点上下 48px；文末区块上 3.2em
```

**换配色**：另有两套预设配色，只需把 `primary-color` 换掉、再按主色重算一遍派生色即可整篇套用——`浅底一档` 取主色 3% 混白、`浅底二档` 取 7% 混白、`荧光笔` 取 20% 混白、`荧光笔浅档` 取 35% 混白，`primary-ink` 与 `primary-fill` 与主色同值。

- **黛蓝** `#2F4A6D`：文人青蓝，学术和研究类内容用它更中性。
- **苍绿** `#3F5E4A`：偏灰的苔绿，适合自然、乡土、慢生活。

---

## 组件索引

| 组件号 | 名称 | 用途一句话 | 对应 Markdown 元素 |
|---|---|---|---|
| 1 | lead 导语 | 上下双线夹住、居中衬线的开篇导语 | 文章开头 `> 引言`（`# 标题` 下的摘要段） |
| 2 | section-title 编号小标题 | 大号 01／02 数字 + 章节名，正文分节主标题 | `## 章节标题`（编号式） |
| 3 | quote-card 金句卡 | 大引号 + 居中衬线金句 + 破折号署名 | `> 金句引用`、他人发言 |
| 4 | stat 数据卡 | 大数字 + 一行注解，并列 2–4 组关键数据 | 核心指标、统计数字列表 |
| 5 | steps 步骤流程 | 圆形序号 + 标题 + 说明，有先后顺序的操作 | 有序列表 `1. 2. 3.` |
| 6 | compare 对比两栏 | 改前／改后左右分栏逐条对照 | 两列对照表、`~~删除~~` 前后对照 |
| 7 | layers 结构分层 | 层名 + 职责，讲清一个系统由哪几层组成 | 嵌套列表（层 → 子项） |
| 8 | checklist 要点清单 | 细线描边 SVG 图标 + 一行要点 | 无序列表 `-`（并列要点） |
| 9 | closing 文末区块 | 主色短条 + 互动引导 + 作者署名 | 文末签名、固定引导语 |
| 10 | article-end 文末收尾 | 居中一句"— 完 —"，纸书式的终章记号 | 正文与签名之间的 `---` |
| 11 | li-label 列表标签 | 900 重加粗标题 + 一行说明的清单 | 无序列表 `- **标签**：说明` |
| 12 | h2-deco 小标题装饰 | 罗马数字 + 一道短色条，压在 h2 标题上方 | `## 章节标题`（书卷式主用法） |
| 13 | hr-deco 分隔装饰 | 三枚花点 `✦ ✦ ✦`，替代水平线的章节分隔 | `---` 分割线 |
| 14 | img-deco 配图画框 | 上下双线夹一层细线，把配图隔进画面 | `![说明](图片)` |

---

## 组件 1 lead 导语

**用途**：文章开头的一段导语——用两三句话说清「这篇讲什么、为什么值得读」。

**来源**：`components/lead.yaml` + `components/shu/lead.yaml`

```html
<section style="margin:0 0 40px; padding:18px 0; border-top:1px solid #111111; border-bottom:1px solid #111111;"><section style="font-family:Georgia, serif; font-size:16px; line-height:1.95; letter-spacing:0.4px; color:#222222; text-align:center;"><section style="margin:0 0 0.9em;"><span leaf="">GPT-6 Astra 在 ARC-AGI-3 上拿到 99.9%，但这不是 AGI 的毕业证，更像一张考卷的退休通知。</span></section><section style="margin:0 0 0;"><span leaf="">真正的问题是：当基准被模型刷满，我们还剩什么可以衡量智能？</span></section></section></section>
```

---

## 组件 2 section-title 编号小标题

**用途**：正文分了 3 段以上、且各段是并列或递进关系时，用编号小标题替代普通 ## 标题。

**来源**：`components/section-title.yaml`

```html
<section style="margin:2.8em 0 1.2em;">
  <section style="display:flex; align-items:baseline;">
    <section style="flex:0 0 auto; font-size:30px; font-weight:800; line-height:1; color:#9E3D30; letter-spacing:-1px;"><span leaf="">01</span></section>
    <section style="flex:1; padding-left:12px; font-size:19px; font-weight:700; color:#1F1F1F; line-height:1.4;"><span leaf="">同一个模型，两个分数</span></section>
  </section>
</section>
```

---

## 组件 3 quote-card 金句卡

**用途**：全文最值得被单独记住、且脱离上下文仍成立的那一句。做成卡片是为了让读者截图转发——

**来源**：`components/quote-card.yaml` + `components/shu/quote-card.yaml`

```html
<section style="margin:48px 22px; text-align:center;"><section style="font-family:Baskerville, Georgia, 'Times New Roman', serif; font-size:64px; line-height:.5; color:#9E3D30; opacity:.35;"><span leaf="">&ldquo;</span></section><section style="font-family:Baskerville, Georgia, 'Times New Roman', serif; font-size:20px; line-height:1.7; color:#111111; margin-top:12px;"><span leaf="">基准分数衡量的是你缺哪个 harness，不是模型的能力上限。</span></section><section style="margin-top:14px; font-family:Baskerville, Georgia, 'Times New Roman', serif; font-size:12.5px; letter-spacing:2px; color:#8A8F98;"><span leaf="">&mdash; AWS 团队 &mdash;</span></section></section>
```

---

## 组件 4 stat 数据卡

**用途**：文章的核心数字。评测、财报解读、行业观察里，读者记不住三段论证，但记得住一个数。

**来源**：`components/stat.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8F98; margin-bottom:14px;"><span leaf="">同一个模型，两个分数</span></section>
  <section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#9E3D30; font-variant-numeric:tabular-nums;"><span leaf="">62.7%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">标准 harness，可跨厂商横向比较</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#9E3D30; font-variant-numeric:tabular-nums;"><span leaf="">99.9%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">Provider Adapter，只能跟自己比</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#9E3D30; font-variant-numeric:tabular-nums;"><span leaf="">37 分</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">两者之差，来自测试框架不是模型</span></section>
  </section>
</section>
```

---

## 组件 5 steps 步骤流程

**用途**：有先后顺序、且顺序错了就做不成的操作流程。教程类文章的主干。

**来源**：`components/steps.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8F98; margin-bottom:16px;"><span leaf="">怎么给一篇文章定媒介</span></section>
  <section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#9E3D30; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">1</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">看账号调性</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">犀利极客走白板，温暖随笔走方格本</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#9E3D30; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">2</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">排除最近三篇</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">避免整个号只剩一种长相</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#9E3D30; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">3</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">本篇全部统一</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">三张图三种媒介像三个人做的</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#9E3D30; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">4</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">再开始生成</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">媒介定死之后才写 prompt</span></section>
    </section>
  </section>
</section>
```

---

## 组件 6 compare 对比两栏

**用途**：两个方案、两个版本、改前改后的逐条对照。左右并排读者能一眼扫出差异，

**来源**：`components/compare.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; font-size:13px; letter-spacing:1px; color:#8A8F98;"><span leaf="">改前</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; font-size:13px; letter-spacing:1px; font-weight:600; color:#9E3D30;"><span leaf="">改后</span></section>
  </section>
  <section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">正文 16px 行高 1.8</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F7EFEE; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">正文 16px 行高 1.95</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">段距 10px 密不透风</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F7EFEE; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">段距 28px 有呼吸感</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">图片挂重投影</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F7EFEE; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">图片零装饰</span></section>
  </section>
</section>
```

---

## 组件 7 layers 结构分层

**用途**：讲一个系统由哪几层组成、每层负责什么。第一列是层名，第二列是该层的职责或子项。

**来源**：`components/layers.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8F98; margin-bottom:12px;"><span leaf="">一次请求经过什么</span></section>
  <section style="background:#F7EFEE; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#9E3D30;"><span leaf="">界面层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">用户视图、输入校验</span></section>
  </section>
<section style="background:#F7EFEE; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#9E3D30;"><span leaf="">逻辑层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">业务逻辑、服务处理</span></section>
  </section>
<section style="background:#F7EFEE; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#9E3D30;"><span leaf="">数据层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">数据访问、数据库</span></section>
  </section>
</section>
```

---

## 组件 8 checklist 要点清单

**用途**：并列的检查项、要点、待办——**没有先后顺序**的那种。有顺序用 steps。

**来源**：`components/checklist.yaml` + `components/shu/checklist.yaml`

```html
<section style="margin:24px 0;"><section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M2.5 8.5 L6.2 12.2 L13.5 3.8" fill="none" stroke="#9E3D30" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">敏感词过一遍</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><circle cx="8" cy="8" r="6.2" fill="none" stroke="#C9CED3" stroke-width="1.4"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">封面在信息流尺寸下可读</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M8 3 L8 9.4" stroke="#9E3D30" stroke-width="1.4" stroke-linecap="round"/><circle cx="8" cy="12.6" r="1.1" fill="#9E3D30"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">外链会触发安全提示</span></section></section></section>
```

---

## 组件 9 closing 文末区块

**用途**：每篇文章的最后一块，固定放互动引导与作者署名。

**来源**：`components/closing.yaml`

```html
<section style="margin:3.2em 0 0;">
  <section style="width:36px; height:4px; background:#9E3D30; margin-bottom:16px;"></section>
  <section style="font-size:15px; line-height:1.85; color:#8A8F98;"><section style="margin:0 0 0.9em;"><span leaf="">你最近一次因为某个基准分改变技术选型是什么时候？评论区聊聊你被哪个榜单坑过。</span></section><section style="margin:0 0 0;"><span leaf="">觉得有用的话点个赞、点个在看，顺手加个星标，我们下期见。</span></section></section>
  <section style="margin-top:14px; font-size:13px; letter-spacing:1px; color:#8A8F98; text-align:right;"><span leaf="">马斯</span></section>
</section>
```

---

## 组件 10 article-end 文末收尾

**用途**：正文结束后的收尾装置，落在签名之前，给文章一个明确的结束感。

**来源**：`components/shu/article-end.yaml`

```html
<section style="margin:56px 0 0; text-align:center; font-family:Georgia, serif; font-size:13px; letter-spacing:6px; color:#9E3D30;"><span leaf="">— 完 —</span></section>
```

---

## 组件 11 li-label 列表标签

**用途**：给列表条目加一个加粗小标签加一行说明，用在清单式列表里。

**来源**：`components/shu/li-label.yaml`

```html
<ul style="margin:0 0 22px; padding-left:22px; list-style:circle;"><li style="margin:0 0 12px;"><span style="font-weight:900; color:#111111;"><span leaf="">标题一</span></span><br><span style="font-size:15px; line-height:1.85; color:#555555;"><span leaf="">一句话说明这一条为什么重要</span></span></li>
<li style="margin:0 0 12px;"><span style="font-weight:900; color:#111111;"><span leaf="">标题二</span></span><br><span style="font-size:15px; line-height:1.85; color:#555555;"><span leaf="">再补一句可执行的做法</span></span></li></ul>
```

---

## 组件 12 h2-deco 小标题装饰

**用途**：小标题的装饰层，和 h2 标题本身拼在一起使用（编号、细线一类）。

**来源**：`components/shu/h2-deco.yaml`

```html
<section style="margin:56px 0 0; text-align:center;"><section style="font-family:Baskerville, Georgia, 'Times New Roman', serif; font-size:15px; letter-spacing:4px; color:#9E3D30;"><span leaf="">II</span></section><section style="display:inline-block; width:28px; height:1px; background:#9E3D30; margin-top:8px;"></section></section><h2 style="font-family:Baskerville, Georgia, 'Times New Roman', serif; font-size:20px; font-weight:700; color:#111111; line-height:1.55; letter-spacing:1px; text-align:center; margin:14px 0 22px;"><span leaf="">同一个模型，两个分数</span></h2>
```

---

## 组件 13 hr-deco 分隔装饰

**用途**：章节之间的分隔装置，替代普通的水平线。

**来源**：`components/shu/hr-deco.yaml`

```html
<section style="margin:48px 0; text-align:center; font-family:Georgia, serif; font-size:16px; letter-spacing:10px; color:#9E3D30;"><span leaf="">✦ ✦ ✦</span></section>
```

---

## 组件 14 img-deco 配图画框

**用途**：给配图套一层画框或衬边，把图片和正文隔开。

**来源**：`components/shu/img-deco.yaml`

```html
<section style="margin:32px 0 0; padding:10px 0; border-top:1px solid #111111; border-bottom:1px solid #111111;"><section style="border-top:1px solid #D9DDE1; border-bottom:1px solid #D9DDE1; padding:4px 0;"><span leaf=""><img src="图片URL" alt="配图" style="max-width:100%;height:auto;display:block;margin:0 auto;"></span></section></section>
```

---

## 完整文章模板骨架

按公众号文章从上到下的顺序，装配顺序如下（序号即上文组件号）：

1. **正文外层容器**（不是组件）：`<section style="max-width:677px;margin:0 auto;padding:16px 0;box-sizing:border-box;font-family:Baskerville,Georgia,'Times New Roman',serif;font-size:15.5px;line-height:1.95;letter-spacing:0.3px;color:#222222;">`——本主题不单设容器组件，全文只有这一层，不做整篇深色底。
2. **组件 1 lead 导语**（可选，强烈建议保留）：容器内第一块，上下双线加居中衬线两条，是整篇的"题记"。
3. **组件 12 h2-deco 小标题装饰**（必备，与第 4 步成对出现）：罗马数字 `I／II／III` + 一道 28px 主色短线。
4. **h2 章节标题**（必备）：紧接组件 12 下方，20px 衬线居中、字距 1px；组件 12 与本标题之间不要插任何内容，两者是一个整体。
5. **章节正文**：纯文字叙述用主题 p 样式写，一段 2–4 句；结构化内容从组件 5 steps（有先后顺序）、组件 8 checklist（并列无顺序）、组件 11 li-label（标签 + 说明）中选一至两种。
6. **组件 14 img-deco 配图画框**（可选）：章节里出现配图时用，上下双线把图片隔进画面。
7. **组件 4 stat 数据卡**（可选）：出现 2 组以上可对比数字时用；本主题适合"少量关键数字"，不要连续摆三张数据卡。
8. **组件 7 layers 结构分层**（可选）：讲"由哪几层组成、每层负责什么"时用。
9. **组件 6 compare 对比两栏**（可选）：改前／改后、方案 A／方案 B 的逐条对照。
10. **组件 3 quote-card 金句卡**（可选，全篇 1–2 处）：章节收束一句值得抄下来的话。
11. **组件 13 hr-deco 分隔装饰**（可选）：章节之间需要喘一口气时插三枚花点，代替普通水平线。
12. **重复第 3–11 步**：罗马数字按 I／II／III／IV 递增，直到正文结束。
13. **组件 10 article-end 文末收尾**（可选）：居中一句"— 完 —"，给正文一个纸书式的句号。
14. **组件 9 closing 文末区块**（必备，全文最后一块）：主色短条 + 互动引导两段 + 右侧署名。
15. **隐藏标记**（必备）：正文容器闭合之后放 `<p style="display:none;"><mp-style-type data-value="3"></mp-style-type></p>`，保证样式类型被平台正确识别。

**必备与可选的界线**：

- **必备**：外层容器、组件 12 + h2 这一对（正文 ≥2 段章节时）、组件 9、隐藏标记。
- **强烈建议**：组件 1 与组件 10——一头一尾的题记与"完"字是纸书感成立的关键，删掉会变成普通衬线排版。
- **可选**：其余组件。组件 5／8／11 在同一篇里选一至两种即可；组件 3 金句卡全篇 ≤2 处；组件 13 花点分隔两章之间用一次即可，不必每章都插。
- **体量控制**：全文用组件 12 与组件 2 两种章节标题会互相打架——同一篇里只选一种，书卷式的内容统一用组件 12。

---

## 文章类型 → 组件组合配方表

核心组件构成这篇的排版主旋律，点缀组件按内容出现处插入；一篇文章点缀组件种类 ≤3。

| 文章类型 | 核心组件组合 | 点缀组件 |
|---|---|---|
| 教程／操作指南 | 1 → 12+h2 → 5 → 11 → 9 | 8（开做前的准备清单）、14（步骤截图）、10 |
| 盘点／工具清单 | 1 → 12+h2 → 11 → 6 → 9 | 4（评分、年份）、14（书影图）、13（分组之间） |
| 观点／深度分析 | 1 → 12+h2 → 3 → 7 → 9 | 6（新旧观点对照）、13、10 |
| 访谈／人物特稿 | 1 → 12+h2 → 3 → 5 → 9 | 14（人物照）、6（前后观点变化）、10 |
| 数据复盘／报告 | 1 → 12+h2 → 4 → 6 → 9 | 7（指标口径分层）、8（待办）、13 |
| 生活随笔 | 1 → 12+h2 → 3 → 9 | 13、14（日常配图）、10 |
| 读书笔记／书评 | 1 → 12+h2 → 3（原书引文）→ 11 → 9 | 13、14（书封）、4（页码／版本信息） |

所有类型共用固定结构：外层容器 + 组件 9 closing + 隐藏标记。

---

## Markdown → 书卷 映射规则

| Markdown 元素 | 对应组件／样式 | 说明 |
|---|---|---|
| `# 标题` | 平台后台标题位 + 组件 1 导语首句 | 正文里不再重复大标题；h1 样式保留给导语缺失的场景：24px 衬线居中 |
| 开头 `> 引言` | 组件 1 lead 导语 | 上下各 1px 黑线，文字居中衬线，两条以内 |
| `## 章节标题` | 组件 12 h2-deco + h2（组合使用，首选）；或组件 2 section-title（需要阿拉伯数字编号时） | 组件 12 给罗马数字与色线，紧跟的 h2 给标题文字 |
| `### 子标题` | 主题 h3 | `font-size:16px;font-weight:700;letter-spacing:1.5px;color:#9E3D30;text-align:center;margin:36px 0 12px;` |
| 普通段落 | 主题 p | `font-family:Baskerville, Georgia, 'Times New Roman', serif;font-size:15.5px;line-height:1.95;letter-spacing:0.3px;color:#222222;margin:0 0 20px;` |
| `**加粗文字**` | 主题 strong | `color:#9E3D30;font-weight:900;`——衬线正文里的彩色重加粗，接近古籍朱批 |
| `*斜体文字*` | 主题 em | `font-style:normal;color:#9E3D30;`——不用真斜体，改为主色正体 |
| `[文字](链接)` | 主题 a | `color:#1F1F1F;text-decoration:none;border-bottom:1px solid #B9BEC4;` |
| 行内 `` `code` `` | 等宽浅灰底 `<span>` | `font-family:Menlo, Consolas, monospace;font-size:13.5px;background:#F2F3F5;padding:1px 5px;` |
| ` ``` 多行代码块 ``` ` | 自建浅灰块 | 本主题不设专属代码块组件：`<section>` 浅底 `#F4F5F7`、直角、`padding:18px 22px`、`border-top:1px solid #D9DDE1;border-bottom:1px solid #D9DDE1`、等宽字体 13.5px |
| 无序列表（并列要点） | 组件 8 checklist（带图标）／组件 11 li-label（标签 + 说明） | 需要"核对感"用 8，书评式"名词 + 解释"用 11 |
| 有序列表（步骤） | 组件 5 steps | 主色正圆序号，只有顺序错了会做不成时才用 |
| 嵌套列表（分层） | 组件 7 layers | 层名用主色小字，职责用正文色 |
| 表格（两列对照） | 组件 6 compare | flex 分栏仿表格，左浅灰右浅朱 |
| 表格（多列数据） | 主题 table | 表头上 2px 黑线、下 1px 黑线，13px 加粗左对齐；`td` 用 `#E6E8EB` 行线。列数超过 3 列建议拆成组件 4 数据卡 |
| `![说明](图片)` | 组件 14 img-deco + 主题 figcaption | 画框外黑线、内细线，图片直角不加圆角；`figcaption` 12.5px 衬线居中、字距 1px |
| `> 引用`（金句） | 组件 3 quote-card | Didot 风格大引号 + 20px 衬线居中正文 |
| `> 引用`（资料／出处） | 主题 blockquote | `text-align:center;padding:0 22px;color:#555555;margin:8px 0 24px;`——不加底色不加竖线 |
| `---` 分割线 | 组件 13 hr-deco（首选）／主题 hr | 章节之间用三枚花点；同一小节内部只用 `height:1px;background:#D9DDE1;margin:44px 0;` 的细线 |
| 核心数字／指标 | 组件 4 stat | 数字 30px 主色 800 + 右侧一行灰色说明 |
| 文末总结 | 组件 3 金句卡 或组件 10 article-end | 需要抄下来的一句用 3，只需要句号用 10 |
| 文末固定签名 | 组件 9 closing | 固定放在全文最后，署名文字右对齐 |
