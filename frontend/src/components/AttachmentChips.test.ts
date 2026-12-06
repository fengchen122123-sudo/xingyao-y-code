import { mount } from '@vue/test-utils';
import { reactive } from 'vue';
import { describe, expect, it } from 'vitest';
import AttachmentChips from './AttachmentChips.vue';
import type { AttachmentItem } from '../types/composer';

const imgItem: AttachmentItem = {
  path: 'C:/tmp/a.png',
  name: 'a.png',
  ext: 'png',
  size: 1024,
  thumb: 'http://localhost:0/media/a.png',
};
const txtItem: AttachmentItem = { path: 'C:/tmp/b.txt', name: 'b.txt', ext: 'txt', size: 8 };

describe('AttachmentChips 图片缩略图 chip', () => {
  it('有 thumb 的附件渲染 img.ac-thumb 且 src 正确；无 thumb 的渲染 emoji 图标', () => {
    const wrapper = mount(AttachmentChips, { props: { items: [imgItem, txtItem] } });

    const thumbs = wrapper.findAll('img.ac-thumb');
    expect(thumbs.length).toBe(1);
    expect(thumbs[0].attributes('src')).toBe('http://localhost:0/media/a.png');
    expect(wrapper.findAll('.ac-icon').length).toBe(1);
  });

  it('点击带缩略图的 chip 触发 open 事件并携带该附件 path', async () => {
    const wrapper = mount(AttachmentChips, { props: { items: [{ ...imgItem }] } });

    await wrapper.get('.attach-chip').trigger('click');
    expect(wrapper.emitted('open')).toEqual([['C:/tmp/a.png']]);
  });

  it('点击 × 触发 remove 且不触发 open（stop 阻止冒泡）', async () => {
    const wrapper = mount(AttachmentChips, { props: { items: [{ ...imgItem }] } });

    await wrapper.get('.ac-remove').trigger('click');
    expect(wrapper.emitted('remove')).toEqual([['C:/tmp/a.png']]);
    expect(wrapper.emitted('open')).toBeUndefined();
  });

  it('缩略图加载失败（img error）后该 chip 回退渲染 emoji 图标且不可再触发 open', async () => {
    const items = reactive<AttachmentItem[]>([{ ...imgItem }]);
    const wrapper = mount(AttachmentChips, { props: { items } });
    expect(wrapper.find('img.ac-thumb').exists()).toBe(true);

    await wrapper.get('img.ac-thumb').trigger('error');
    expect(wrapper.find('img.ac-thumb').exists()).toBe(false);
    expect(wrapper.find('.ac-icon').exists()).toBe(true);

    await wrapper.get('.attach-chip').trigger('click');
    expect(wrapper.emitted('open')).toBeUndefined();
  });

  it('loading 占位 chip 不渲染缩略图，保持 emoji + 加载条', () => {
    const loadingItem: AttachmentItem = { path: 'C:/tmp/c.png', name: 'c.png', ext: 'png', size: null, loading: true };
    const wrapper = mount(AttachmentChips, { props: { items: [loadingItem] } });

    expect(wrapper.find('.ac-thumb').exists()).toBe(false);
    expect(wrapper.find('.ac-icon').exists()).toBe(true);
    expect(wrapper.find('.attach-chip.loading').exists()).toBe(true);
    expect(wrapper.find('.ac-progress').exists()).toBe(true);
  });

  it('图片附件只显示缩略图，不渲染文件名与大小', () => {
    const wrapper = mount(AttachmentChips, { props: { items: [imgItem, txtItem] } });

    const chips = wrapper.findAll('.attach-chip');
    expect(chips.length).toBe(2);

    // 图片 chip：保留缩略图，文字块整体不渲染
    expect(chips[0].classes()).toContain('image-only');
    expect(chips[0].find('.ac-thumb').exists()).toBe(true);
    expect(chips[0].find('.ac-text').exists()).toBe(false);
    expect(chips[0].text()).toBe('');

    // 非图片 chip：文件名与大小照旧
    expect(chips[1].classes()).not.toContain('image-only');
    expect(chips[1].find('.ac-text').exists()).toBe(true);
    expect(chips[1].text()).toContain('b.txt');
  });

  it('loading 占位仍显示文件名（此时还没有缩略图）', () => {
    const loadingItem: AttachmentItem = { path: 'C:/tmp/c.png', name: 'c.png', ext: 'png', size: null, loading: true };
    const wrapper = mount(AttachmentChips, { props: { items: [loadingItem] } });

    expect(wrapper.find('.ac-text').exists()).toBe(true);
    expect(wrapper.get('.attach-chip').classes()).not.toContain('image-only');
  });

  it('文件元信息中扩展名与大小以分隔点分开，不粘连且带有分类图标', () => {
    const batItem: AttachmentItem = { path: 'D:/verify_ycode.bat', name: 'verify_ycode.bat', ext: 'bat', size: 2734 };
    const wrapper = mount(AttachmentChips, { props: { items: [batItem] } });

    expect(wrapper.get('.ac-name').text()).toBe('verify_ycode.bat');
    expect(wrapper.get('.ac-ext').text()).toBe('BAT');
    expect(wrapper.get('.ac-dot').text()).toBe('·');
    expect(wrapper.get('.ac-size').text()).toBe('2.67 KB');
    expect(wrapper.get('.ac-icon').classes()).toContain('cat-script');
    expect(wrapper.find('.ac-icon svg').exists()).toBe(true);
  });
});
