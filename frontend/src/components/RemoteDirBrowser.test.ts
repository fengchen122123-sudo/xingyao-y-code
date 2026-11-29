import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import RemoteDirBrowser from './RemoteDirBrowser.vue';
import { useAppStore } from '../stores/appStore';

function flush() {
  return new Promise((r) => setTimeout(r, 0));
}

describe('RemoteDirBrowser 远程文件选择与新建', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    delete (window as any).__ycRemoteBridge;
    delete (window as any).__ycRemotePeerName;
    delete (window as any).pywebview;
  });

  it('在远程窗口模式下 pickFiles 走远程浏览而非本机文件弹窗，并支持多选文件', async () => {
    (window as any).__ycRemoteBridge = true;
    (window as any).__ycRemotePeerName = '笔记本';

    const browse_remote_dirs = vi.fn(async (path: string, includeFiles?: boolean) => ({
      ok: true,
      current: path || 'D:\\B_Workspace',
      is_root: false,
      dirs: [{ name: 'docs', path: 'D:\\B_Workspace\\docs' }],
      files: includeFiles
        ? [
            { name: 'report.md', path: 'D:\\B_Workspace\\report.md', size: 128, ext: '.md' },
            { name: 'data.csv', path: 'D:\\B_Workspace\\data.csv', size: 2048, ext: '.csv' },
          ]
        : [],
    }));
    const pick_files = vi.fn(async () => ({ ok: true, paths: ['C:\\A\\wrong.txt'] }));
    (window as any).pywebview = {
      api: { browse_remote_dirs, pick_files },
    };

    const store = useAppStore();
    store.workdir = 'D:\\B_Workspace';
    const wrapper = mount(RemoteDirBrowser);

    const pending = store.pickFiles();
    await flush();

    expect(pick_files).not.toHaveBeenCalled();
    expect(browse_remote_dirs).toHaveBeenCalledWith('D:\\B_Workspace', true);
    expect(wrapper.find('[data-test="rdb-file-report.md"]').exists()).toBe(true);

    await wrapper.find('[data-test="rdb-file-report.md"]').trigger('click');
    await wrapper.find('[data-test="rdb-confirm"]').trigger('click');

    const picked = await pending;
    expect(picked).toEqual(['D:\\B_Workspace\\report.md']);
    expect(store.remoteDirBrowser.show).toBe(false);
    wrapper.unmount();
  });

  it('支持在远程浏览弹窗内直接调用 B 端新建文件夹与新建文件', async () => {
    (window as any).__ycRemoteBridge = true;
    const dirsState = [{ name: 'src', path: 'D:\\B_Proj\\src' }];
    const filesState: Array<{ name: string; path: string; size?: number; ext?: string }> = [];

    const browse_remote_dirs = vi.fn(async (_path: string, includeFiles?: boolean) => ({
      ok: true,
      current: 'D:\\B_Proj',
      is_root: false,
      dirs: [...dirsState],
      files: includeFiles ? [...filesState] : [],
    }));
    const create_remote_folder = vi.fn(async (parent: string, name: string) => {
      const p = `${parent}\\${name}`;
      dirsState.push({ name, path: p });
      return { ok: true, path: p };
    });
    const create_remote_file = vi.fn(async (parent: string, name: string) => {
      const p = `${parent}\\${name}`;
      filesState.push({ name, path: p, size: 0, ext: '.md' });
      return { ok: true, path: p };
    });
    const select_workspace_folder = vi.fn(async () => ({ ok: true, workdir: 'C:\\A\\wrong' }));

    (window as any).pywebview = {
      api: {
        browse_remote_dirs,
        create_remote_folder,
        create_remote_file,
        select_workspace_folder,
      },
    };

    const store = useAppStore();
    const wrapper = mount(RemoteDirBrowser);

    await store.openWorkspaceFolder();
    await flush();
    expect(select_workspace_folder).not.toHaveBeenCalled();
    expect(browse_remote_dirs).toHaveBeenCalledWith('', false);

    await wrapper.find('[data-test="rdb-new-folder"]').trigger('click');
    await wrapper.find('[data-test="rdb-create-input"]').setValue('notes_dir');
    await wrapper.find('[data-test="rdb-create-submit"]').trigger('click');
    await flush();

    expect(create_remote_folder).toHaveBeenCalledWith('D:\\B_Proj', 'notes_dir');
    expect(wrapper.find('[data-test="rdb-select-notes_dir"]').exists()).toBe(true);

    await wrapper.find('[data-test="rdb-new-file"]').trigger('click');
    await wrapper.find('[data-test="rdb-create-input"]').setValue('todo.md');
    await wrapper.find('[data-test="rdb-create-submit"]').trigger('click');
    await flush();

    expect(create_remote_file).toHaveBeenCalledWith('D:\\B_Proj', 'todo.md', '');
    wrapper.unmount();
  });
});
