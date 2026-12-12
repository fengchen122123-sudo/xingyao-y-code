# 公众号排版组件库 —— 资讯

> **使用说明**：本组件库为「资讯」主题，共 11 个组件，全部是**内联样式**的成品片段，可整段复制粘贴进微信公众号后台编辑器。使用方式：按下方装配顺序拼接，只替换示例文字，HTML 结构与数值一律不改。
>
> **设计风格**：媒体号语法——辨识度在字不在线：17px 大字、0.8px 松字距、整句彩色粗体、灰底圆角块，全篇只有发丝线，没有一处粗边重色的装饰。信息密度高也不显吵，读起来像一份每天都在更新的行业日报。适合快讯、评测、行业观察；不适合抒情散文与个人随笔，也不适合段落极短的碎片化内容——大字加松字距会让篇幅显得空。
>
> **公众号平台限制须知**：
> - ❌ 不支持 `<style>`／`<script>`、CSS class 与 id、`position:fixed/absolute`、`float`、`@media`／`@keyframes`、`display:grid`
> - ✅ 支持内联 `style`、`display:flex`、`border-radius`、`background`、`border-bottom`、`letter-spacing`、`font-variant-numeric`、`<svg>` 内联图标、`<section>/<p>/<span>/<strong>/<em>/<h2>/<h3>/<ul>/<li>/<img>/` 等基础标签
> - ⚠️ 复制时必须带上最外层 `<section>`，微信编辑器靠它保住内边距与外边距
>
> **WeChat 兼容铁律**（下方组件已全部按此写好，二次改动时不得破坏）：
> - 不用 `class`／`id`／`<style>`，所有样式写在 `style` 属性里
> - 每一个可见文字节点都包在 `<span leaf="">` 里，包括纯数字与标点——微信会重排裸文字节点
> - 数字一律配 `font-variant-numeric:tabular-nums`，保证同一列数据的小数点对齐
> - 分节靠"字号 + 字重 + 一条发丝线"，不靠色块和粗线；不要给标题加底色
> - 左右并排一律 `display:flex`，栏间距靠中间一个定宽的 `<section>` 撑开
> - 行内代码用 `<span>` 模拟（`font-family:Menlo, Consolas, monospace`），不用 `<code>` 标签
> - 图片只保留 `src`／`alt`／`style`，不带 `class`／`data-ratio`／`data-w` 等编辑器内部属性
> - 列表项 `<li>` 内的文字用 `<section>` 或 `<span>` 包一层，`list-style` 走行内写法

---

## 设计变量速查表

```
配色（默认档：墨绿）
主色 · 编号／步骤圆点／引用句／链接：    #1F6F5F   ← primary-color
主色文字 · 加粗／em／节标题强调：       #1F6F5F   ← primary-ink
主色实底 · 步骤序号圆点：               #1F6F5F   ← primary-fill
浅底一档 · 大面积浅色块：               #F6F9F9   ← bg-accent-soft
浅底二档 · 结构分层卡／对比右栏：        #EDF3F2   ← bg-accent-color
荧光笔 · 引用左线／强调底线：            #C5DAD5   ← highlight-pen
荧光笔浅档 · 浅强调底：                #DBE8E5   ← highlight-soft
中性浅灰底 · 导语框／金句卡／代码底：     #F4F5F7
正文色：                              #111111   ← text-color
次要文字 · 说明／署名／标签：             #8A8F98   ← text-muted
金句卡署名／图注：                      #6B7078
列表说明文字：                          #3A3F47
对比左栏文字：                          #5A6068
发丝线（h2 下边线）：                   #E3E6EA
发丝线（表格 / 未选项）：                #C9CED3

排版
正文字号：            17px（p）
正文行高：            2.0
正文字距：            0.8px
段落下间距：          30px
h1（文章主标题）：      26px / 行高 1.4 / 字重 800 / 字距 0.5px / 下间距 28px
h2（章节标题）：       21px / 行高 1.5 / 字重 800 / 字距 0.8px / 下边距 14px 后接 1px 发丝线 / 上间距 60px
h3（子标题）：          18px / 行高 1.6 / 字重 800 / 字距 0.5px / 上间距 40px 下间距 14px
li（列表项）：          17px / 行高 1.9 / 字距 0.6px
字体栈（正文）：        -apple-system, system-ui, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif（组件不硬编码字体，跟随平台默认的西文无衬线）
等宽字体（代码）：      Menlo, Consolas, monospace
最大宽度：             677px（公众号正文容器标准宽度）
容器内边距：           16px 22px（上下 16px、左右 22px；组件 1 导语用 margin:0 -22px 做出边到边的浅底块）
圆角档位：             12px（统一档：导语框、金句卡、对比栏、分层卡、引用块）／13px（步骤序号正圆，直径 26px）
段落间距：             正文 30px；导语下 40px；金句卡上下 48px；文末区块上 3.2em
```

**换配色**：另有两套预设配色，只需把 `primary-color` 换掉、再按主色重算一遍派生色即可整篇套用——`浅底一档` 取主色 3% 混白、`浅底二档` 取 7% 混白、`荧光笔` 取 20% 混白、`荧光笔浅档` 取 35% 混白，`primary-ink` 与 `primary-fill` 与主色同值。

- **绛红** `#9B2D30`：偏暗的正红，适合观点评论和需要一点火气的稿子。
- **藏青** `#24406B`：最接近传统媒体的一档，严肃、可信、不抢内容。

---

## 组件索引

| 组件号 | 名称 | 用途一句话 | 对应 Markdown 元素 |
|---|---|---|---|
| 1 | lead 导语 | 开篇两三句话说清这篇讲什么、为什么值得读 | 文章开头导语（`# 标题` 下的摘要段） |
| 2 | section-title 编号小标题 | 大号 01／02 数字 + 章节名，正文分节主标题 | `## 章节标题` |
| 3 | quote-card 金句卡 | 灰底圆角卡 + 主色大字，放全文最值得记住的一句 | `> 金句引用`、引述发言 |
| 4 | stat 数据卡 | 大数字 + 一行注解，并列 2–4 组关键数据 | 核心指标、统计数字列表 |
| 5 | steps 步骤流程 | 圆形序号 + 标题 + 说明，有先后顺序的操作 | 有序列表 `1. 2. 3.` |
| 6 | compare 对比两栏 | 改前／改后左右分栏逐条对照 | 两列对照表、`~~删除~~` 前后对照 |
| 7 | layers 结构分层 | 层名 + 职责，讲清一个系统由哪几层组成 | 嵌套列表（层 → 子项） |
| 8 | checklist 要点清单 | 勾／圈／叹号三种 SVG 图标 + 一行要点 | 无序列表 `-`（并列要点） |
| 9 | closing 文末区块 | 主色短条 + 互动引导 + 作者署名 | 文末签名、固定引导语 |
| 10 | article-end 文末收尾 | 一枚主色小方点，正文到此为止 | 正文与签名之间的 `---` |
| 11 | li-label 列表标签 | 加粗黑标题 + 一行说明的清单式列表 | 无序列表 `- **标签**：说明` |

---

## 组件 1 lead 导语

**用途**：文章开头的一段导语——用两三句话说清「这篇讲什么、为什么值得读」。

**来源**：`components/lead.yaml` + `components/bao/lead.yaml`

```html
<section style="margin:0 -22px 40px; padding:20px 22px; background:#F4F5F7; border-radius:12px; font-size:16.5px; line-height:1.95; letter-spacing:0.6px; color:#444444;"><section style="margin:0 0 0.9em;"><span leaf="">GPT-6 Astra 在 ARC-AGI-3 上拿到 99.9%，但这不是 AGI 的毕业证，更像一张考卷的退休通知。</span></section><section style="margin:0 0 0;"><span leaf="">真正的问题是：当基准被模型刷满，我们还剩什么可以衡量智能？</span></section></section>
```

---

## 组件 2 section-title 编号小标题

**用途**：正文分了 3 段以上、且各段是并列或递进关系时，用编号小标题替代普通 ## 标题。

**来源**：`components/section-title.yaml`

```html
<section style="margin:2.8em 0 1.2em;">
  <section style="display:flex; align-items:baseline;">
    <section style="flex:0 0 auto; font-size:30px; font-weight:800; line-height:1; color:#1F6F5F; letter-spacing:-1px;"><span leaf="">01</span></section>
    <section style="flex:1; padding-left:12px; font-size:19px; font-weight:700; color:#111111; line-height:1.4;"><span leaf="">同一个模型，两个分数</span></section>
  </section>
</section>
```

---

## 组件 3 quote-card 金句卡

**用途**：全文最值得被单独记住、且脱离上下文仍成立的那一句。做成卡片是为了让读者截图转发——

**来源**：`components/quote-card.yaml` + `components/bao/quote-card.yaml`

```html
<section style="margin:48px 0; padding:24px 22px; background:#F4F5F7; border-radius:12px;"><section style="font-size:21px; line-height:1.65; letter-spacing:0.5px; font-weight:800; color:#1F6F5F;"><span leaf="">基准分数衡量的是你缺哪个 harness，不是模型的能力上限。</span></section><section style="margin-top:12px; font-size:13px; letter-spacing:1px; color:#6B7078;"><span leaf="">—— AWS 团队</span></section></section>
```

---

## 组件 4 stat 数据卡

**用途**：文章的核心数字。评测、财报解读、行业观察里，读者记不住三段论证，但记得住一个数。

**来源**：`components/stat.yaml`

```html
<section style="margin:2.4em 0;">
  <section style="font-size:13px; letter-spacing:1px; color:#8A8F98; margin-bottom:14px;"><span leaf="">同一个模型，两个分数</span></section>
  <section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#1F6F5F; font-variant-numeric:tabular-nums;"><span leaf="">62.7%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">标准 harness，可跨厂商横向比较</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#1F6F5F; font-variant-numeric:tabular-nums;"><span leaf="">99.9%</span></section>
    <section style="flex:1; padding-left:14px; font-size:14px; line-height:1.6; color:#8A8F98;"><span leaf="">Provider Adapter，只能跟自己比</span></section>
  </section>
<section style="display:flex; align-items:baseline; padding:0 0 16px;">
    <section style="flex:0 0 auto; min-width:96px; font-size:30px; font-weight:800; line-height:1.1; letter-spacing:-1px; color:#1F6F5F; font-variant-numeric:tabular-nums;"><span leaf="">37 分</span></section>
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
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#1F6F5F; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">1</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#111111; line-height:1.5;"><span leaf="">看账号调性</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">犀利极客走白板，温暖随笔走方格本</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#1F6F5F; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">2</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#111111; line-height:1.5;"><span leaf="">排除最近三篇</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">避免整个号只剩一种长相</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#1F6F5F; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">3</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#111111; line-height:1.5;"><span leaf="">本篇全部统一</span></section>
      <section style="margin-top:5px; font-size:14px; color:#8A8F98; line-height:1.7;"><span leaf="">三张图三种媒介像三个人做的</span></section>
    </section>
  </section>
<section style="display:flex; align-items:flex-start; padding:0 0 18px;">
    <section style="flex:0 0 auto; width:26px; height:26px; border-radius:13px; background:#1F6F5F; color:#FFFFFF; text-align:center; line-height:26px; font-size:13px; font-weight:800;"><span leaf="">4</span></section>
    <section style="flex:1; padding-left:14px;">
      <section style="font-size:16.5px; font-weight:600; color:#111111; line-height:1.5;"><span leaf="">再开始生成</span></section>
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
    <section style="flex:1; font-size:13px; letter-spacing:1px; font-weight:600; color:#1F6F5F;"><span leaf="">改后</span></section>
  </section>
  <section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">正文 16px 行高 1.8</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#EDF3F2; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#111111;"><span leaf="">正文 16px 行高 1.95</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">段距 10px 密不透风</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#EDF3F2; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#111111;"><span leaf="">段距 28px 有呼吸感</span></section>
  </section>
<section style="display:flex; margin-bottom:10px;">
    <section style="flex:1; padding:14px 14px; background:#F4F5F7; border-radius:12px; font-size:15px; line-height:1.7; color:#5A6068;"><span leaf="">图片挂重投影</span></section>
    <section style="width:10px;"></section>
    <section style="flex:1; padding:14px 14px; background:#EDF3F2; border-radius:12px; font-size:15px; line-height:1.7; font-weight:500; color:#111111;"><span leaf="">图片零装饰</span></section>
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
  <section style="background:#EDF3F2; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#1F6F5F;"><span leaf="">界面层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#111111;"><span leaf="">用户视图、输入校验</span></section>
  </section>
<section style="background:#EDF3F2; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#1F6F5F;"><span leaf="">逻辑层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#111111;"><span leaf="">业务逻辑、服务处理</span></section>
  </section>
<section style="background:#EDF3F2; border-radius:12px; padding:14px 16px; margin-bottom:8px;">
    <section style="font-size:13px; letter-spacing:1px; font-weight:700; color:#1F6F5F;"><span leaf="">数据层</span></section>
    <section style="margin-top:5px; font-size:14.5px; line-height:1.65; color:#111111;"><span leaf="">数据访问、数据库</span></section>
  </section>
</section>
```

---

## 组件 8 checklist 要点清单

**用途**：并列的检查项、要点、待办——**没有先后顺序**的那种。有顺序用 steps。

**来源**：`components/checklist.yaml` + `components/bao/checklist.yaml`

```html
<section style="margin:24px 0;"><section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M2.5 8.5 L6.2 12.2 L13.5 3.8" fill="none" stroke="#1F6F5F" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#111111;"><span leaf="">敏感词过一遍</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><circle cx="8" cy="8" r="6.2" fill="none" stroke="#C9CED3" stroke-width="2"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#111111;"><span leaf="">封面在信息流尺寸下可读</span></section></section>
<section style="display:flex; align-items:flex-start; padding:0 0 12px;"><section style="flex:0 0 auto; width:26px; padding-top:5px;"><svg width="16" height="16" viewBox="0 0 16 16" style="display:block;"><path d="M8 3 L8 9.4" stroke="#1F6F5F" stroke-width="2" stroke-linecap="round"/><circle cx="8" cy="12.6" r="1.1" fill="#1F6F5F"/></svg></section><section style="flex:1; font-size:16px; line-height:1.8; color:#111111;"><span leaf="">外链会触发安全提示</span></section></section></section>
```

---

## 组件 9 closing 文末区块

**用途**：每篇文章的最后一块，固定放互动引导与作者署名。

**来源**：`components/closing.yaml`

```html
<section style="margin:3.2em 0 0;">
  <section style="width:36px; height:4px; background:#1F6F5F; margin-bottom:16px;"></section>
  <section style="font-size:15px; line-height:1.85; color:#8A8F98;"><section style="margin:0 0 0.9em;"><span leaf="">你最近一次因为某个基准分改变技术选型是什么时候？评论区聊聊你被哪个榜单坑过。</span></section><section style="margin:0 0 0;"><span leaf="">觉得有用的话点个赞、点个在看，顺手加个星标，我们下期见。</span></section></section>
  <section style="margin-top:14px; font-size:13px; letter-spacing:1px; color:#8A8F98; text-align:right;"><span leaf="">马斯</span></section>
</section>
```

---

## 组件 10 article-end 文末收尾

**用途**：正文结束后的收尾装置，落在签名之前，给文章一个明确的结束感。

**来源**：`components/bao/article-end.yaml`

```html
<section style="margin:56px 0 0;"><section style="width:8px; height:8px; background:#1F6F5F;"></section></section>
```

---

## 组件 11 li-label 列表标签

**用途**：给列表条目加一个加粗小标签加一行说明，用在清单式列表里。

**来源**：`components/bao/li-label.yaml`

```html
<ul style="margin:0 0 30px; padding-left:22px; list-style:disc;"><li style="margin:0 0 12px;"><span style="font-weight:800; color:#111111;"><span leaf="">标题一</span></span><br><span style="font-size:16px; line-height:1.85; color:#3A3F47;"><span leaf="">一句话说明这一条为什么重要</span></span></li>
<li style="margin:0 0 12px;"><span style="font-weight:800; color:#111111;"><span leaf="">标题二</span></span><br><span style="font-size:16px; line-height:1.85; color:#3A3F47;"><span leaf="">再补一句可执行的做法</span></span></li></ul>
```

---

## 完整文章模板骨架

按公众号文章从上到下的顺序，装配顺序如下（序号即上文组件号）：

1. **正文外层容器**（不是组件）：`<section style="max-width:677px;margin:0 auto;padding:16px 22px;box-sizing:border-box;font-size:17px;line-height:2.0;letter-spacing:0.8px;color:#111111;font-variant-numeric:tabular-nums;font-family:-apple-system,system-ui,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;">`——本主题不单设容器组件，全文只有这一层，不做整篇深色底。
2. **组件 1 lead 导语**（可选，强烈建议保留）：容器内第一块，自带 `margin:0 -22px 40px`，灰底块左右顶到容器边缘。
3. **组件 2 section-title 编号小标题（01）**（必备）：第一章入口，数字取主色。
4. **章节正文**：纯文字叙述用主题 p 样式写，一段控制在 2–4 句；需要结构化时从组件 5 steps（有先后顺序）、组件 8 checklist（并列无顺序）、组件 11 li-label（标签 + 说明）中选一至两种。
5. **组件 4 stat 数据卡**（可选）：出现 2 组以上可对比数字时，插在论证段之后，数字列宽固定 96px 保证对齐。
6. **组件 7 layers 结构分层**（可选）：讲"由哪几层组成、每层负责什么"时用，浅绿底卡片逐层往下。
7. **组件 6 compare 对比两栏**（可选）：改前／改后、方案 A／方案 B 的逐条对照。
8. **组件 3 quote-card 金句卡**（可选，全篇 1–2 处）：引述发言或一句结论，主色大字压在灰底上。
9. **组件 2 编号递增到 02／03……**：重复第 3–8 步，直到正文结束；分节样式统一用组件 2，不要中途换成其它标题形式。
10. **组件 10 article-end 文末收尾**（可选）：一枚 8px 主色方点，表示正文讲完了。
11. **组件 9 closing 文末区块**（必备，全文最后一块）：主色短条 + 互动引导两段 + 右侧署名。
12. **隐藏标记**（必备）：正文容器闭合之后放 `<p style="display:none;"><mp-style-type data-value="3"></mp-style-type></p>`，保证样式类型被平台正确识别。

**必备与可选的界线**：

- **必备**：外层容器、组件 2（正文 ≥3 段章节时）、组件 9、隐藏标记。
- **强烈建议**：组件 1——资讯体的节奏靠导语先立住"这篇讲什么"，没有导语会直接掉进第一段。
- **可选**：其余组件。组件 5／8／11 在同一篇里选一至两种即可；组件 3 金句卡全篇 ≤2 处；组件 4 数据卡全篇 ≤2 处；组件 10 只在正文结束时出现一次。
- **不要用**：任何带底色或粗边框的标题块——本主题的分节语法只有"字号 + 字重 + 发丝线"，加了色块整篇会串味。

---

## 文章类型 → 组件组合配方表

核心组件构成这篇的排版主旋律，点缀组件按内容出现处插入；一篇文章点缀组件种类 ≤3。

| 文章类型 | 核心组件组合 | 点缀组件 |
|---|---|---|
| 教程／操作指南 | 1 → 2 → 5 → 11 → 9 | 8（开做前的准备清单）、4（耗时／成本数据）、3（一句话总结） |
| 盘点／工具清单 | 1 → 2 → 11 → 6 → 9 | 4（条目数、评分）、8（筛选标准）、3（推荐结论） |
| 观点／深度分析 | 1 → 2 → 3 → 6 → 9 | 4（论据数据）、7（论证分层）、10 |
| 访谈／人物特稿 | 1 → 2 → 3 → 5 → 9 | 6（前后观点对照）、4（关键节点数据）、10 |
| 数据复盘／报告 | 1 → 2 → 4 → 6 → 9 | 7（指标口径分层）、8（下一步待办）、3（结论句） |
| 生活随笔 | 1 → 2 → 3 → 9 | 10、11（清单式日常）、4（数字化的生活） |
| 快讯／新品发布 | 1 → 2 → 4 → 9 | 3（一句话定性）、6（新旧版本）、10 |

所有类型共用固定结构：外层容器 + 组件 9 closing + 隐藏标记。

---

## Markdown → 资讯 映射规则

| Markdown 元素 | 对应组件／样式 | 说明 |
|---|---|---|
| `# 标题` | 平台后台标题位 + 组件 1 导语首句 | 正文里不再重复大标题，h1 只在导语缺失时用 |
| 开头 `> 引言` | 组件 1 lead 导语 | 两条以内，灰底 12px 圆角块 |
| `## 章节标题` | 组件 2 section-title | 编号 01／02／03…，数字主色 30px；也可用 h2 样式：21px／800／字距 0.8px／下边线 1px `#E3E6EA` |
| `### 子标题` | 主题 h3 | `font-size:18px;font-weight:800;letter-spacing:0.5px;color:#111111;margin:40px 0 14px;`——只有字，没有装饰 |
| 普通段落 | 主题 p | `font-size:17px;line-height:2.0;letter-spacing:0.8px;color:#111111;margin:0 0 30px;font-variant-numeric:tabular-nums;` |
| `**加粗文字**` | 主题 strong | `color:#1F6F5F;font-weight:700;`——整句涂成主色粗体是本主题的签名动作，每段最多一处 |
| `*斜体文字*` | 主题 em | `font-style:normal;font-weight:700;color:#111111;`——加粗而不是变斜 |
| `[文字](链接)` | 主题 a | `color:#1F6F5F;font-weight:500;border-bottom:1px solid #1F6F5F;` |
| 行内 `` `code` `` | 等宽浅灰底 `<span>` | `font-family:Menlo, Consolas, monospace;font-size:14.5px;background:#F4F5F7;padding:1px 6px;border-radius:4px;` |
| ` ``` 多行代码块 ``` ` | 自建浅灰块 | 本主题不设专属代码块组件：`<section>` 浅底 `#F4F5F7`、圆角 12px、`padding:20px 22px`、`border-left:3px solid #C5DAD5`、等宽字体 14.5px、行高 1.8 |
| 无序列表（并列要点） | 组件 8 checklist（带图标）／组件 11 li-label（标签 + 说明） | 需要"核对感"用 8，需要"名词 + 解释"用 11 |
| 有序列表（步骤） | 组件 5 steps | 只有顺序错了会做不成时才用 |
| 嵌套列表（分层） | 组件 7 layers | 层名用主色 13px 小字，职责用正文色 |
| 表格（两列对照） | 组件 6 compare | flex 分栏仿表格，左浅灰右浅绿 |
| 表格（多列数据） | 主题 table | 发丝线表格：`th` 用 `#8A8F98` 13px 加字距 1px + 下边线 `#C9CED3`，`td` 用 12px 内边距 + 下边线 `#E3E6EA`；列数超过 3 列建议拆成组件 4 数据卡 |
| `![说明](图片)` | 主题 img + figcaption | `img` 宽度 100%、不加圆角不加阴影；`figcaption` 13px `#8A8F98`、上下间距 10px／34px |
| `> 引用`（金句／引述） | 组件 3 quote-card | 灰底 12px 圆角，主色 21px 大字 |
| `> 引用`（资料／出处） | 主题 blockquote | `background:#F4F5F7;border-radius:12px;padding:20px 22px;color:#555555;`——不用左侧竖线 |
| `---` 分割线 | 主题 hr | `height:1px;background:#E3E6EA;margin:48px 0;`——整行发丝线 |
| 核心数字／指标 | 组件 4 stat | 数字 30px 主色 800 + 右侧一行灰色说明 |
| 文末总结 | 组件 3 金句卡 或组件 10 article-end | 需要记住一句话用 3，只需要视觉收尾用 10 |
| 文末固定签名 | 组件 9 closing | 固定放在全文最后，署名文字右对齐 |
