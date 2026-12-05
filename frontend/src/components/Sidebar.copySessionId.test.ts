import { mount, type VueWrapper } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { afterEach, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import Sidebar from './Sidebar.vue';
import { useAppStore } from '../stores/appStore';

const wrappers: VueWrapper[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((w) => w.unmount());
  delete (window as any).pywebview;
});

const UUID_A = 'ff49ffff-0efe-4b3b-8ce5-cd7f1c064306';
const UUID_B = '0b7c1d2e-3f40-4a5b-8c6d-7e8f90a1b2c3';

function sessionGroups() {
  return [
    {
      folder_path: 'GLOBAL',
      folder_name: '对话',
      is_global: true,
      is_current: true,
      sessions: [
        {
          name: 'session-a',
          display_name: '会话 A',
          updated_at: '',
          workdir: 'GLOBAL',
          session_uuid: UUID_A,
        },
        {
          name: 'session-b',
          display_name: '会话 B',
          updated_at: '',
          workdir: 'GLOBAL',
          session_uuid: UUID_B,
        },
      ],
    },
  ];
}

function setup(api: Record<string, any> = {}) {
  (window as any).pywebview = { api };
  const pinia = createPinia();
  setActivePinia(pinia);
  const store = useAppStore();
  store.sessionGroups = sessionGroups() as any;
  const wrapper = mount(Sidebar, { global: { plugins: [pinia] }, attachTo: document.body });
  wrappers.push(wrapper);
  return { wrapper, store };
}

async function openMenu(
  wrapper: VueWrapper,
  index = 0,
  at: { clientX: number; clientY: number } = { clientX: 40, clientY: 60 },
) {
  const el = wrapper.findAll('.session-item')[index].element as HTMLElement;
  el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, ...at }));
  await nextTick();
}

function mockClipboard() {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  return writeText;
}

it('右键会话项后菜单里存在「复制会话 ID」项', async () => {
  const { wrapper } = setup();
  await openMenu(wrapper, 0);

  const item = wrapper.find('[data-test="ctx-copy-id"]');
  expect(item.exists()).toBe(true);
  expect(item.text()).toBe('复制会话 ID');
});

it('点击「复制会话 ID」把该会话的 session_uuid 写入剪贴板', async () => {
  const writeText = mockClipboard();
  const { wrapper } = setup();
  await openMenu(wrapper, 0);

  await wrapper.find('[data-test="ctx-copy-id"]').trigger('click');
  await new Promise((r) => setTimeout(r, 0));

  expect(writeText).toHaveBeenCalledTimes(1);
  expect(writeText).toHaveBeenCalledWith(UUID_A);
});

it('右键第二个会话项时复制的是它自己的 session_uuid', async () => {
  const writeText = mockClipboard();
  const { wrapper } = setup();
  await openMenu(wrapper, 1);

  await wrapper.find('[data-test="ctx-copy-id"]').trigger('click');
  await new Promise((r) => setTimeout(r, 0));

  expect(writeText).toHaveBeenCalledWith(UUID_B);
});

it('点击「复制会话 ID」后菜单关闭', async () => {
  mockClipboard();
  const { wrapper } = setup();
  await openMenu(wrapper, 0);
  expect(wrapper.find('[data-test="session-ctx-menu"]').exists()).toBe(true);

  await wrapper.find('[data-test="ctx-copy-id"]').trigger('click');
  await nextTick();

  expect(wrapper.find('[data-test="session-ctx-menu"]').exists()).toBe(false);
});
