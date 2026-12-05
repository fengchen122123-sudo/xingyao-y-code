import { expect, it } from 'vitest';
import { mount } from '@vue/test-utils';

import SearchableSelect from './SearchableSelect.vue';

const options = [
  { value: 'agnes-2.5-flash', label: 'agnes-2.5-flash' },
  { value: 'glm-5.3', label: 'glm-5.3', hint: '文本' },
  { value: 'kimi-k3', label: 'kimi-k3', hint: '多模态' },
];

it('未选中时显示占位文案，展开后列出全部候选', async () => {
  const wrapper = mount(SearchableSelect, {
    props: { options, placeholder: '共 3 个模型，点选自动填充' },
  });

  expect(wrapper.find('.ss-trigger-text').text()).toBe('共 3 个模型，点选自动填充');
  expect(wrapper.find('.ss-panel').exists()).toBe(false);

  await wrapper.find('.ss-trigger').trigger('click');

  expect(wrapper.find('.ss-panel').exists()).toBe(true);
  expect(wrapper.findAll('.ss-item')).toHaveLength(3);
  expect(wrapper.find('.ss-foot').text()).toContain('共 3 个');
  wrapper.unmount();
});

it('搜索框按关键字过滤候选，无命中时给出空态', async () => {
  const wrapper = mount(SearchableSelect, { props: { options } });
  await wrapper.find('.ss-trigger').trigger('click');

  await wrapper.find('.ss-search').setValue('glm');
  let items = wrapper.findAll('.ss-item');
  expect(items).toHaveLength(1);
  expect(items[0].text()).toContain('glm-5.3');

  await wrapper.find('.ss-search').setValue('不存在的模型');
  expect(wrapper.findAll('.ss-item')).toHaveLength(0);
  expect(wrapper.find('.ss-empty').exists()).toBe(true);
  wrapper.unmount();
});

it('点选候选后回填选中值并关闭面板', async () => {
  const wrapper = mount(SearchableSelect, { props: { options, placeholder: '请选择' } });
  await wrapper.find('.ss-trigger').trigger('click');
  await wrapper.findAll('.ss-item')[1].trigger('mousedown');

  expect(wrapper.emitted('select')?.[0]).toEqual(['glm-5.3']);
  expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['glm-5.3']);
  expect(wrapper.find('.ss-panel').exists()).toBe(false);
  wrapper.unmount();
});

it('已选值不在候选内时仍回显该值，居中展示', () => {
  const wrapper = mount(SearchableSelect, {
    props: { options, modelValue: 'hand-typed-model', placeholder: '请选择' },
  });

  expect(wrapper.find('.ss-trigger-text').text()).toBe('hand-typed-model');
  expect(wrapper.find('.ss-trigger').classes()).not.toContain('ss-placeholder');
  wrapper.unmount();
});

it('按 Esc 关闭面板，点击外部同样关闭', async () => {
  const wrapper = mount(SearchableSelect, { props: { options }, attachTo: document.body });
  await wrapper.find('.ss-trigger').trigger('click');
  await wrapper.find('.ss-search').trigger('keydown', { key: 'Escape' });
  expect(wrapper.find('.ss-panel').exists()).toBe(false);

  await wrapper.find('.ss-trigger').trigger('click');
  document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
  await wrapper.vm.$nextTick();
  expect(wrapper.find('.ss-panel').exists()).toBe(false);
  wrapper.unmount();
});

it('键盘上下移动高亮并按 Enter 选中', async () => {
  const wrapper = mount(SearchableSelect, { props: { options } });
  await wrapper.find('.ss-trigger').trigger('click');

  const search = wrapper.find('.ss-search');
  await search.trigger('keydown', { key: 'ArrowDown' });
  await search.trigger('keydown', { key: 'Enter' });

  expect(wrapper.emitted('select')?.[0]).toEqual(['glm-5.3']);
  wrapper.unmount();
});

it('下拉只在浮层内滚动，不撑破面板', async () => {
  const many = Array.from({ length: 43 }, (_, i) => ({ value: `model-${i}`, label: `model-${i}` }));
  const wrapper = mount(SearchableSelect, { props: { options: many } });
  await wrapper.find('.ss-trigger').trigger('click');

  // 列表容器限高由样式控制（max-height: 224px），这里校验 DOM 上不存在把全部候选
  // 一次性铺开的结构：条目挂在唯一可滚动的 .ss-list 里
  expect(wrapper.findAll('.ss-item')).toHaveLength(43);
  expect(wrapper.find('.ss-list').findAll('.ss-item')).toHaveLength(43);
  expect(wrapper.find('.ss-panel').findAll('.ss-list')).toHaveLength(1);
  wrapper.unmount();
});

it('setValue 后不会把用户输入当成选中值', async () => {
  const wrapper = mount(SearchableSelect, { props: { options, modelValue: 'glm-5.3' } });
  expect(wrapper.find('.ss-trigger-text').text()).toBe('glm-5.3');

  await wrapper.find('.ss-trigger').trigger('click');
  await wrapper.find('.ss-search').setValue('kimi');
  expect(wrapper.emitted('update:modelValue')).toBeUndefined();
  wrapper.unmount();
});