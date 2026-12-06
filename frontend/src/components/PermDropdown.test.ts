import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import PermDropdown from './PermDropdown.vue';
import { useAppStore } from '../stores/appStore';

beforeEach(() => {
  setActivePinia(createPinia());
  document.body.innerHTML = '';
});

function mountDropdown() {
  const anchor = document.createElement('button');
  document.body.appendChild(anchor);
  return mount(PermDropdown, {
    props: { visible: true, anchorEl: anchor },
    attachTo: document.body,
  });
}

it('点击完全访问弹出二次确认，取消时不切换，确认后才切换到 full', async () => {
  const setPerm = vi.fn(async (mode: string) => ({ ok: true, permission_mode: mode }));
  (window as any).pywebview = { api: { set_permission_mode: setPerm } };

  const store = useAppStore();
  store.currentSessionName = 'session-1';
  store.permissionMode = 'confirm';

  const wrapper = mountDropdown();
  const items = document.body.querySelectorAll('#dropdown .dd-item');
  const fullItem = Array.from(items).find((el) => el.textContent?.includes('完全访问')) as HTMLElement;
  expect(fullItem).toBeTruthy();

  // 第一次点击 -> 弹二次确认 -> 取消
  fullItem.click();
  await wrapper.vm.$nextTick();
  expect(store.confirmModal.show).toBe(true);
  expect(store.confirmModal.title).toContain('完全访问');
  expect(setPerm).not.toHaveBeenCalled();

  store.resolveConfirm(false);
  await Promise.resolve();
  await wrapper.vm.$nextTick();
  expect(store.permissionMode).toBe('confirm');
  expect(setPerm).not.toHaveBeenCalled();

  // 第二次点击 -> 确认开启
  fullItem.click();
  await wrapper.vm.$nextTick();
  expect(store.confirmModal.show).toBe(true);

  store.resolveConfirm(true);
  await new Promise((r) => setTimeout(r, 0));
  expect(setPerm).toHaveBeenCalledWith('full', 'session-1');
  expect(store.permissionMode).toBe('full');

  wrapper.unmount();
});

it('点击计划模式等非完全访问档位时直接切换，不弹二次确认', async () => {
  const setPerm = vi.fn(async (mode: string) => ({ ok: true, permission_mode: mode }));
  (window as any).pywebview = { api: { set_permission_mode: setPerm } };

  const store = useAppStore();
  store.currentSessionName = 'session-1';
  store.permissionMode = 'confirm';

  const wrapper = mountDropdown();
  const items = document.body.querySelectorAll('#dropdown .dd-item');
  const planItem = Array.from(items).find((el) => el.textContent?.includes('只读规划') || el.textContent?.includes('计划')) as HTMLElement;
  expect(planItem).toBeTruthy();

  planItem.click();
  await new Promise((r) => setTimeout(r, 0));

  expect(store.confirmModal.show).toBe(false);
  expect(setPerm).toHaveBeenCalledWith('plan', 'session-1');
  expect(store.permissionMode).toBe('plan');

  wrapper.unmount();
});
