# 公众号排版组件库 —— 杂志

> **使用说明**：本组件库为「杂志」主题，共 13 个组件，全部是**内联样式**的成品片段，可整段复制粘贴进微信公众号后台编辑器。使用方式：按下方装配顺序拼接，只替换示例文字，HTML 结构与数值一律不改。
>
> **设计风格**：杂志风——Didot／Bodoni 的英文小字与大号章节数字做版面纹理，正文走窄栏（左右各缩进 14px）、行高放到 2.0、字距 0.4px，段落之间留大片空白；章节标题由一枚 42px 的编号加一道细线领起，章节之间用一条手绘感的 S 曲线分隔，文末一枚 54px 的 END 圆章收尾。整体克制、编辑感强，版面感有一半靠配图撑起来。适合品牌故事、人物访谈、生活方式；不适合纯文字无配图的稿子，也不适合信息型短文——窄栏加大留白会让读者觉得话说得太少。
>
> **公众号平台限制须知**：
> - ❌ 不支持 `<style>`／`<script>`、CSS class 与 id、`position:fixed/absolute`、`float`、`@media`／`@keyframes`、`display:grid`
> - ✅ 支持内联 `style`、`display:flex`、`writing-mode:vertical-rl`（竖排英文小字靠它）、`letter-spacing`、`border-left`、`text-transform`、`<svg>` 内联图形、`<section>/<p>/<span>/<strong>/<em>/<h2>/<h3>/<ul>/<li>/<img>/` 等基础标签
> - ⚠️ 复制时必须带上最外层 `<section>`，微信编辑器靠它保住内边距与外边距
>
> **WeChat 兼容铁律**（下方组件已全部按此写好，二次改动时不得破坏）：
> - 不用 `class`／`id`／`<style>`，所有样式写在 `style` 属性里
> - 每一个可见文字节点都包在 `<span leaf="">` 里，包括纯数字与标点——微信会重排裸文字节点
> - 竖排标签（`writing-mode:vertical-rl`）必须给外层 `<section>` 一个固定高度，否则在部分安卓机型上会被压扁
> - SVG 里的文字用 `<text>` 元素，不用 `<span>`；S 曲线与圆章完全由路径与描边构成，不引入图片
> - 装饰性细线一律 `height:1px` + 背景色，不用 `<hr>` 的默认样式
> - 左右并排一律 `display:flex`，栏间距靠 `margin-right`／定宽空 `<section>` 撑开
> - 行内代码用 `<span>` 模拟（`font-family:Menlo, Consolas, monospace`），不用 `<code>` 标签
> - 图片只保留 `src`／`alt`／`style`，不带 `class`／`data-ratio`／`data-w` 等编辑器内部属性
> - 列表项 `<li>` 内的文字用 `<section>` 或 `<span>` 包一层，`list-style` 走行内写法（本主题用 `circle` 空心圆点）

---

## 设计变量速查表

```
配色（默认档：石青）
主色 · 章节编号／竖排标签／S 曲线／END 圆章： #4A5D6E   ← primary-color
主色文字 · em／加粗／h3 小标题：          #4A5D6E   ← primary-ink
主色实底 · 步骤序号圆点／文末短条：        #4A5D6E   ← primary-fill
浅底一档 · 大面积浅色块：                #F8F9F9   ← bg-accent-soft
浅底二档 · 结构分层卡／对比右栏：           #F1F2F3   ← bg-accent-color
荧光笔 · 强调线／引用细线：               #D0D5D9   ← highlight-pen
荧光笔浅档 · 浅强调底：                  #E2E5E8   ← highlight-soft
中性浅灰底 · 对比左栏／代码底：            #F4F5F7
正文色：                                #1F1F1F   ← text-color
段落正文色（略浅一档，杂志正文）：          #2A2A2A
次要文字 · 竖排标签／图注／署名：           #8A8A8A   ← text-muted
引语文字：                              #555555
内层细线：                              #D9DDE1 ／ #C9CED3 ／ #EEF0F2（由粗到细）

排版
正文字号：            15px（p，窄栏）
正文行高：            2.0
正文字距：            0.4px
段落间距：            下间距 24px、左右缩进 14px（窄栏是这套版面的骨架）
h1（文章主标题）：      24px / 行高 1.5 / 字重 600 / 字距 1px / 左右缩进 14px / 下间距 24px
h2（章节标题）：       19px / 行高 1.55 / 字重 600 / 字距 1px / 左右缩进 14px / 上间距 12px 下间距 20px
h3（文中子标题）：      15px / 字重 600 / 字距 2.5px / 主色 / 左右缩进 14px / 上间距 36px 下间距 12px
li（列表项）：          15px / 行高 1.9 / 字距 0.3px / 空心圆点
字体栈（正文）：        -apple-system, system-ui, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif（组件不硬编码正文无衬线字体）
字体栈（英文装饰）：     Didot, 'Bodoni 72', Baskerville, serif——只用于竖排标签、章节大编号、引号、END 圆章
等宽字体（代码）：      Menlo, Consolas, monospace
最大宽度：             677px（公众号正文容器标准宽度）
容器内边距：           16px 14px（上下 16px、左右 14px）
圆角档位：             全篇基本不用圆角——只有步骤序号（26px 正圆）与对比栏（12px）两处，其余一律直角
线条规格：             1px 细线贯穿全篇，颜色按 `#C9CED3`（表头）→ `#D9DDE1`（主体分隔）→ `#EEF0F2`（表格行）分三档
留白规格：             分隔曲线上下 56px；END 圆章上 80px；文末区块上 3.2em
```

**换配色**：另有两套预设配色，只需把 `primary-color` 换掉、再按主色重算一遍派生色即可整篇套用——`浅底一档` 取主色 3% 混白、`浅底二档` 取 7% 混白、`荧光笔` 取 20% 混白、`荧光笔浅档` 取 35% 混白，`primary-ink` 与 `primary-fill` 与主色同值。

- **驼褐** `#8A6A4B`：暖棕，适合食物、旅行、手作一类有温度的题材。
- **铁锈** `#9C4F3B`：偏橙的红棕，人物和故事类稿子用它更有情绪。

---

## 组件索引

| 组件号 | 名称 | 用途一句话 | 对应 Markdown 元素 |
|---|---|---|---|
| 1 | lead 导语 | 左侧竖排 Feature 小字 + 右侧窄栏导语，末尾一道主色短线 | 文章开头 `> 引言`（`# 标题` 下的摘要段） |
| 2 | section-title 编号小标题 | 大号 01／02 数字 + 章节名，正文分节主标题 | `## 章节标题`（阿拉伯数字编号式） |
| 3 | quote-card 金句卡 | Didot 大引号 + 21px 正文 + 字距 3px 的署名 | `> 金句引用`、人物发言 |
| 4 | stat 数据卡 | 大数字 + 一行注解，并列 2–4 组关键数据 | 核心指标、统计数字列表 |
| 5 | steps 步骤流程 | 圆形序号 + 标题 + 说明，有先后顺序的操作 | 有序列表 `1. 2. 3.` |
| 6 | compare 对比两栏 | 改前／改后左右分栏逐条对照 | 两列对照表、`~~删除~~` 前后对照 |
| 7 | layers 结构分层 | 层名 + 职责，讲清一个系统由哪几层组成 | 嵌套列表（层 → 子项） |
| 8 | checklist 要点清单 | 细线描边 SVG 图标 + 一行要点 | 无序列表 `-`（并列要点） |
| 9 | closing 文末区块 | 主色短条 + 互动引导 + 作者署名 | 文末签名、固定引导语 |
| 10 | article-end 文末收尾 | 54px 的 END 圆章，杂志式的终页记号 | 正文与签名之间的 `---` |
| 11 | li-label 列表标签 | 600 字重标签 + 一行说明的清单 | 无序列表 `- **标签**：说明` |
| 12 | h2-deco 小标题装饰 | Didot 42px 大编号 + 一道细线，压在 h2 标题上方 | `## 章节标题`（杂志式主用法） |
| 13 | hr-deco 分隔装饰 | 一条手绘感 S 曲线，替代水平线的章节分隔 | `---` 分割线 |

---

## 组件 1 lead 导语

**用途**：文章开头的一段导语——用两三句话说清「这篇讲什么、为什么值得读」。

**来源**：`components/lead.yaml` + `components/yi/lead.yaml`

```html
<section style="margin:6px 14px 48px; display:flex; align-items:flex-start;"><section style="flex:0 0 auto; width:22px; margin-right:16px;"><section style="writing-mode:vertical-rl; font-family:Didot, 'Bodoni 72', Baskerville, serif; font-size:11px; letter-spacing:5px; color:#8A8A8A; text-transform:uppercase; height:120px;"><span leaf="">Feature</span></section></section><section style="flex:1;"><section style="font-size:17px; line-height:1.95; letter-spacing:0.5px; color:#1F1F1F;"><section style="margin:0 0 0.9em;"><span leaf="">GPT-6 Astra 在 ARC-AGI-3 上拿到 99.9%，但这不是 AGI 的毕业证，更像一张考卷的退休通知。</span></section><section style="margin:0 0 0;"><span leaf="">真正的问题是：当基准被模型刷满，我们还剩什么可以衡量智能？</span></section></section><section style="width:36px; height:1px; background:#4A5D6E; margin-top:24px;"></section></section></section>
```

---

## 组件 2 section-title 编号小标题

**用途**：正文分了 3 段以上、且各段是并列或递进关系时，用编号小标题替代普通 ## 标题。

**来源**：`components/section-title.yaml`

```html
<section style="margin:2.8em 0 1.2em;">
  <section style="display:flex; align-items:baseline;">
    <section style="flex:0 0 auto; font-size:30px; font-weight:800; line-height:1; color:#4A5D6E; letter-spacing:-1px;"><span leaf="">01</span></section>
    <section style="flex:1; padding-left:12px; font-size:19px; font-weight:700; color:#1F1F1F; line-height:1.4;"><span leaf="">同一个模型，两个分数</span></section>
  </section>
</section>
```

---

## 组件 3 quote-card 金句卡

**用途**：全文最值得被单独记住、且脱离上下文仍成立的那一句。做成卡片是为了让读者截图转发——

**来源**：`components/quote-card.yaml` + `components/yi/quote-card.yaml`

```html
<section style="margin:56px 14px;"><section style="font-family:Didot, 'Bodoni 72', Baskerville, serif; font-size:72px; line-height:.55; color:#4A5D6E; opacity:.3;"><span leaf="">&ldquo;</span></section><section style="font-size:21px; line-height:1.75; letter-spacing:0.5px; color:#1F1F1F; margin-top:10px;"><span leaf="">基准分数衡量的是你缺哪个 harness，不是模型的能力上限。</span></section><section style="margin-top:18px; font-size:11px; letter-spacing:3px; color:#8A8A8A;"><span leaf="">&mdash;&nbsp;&nbsp;AWS 团队</span></section></section>
```

---

## 组件 4 stat 数据卡

**用途**：文章的核心数字。评测、财报解读、行业观察里，读者记不住三段论证，但记得住一个数。

**来源**：`components/stat.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8A8A; margin-bottom:14px;"><span leaf="">同一个模型，两个分数</span></section>
  <section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#4A5D6E; font-variant-numeric:tabular-nums;"><span leaf="">62.7%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8A8A;"><span leaf="">标准 harness，可跨厂商横向比较</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#4A5D6E; font-variant-numeric:tabular-nums;"><span leaf="">99.9%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8A8A;"><span leaf="">Provider Adapter，只能跟自己比</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#4A5D6E; font-variant-numeric:tabular-nums;"><span leaf="">37 分</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8A8A;"><span leaf="">两者之差，来自测试框架不是模型</span></section>
  </section>
</section>
```

---

## 组件 5 steps 步骤流程

**用途**：有先后顺序、且顺序错了就做不成的操作流程。教程类文章的主干。

**来源**：`components/steps.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8A8A; margin-bottom:16px;"><span leaf="">怎么给一篇文章定媒介</span></section>
  <section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#4A5D6E; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">1</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">看账号调性</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8A8A; line-height:1.7;"><span leaf="">犀利极客走白板，温暖随笔走方格本</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#4A5D6E; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">2</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">排除最近三篇</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8A8A; line-height:1.7;"><span leaf="">避免整个号只剩一种长相</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#4A5D6E; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">3</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">本篇全部统一</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8A8A; line-height:1.7;"><span leaf="">三张图三种媒介像三个人做的</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#4A5D6E; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">4</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#1F1F1F; line-height:1.5;"><span leaf="">再开始生成</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8A8A; line-height:1.7;"><span leaf="">媒介定死之后才写 prompt</span></section>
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
    <section style="flex:1; font-size:13px; letter-spacing:1px; color:#8A8A8A;"><span leaf="">改前</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; font-size:13px; letter-spacing:1px; font-weight:600; color:#4A5D6E;"><span leaf="">改后</span></section>
  </section>
  <section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">正文 16px 行高 1.8</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F1F2F3; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">正文 16px 行高 1.95</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">段距 10px 密不透风</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F1F2F3; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">段距 28px 有呼吸感</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">图片挂重投影</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#F1F2F3; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#1F1F1F;"><span leaf="">图片零装饰</span></section>
  </section>
</section>
```

---

## 组件 7 layers 结构分层

**用途**：讲一个系统由哪几层组成、每层负责什么。第一列是层名，第二列是该层的职责或子项。

**来源**：`components/layers.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8A8A; margin-bottom:12px;"><span leaf="">一次请求经过什么</span></section>
  <section style="background:#F1F2F3; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#4A5D6E;"><span leaf="">界面层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">用户视图、输入校验</span></section>
  </section>
<section style="background:#F1F2F3; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#4A5D6E;"><span leaf="">逻辑层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">业务逻辑、服务处理</span></section>
  </section>
<section style="background:#F1F2F3; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#4A5D6E;"><span leaf="">数据层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#1F1F1F;"><span leaf="">数据访问、数据库</span></section>
  </section>
</section>
```

---

## 组件 8 checklist 要点清单

**用途**：并列的检查项、要点、待办——**没有先后顺序**的那种。有顺序用 steps。

**来源**：`components/checklist.yaml` + `components/yi/checklist.yaml`

```html
<section style="margin:24px 14px;"><section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:24px; padding-top:5px;"><svg width="15" height="15" viewBox="0 0 16 16" style="display:block;"><path d="M2.5 8.5 L6.2 12.2 L13.5 3.8" fill="none" stroke="#4A5D6E" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></svg></section><section style="flex:1; font-size:15px; line-height:1.85; color:#2A2A2A;"><span leaf="">敏感词过一遍</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:24px; padding-top:5px;"><svg width="15" height="15" viewBox="0 0 16 16" style="display:block;"><circle cx="8" cy="8" r="6" fill="none" stroke="#C9CED3" stroke-width="1"/></svg></section><section style="flex:1; font-size:15px; line-height:1.85; color:#2A2A2A;"><span leaf="">封面在信息流尺寸下可读</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:24px; padding-top:5px;"><svg width="15" height="15" viewBox="0 0 16 16" style="display:block;"><path d="M8 3 L8 9.4" stroke="#4A5D6E" stroke-width="1.2" stroke-linecap="round"/><circle cx="8" cy="12.4" r="0.9" fill="#4A5D6E"/></svg></section><section style="flex:1; font-size:15px; line-height:1.85; color:#2A2A2A;"><span leaf="">外链会触发安全提示</span></section></section></section>
```

---

## 组件 9 closing 文末区块

**用途**：每篇文章的最后一块，固定放互动引导与作者署名。

**来源**：`components/closing.yaml`

```html
<section style="margin:3.2em 0 0;">
  <section style="width:36px; height:4px; background:#4A5D6E; margin-bottom:16px;"></section>
  <section style="font-size:15px; line-height:1.85; color:#8A8A8A;"><section style="margin:0 0 0.9em;"><span leaf="">你最近一次因为某个基准分改变技术选型是什么时候？评论区聊聊你被哪个榜单坑过。</span></section><section style="margin:0 0 0;"><span leaf="">觉得有用的话点个赞、点个在看，顺手加个星标，我们下期见。</span></section></section>
  <section style="margin-top:14px; font-size:13px; letter-spacing:1px; color:#8A8A8A; text-align:right;"><span leaf="">马斯</span></section>
</section>
```

---

## 组件 10 article-end 文末收尾

**用途**：正文结束后的收尾装置，落在签名之前，给文章一个明确的结束感。

**来源**：`components/yi/article-end.yaml`

```html
<section style="margin:80px 0 0; text-align:center;"><svg width="54" height="54" viewBox="0 0 54 54" style="display:block; margin:0 auto;"><circle cx="27" cy="27" r="26" fill="none" stroke="#4A5D6E" stroke-width="1"/><text x="27" y="31" text-anchor="middle" font-family="Didot, serif" font-size="11" letter-spacing="2.5" fill="#4A5D6E">END</text></svg></section>
```

---

## 组件 11 li-label 列表标签

**用途**：给列表条目加一个加粗小标签加一行说明，用在清单式列表里。

**来源**：`components/yi/li-label.yaml`

```html
<ul style="margin:0 14px 24px; padding-left:18px; list-style:circle;"><li style="margin:0 0 14px;"><span style="font-weight:600; color:#1F1F1F;"><span leaf="">标题一</span></span><br><span style="font-size:15px; line-height:1.85; color:#555555;"><span leaf="">一句话说明这一条为什么重要</span></span></li>
<li style="margin:0 0 14px;"><span style="font-weight:600; color:#1F1F1F;"><span leaf="">标题二</span></span><br><span style="font-size:15px; line-height:1.85; color:#555555;"><span leaf="">再补一句可执行的做法</span></span></li></ul>
```

---

## 组件 12 h2-deco 小标题装饰

**用途**：小标题的装饰层，和 h2 标题本身拼在一起使用（编号、细线一类）。

**来源**：`components/yi/h2-deco.yaml`

```html
<section style="margin:64px 14px 0; display:flex; align-items:flex-end;"><section style="flex:0 0 auto; font-family:Didot, 'Bodoni 72', Baskerville, serif; font-size:42px; line-height:1; color:#4A5D6E; letter-spacing:-1px;"><span leaf="">02</span></section><section style="flex:1; height:1px; background:#D9DDE1; margin:0 0 10px 16px;"></section></section><h2 style="font-size:19px; font-weight:600; letter-spacing:1px; color:#1F1F1F; line-height:1.55; margin:12px 14px 20px;"><span leaf="">同一个模型，两个分数</span></h2>
```

---

## 组件 13 hr-deco 分隔装饰

**用途**：章节之间的分隔装置，替代普通的水平线。

**来源**：`components/yi/hr-deco.yaml`

```html
<section style="margin:56px 14px;"><svg width="180" height="22" viewBox="0 0 180 22" style="display:block;"><path d="M0 11 C36 -3 72 25 108 11 C132 2 156 4 180 11" fill="none" stroke="#4A5D6E" stroke-width="1" stroke-linecap="round"/></svg></section>
```

---

## 完整文章模板骨架

按公众号文章从上到下的顺序，装配顺序如下（序号即上文组件号）：

1. **正文外层容器**（不是组件）：`<section style="max-width:677px;margin:0 auto;padding:16px 14px;box-sizing:border-box;font-size:15px;line-height:2.0;letter-spacing:0.4px;color:#1F1F1F;">`——本主题不单设容器组件，全文只有这一层，不做整篇深色底。
2. **组件 1 lead 导语**（可选，强烈建议保留）：容器内第一块，左侧竖排 Feature 是这套版面的第一道纹理。
3. **组件 12 h2-deco 小标题装饰**（必备，与第 4 步成对出现）：Didot 42px 大编号 + 右侧一道渐隐细线。
4. **h2 章节标题**（必备）：紧接组件 12 下方，19px 字重 600、字距 1px、左右缩进 14px；组件 12 与本标题之间不插任何内容，两者是一个整体。
5. **章节正文**：纯文字叙述用主题 p 样式写，一段 2–3 句、段间留 24px；结构化内容从组件 5 steps（有先后顺序）、组件 8 checklist（并列无顺序）、组件 11 li-label（标签 + 说明）中选一至两种。
6. **配图**（可选但重要）：本主题版面感有一半靠图撑，每个大章至少一张，图片宽度 100%、不加圆角不加阴影，图注 11px 字距 2px 全大写。
7. **组件 4 stat 数据卡**（可选）：出现 2 组以上可对比数字时用，数字列宽固定 96px 保证对齐。
8. **组件 7 layers 结构分层**（可选）：讲"由哪几层组成、每层负责什么"时用。
9. **组件 6 compare 对比两栏**（可选）：改前／改后、方案 A／方案 B 的逐条对照。
10. **组件 3 quote-card 金句卡**（可选，全篇 1–2 处）：人物发言或一句情绪落点，Didot 大引号领起。
11. **组件 13 hr-deco 分隔装饰**（可选）：章节之间插一条 S 曲线，代替普通水平线；上下各 56px 留白。
12. **重复第 3–11 步**：编号按 01／02／03 递增，直到正文结束。
13. **组件 10 article-end 文末收尾**（可选）：54px END 圆章居中，上留白 80px。
14. **组件 9 closing 文末区块**（必备，全文最后一块）：主色短条 + 互动引导两段 + 右侧署名。
15. **隐藏标记**（必备）：正文容器闭合之后放 `<p style="display:none;"><mp-style-type data-value="3"></mp-style-type></p>`，保证样式类型被平台正确识别。

**必备与可选的界线**：

- **必备**：外层容器、组件 12 + h2 这一对（正文 ≥2 段章节时）、组件 9、隐藏标记。
- **强烈建议**：组件 1 与组件 10——竖排 Feature 与 END 圆章是杂志感的一头一尾，删掉整篇会退化成普通窄栏排版。
- **可选**：其余组件。组件 5／8／11 在同一篇里选一至两种即可；组件 3 金句卡全篇 ≤2 处；组件 13 分隔曲线两章之间用一次即可。
- **体量控制**：同一篇里只选一种章节标题——杂志式内容统一用组件 12；组件 2（阿拉伯数字 + 章节名）留给需要连续编号的长篇。窄栏留白是这套的成本，正文总量建议控制在 2500 字以内，太长会显得满地空白。

---

## 文章类型 → 组件组合配方表

核心组件构成这篇的排版主旋律，点缀组件按内容出现处插入；一篇文章点缀组件种类 ≤3。

| 文章类型 | 核心组件组合 | 点缀组件 |
|---|---|---|
| 教程／操作指南 | 1 → 12+h2 → 5 → 11 → 9 | 8（开做前的准备清单）、配图（步骤截图）、10 |
| 盘点／工具清单 | 1 → 12+h2 → 11 → 6 → 9 | 配图（单品图）、4（价格、年份）、13 |
| 观点／深度分析 | 1 → 12+h2 → 3 → 7 → 9 | 6（新旧观点对照）、13、10 |
| 访谈／人物特稿 | 1 → 12+h2 → 3 → 5 → 9 | 配图（人物照，每章一张）、6（前后观点变化）、10 |
| 数据复盘／报告 | 1 → 12+h2 → 4 → 6 → 9 | 7（指标口径分层）、8（待办）、13 |
| 生活随笔 | 1 → 12+h2 → 3 → 9 | 13、配图（日常）、10 |
| 品牌故事／产品叙事 | 1 → 12+h2 → 3 → 4 → 9 | 配图（产品图）、6（改造前后）、13、10 |

所有类型共用固定结构：外层容器 + 组件 9 closing + 隐藏标记。

---

## Markdown → 杂志 映射规则

| Markdown 元素 | 对应组件／样式 | 说明 |
|---|---|---|
| `# 标题` | 平台后台标题位 + 组件 1 导语首句 | 正文里不再重复大标题；h1 样式保留给导语缺失的场景：24px／字距 1px／左右缩进 14px |
| 开头 `> 引言` | 组件 1 lead 导语 | 左侧竖排 Feature + 右侧两条导语，末尾主色短线收尾 |
| `## 章节标题` | 组件 12 h2-deco + h2（组合使用，首选）；或组件 2 section-title（阿拉伯数字编号式） | 组件 12 给大编号与细线，紧跟的 h2 给标题文字 |
| `### 子标题` | 主题 h3 | `font-size:15px;font-weight:600;letter-spacing:2.5px;color:#4A5D6E;margin:36px 14px 12px;`——字距拉开的全大写式小标题 |
| 普通段落 | 主题 p | `font-size:15px;line-height:2.0;letter-spacing:0.4px;color:#2A2A2A;margin:0 14px 24px;` |
| `**加粗文字**` | 主题 strong | `color:#4A5D6E;font-weight:600;`——主色 600，不加粗到 700，靠字距和留白说话 |
| `*斜体文字*` | 主题 em | `font-style:normal;color:#4A5D6E;` |
| `[文字](链接)` | 主题 a | `color:#1F1F1F;text-decoration:none;border-bottom:1px solid #C9CED3;` |
| 行内 `` `code` `` | 等宽浅灰底 `<span>` | `font-family:Menlo, Consolas, monospace;font-size:13px;background:#F2F3F5;padding:1px 5px;` |
| ` ``` 多行代码块 ``` ` | 自建浅灰块 | 本主题不设专属代码块组件：`<section>` 浅底 `#F4F5F7`、直角、`padding:18px`、`margin:0 14px 24px`、`border-left:1px solid #C9CED3`、等宽字体 13px、行高 1.8 |
| 无序列表（并列要点） | 组件 8 checklist（带图标）／组件 11 li-label（标签 + 说明） | 需要"清单感"用 8，需要"名词 + 解释"用 11 |
| 有序列表（步骤） | 组件 5 steps | 主色正圆序号，只有顺序错了会做不成时才用 |
| 嵌套列表（分层） | 组件 7 layers | 层名用主色 13px 小字，职责用正文色 |
| 表格（两列对照） | 组件 6 compare | flex 分栏仿表格，左浅灰右浅石青 |
| 表格（多列数据） | 主题 table | `th` 走全大写 11px、字距 2px、`#8A8A8A`、下边线 `#C9CED3`；`td` 用 `#EEF0F2` 行线、15px 行高 1.7。列数超过 3 列建议拆成组件 4 数据卡 |
| `![说明](图片)` | 主题 img + figcaption | 图片宽度 100%、直角不加阴影；`figcaption` 11px、字距 2px、`text-transform:uppercase`、左右缩进 14px |
| `> 引用`（金句） | 组件 3 quote-card | Didot 72px 引号 + 21px 正文 + 字距 3px 署名 |
| `> 引用`（资料／出处） | 主题 blockquote | `padding:0 0 0 16px;border-left:1px solid #C9CED3;color:#555555;margin:8px 14px 28px;`——只用一条细竖线 |
| `---` 分割线 | 组件 13 hr-deco（首选）／主题 hr | 章节之间用 S 曲线；同一小节内部只用 `height:1px;background:#D9DDE1;margin:56px 14px;` 的细线 |
| 核心数字／指标 | 组件 4 stat | 数字 30px 主色 800 + 右侧一行灰色说明 |
| 文末总结 | 组件 3 金句卡 或组件 10 article-end | 需要一个情绪落点用 3，只需要终页记号用 10 |
| 文末固定签名 | 组件 9 closing | 固定放在全文最后，署名文字右对齐 |
