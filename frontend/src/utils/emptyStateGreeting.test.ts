import { beforeEach, describe, expect, it } from 'vitest';
import {
  TIME_GREETING_TEMPLATES,
  formatEmptyStateGreeting,
  getTimeGreetingSlot,
  pickGreetingVariantIndex,
  pickNextGreetingVariantIndex,
  resetGreetingHistory,
  type TimeGreetingSlot,
} from './emptyStateGreeting';

describe('emptyStateGreeting', () => {
  beforeEach(() => {
    resetGreetingHistory();
  });

  it('将 24 小时准确映射到 7 个时段', () => {
    const cases: Array<[number, TimeGreetingSlot]> = [
      [0, 'lateNight'],
      [3, 'lateNight'],
      [4, 'lateNight'],
      [5, 'earlyMorning'],
      [8, 'earlyMorning'],
      [9, 'morning'],
      [11, 'morning'],
      [12, 'noon'],
      [13, 'noon'],
      [14, 'afternoon'],
      [17, 'afternoon'],
      [18, 'evening'],
      [19, 'evening'],
      [20, 'night'],
      [22, 'night'],
      [23, 'lateNight'],
    ];
    for (const [hour, expected] of cases) {
      expect(getTimeGreetingSlot(new Date(2026, 5, 1, hour, 30, 0))).toBe(expected);
    }
  });

  it('每个时段均具备多条去重且包含助手名占位符的问候语', () => {
    for (const templates of Object.values(TIME_GREETING_TEMPLATES)) {
      expect(templates.length).toBeGreaterThanOrEqual(16);
      expect(new Set(templates).size).toBe(templates.length);
      for (const tpl of templates) {
        expect(tpl).toContain('{name}');
      }
    }
  });

  it('正确替换自定义助手名并在空值时回退到星瑶', () => {
    expect(formatEmptyStateGreeting('earlyMorning', '星瑶', 0)).toBe('早安，让星瑶帮你开启今天');
    expect(formatEmptyStateGreeting('night', '小助手', 1)).toBe('晚上好，想让小助手帮你做什么');
    expect(formatEmptyStateGreeting('noon', '   ', 0)).toBe('中午好，琐事交给星瑶就行');
    expect(formatEmptyStateGreeting('afternoon', undefined, 0)).toBe('下午好，让星瑶帮你完成任务');
  });

  it('安全处理变体索引边界、随机值与防连续重复', () => {
    const count = TIME_GREETING_TEMPLATES.evening.length;
    expect(pickGreetingVariantIndex('evening', () => 0)).toBe(0);
    expect(pickGreetingVariantIndex('evening', () => 0.999)).toBe(count - 1);
    expect(pickGreetingVariantIndex('evening', () => 1.5)).toBe(count - 1);
    expect(pickGreetingVariantIndex('evening', () => -0.5)).toBe(0);
    expect(formatEmptyStateGreeting('evening', '星瑶', -1)).toBe(
      TIME_GREETING_TEMPLATES.evening[count - 1].replaceAll('{name}', '星瑶'),
    );

    // 传入 excludeIndex 时不会抽到同一索引
    expect(pickGreetingVariantIndex('evening', () => 0, 0)).toBe(1);
    expect(pickGreetingVariantIndex('evening', () => 0, 2)).toBe(0);

    // 连续调用 pickNextGreetingVariantIndex 不会连续两次返回相同索引
    const first = pickNextGreetingVariantIndex('morning', () => 0);
    const second = pickNextGreetingVariantIndex('morning', () => 0);
    expect(first).toBe(0);
    expect(second).not.toBe(first);
  });
});
