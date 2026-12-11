# 公众号排版组件库 —— 亲和

> **使用说明**：本组件库为「亲和」主题，共 11 个组件，全部是**内联样式**的成品片段，可整段复制粘贴进微信公众号后台编辑器。使用方式：按下方装配顺序拼接，只替换示例文字，HTML 结构与数值一律不改。
>
> **设计风格**：圆润友好——实心胶囊章节标题（紫底白字、圆角 999px、居中）、大圆角灰底引用块、荧光笔下划线式的加粗、紫调编号与圆形步骤点。整篇没有一条硬直线，全靠大圆角和色块分层，语气软、门槛低，读者不会一眼觉得难。适合教程、职场、面向新手的解释性长文；不适合严肃议题、财报解读，也不适合调性冷硬极简的品牌号。
>
> **公众号平台限制须知**：
> - ❌ 不支持 `<style>`／`<script>`、CSS class 与 id、`position:fixed/absolute`、`float`、`@media`／`@keyframes`、`display:grid`
> - ✅ 支持内联 `style`、`display:flex`、`border-radius`、`background`、`letter-spacing`、`box-shadow`、`<svg>` 内联图标、`<section>/<p>/<span>/<strong>/<em>/<h2>/<h3>/<ul>/<li>/<img>/<figcaption>` 等基础标签
> - ⚠️ 复制时必须带上最外层 `<section>`，微信编辑器靠它保住内边距与外边距
>
> **WeChat 兼容铁律**（下方组件已全部按此写好，二次改动时不得破坏）：
> - 不用 `class`／`id`／`<style>`，所有样式写在 `style` 属性里
> - 每一个可见文字节点都包在 `<span leaf="">` 里，包括纯数字与标点——微信会重排裸文字节点
> - 胶囊标题靠 `border-radius:999px` + `padding` 实现，不用伪元素、不用 `::before/::after`
> - 左右并排一律 `display:flex`，栏间距靠中间一个定宽的 `<section>` 撑开
> - 行内代码用 `<span>` 模拟（`font-family:Menlo, Consolas, monospace`），不用 `<code>` 标签
> - 图片只保留 `src`／`alt`／`style`，不带 `class`／`data-ratio`／`data-w` 等编辑器内部属性
> - 列表项 `<li>` 内的文字用 `<section>` 或 `<span>` 包一层，`list-style` 走行内写法

---

## 设计变量速查表

```
配色（默认档：黛紫）
主色 · 编号／步骤圆点／强调标签／链接：   #6B5B95   ← primary-color
主色文字 · 行内强调／h3 小标题：        #6B5B95   ← primary-ink
主色实底 · 胶囊章节标题／金句卡背景：     #6B5B95   ← primary-fill
浅底一档 · 大面积浅色块：               #F9F8FB   ← bg-accent-soft
浅底二档 · 导语框／结构分层卡：          #F3F2F7   ← bg-accent-color
荧光笔 · 加粗下划线段／分隔短条：         #D9D4E3   ← highlight-pen
荧光笔浅档 · strong 渐变覆盖色：         #E7E5EE   ← highlight-soft
次要浅灰底 · 对比左栏／代码底：          #F4F5F7
正文色：                              #1F1F1F   ← text-color
次要文字 · 说明／署名／标签：             #8A8F98   ← text-muted
对比左栏文字：                          #5A6068
辅助灰线 · checklist 未选项：           #C9CED3

排版
正文字号：            16px（p）
正文行高：            1.95
正文字距：            0.5px
段落下间距：          26px
h1（文章主标题）：      24px / 行高 1.4 / 字重 800 / 颜色 #1F1F1F / 下间距 28px
h2（胶囊章节标题）：    19px / 行高 1.5 / 字重 700 / 白字 / 实底 primary-fill / 圆角 999px / padding 12px 22px / 居中 / 上间距 56px 下间距 24px
h3（胶囊小标题）：      17px / 行高 1.6 / 字重 700 / primary-ink 字 / 浅底二档 / 圆角 999px / padding 4px 14px / 上间距 36px 下间距 12px
字体栈（正文）：        -apple-system, system-ui, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif（组件不硬编码字体，跟随平台默认的西文无衬线）
等宽字体（代码）：      Menlo, Consolas, monospace
最大宽度：             677px（公众号正文容器标准宽度）
容器内边距：           16px 20px（上下 16px、左右 20px；组件 1 导语用 margin:0 -20px 做出边到边的浅底块）
圆角档位：             12px（卡片）／16px（引用块、图片）／18px（导语框）／20px（金句卡）／999px（胶囊）
段落间距：             正文 26px；导语下 36px；金句卡上下 44px；文末区块上 3.2em
```

**换配色**：另有两套预设配色，只需把 `primary-color` 换掉、再按主色重算一遍派生色即可整篇套用——`浅底一档` 取主色 3% 混白、`浅底二档` 取 7% 混白、`荧光笔` 取 20% 混白、`荧光笔浅档` 取 35% 混白，`primary-ink` 与 `primary-fill` 与主色同值。

- **松绿** `#4E7D6B`：克制的植物绿，适合健康、成长、可持续一类话题。
- **靛蓝** `#3F5F9E`：偏正统的蓝，最保险的一档，企业号与 B 端内容用它不会错。

---

## 组件索引

| 组件号 | 名称 | 用途一句话 | 对应 Markdown 元素 |
|---|---|---|---|
| 1 | lead 导语 | 开篇两三句话说清这篇讲什么、为什么值得读 | 文章开头导语（`# 标题` 下的摘要段） |
| 2 | section-title 编号小标题 | 大号 01／02 数字 + 章节名，正文分节主标题 | `## 章节标题` |
| 3 | quote-card 金句卡 | 紫底白字圆角卡，放全文最值得被单独记住的一句 | `> 金句引用`、结论式加粗段 |
| 4 | stat 数据卡 | 大数字 + 一行注解，并列 2–4 组关键数据 | 核心指标、统计数字列表 |
| 5 | steps 步骤流程 | 圆形序号 + 标题 + 说明，有先后顺序的操作 | 有序列表 `1. 2. 3.` |
| 6 | compare 对比两栏 | 改前／改后左右分栏逐条对照 | 两列对照表、`~~删除~~` 前后对照 |
| 7 | layers 结构分层 | 层名 + 职责，讲清一个系统由哪几层组成 | 嵌套列表（层 → 子项） |
| 8 | checklist 要点清单 | 勾／圈／叹号三种 SVG 图标 + 一行要点 | 无序列表 `-`（并列要点） |
| 9 | closing 文末区块 | 主色短条 + 互动引导 + 作者署名 | 文末签名、固定引导语 |
| 10 | article-end 文末收尾 | 圆角 END 胶囊，给正文一个明确的结束点 | 正文与签名之间的 `---` |
| 11 | li-label 列表标签 | 加粗小标签 + 一行说明的清单式列表 | 无序列表 `- **标签**：说明` |

---

## 组件 1 lead 导语

**用途**：文章开头的一段导语——用两三句话说清「这篇讲什么、为什么值得读」。

**来源**：`components/lead.yaml` + `components/kuai/lead.yaml`

```html
<section style="margin:0 -20px 36px; padding:20px 20px; background:#F3F2F7; border-radius:18px; font-size:17px; line-height:1.9; font-weight:600; color:#1F1F1F;"><section style="margin:0 0 0.9em;"><span leaf="">GPT-6 Astra 在 ARC-AGI-3 上拿到 99.9%，但这不是 AGI 的毕业证，更像一张考卷的退休通知。</span></section><section style="margin:0 0 0;"><span leaf="">真正的问题是：当基准被模型刷满，我们还剩什么可以衡量智能？</span></section></section>
```

---

## 组件 2 section-title 编号小标题

**用途**：正文分了 3 段以上、且各段是并列或递进关系时，用编号小标题替代普通 ## 标题。

**来源**：`components/section-title.yaml`

```html
<section style="margin:2.8em 0 1.2em;">
  <section style="display:flex; align-items:baseline;">
    <section style="flex:0 0 auto; font-size:30px; font-weight:800; line-height:1; color:#6B5B95; letter-spacing:-1px;"><span leaf="">01</span></section>
    <section style="flex:1; padding-left:12px; font-size:19px; font-weight:700; color:#1F1F1F; line-height:1.4;"><span leaf="">同一个模型，两个分数</span></section>
  </section>
</section>
```

---

## 组件 3 quote-card 金句卡

**用途**：全文最值得被单独记住、且脱离上下文仍成立的那一句。做成卡片是为了让读者截图转发——

**来源**：`components/quote-card.yaml` + `components/kuai/quote-card.yaml`

```html
<section style="margin:44px 0; padding:26px 22px; background:#6B5B95; border-radius:20px; color:#FFFFFF;"><section style="font-size:20px; line-height:1.65; font-weight:700;"><span leaf="">基准分数衡量的是你缺哪个 harness，不是模型的能力上限。</span></section><section style="margin-top:14px; font-size:13px; opacity:.8;"><span leaf="">— AWS 团队</span></section></section>
```

---

## 组件 4 stat 数据卡

**用途**：文章的核心数字。评测、财报解读、行业观察里，读者记不住三段论证，但记得住一个数。

**来源**：`components/stat.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8F98; margin-bottom:14px;"><span leaf="">同一个模型，两个分数</span></section>
  <section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#6B5B95; font-variant-numeric:tabular-nums;"><span leaf="">62.7%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">标准 harness，可跨厂商横向比较</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#6B5B95; font-variant-numeric:tabular-nums;"><span leaf="">99.9%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">Provider Adapter，只能跟自己比</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#6B5B95; font-variant-numeric:tabular-nums;"><span leaf="">37 分</span></section>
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
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#6B5B95; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">1</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">看账号调性</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">犀利极客走白板，温暖随笔走方格本</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#6B5B95; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">2</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">排除最近三篇</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">避免整个号只剩一种长相</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#6B5B95; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">3</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">本篇全部统一</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">三张图三种媒介像三个人做的</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#6B5B95; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">4</span></section>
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
    <section style="flex:1; font-size:13px; letter-spacing:1px; font-weight:600; color:#6B5B95;"><span leaf="">改后</span></section>
  </section>
  <section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">正文 16px 行高 1.8</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F3F2F7; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">正文 16px 行高 1.95</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">段距 10px 密不透风</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F3F2F7; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">段距 28px 有呼吸感</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">图片挂重投影</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F3F2F7; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">图片零装饰</span></section>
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
  <section style="background:#F3F2F7; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#6B5B95;"><span leaf="">界面层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">用户视图、输入校验</span></section>
  </section>
<section style="background:#F3F2F7; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#6B5B95;"><span leaf="">逻辑层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">业务逻辑、服务处理</span></section>
  </section>
<section style="background:#F3F2F7; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#6B5B95;"><span leaf="">数据层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">数据访问、数据库</span></section>
  </section>
</section>
```

---

## 组件 8 checklist 要点清单

**用途**：并列的检查项、要点、待办——**没有先后顺序**的那种。有顺序用 steps。

**来源**：`components/checklist.yaml` + `components/kuai/checklist.yaml`

```html
<section style="margin:24px 0;"><section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M2.5 8.5 L6.2 12.2 L13.5 3.8" fill="none" stroke="#6B5B95" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">敏感词过一遍</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><circle cx="8" cy="8" r="6.2" fill="none" stroke="#C9CED3" stroke-width="2"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">封面在信息流尺寸下可读</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M8 3 L8 9.4" stroke="#6B5B95" stroke-width="2" stroke-linecap="round"/><circle cx="8" cy="12.6" r="1.1" fill="#6B5B95"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#1F1F1F;"><span leaf="">外链会触发安全提示</span></section></section></section>
```

---

## 组件 9 closing 文末区块

**用途**：每篇文章的最后一块，固定放互动引导与作者署名。

**来源**：`components/closing.yaml`

```html
<section style="margin:3.2em 0 0;">
  <section style="width:36px; height:4px; background:#6B5B95; margin-bottom:16px;"></section>
  <section style="font-size:15px; line-height:1.85; color:#8A8F98;"><section style="margin:0 0 0.9em;"><span leaf="">你最近一次因为某个基准分改变技术选型是什么时候？评论区聊聊你被哪个榜单坑过。</span></section><section style="margin:0 0 0;"><span leaf="">觉得有用的话点个赞、点个在看，顺手加个星标，我们下期见。</span></section></section>
  <section style="margin-top:14px; font-size:13px; letter-spacing:1px; color:#8A8F98; text-align:right;"><span leaf="">马斯</span></section>
</section>
```

---

## 组件 10 article-end 文末收尾

**用途**：正文结束后的收尾装置，落在签名之前，给文章一个明确的结束感。

**来源**：`components/kuai/article-end.yaml`

```html
<section style="margin:56px 0 0; text-align:center;"><section style="display:inline-block; padding:6px 22px; border-radius:999px; background:#F3F2F7; font-size:12px; letter-spacing:3px; color:#6B5B95;"><span leaf="">END</span></section></section>
```

---

## 组件 11 li-label 列表标签

**用途**：给列表条目加一个加粗小标签加一行说明，用在清单式列表里。

**来源**：`components/kuai/li-label.yaml`

```html
<ul style="margin:0 0 26px; padding-left:22px; list-style:disc;"><li style="margin:0 0 12px;"><span style="font-weight:700; color:#6B5B95;"><span leaf="">标题一</span></span><br><span style="font-size:15.5px; line-height:1.8; color:#555555;"><span leaf="">一句话说明这一条为什么重要</span></span></li>
<li style="margin:0 0 12px;"><span style="font-weight:700; color:#6B5B95;"><span leaf="">标题二</span></span><br><span style="font-size:15.5px; line-height:1.8; color:#555555;"><span leaf="">再补一句可执行的做法</span></span></li></ul>
```

---

## 完整文章模板骨架

按公众号文章从上到下的顺序，装配顺序如下（序号即上文组件号）：

1. **正文外层容器**（不是组件）：`<section style="max-width:677px;margin:0 auto;padding:16px 20px;box-sizing:border-box;font-size:16px;line-height:1.95;letter-spacing:0.5px;color:#1F1F1F;font-family:-apple-system,system-ui,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;">`——本主题不单设容器组件，全文只有这一层，不做整篇深色底。
2. **组件 1 lead 导语**（可选，强烈建议保留）：容器内第一块，自带 `margin:0 -20px 36px`，左右顶到容器边缘。
3. **组件 2 section-title 编号小标题（01）**（必备）：第一章入口，数字取主色。
4. **章节正文**：从组件 5 steps（有先后顺序）、组件 8 checklist（并列无顺序）、组件 11 li-label（标签 + 说明）中选一至两种；纯文字叙述直接用主题 p 样式写。
5. **组件 4 stat 数据卡**（可选）：章节里出现 2 组以上可对比数字时，插在论证段之后。
6. **组件 7 layers 结构分层**（可选）：需要讲"由哪几层组成、每层负责什么"时用。
7. **组件 6 compare 对比两栏**（可选）：改前／改后、方案 A／方案 B 的逐条对照。
8. **组件 3 quote-card 金句卡**（可选，全篇 1–2 处）：章节收束一句能被读者截图转发的话。
9. **组件 2 编号递增到 02／03……**：重复第 3–8 步，直到正文结束；分节样式统一用组件 2，不要中途换成其它标题形式。
10. **组件 10 article-end 文末收尾**（可选）：正文写完后的视觉分段，圆角 END 胶囊居中。
11. **组件 9 closing 文末区块**（必备，全文最后一块）：主色短条 + 互动引导两段 + 右侧署名。
12. **隐藏标记**（必备）：正文容器闭合之后放 `<p style="display:none;"><mp-style-type data-value="3"></mp-style-type></p>`，保证样式类型被平台正确识别。

**必备与可选的界线**：

- **必备**：外层容器、组件 2（正文 ≥3 段章节时）、组件 9、隐藏标记。
- **强烈建议**：组件 1——亲和的软语气靠一段浅底导语先落地，缺了导语整篇会显得单薄。
- **可选**：其余组件。组件 5／8／11 在同一篇里选一至两种即可，三种全上会乱；组件 3 金句卡全篇 ≤2 处；组件 4 数据卡全篇 ≤2 处；组件 10 只在正文确实结束时出现一次。

---

## 文章类型 → 组件组合配方表

核心组件构成这篇的排版主旋律，点缀组件按内容出现处插入；一篇文章点缀组件种类 ≤3。

| 文章类型 | 核心组件组合 | 点缀组件 |
|---|---|---|
| 教程／操作指南 | 1 → 2 → 5 → 11 → 9 | 8（开做前的准备清单）、3（一句话总结）、4（耗时／成本数据） |
| 盘点／工具清单 | 1 → 2 → 11 → 6 → 9 | 4（条目数量、评分）、8（筛选标准）、3（推荐结论） |
| 观点／深度分析 | 1 → 2 → 7 → 3 → 9 | 6（新旧观点对照）、4（论据数据）、10 |
| 访谈／人物特稿 | 1 → 2 → 3 → 6 → 9 | 5（人物经历分段）、4（关键节点数据）、10 |
| 数据复盘／报告 | 1 → 2 → 4 → 7 → 9 | 6（同比／环比对照）、8（下一步待办）、3（结论句） |
| 生活随笔 | 1 → 2 → 3 → 9 | 10、6（前后心情对照）、4（数字化的日常） |
| 产品发布／功能介绍 | 1 → 2 → 7 → 4 → 9 | 6（旧版／新版）、5（上手三步）、3（一句话卖点） |

所有类型共用固定结构：外层容器 + 组件 9 closing + 隐藏标记。

---

## Markdown → 亲和 映射规则

| Markdown 元素 | 对应组件／样式 | 说明 |
|---|---|---|
| `# 标题` | 平台后台标题位 + 组件 1 导语首句 | 正文里不再重复大标题，h1 只在导语缺失时用 |
| 开头 `> 引言` | 组件 1 lead 导语 | 两条以内，第 1 条讲"讲什么"，第 2 条讲"为什么值得读" |
| `## 章节标题` | 组件 2 section-title | 编号 01／02／03…，数字是主色 30px |
| `### 子标题` | 主题 h3 胶囊小标题 | `font-size:17px;font-weight:700;color:#6B5B95;background:#F3F2F7;border-radius:999px;padding:4px 14px;display:inline-block;` |
| 普通段落 | 主题 p | `font-size:16px;line-height:1.95;letter-spacing:0.5px;color:#1F1F1F;margin:0 0 26px;` |
| `**加粗文字**` | 主题 strong（荧光笔） | `color:#1F1F1F;font-weight:700;background:linear-gradient(transparent 74%,#E7E5EE 74%);` |
| `*斜体文字*` | 主题 em | `font-style:normal;color:#6B5B95;font-weight:600;`——正体主色，不用真斜体 |
| `[文字](链接)` | 主题 a | `color:#6B5B95;text-decoration:none;font-weight:500;`（公众号外链会转成安全提示页） |
| 行内 `` `code` `` | 等宽浅灰底 `<span>` | `font-family:Menlo, Consolas, monospace;font-size:14px;background:#F2F3F5;padding:1px 6px;border-radius:6px;` |
| ` ``` 多行代码块 ``` ` | 自建浅灰块 | 本主题不设专属代码块组件：`<section>` 浅底 `#F4F5F7`、圆角 12px、`padding:16px`、`border-left:4px solid #6B5B95`、等宽字体 14px |
| 无序列表（并列要点） | 组件 8 checklist（带图标）／组件 11 li-label（标签 + 说明） | 需要"检查感"用 8，需要"名词 + 解释"用 11 |
| 有序列表（步骤） | 组件 5 steps | 只有顺序错了会做不成时才用 |
| 嵌套列表（分层） | 组件 7 layers | 层名用主色小字，职责用正文色 |
| 表格（两列对照） | 组件 6 compare | flex 分栏仿表格，浅灰左栏 + 浅紫右栏 |
| 表格（多列数据） | 主题 table | 微信支持 `<table>`；`th` 用主色实底白字、`td` 用 `border-bottom:1px solid #EEF0F2`；列数超过 3 列在手机上会挤，建议拆成组件 4 数据卡或组件 7 分层 |
| `![说明](图片)` | 主题 img + figcaption | `img` 圆角 16px、宽度 100%；`figcaption` 居中 13px `#8A8F98`、上下间距 10px／32px |
| `> 引用`（金句） | 组件 3 quote-card | 紫底白字，圆形 20px 大圆角 |
| `> 引用`（资料／出处） | 主题 blockquote | `background:#F5F6F8;border-left:5px solid #D9D4E3;border-radius:0 16px 16px 0;padding:16px 18px;` |
| `---` 分割线 | 主题 hr | `height:6px;width:48px;background:#D9D4E3;border-radius:3px;margin:52px auto;`——短粗圆头，不是整行细线 |
| 核心数字／指标 | 组件 4 stat | 数字 30px 主色 800 + 右侧一行说明 |
| 文末总结 | 组件 3 金句卡 或组件 10 article-end | 需要记住一句话用 3，只需要视觉收尾用 10 |
| 文末固定签名 | 组件 9 closing | 固定放在全文最后，署名文字右对齐 |
