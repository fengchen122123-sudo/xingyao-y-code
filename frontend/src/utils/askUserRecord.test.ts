import { describe, expect, it } from 'vitest';
import { collectAskUserAnswers, parseAskUserAnswer } from './askUserRecord';
import type { ToolExecutionCall } from './toolTrace';

function makeCall(overrides: Partial<ToolExecutionCall> = {}): ToolExecutionCall {
  return {
    id: 'call-1',
    name: 'ask_user',
    label: 'ask_user',
    ...overrides,
  };
}

function withResult(payload: unknown, rest: Partial<ToolExecutionCall> = {}): ToolExecutionCall {
  return makeCall({
    result: { ok: true, summary: '', result: JSON.stringify(payload) },
    ...rest,
  });
}

describe('parseAskUserAnswer', () => {
  it('解析选项回答：字母来自 selected_index，问题与回答来自结果 JSON', () => {
    const record = parseAskUserAnswer(withResult({
      question: '这次本地修复采用哪种数据库权限策略？',
      selected_index: 1,
      selected: '本地改成 Agent 管理员绕过数据库范围限制（风险较高）',
    }));

    expect(record).toMatchObject({
      callId: 'call-1',
      question: '这次本地修复采用哪种数据库权限策略？',
      selectedIndex: 1,
      selected: '本地改成 Agent 管理员绕过数据库范围限制（风险较高）',
      letter: 'B',
      custom: false,
      cancelled: false,
      decidedBy: '',
    });
    expect(record?.options).toEqual([]);
  });

  it('自定义回答：字母取选项数后的下一个字母，并标记 custom', () => {
    const record = parseAskUserAnswer(withResult(
      {
        question: '这次本地修复采用哪种数据库权限策略？',
        selected_index: -1,
        selected: '修改 ImomAgent 的代码吗，管理员应该可以查询所有的表才对吧',
        custom: true,
      },
      {
        arguments: {
          question: '这次本地修复采用哪种数据库权限策略？',
          options: ['选项 A', '选项 B', '选项 C'],
        },
      },
    ));

    expect(record).toMatchObject({
      letter: 'D',
      custom: true,
      cancelled: false,
      selected: '修改 ImomAgent 的代码吗，管理员应该可以查询所有的表才对吧',
    });
    expect(record?.options).toHaveLength(3);
  });

  it('无参数时仅凭结果 JSON 也能渲染；自定义回答不硬造字母', () => {
    const record = parseAskUserAnswer(withResult({
      question: '要如何处理未跟踪的 app/ 目录？',
      selected_index: -1,
      selected: '先保留现状',
      custom: true,
    }));

    expect(record).toMatchObject({
      question: '要如何处理未跟踪的 app/ 目录？',
      selected: '先保留现状',
      letter: '',
      custom: true,
      options: [],
    });
  });

  it('自动决策（JEV）保留 decidedBy 标记', () => {
    const record = parseAskUserAnswer(withResult({
      question: '是否继续？',
      selected_index: 0,
      selected: '继续',
      decided_by: 'jev',
    }));

    expect(record).toMatchObject({ letter: 'A', selected: '继续', decidedBy: 'jev' });
  });

  it('取消/超时：status=cancelled 视为未作答', () => {
    const record = parseAskUserAnswer(withResult({
      status: 'cancelled',
      question: '要如何处理未跟踪的 app/ 目录？',
      selected_index: -2,
      selected: null,
    }));

    expect(record).toMatchObject({
      question: '要如何处理未跟踪的 app/ 目录？',
      selected: '',
      letter: '',
      custom: false,
      cancelled: true,
      decidedBy: '',
    });
  });

  it('结果不是 JSON 或尚无结果时返回 null', () => {
    expect(parseAskUserAnswer(makeCall())).toBeNull();
    expect(parseAskUserAnswer(makeCall({
      result: { ok: true, summary: '', result: '非 JSON 文本' },
    }))).toBeNull();
    expect(parseAskUserAnswer(makeCall({
      name: 'read_file',
      result: { ok: true, summary: '', result: '{}' },
    }))).toBeNull();
  });

  it('collectAskUserAnswers 只收集已完成 ask_user，保持调用顺序', () => {
    const calls = [
      makeCall({ id: 'pending' }),
      withResult({ question: '问题一', selected_index: 0, selected: '选项一' }, { id: 'a' }),
      makeCall({
        id: 'other',
        name: 'read_file',
        result: { ok: true, summary: '', result: '{"selected_index":0,"selected":"x"}' },
      }),
      withResult({ question: '问题二', selected_index: 1, selected: '选项二' }, { id: 'b' }),
    ];

    expect(collectAskUserAnswers(calls).map((r) => r.callId)).toEqual(['a', 'b']);
  });
});
