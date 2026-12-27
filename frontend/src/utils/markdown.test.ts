import { describe, it, expect } from 'vitest';
import { renderMarkdown } from './markdown';

describe('renderMarkdown 表格渲染', () => {
  it('渲染标准三行表格', () => {
    const md = [
      '| # | 问题 | 状态 |',
      '|---|---|---|',
      '| 1 | `manage_task` 不认识 | ✅ 已修复 |',
      '| 2 | 普通问题 | ⚠️ 待办 |',
      '| 3 | 另一个问题 | ✅ 已提交 |',
    ].join('\n');
    const html = renderMarkdown(md);
    expect(html).toContain('<table>');
    expect((html.match(/<tr>/g) || []).length).toBe(4);
    expect(html).not.toContain('|---|');
  });

  it('某行含空的反引号对（上游占位符被清理后的残留）不应吞掉后续表格行', () => {
    const md = [
      '| # | 问题 | 状态 |',
      '|---|---|---|',
      '| 1 | `manage_task` 不认识 | ✅ 已修复 |',
      '| 2 | `` 占位符泄漏到用户界面 | ⚠️ 详见下文 |',
      '| 3 | 后台任务轮询被拦截 | ✅ 已提交 |',
      '| 4 | MCP stdio errlog | ✅ `_resolve_stdio_errlog()` 在位 |',
    ].join('\n');
    const html = renderMarkdown(md);
    expect(html).toContain('<table>');
    // 表头 + 4 个数据行都必须存在
    expect((html.match(/<tr>/g) || []).length).toBe(5);
    expect(html).toContain('占位符泄漏到用户界面');
    expect(html).toContain('_resolve_stdio_errlog()');
  });

  it('行内代码不跨行匹配：一行内的孤立反引号保持为字面量', () => {
    const md = '第一段有个孤立反引号 ` 结尾\n第二行 `code` 正常';
    const html = renderMarkdown(md);
    expect(html).toContain('<code>code</code>');
    expect(html).not.toMatch(/<code>[^<]*\n/);
  });

  it('表格单元格内的正常行内代码仍渲染为 <code>', () => {
    const md = [
      '| 函数 | 说明 |',
      '|---|---|',
      '| `renderMarkdown()` | 主入口 |',
    ].join('\n');
    const html = renderMarkdown(md);
    expect(html).toContain('<table>');
    expect(html).toContain('<code>renderMarkdown()</code>');
  });

  it('表格单元格内路径型行内代码按设计渲染为可点击文件链接', () => {
    const md = [
      '| 文件 | 说明 |',
      '|---|---|',
      '| `core/llm.py` | 主循环 |',
    ].join('\n');
    const html = renderMarkdown(md);
    expect(html).toContain('<table>');
    expect(html).toContain('data-file-link="core/llm.py"');
  });
});

describe('renderMarkdown 链接文字内的行内代码', () => {
  it('路径型行内代码作为链接文字时不泄漏占位符，也不嵌套 <a>', () => {
    const md = '文档已写好：[`docs/imom-agent-jenkins-release-guide.md`](docs/imom-agent-jenkins-release-guide.md)';
    const html = renderMarkdown(md);
    expect(html).not.toContain('\uE000');
    expect(html).not.toContain('FL0');
    expect(html).toContain('data-file-link="docs/imom-agent-jenkins-release-guide.md"');
    expect(html).toContain('<code>docs/imom-agent-jenkins-release-guide.md</code>');
    expect((html.match(/<a\b/g) || []).length).toBe(1);
  });

  it('普通行内代码作为链接文字时保留 <code> 且不泄漏占位符', () => {
    const md = '见 [`renderMarkdown()`](https://example.com/docs)';
    const html = renderMarkdown(md);
    expect(html).not.toContain('\uE000');
    expect(html).not.toContain('IC0');
    expect(html).toContain('<a href="https://example.com/docs" target="_blank" rel="noopener noreferrer">');
    expect(html).toContain('<code>renderMarkdown()</code>');
  });

  it('链接文字混排普通文本与行内代码时按原顺序渲染', () => {
    const md = '见 [函数 `foo()` 的说明](docs/a.md)';
    const html = renderMarkdown(md);
    expect(html).not.toContain('\uE000');
    expect(html).toContain('data-file-link="docs/a.md"');
    expect(html).toContain('函数 <code>foo()</code> 的说明');
  });

  it('同一条消息里的多个嵌套链接各自正确还原', () => {
    const md = '[`a.md`](a.md) 和 [`b.md`](b.md) 以及 [文档 `b.md`](b.md)';
    const html = renderMarkdown(md);
    expect(html).not.toContain('\uE000');
    expect(html).not.toMatch(/\b(?:FL|IC)\d+\b/);
    expect((html.match(/<a\b/g) || []).length).toBe(3);
    expect(html).toContain('<code>a.md</code>');
    expect(html).toContain('<code>b.md</code>');
  });
});
