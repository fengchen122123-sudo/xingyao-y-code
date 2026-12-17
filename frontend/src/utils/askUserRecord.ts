import type { ToolExecutionCall } from './toolTrace';

/**
 * ask_user 已回答记录：从 tool call（问题/选项）与工具结果 JSON
 * （{question, selected_index, selected, custom?, decided_by?} 或
 *  {status:"cancelled", ...}）中解析出的展示数据。
 */
export interface AskUserAnswerRecord {
  callId: string;
  question: string;
  /** 完整选项列表；实时事件/历史缺失参数时为空数组 */
  options: string[];
  /** 选中项下标；自定义输入与已取消为 -1 */
  selectedIndex: number;
  selected: string;
  /** 展示用字母徽标：选项为 A/B/…；自定义为选项数后的下一个字母；未知为空 */
  letter: string;
  custom: boolean;
  cancelled: boolean;
  /** 'jev' 表示由 JEV 自动决策代答 */
  decidedBy: string;
}

function asPlainObject(value: unknown): Record<string, any> | null {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return value as Record<string, any>;
  }
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  try {
    const parsed = JSON.parse(trimmed);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, any>)
      : null;
  } catch {
    return null;
  }
}

function letterAt(index: number): string {
  if (!Number.isInteger(index) || index < 0 || index > 25) return '';
  return String.fromCharCode(65 + index);
}

/** 解析单个 ask_user 工具调用；尚未完成（无结果）或非 ask_user 返回 null。 */
export function parseAskUserAnswer(call: ToolExecutionCall | null | undefined): AskUserAnswerRecord | null {
  if (!call || call.name !== 'ask_user') return null;
  const payload = asPlainObject(call.result?.result);
  if (!payload) return null;

  const args = asPlainObject((call as { arguments?: unknown }).arguments);
  const options = Array.isArray(args?.options)
    ? (args!.options as unknown[])
        .map((item) => String(item ?? '').trim())
        .filter(Boolean)
    : [];

  const question =
    String(payload.question || '').trim()
    || String(args?.question || '').trim()
    || String(call.display?.target || '').trim();
  if (!question) return null;

  const rawSelected = payload.selected;
  const selected = rawSelected == null ? '' : String(rawSelected);
  const status = String(payload.status || '').trim().toLowerCase();
  const cancelled = status === 'cancelled' || !selected;

  const rawIndex = Number(payload.selected_index);
  const selectedIndex = Number.isFinite(rawIndex) ? rawIndex : -1;
  const decidedBy = String(payload.decided_by || '').trim();

  if (cancelled) {
    return {
      callId: String(call.id || ''),
      question,
      options,
      selectedIndex: -1,
      selected: '',
      letter: '',
      custom: false,
      cancelled: true,
      decidedBy: '',
    };
  }

  const custom = payload.custom === true || selectedIndex < 0;
  let letter = '';
  if (custom) {
    if (options.length > 0) letter = letterAt(options.length);
  } else {
    letter = letterAt(selectedIndex);
  }

  return {
    callId: String(call.id || ''),
    question,
    options,
    selectedIndex,
    selected,
    letter,
    custom,
    cancelled: false,
    decidedBy,
  };
}

/** 按调用顺序收集一组 tool_calls 里已完成的 ask_user 记录。 */
export function collectAskUserAnswers(
  calls: ToolExecutionCall[] | null | undefined,
): AskUserAnswerRecord[] {
  const records: AskUserAnswerRecord[] = [];
  for (const call of calls || []) {
    const record = parseAskUserAnswer(call);
    if (record) records.push(record);
  }
  return records;
}
