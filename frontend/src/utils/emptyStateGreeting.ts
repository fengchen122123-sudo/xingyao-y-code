export type TimeGreetingSlot =
  | 'earlyMorning'
  | 'morning'
  | 'noon'
  | 'afternoon'
  | 'evening'
  | 'night'
  | 'lateNight';

export const TIME_GREETING_TEMPLATES: Record<TimeGreetingSlot, readonly string[]> = {
  earlyMorning: [
    '早安，让{name}帮你开启今天',
    '新的一天，和{name}一起开工',
    '早安，今天先让{name}做点什么',
    '晨光正好，{name}已经就位',
    '早上好，今天的目标交给{name}',
    '清早思路最清楚，让{name}记下来',
    '早安，从一件小事开始交给{name}',
    '新的一天，让{name}替你打好头阵',
    '早上好，{name}随时准备出发',
    '早起的人先拿到好结果，{name}已就位',
    '咖啡还没凉，让{name}先热个身',
    '趁世界还没醒，和{name}悄悄领先一步',
    '早安打工人，今天也由{name}为你撑腰',
    '第一杯水喝完，剩下的交给{name}冲',
    '大脑刚开机？复杂活先甩给{name}',
    '清晨限定高能模式，{name}听你指挥',
  ],
  morning: [
    '上午好，让{name}帮你推进任务',
    '今天想先搞定什么？交给{name}',
    '状态正好，让{name}助你一臂之力',
    '上午好，把棘手的交给{name}',
    '进入节奏，让{name}和你一起加速',
    '有新点子吗？先和{name}聊聊',
    '上午好，{name}正在等你派活',
    '专注当下，繁琐的事交给{name}',
    '上午好，让{name}陪你攻克难题',
    '待办列表很长？交给{name}一条条清掉',
    '别自己硬扛，{name}就是拿来使唤的',
    '脑洞只管开大，落地的事交给{name}',
    '代码、文档还是杂活？{name}全接单',
    '今天不想内耗，把难题直接丢给{name}',
    '你负责定方向，{name}负责把路铺平',
    '开局直接上强度？{name}奉陪到底',
  ],
  noon: [
    '中午好，琐事交给{name}就行',
    '午间小憩，剩下的让{name}接着做',
    '中午好，有什么需要{name}顺手处理',
    '忙里偷闲，把任务丢给{name}吧',
    '午后之前，让{name}帮你理清思路',
    '中午好，吃饭之余交给{name}盯着',
    '歇一会儿，手头的事让{name}来接手',
    '午间时光，{name}随时响应你的想法',
    '中午好，要不要让{name}先跑个方案',
    '干饭要紧，杂活丢给{name}慢慢跑',
    '午休归你，跑腿和动脑归{name}',
    '你先去炫饭，{name}帮你守着工位',
    '电量告急？先充个电，{name}先顶上',
    '中午不卷自己，卷{name}就够了',
    '趁午休空档，让{name}偷偷帮你干一票',
    '发呆也是生产力，动手的事交给{name}',
  ],
  afternoon: [
    '下午好，让{name}帮你完成任务',
    '下午继续推进，{name}随时待命',
    '有什么想法，让{name}帮你落地',
    '下午好，今天进度交给{name}加速',
    '灵感来了？快告诉{name}试试看',
    '午后犯困的话，重活交给{name}',
    '下午好，和{name}一起把事做成',
    '卡住了吗？让{name}帮你换个思路',
    '下午好，接下来由{name}为你效劳',
    '下午三点灵魂出窍？{name}替你保持清醒',
    'Bug 越诡异，{name}越来劲',
    '不想写样板代码？全包给{name}',
    '思路打结了？丢给{name}一刀理顺',
    '下午续命靠咖啡，干活靠{name}',
    '需求又变了？淡定，{name}帮你接招',
    '你只管提要求，剩下的{name}来硬核搞定',
  ],
  evening: [
    '傍晚好，让{name}帮你收尾今天',
    '忙碌了一天，剩下的交给{name}',
    '傍晚好，还有什么要{name}处理',
    '天色渐晚，让{name}帮你加快收工',
    '傍晚好，今天的事让{name}替你捋一遍',
    '最后冲刺，{name}帮你把细节补齐',
    '日落时分，把收尾工作交给{name}',
    '傍晚好，想让{name}帮你总结一下吗',
    '忙完这一步，剩下的放心交给{name}',
    '离下班就差临门一脚，{name}来推一把',
    '别让收尾拖后腿，交给{name}速战速决',
    '夕阳正好，写完这点就交给{name}收摊',
    '今天已经够棒了，最后一段让{name}代跑',
    '不想加班？快把剩下的甩给{name}',
    '傍晚微风刚好，琐碎活留给{name}处理',
    '收工前的最后几步，{name}帮你稳稳落地',
  ],
  night: [
    '晚上好，让{name}陪你专注此刻',
    '晚上好，想让{name}帮你做什么',
    '夜色正好，把任务交给{name}',
    '安静的夜晚，适合和{name}打磨细节',
    '晚上好，有想法随时交给{name}',
    '晚间灵感不断，{name}随时接住',
    '晚上好，让{name}帮你把事情收干净',
    '夜幕降临，{name}依然在线待命',
    '晚上好，今晚想和{name}折腾点什么',
    '白天应付世界，晚上和{name}做点酷的',
    '夜场专属外挂，{name}已上线',
    '耳机一戴，和{name}进入心流时刻',
    '晚上脑子最活络，想到啥快让{name}试',
    '别人都在刷手机，你和{name}在悄悄升级',
    '今夜不摆烂，让{name}陪你搓个大的',
    '关掉噪音，只留你、灵感和{name}',
  ],
  lateNight: [
    '夜深了，{name}陪你收个尾',
    '深夜灵感来了？交给{name}',
    '这么晚还在忙，让{name}来分担',
    '夜深人静，{name}在这里陪你',
    '别太累了，繁琐的交给{name}就好',
    '星光不歇，{name}陪你攻克最后一关',
    '凌晨模式开启，{name}随时听候差遣',
    '夜深了，抓紧让{name}帮你搞定早点歇',
    '还没睡吗？把剩下的交给{name}',
    '熬夜冠军，{name}陪你打完这一局',
    '凌晨的灵感最值钱，快丢给{name}接住',
    '世界睡着了，但{name}和你的想法还醒着',
    '再修完这一个就睡，{name}帮你提速',
    '深夜不孤单，{name}24小时为你亮灯',
    '修仙路漫漫，繁琐活统统交给{name}',
    '别跟眼皮较劲，让{name}替你多扛一点',
  ],
};

const lastVariantBySlot: Partial<Record<TimeGreetingSlot, number>> = {};

export function getTimeGreetingSlot(date: Date = new Date()): TimeGreetingSlot {
  const hour = date.getHours();
  if (hour >= 5 && hour < 9) return 'earlyMorning';
  if (hour >= 9 && hour < 12) return 'morning';
  if (hour >= 12 && hour < 14) return 'noon';
  if (hour >= 14 && hour < 18) return 'afternoon';
  if (hour >= 18 && hour < 20) return 'evening';
  if (hour >= 20 && hour < 23) return 'night';
  return 'lateNight';
}

export function pickGreetingVariantIndex(
  slot: TimeGreetingSlot,
  random: () => number = Math.random,
  excludeIndex?: number,
): number {
  const templates = TIME_GREETING_TEMPLATES[slot];
  const count = templates.length;
  if (count <= 1) return 0;

  const value = random();
  const normalized = Number.isFinite(value) ? Math.min(Math.max(value, 0), 0.999999) : 0;

  const hasValidExclude =
    typeof excludeIndex === 'number' &&
    Number.isInteger(excludeIndex) &&
    excludeIndex >= 0 &&
    excludeIndex < count;

  if (!hasValidExclude) {
    return Math.floor(normalized * count);
  }

  const picked = Math.floor(normalized * (count - 1));
  return picked >= excludeIndex ? picked + 1 : picked;
}

export function pickNextGreetingVariantIndex(
  slot: TimeGreetingSlot,
  random: () => number = Math.random,
): number {
  const nextIndex = pickGreetingVariantIndex(slot, random, lastVariantBySlot[slot]);
  lastVariantBySlot[slot] = nextIndex;
  return nextIndex;
}

export function resetGreetingHistory(): void {
  for (const key of Object.keys(lastVariantBySlot) as TimeGreetingSlot[]) {
    delete lastVariantBySlot[key];
  }
}

export function formatEmptyStateGreeting(
  slot: TimeGreetingSlot,
  agentName?: string,
  variantIndex = 0,
): string {
  const templates = TIME_GREETING_TEMPLATES[slot];
  const safeIndex = ((Math.trunc(variantIndex) % templates.length) + templates.length) % templates.length;
  const resolvedName = String(agentName || '').trim() || '星瑶';
  return templates[safeIndex].replaceAll('{name}', resolvedName);
}
