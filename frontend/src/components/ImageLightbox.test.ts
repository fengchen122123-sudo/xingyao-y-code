import { readFileSync } from 'node:fs';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it } from 'vitest';
import ImageLightbox from './ImageLightbox.vue';
import { useAppStore } from '../stores/appStore';

beforeEach(() => setActivePinia(createPinia()));

function openSingleImage() {
  const store = useAppStore();
  store.openLightbox(['data:image/svg+xml;charset=utf-8,x'], 0);
  return store;
}

function imgTransform(wrapper: ReturnType<typeof mount>): string {
  return wrapper.get('.lb-img').attributes('style') || '';
}

describe('ImageLightbox 缩放与拖动', () => {
  it('滚轮放大/缩小，倍率写入 transform 并显示百分比角标', async () => {
    openSingleImage();
    const wrapper = mount(ImageLightbox);
    const mask = wrapper.get('.lightbox-mask');

    await mask.trigger('wheel', { deltaY: -100 });
    expect(imgTransform(wrapper)).toContain('scale(1.2)');
    expect(wrapper.get('.lb-zoom').text()).toBe('120%');

    await mask.trigger('wheel', { deltaY: 100 });
    expect(imgTransform(wrapper)).toContain('scale(1)');
    expect(wrapper.find('.lb-zoom').exists()).toBe(false);
    wrapper.unmount();
  });

  it('缩放 clamp 在 [0.5, 6]', async () => {
    openSingleImage();
    const wrapper = mount(ImageLightbox);
    const mask = wrapper.get('.lightbox-mask');

    for (let i = 0; i < 20; i++) await mask.trigger('wheel', { deltaY: -100 });
    expect(imgTransform(wrapper)).toContain('scale(6)');

    for (let i = 0; i < 30; i++) await mask.trigger('wheel', { deltaY: 100 });
    expect(imgTransform(wrapper)).toContain('scale(0.5)');
    expect(wrapper.get('.lb-zoom').text()).toBe('50%');
    wrapper.unmount();
  });

  it('双击复位 zoom 与平移', async () => {
    openSingleImage();
    const wrapper = mount(ImageLightbox);
    const mask = wrapper.get('.lightbox-mask');
    const img = wrapper.get('.lb-img');

    await mask.trigger('wheel', { deltaY: -100 });
    img.element.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100 }));
    img.element.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 130, clientY: 120 }));
    await wrapper.vm.$nextTick();
    expect(imgTransform(wrapper)).toContain('translate(30px, 20px)');

    await img.trigger('dblclick');
    expect(imgTransform(wrapper)).toContain('translate(0px, 0px) scale(1)');
    wrapper.unmount();
  });

  it('zoom=1 时不允许拖动（平移保持 0）', async () => {
    openSingleImage();
    const wrapper = mount(ImageLightbox);
    const img = wrapper.get('.lb-img');

    img.element.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 100 }));
    img.element.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 160, clientY: 150 }));
    await wrapper.vm.$nextTick();
    expect(imgTransform(wrapper)).toContain('translate(0px, 0px)');
    wrapper.unmount();
  });

  it('切换图片时复位缩放与平移', async () => {
    const store = useAppStore();
    store.openLightbox(['a', 'b'], 0);
    const wrapper = mount(ImageLightbox);
    await wrapper.get('.lightbox-mask').trigger('wheel', { deltaY: -100 });
    expect(imgTransform(wrapper)).toContain('scale(1.2)');

    store.lightboxNav(1);
    await wrapper.vm.$nextTick();
    expect(imgTransform(wrapper)).toContain('scale(1)');
    wrapper.unmount();
  });

  it('Esc 关闭灯箱（既有行为不回归）', async () => {
    const store = openSingleImage();
    const wrapper = mount(ImageLightbox);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await wrapper.vm.$nextTick();
    expect(store.lightbox.show).toBe(false);
    expect(wrapper.find('.lightbox-mask').exists()).toBe(false);
    wrapper.unmount();
  });

  it('SVG 分支垫主题底板（浅色主题边线在纯黑遮罩上隐形的修复）', async () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10"><text>x</text></svg>';
    const store = useAppStore();
    store.openLightbox([svg], 0);
    const wrapper = mount(ImageLightbox);

    expect(wrapper.find('.lb-svg').exists()).toBe(true);
    wrapper.unmount();

    // 样式断言：底板 background/border 必须存在于组件样式
    //（jsdom 不做 CSSOM 计算，读 SFC 源码兜底防止样式被静默移除；
    // vitest 默认以 frontend 为工作目录，import.meta.url 在 jsdom 下非
    // file 协议，不能走 new URL 拼路径）
    const source = readFileSync('src/components/ImageLightbox.vue', 'utf-8');
    const css = source.slice(source.indexOf('<style'));
    expect(css).toMatch(/\.lb-svg\s*{[^}]*background:\s*var\(--bg2\)/);
    expect(css).toMatch(/\.lb-svg\s*{[^}]*border:\s*1px solid var\(--border\)/);
  });

  it('mermaid SVG 字符串走 v-html 直注分支（不绕 data URL + img）', async () => {
    // 灯箱裂图修复回归：SVG 必须直注 DOM（与气泡同渲染路径），
    // 任何把它再包成 data URL 喂 img 的改动都应被本用例拦下
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10"><text>节点</text></svg>';
    const store = useAppStore();
    store.openLightbox([svg], 0);
    const wrapper = mount(ImageLightbox);

    const holder = wrapper.get('.lb-svg');
    expect(wrapper.find('.lb-img').exists()).toBe(false);
    expect(holder.html()).toContain('<text>节点</text>');

    await wrapper.get('.lightbox-mask').trigger('wheel', { deltaY: -100 });
    expect(holder.attributes('style')).toContain('scale(1.2)');
    wrapper.unmount();
  });
});

describe('ImageLightbox 复制原图', () => {
  it('位图灯箱显示复制按钮，点击把当前图片地址交给桥接', async () => {
    const calls: string[] = [];
    (window as any).pywebview = {
      api: {
        copy_image_to_clipboard: async (src: string) => {
          calls.push(src);
          return { ok: true };
        },
      },
    };
    const store = useAppStore();
    store.openLightbox(['http://127.0.0.1:9/media/a.png'], 0);
    const wrapper = mount(ImageLightbox);

    const btn = wrapper.get('.lb-copy');
    expect(btn.attributes('title')).toBe('复制原图');
    await btn.trigger('click');
    await Promise.resolve();
    await Promise.resolve();

    expect(calls).toEqual(['http://127.0.0.1:9/media/a.png']);
    expect(wrapper.get('.lb-copy').classes()).toContain('done');

    wrapper.unmount();
    delete (window as any).pywebview;
  });

  it('桥接返回失败时按钮进入失败态', async () => {
    (window as any).pywebview = {
      api: { copy_image_to_clipboard: async () => ({ ok: false, msg: '写入剪贴板失败' }) },
    };
    const store = useAppStore();
    store.openLightbox(['http://127.0.0.1:9/media/b.png'], 0);
    const wrapper = mount(ImageLightbox);

    await wrapper.get('.lb-copy').trigger('click');
    await Promise.resolve();
    await Promise.resolve();

    expect(wrapper.get('.lb-copy').classes()).toContain('failed');
    wrapper.unmount();
    delete (window as any).pywebview;
  });

  it('SVG 灯箱不显示复制按钮（没有可复制的位图源）', () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10"><text>x</text></svg>';
    const store = useAppStore();
    store.openLightbox([svg], 0);
    const wrapper = mount(ImageLightbox);

    expect(wrapper.find('.lb-svg').exists()).toBe(true);
    expect(wrapper.find('.lb-copy').exists()).toBe(false);
    wrapper.unmount();
  });
});
