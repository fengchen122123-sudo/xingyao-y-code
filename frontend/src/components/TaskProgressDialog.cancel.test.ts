import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';

import TaskProgressDialog from './TaskProgressDialog.vue';
import { useAppStore } from '../stores/appStore';

beforeEach(() => {
  setActivePinia(createPinia());
  delete (window as any).pywebview;
});

function mountWithPlan(items: Array<Record<string, unknown>>) {
  const store = useAppStore();
  store.planData = {
    title: '取消计划测试',
    progress: 0,
    items: items as any,
  };
  const wrapper = mount(TaskProgressDialog);
  return { store, wrapper };
}

it('底部提供「取消计划」按钮，既有「复制清单」按钮不受影响', () => {
  const { wrapper } = mountWithPlan([{ id: '1', text: '第一步', status: 'todo' }]);

  const cancelBtn = wrapper.find('[data-test="task-pop-cancel-plan"]');
  expect(cancelBtn.exists()).toBe(true);
  expect(cancelBtn.text()).toContain('取消计划');
  // 回归护栏：新增按钮不能挤掉既有的复制清单入口
  expect(wrapper.find('[data-test="task-pop-copy"]').exists()).toBe(true);

  wrapper.unmount();
});

it('点击取消计划先走二次确认，文案含「结束正在执行的任务」（有 in_progress 项）', async () => {
  const { store, wrapper } = mountWithPlan([
    { id: '1', text: '跑通单测', status: 'done' },
    { id: '2', text: '构建产物', status: 'in_progress' },
  ]);
  const confirmSpy = vi.spyOn(store, 'askConfirm').mockResolvedValue(false);
  const cancelSpy = vi.spyOn(store, 'cancelPlan').mockResolvedValue(true);

  await wrapper.find('[data-test="task-pop-cancel-plan"]').trigger('click');
  await flushPromises();

  expect(confirmSpy).toHaveBeenCalledTimes(1);
  const [title, , message] = confirmSpy.mock.calls[0] as [string, string, string];
  expect(title).toBe('取消计划');
  expect(message).toContain('结束正在执行的任务');
  // 用户在弹窗里点了取消 → 不得调用后端
  expect(cancelSpy).not.toHaveBeenCalled();

  wrapper.unmount();
});

it('askConfirm 返回 false 时不调用 store.cancelPlan', async () => {
  const { store, wrapper } = mountWithPlan([{ id: '1', text: '待办项', status: 'todo' }]);
  vi.spyOn(store, 'askConfirm').mockResolvedValue(false);
  const cancelSpy = vi.spyOn(store, 'cancelPlan').mockResolvedValue(true);

  await wrapper.find('[data-test="task-pop-cancel-plan"]').trigger('click');
  await flushPromises();

  expect(cancelSpy).not.toHaveBeenCalled();

  wrapper.unmount();
});

it('askConfirm 返回 true 时以 { stopRunning: true } 调用 store.cancelPlan', async () => {
  const { store, wrapper } = mountWithPlan([{ id: '1', text: '待办项', status: 'todo' }]);
  vi.spyOn(store, 'askConfirm').mockResolvedValue(true);
  const cancelSpy = vi.spyOn(store, 'cancelPlan').mockResolvedValue(true);

  await wrapper.find('[data-test="task-pop-cancel-plan"]').trigger('click');
  await flushPromises();

  expect(cancelSpy).toHaveBeenCalledTimes(1);
  expect(cancelSpy).toHaveBeenCalledWith({ stopRunning: true });

  wrapper.unmount();
});
