import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';

import Topbar from './Topbar.vue';
import { useAppStore } from '../stores/appStore';
import type { GuiTheme, ThemeRegionId } from '../themes/types';


const regionIds: ThemeRegionId[] = [
  'app_header', 'sidebar', 'conversation_toolbar', 'workspace',
  'composer', 'right_panel', 'statusbar',
];

function builtinTheme(id: 'builtin.light' | 'builtin.classic' | 'builtin.dark'): GuiTheme {
  const light = id !== 'builtin.dark';
  const region = {
    background: light ? '#f4f4f1' : '#1a1a18',
    text: light ? '#20201e' : '#f4f4f1',
    border: light ? '#d8d8d2' : '#363632',
    accent: '#6c63ff', background_opacity: 1, image: null, image_opacity: 0,
    image_size: 'cover' as const, image_position: 'center' as const,
  };
  return {
    schema_version: 1, id, name: id, appearance: light ? 'light' : 'dark',
    extends: id, builtin: true,
    tokens: { background_app: region.background, text_primary: region.text, accent: region.accent },
    native_titlebar: {
      background: region.background, text: region.text, border: region.border,
      mode: light ? 'light' : 'dark',
    },
    app_image: { image: null, image_opacity: 1, image_size: 'cover' as const, image_position: 'center' as const },
    regions: Object.fromEntries(regionIds.map(regionId => [regionId, { ...region }])) as GuiTheme['regions'],
  };
}

const setActive = vi.fn();

beforeEach(() => {
  setActivePinia(createPinia());
  document.body.className = '';
  setActive.mockReset().mockImplementation(async (id: 'builtin.light' | 'builtin.classic' | 'builtin.dark') => ({
    ok: true,
    theme: builtinTheme(id),
    native_titlebar_color_capability: 'supported',
  }));
  (window as any).pywebview = {
    api: {
      set_active_gui_theme: setActive,
      get_gui_theme_asset: vi.fn(),
    },
  };
});

describe('Topbar GUI theme quick switcher', () => {
  it('opens the theme picker menu and activates the chosen built-in theme', async () => {
    const store = useAppStore();
    store.guiTheme = builtinTheme('builtin.dark');
    store.savedGuiTheme = builtinTheme('builtin.dark');
    store.themeLight = false;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(false);
    await wrapper.get('#btn-theme').trigger('click');
    expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(true);
    expect(wrapper.get('[data-test="theme-option-builtin.dark"]').attributes('aria-checked')).toBe('true');
    expect(wrapper.get('[data-test="theme-option-builtin.classic"]').text()).toContain('星瑶经典');

    await wrapper.get('[data-test="theme-option-builtin.classic"]').trigger('click');
    expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(false);
    await vi.waitFor(() => expect(setActive).toHaveBeenCalledWith('builtin.classic'));
    await vi.waitFor(() => expect(store.savedGuiTheme?.id).toBe('builtin.classic'));

    expect(store.themeLight).toBe(true);
    expect(localStorage.getItem('ycode-theme-light')).toBeNull();
  });

  it('closes the theme picker menu on Escape and outside click', async () => {
    const wrapper = mount(Topbar, { attachTo: document.body, global: { stubs: { AppIcon: true } } });
    try {
      await wrapper.get('#btn-theme').trigger('click');
      expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(true);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      await wrapper.vm.$nextTick();
      expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(false);

      await wrapper.get('#btn-theme').trigger('click');
      expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(true);

      document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      await wrapper.vm.$nextTick();
      expect(wrapper.find('[data-test="theme-picker-menu"]').exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('keeps the current appearance when activation fails', async () => {
    setActive.mockResolvedValueOnce({
      ok: false,
      error: { code: 'native_titlebar_failed', path: 'native_titlebar', message: '标题栏失败' },
    });
    const store = useAppStore();
    store.guiTheme = builtinTheme('builtin.dark');
    store.savedGuiTheme = builtinTheme('builtin.dark');
    store.themeLight = false;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    await wrapper.get('#btn-theme').trigger('click');
    await wrapper.get('[data-test="theme-option-builtin.light"]').trigger('click');
    await vi.waitFor(() => expect(setActive).toHaveBeenCalledOnce());

    expect(store.themeLight).toBe(false);
    expect(store.savedGuiTheme?.id).toBe('builtin.dark');
  });
});

describe('Topbar frameless window controls', () => {
  beforeEach(() => {
    (window as any).pywebview = {
      api: {
        window_minimize: vi.fn().mockResolvedValue({ ok: true }),
        window_toggle_maximize: vi.fn().mockResolvedValue({ ok: true, maximized: true }),
        window_close: vi.fn().mockResolvedValue({ ok: true }),
        window_is_maximized: vi.fn().mockResolvedValue({ ok: true, maximized: false }),
        window_native_maximize: vi.fn().mockResolvedValue({ ok: true }),
        window_begin_drag: vi.fn().mockResolvedValue({ ok: true }),
      },
    };
  });

  it('renders minimize/maximize/close buttons and wires them to the bridge', async () => {
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
    const api = (window as any).pywebview.api;

    await wrapper.get('[data-test="win-min"]').trigger('click');
    expect(api.window_minimize).toHaveBeenCalledOnce();

    await wrapper.get('[data-test="win-max"]').trigger('click');
    expect(api.window_toggle_maximize).toHaveBeenCalledOnce();

    await wrapper.get('[data-test="win-close"]').trigger('click');
    expect(api.window_close).toHaveBeenCalledOnce();
  });

  it('toggles maximize natively on drag-region dblclick (not the JS-move path)', async () => {
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
    const api = (window as any).pywebview.api;
    await wrapper.get('.titlebar-drag').trigger('dblclick');
    // 原生最大化（HTCAPTION 双击等效）：window_native_maximize 可缺省回退
    expect(api.window_native_maximize).toHaveBeenCalledOnce();
    // 禁止走 beginDrag 的 SC_MOVE 移动循环路径，避免吃掉双击
    expect(api.window_begin_drag).not.toHaveBeenCalled();
  });

  it('starts the native move loop on drag-region mousedown (Aero Snap)', async () => {
    vi.useFakeTimers();
    try {
      const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
      await wrapper.get('.titlebar-drag').trigger('mousedown', { button: 0 });
      expect((window as any).pywebview.api.window_begin_drag).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(450);
      expect((window as any).pywebview.api.window_begin_drag).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  it('allows an immediate drag after dblclick when mousedown detail is 3', async () => {
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
    const beginDrag = (window as any).pywebview.api.window_begin_drag;

    wrapper.get('.titlebar-drag').element.dispatchEvent(new MouseEvent('mousedown', {
      bubbles: true, button: 0, detail: 3, clientX: 10, clientY: 10,
    }));
    window.dispatchEvent(new MouseEvent('mousemove', {
      bubbles: true, buttons: 1, clientX: 20, clientY: 10,
    }));

    expect(beginDrag).toHaveBeenCalledOnce();
  });

  it('cancels a pending drag when the mouse button is released', async () => {
    vi.useFakeTimers();
    try {
      const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
      const beginDrag = (window as any).pywebview.api.window_begin_drag;

      wrapper.get('.titlebar-drag').element.dispatchEvent(new MouseEvent('mousedown', {
        bubbles: true, button: 0, detail: 1, clientX: 10, clientY: 10,
      }));
      window.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, button: 0 }));
      await vi.advanceTimersByTimeAsync(450);

      expect(beginDrag).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('clears an early-drag timer before the next drag attempt starts', async () => {
    vi.useFakeTimers();
    try {
      const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
      const beginDrag = (window as any).pywebview.api.window_begin_drag;

      wrapper.get('.titlebar-drag').element.dispatchEvent(new MouseEvent('mousedown', {
        bubbles: true, button: 0, detail: 1, clientX: 0, clientY: 0,
      }));
      window.dispatchEvent(new MouseEvent('mousemove', {
        bubbles: true, buttons: 1, clientX: 10, clientY: 0,
      }));
      expect(beginDrag).toHaveBeenCalledOnce();

      await vi.advanceTimersByTimeAsync(300);
      wrapper.get('.titlebar-drag').element.dispatchEvent(new MouseEvent('mousedown', {
        bubbles: true, button: 0, detail: 1, clientX: 0, clientY: 0,
      }));
      await vi.advanceTimersByTimeAsync(101);
      expect(beginDrag).toHaveBeenCalledOnce();

      await vi.advanceTimersByTimeAsync(299);
      expect(beginDrag).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not crash when the bridge is unavailable', async () => {
    (window as any).pywebview = undefined;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });
    await wrapper.get('[data-test="win-min"]').trigger('click');
    await wrapper.get('[data-test="win-max"]').trigger('click');
    await wrapper.get('[data-test="win-close"]').trigger('click');
    expect(wrapper.find('[data-test="win-min"]').exists()).toBe(true);
  });
});

describe('Topbar terminal toggle', () => {
  it('toggles the bottom terminal panel through the store', async () => {
    const store = useAppStore();
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    await wrapper.get('[data-test="btn-terminal"]').trigger('click');
    expect(store.terminalPanelOpen).toBe(true);

    await wrapper.get('[data-test="btn-terminal"]').trigger('click');
    expect(store.terminalPanelOpen).toBe(false);
  });
});

describe('Topbar sidebar toggle', () => {
  it('collapses and expands the sidebar when the logo mark is clicked', async () => {
    const store = useAppStore();
    store.sidebarCollapsed = false;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    await wrapper.get('.logo .mark').trigger('click');
    expect(store.sidebarCollapsed).toBe(true);

    await wrapper.get('.logo .mark').trigger('click');
    expect(store.sidebarCollapsed).toBe(false);
  });

  it('keeps the toggle hit area on the icon rather than the wordmark', async () => {
    const store = useAppStore();
    store.sidebarCollapsed = false;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    await wrapper.get('.logo .name').trigger('click');
    expect(store.sidebarCollapsed).toBe(false);

    expect(wrapper.find('button#btn-toggle-side').exists()).toBe(false);
    expect(wrapper.get('#btn-toggle-side').classes()).toContain('mark');
  });

  it('provides an explicit mobile menu button that toggles the sidebar drawer', async () => {
    const store = useAppStore();
    store.sidebarCollapsed = true;
    const wrapper = mount(Topbar, { global: { stubs: { AppIcon: true } } });

    await wrapper.get('[data-test="mobile-sidebar-toggle"]').trigger('click');
    expect(store.sidebarCollapsed).toBe(false);

    await wrapper.get('[data-test="mobile-sidebar-toggle"]').trigger('click');
    expect(store.sidebarCollapsed).toBe(true);
  });
});
