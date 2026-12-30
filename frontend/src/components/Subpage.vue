<template>
  <div id="subpage" :class="{ show: visible }">
    <div class="sub-head">
      <button class="sub-back" @click="emit('close')"><AppIcon name="arrow-left" :size="13" /> 返回</button>
      <h2>{{ title }}</h2>
      <span class="sub-desc">{{ desc }}</span>
    </div>

    <div class="sub-body">
      <div v-if="subType === 'skills'">
        <p class="sub-note" data-test="session-snapshot-note">
          已打开的会话将在新会话中生效：进行中的会话沿用其启动时的目录快照，以保证前缀缓存稳定。
        </p>
        <div class="sub-toolbar">
          <div class="src-filter" data-test="source-filter">
            <button class="seg-btn" :class="{ active: sourceFilter === 'all' }" data-test="src-filter-all" @click="sourceFilter = 'all'">全部</button>
            <button class="seg-btn" :class="{ active: sourceFilter === 'builtin' }" data-test="src-filter-builtin" @click="sourceFilter = 'builtin'">内置</button>
            <button class="seg-btn" :class="{ active: sourceFilter === 'user' }" data-test="src-filter-user" @click="sourceFilter = 'user'">用户</button>
          </div>
          <span class="toolbar-spacer"></span>
          <input
            v-model="searchQuery"
            class="sub-search"
            data-test="sub-search-input"
            placeholder="搜索技能…"
            title="按名称 / ID / 介绍搜索，多个关键词用空格分隔"
          />
          <button
            class="chip-btn"
            data-test="refresh-skills-btn"
            title="重新扫描所有技能"
            :disabled="refreshingSkills"
            @click="onRefreshSkills"
          >{{ refreshingSkills ? '刷新中…' : '刷新技能' }}</button>
        </div>
        <div v-if="store.skills.length === 0" class="sub-empty">
          {{ store.skillsLoading ? '技能加载中…' : '暂无可用技能' }}
        </div>
        <div v-else-if="filteredSkills.length === 0" class="sub-empty">没有符合筛选条件的技能</div>
        <div v-else class="sub-list">
          <div v-for="s in filteredSkills" :key="s.id" class="sub-row">
            <AppIcon name="sparkle" :size="15" class="row-mark" />
            <div class="row-main">
              <div class="row-name">{{ s.name || s.id }}</div>
              <div class="row-sub" :title="s.description || ''">{{ s.description || '项目/用户自定义扩展技能' }}</div>
            </div>
            <div class="row-side">
              <button
                v-if="s.from_builtin === true && s.source !== 'builtin'"
                class="row-text-btn"
                data-test="restore-skill-btn"
                title="用内置源覆盖当前技能文件中的用户改动"
                @click.stop="onRestoreSkill(s)"
              >恢复内置版本</button>
              <label class="switch" title="启用/禁用该技能" @click.stop>
                <input type="checkbox" :checked="s.enabled" @change="onToggleSkill(s, ($event.target as HTMLInputElement).checked)" />
                <span class="switch-track"></span>
              </label>
              <button class="row-trash" title="删除该技能目录" @click.stop="onDeleteSkill(s)">
                <AppIcon name="trash" :size="15" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="subType === 'mcp'">
         <div class="sub-toolbar">
           <span class="toolbar-spacer"></span>
           <input
             v-model="searchQuery"
             class="sub-search"
             data-test="sub-search-input"
             placeholder="搜索服务名…"
             title="按 MCP 服务名搜索"
           />
           <button class="chip-btn" title="添加自定义 MCP 服务" @click="addForm.show = !addForm.show">添加服务</button>
           <button class="chip-btn" title="重新连接所有 MCP 服务" @click="store.reconnectMcp()">重连</button>
         </div>
         <div v-if="addForm.show" class="mcp-add-form">
           <div class="maf-row">
             <input v-model="addForm.name" placeholder="服务名（如 filesystem）" style="width:180px" />
             <select v-model="addForm.mode" class="maf-mode" data-test="mcp-add-mode" title="接入方式">
               <option value="stdio">本地 stdio</option>
               <option value="http">远程 HTTP</option>
             </select>
             <template v-if="addForm.mode === 'stdio'">
               <input v-model="addForm.command" placeholder="启动命令：npx / node / python" style="width:200px" />
               <input v-model="addForm.args" placeholder="参数，空格分隔（如 -y @modelcontextprotocol/server-filesystem）" style="flex:1;min-width:220px" />
             </template>
             <input v-else v-model="addForm.url" data-test="mcp-add-url" placeholder="远程 MCP 地址，如 https://mcp.exa.ai/mcp?tools=web_search_exa" style="flex:1;min-width:260px" />
           </div>
           <div v-if="addForm.mode === 'stdio'" class="maf-hint">启动命令仅支持 npx / node / python 裸名，不能填路径；其他 CLI 类服务可用 node 启动它的入口脚本。</div>
           <textarea v-if="addForm.mode === 'stdio'" v-model="addForm.env" class="maf-env" rows="3" placeholder="环境变量（可选），每行一个 KEY=VALUE，如：&#10;API_KEY=sk-xxx"></textarea>
           <template v-else>
             <div class="maf-hint">仅支持 https（本机 localhost 可 http）；请求头值写入 mcp.json 前会自动加密。</div>
             <textarea v-model="addForm.headers" class="maf-env" data-test="mcp-add-headers" rows="3" placeholder="请求头（可选），每行一个 KEY: VALUE，如：&#10;Authorization: Bearer sk-xxx"></textarea>
           </template>
           <div class="maf-row maf-actions">
             <label class="maf-check"><input type="checkbox" v-model="addForm.enabled" /> 添加后立即启用</label>
             <span style="flex:1"></span>
             <button class="chip-btn" @click="addForm.show = false">取消</button>
             <button class="chip-btn maf-confirm" @click="submitAddMcp">添加</button>
           </div>
         </div>
         <div v-if="builtinCards.length" class="mcp-builtin-block" data-test="mcp-builtin-block">
           <div class="mcp-builtin-head">
             内置 MCP 服务
             <span class="mcp-builtin-hint" data-test="mcp-builtin-default-off">默认关闭 · 需手动启用后才会连接</span>
           </div>
           <div
             v-for="b in builtinCards"
             :key="b.id"
             class="mcp-builtin-card"
             :data-test="`mcp-builtin-${b.id}`"
           >
             <div class="mcp-builtin-info">
               <div class="row-name">{{ b.title }}</div>
               <div class="mcp-builtin-desc">{{ b.description }}</div>
               <div class="mcp-builtin-quota">{{ b.quota_note }}</div>
             </div>
             <div class="mcp-builtin-side">
               <span v-if="b.connected" class="mcp-builtin-state ok">已启用</span>
               <span v-else-if="b.installed" class="mcp-builtin-state wait">已添加 · 未连接</span>
               <button
                 v-else
                 class="chip-btn"
                 :data-test="`mcp-builtin-enable-${b.id}`"
                 @click="onEnableBuiltin(b)"
               >启用</button>
             </div>
           </div>
         </div>
        <div v-if="store.mcps.length === 0" class="sub-empty">暂无已配置的 MCP 服务</div>
        <div v-else-if="filteredMcps.length === 0" class="sub-empty">没有匹配的 MCP 服务</div>
        <div v-else class="sub-list">
          <div v-for="m in filteredMcps" :key="m.name" class="sub-row">
            <AppIcon name="blocks" :size="15" class="row-mark" />
            <div class="row-main">
              <div class="row-name">{{ m.name }}</div>
              <div
                class="row-sub"
                :class="[mcpStatusClass(m), { bad: !!mcpErrorText(m) }]"
                :title="mcpErrorFull(m) || mcpStatusText(m)"
              >{{ mcpRowText(m) }}</div>
            </div>
            <div class="row-side">
              <label class="switch" title="启用/禁用该 MCP 服务" @click.stop>
                <input type="checkbox" :checked="m.enabled" @change="onToggleMcp(m, ($event.target as HTMLInputElement).checked)" />
                <span class="switch-track"></span>
              </label>
              <button class="row-trash" title="删除该 MCP 服务" @click.stop="onRemoveMcp(m)">
                <AppIcon name="trash" :size="15" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="subType === 'plugins'">
        <div class="sub-toolbar">
          <div class="src-filter" data-test="source-filter">
            <button class="seg-btn" :class="{ active: sourceFilter === 'all' }" data-test="src-filter-all" @click="sourceFilter = 'all'">全部</button>
            <button class="seg-btn" :class="{ active: sourceFilter === 'builtin' }" data-test="src-filter-builtin" @click="sourceFilter = 'builtin'">内置</button>
            <button class="seg-btn" :class="{ active: sourceFilter === 'user' }" data-test="src-filter-user" @click="sourceFilter = 'user'">用户</button>
          </div>
          <span class="toolbar-spacer"></span>
          <input
            v-model="searchQuery"
            class="sub-search"
            data-test="sub-search-input"
            placeholder="搜索插件…"
            title="按名称 / 介绍 / 工具名搜索，多个关键词用空格分隔"
          />
          <button
            v-if="removedPluginCount"
            class="seg-btn"
            :class="{ active: showRemoved }"
            data-test="plugins-show-removed"
            title="查看被移除的内置插件并恢复"
            @click="showRemoved = !showRemoved"
          >已移除 {{ removedPluginCount }}</button>
        </div>
        <div v-if="store.plugins.length === 0" class="sub-empty">暂无已安装的插件</div>
        <div v-else-if="filteredPlugins.length === 0 && showRemoved" class="sub-empty">没有被移除的内置插件</div>
        <div v-else-if="filteredPlugins.length === 0" class="sub-empty">没有符合筛选条件的插件</div>
        <div v-else class="sub-list">
          <div v-for="p in filteredPlugins" :key="p.name" class="sub-row">
            <AppIcon name="hexagon" :size="15" class="row-mark" />
            <div class="row-main">
              <div class="row-name">{{ p.name }}</div>
              <div
                class="row-sub"
                :class="{ bad: p.status === 'failed' }"
                :title="p.status === 'failed' ? pluginStatusText(p) : (p.description || '')"
              >{{ pluginDescText(p) }}</div>
            </div>
            <div class="row-side">
              <button v-if="p.status === 'untrusted'" class="row-text-btn solid" title="确认插件内容后加载" @click.stop="store.trustPlugin(p.name)">信任并加载</button>
              <button v-if="p.status === 'removed'" class="row-text-btn solid" data-test="plugin-restore-btn" title="恢复该内置插件并立即加载" @click.stop="store.restorePlugin(p.name)">恢复</button>
              <label v-if="p.status !== 'removed'" class="switch" title="启用/禁用该插件（重启后完全生效）" @click.stop>
                <input type="checkbox" :checked="p.enabled" @change="store.togglePlugin(p.name, ($event.target as HTMLInputElement).checked)" />
                <span class="switch-track"></span>
              </label>
              <button
                v-if="p.status !== 'removed'"
                class="row-trash"
                :title="p.source === 'user' ? '删除该插件目录' : '移除该内置插件（不删随包文件，可恢复）'"
                @click.stop="onDeletePlugin(p)"
              >
                <AppIcon name="trash" :size="15" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-else-if="subType === 'automations' || subType === 'workflows'" class="auto-page">
        <div class="auto-tabs" role="tablist" aria-label="星轨页签" data-test="auto-tabs">
          <button
            class="seg-btn"
            :class="{ active: subType === 'automations' }"
            role="tab"
            :aria-selected="subType === 'automations'"
            data-test="auto-tab-automations"
            @click="switchAutoTab('automations')"
          >星轨</button>
          <button
            class="seg-btn"
            :class="{ active: subType === 'workflows' }"
            role="tab"
            :aria-selected="subType === 'workflows'"
            data-test="auto-tab-workflows"
            @click="switchAutoTab('workflows')"
          >星流</button>
        </div>
        <AutomationPane v-if="subType === 'automations'" />
        <WorkflowPane v-else />
      </div>

      <div v-else class="models-page">
        <div class="model-section-title">添加供应商</div>
        <div class="model-form">
          <input v-model="newProvider.name" placeholder="供应商名称" />
          <input v-model="newProvider.base_url" placeholder="API 地址 (base_url)" style="flex:1;min-width:180px" />
          <input v-model="newProvider.api_key" type="password" placeholder="API Key" />
          <select v-model="newProvider.protocol" title="接口协议">
            <option value="openai">openai</option>
            <option value="anthropic">anthropic</option>
          </select>
          <button class="btn primary" :disabled="addingProvider" title="添加供应商" @click="submitAddProvider">
            <span v-if="addingProvider" class="mini-spin"></span>添加供应商
          </button>
        </div>

        <div class="model-section-title">添加模型</div>
        <div class="model-form">
          <select v-model="newModel.provider_id" title="选择供应商" style="min-width:140px" @change="subpageRemoteModels = null">
            <option value="" disabled>选择供应商</option>
            <option v-for="p in store.providerOptions" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
          <input v-model="newModel.model_name" placeholder="模型名称" />
          <input v-model.number="newModel.context_window" type="number" min="0" placeholder="上下文窗口" style="width:120px" />
          <button class="btn" :disabled="subpageFetchingModels" title="从厂商拉取可用模型列表" @click="fetchSubpageModels">
            <span v-if="subpageFetchingModels" class="mini-spin"></span>获取模型列表
          </button>
          <button class="btn primary" :disabled="addingModel" title="添加模型" @click="submitAddModel">
            <span v-if="addingModel" class="mini-spin"></span>添加模型
          </button>
        </div>
        <div v-if="subpageRemoteModels && subpageRemoteModels.length" class="model-form">
          <select style="flex:1" data-test="subpage-remote-model-select" @change="pickSubpageModel">
            <option value="">共 {{ subpageRemoteModels.length }} 个模型，点选自动填充（上下文/最大输出/多模态）</option>
            <option v-for="entry in subpageRemoteModels" :key="entry.id" :value="entry.id">
              {{ entry.id }}{{ entry.model_type ? `（${entry.model_type}）` : '' }}
            </option>
          </select>
        </div>
        <div class="model-form">
          <input v-model.number="newModel.max_tokens" type="number" min="0" placeholder="最大输出（留空默认）" style="width:150px" />
        </div>

        <div class="model-section-title">已配置模型</div>
        <div v-if="store.models.length === 0" class="sub-empty">暂无模型，请先在上方添加</div>
        <div v-else class="model-groups">
          <div v-for="(list, provider) in store.modelsByProvider" :key="provider" class="model-group">
            <div class="model-group-title">{{ provider }}</div>
            <div v-for="m in list" :key="m.id" class="model-row">
              <span class="m-name">{{ m.name }}</span>
              <span v-if="m.id === store.activeModelId" class="m-active"><i class="m-active-dot"></i>使用中</span>
              <span
                v-if="testResults[m.id]"
                class="m-test-result"
                :class="testResults[m.id].status"
                :title="testResults[m.id].msg"
              >
                <AppIcon
                  v-if="testResults[m.id].status === 'ok'"
                  name="check"
                  :size="11"
                  :stroke-width="2.25"
                />
                <AppIcon
                  v-else-if="testResults[m.id].status === 'fail'"
                  name="x"
                  :size="11"
                  :stroke-width="2.25"
                />
                <AppIcon
                  v-else-if="testResults[m.id].status === 'testing'"
                  name="loader"
                  :size="11"
                  class="icon-spin"
                />
                {{ testResults[m.id].msg }}
              </span>
              <span class="model-row-actions">
                <button class="chip-btn" :disabled="testingModelId === m.id" title="测试连接" @click="testModelRow(m)">
                  <span v-if="testingModelId === m.id" class="mini-spin"></span>测试连接
                </button>
                <button class="chip-btn" title="切换为当前使用模型" @click="store.setModel(m.id)">切换使用</button>
                <button class="chip-btn danger" title="删除该模型" @click="store.deleteModel(m)">删除</button>
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

  </div>

  <Teleport to="body">
    <div
      v-if="keyDialog"
      class="mcp-key-mask"
      data-test="mcp-key-dialog-mask"
      @click.self="closeKeyDialog"
    >
      <div
        class="mcp-key-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="mcp-key-dialog-title"
        tabindex="-1"
        data-test="mcp-key-dialog"
        @keydown.esc.stop="closeKeyDialog"
      >
        <div class="mcp-key-head">
          <h3 id="mcp-key-dialog-title" class="mcp-key-title">{{ keyDialog.title }}</h3>
          <button
            type="button"
            class="mcp-key-close"
            aria-label="关闭"
            data-test="mcp-key-dialog-close"
            @click="closeKeyDialog"
          ><AppIcon name="x" :size="14" /></button>
        </div>
        <p v-if="keyDialog.message" class="mcp-key-msg" data-test="mcp-key-dialog-msg">{{ keyDialog.message }}</p>
        <p class="mcp-key-hint">{{ keyDialog.hint }}</p>
        <input
          ref="keyDialogInput"
          v-model="keyDialog.apiKey"
          type="password"
          class="mcp-key-input"
          data-test="mcp-key-dialog-input"
          :placeholder="keyDialog.placeholder"
          autocomplete="off"
          spellcheck="false"
          @keyup.enter="submitKeyDialog"
        />
        <div v-if="keyDialog.signupUrl" class="mcp-key-signup">
          <button
            type="button"
            class="chip-btn"
            data-test="mcp-key-dialog-signup"
            @click="store.openExternalUrl(keyDialog.signupUrl)"
          >去注册 / 获取 API Key</button>
          <span class="mcp-key-url">{{ keyDialog.signupUrl }}</span>
        </div>
        <div class="mcp-key-foot">
          <button
            type="button"
            class="chip-btn"
            data-test="mcp-key-dialog-cancel"
            @click="closeKeyDialog"
          >取消</button>
          <button
            type="button"
            class="chip-btn maf-confirm"
            data-test="mcp-key-dialog-confirm"
            :disabled="keyDialog.busy"
            @click="submitKeyDialog"
          >{{ keyDialog.busy ? '校验中…' : '确认启用' }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';
import AutomationPane from './AutomationPane.vue';
import WorkflowPane from './WorkflowPane.vue';
import { useAppStore, type SubpageType } from '../stores/appStore';
import type { SkillInfo, McpInfo, McpBuiltinInfo, ModelInfo, PluginInfo } from '../types/pywebview';
import { parseModelTestError } from '../utils/errorParser';

const props = defineProps<{
  visible: boolean;
  subType: SubpageType;
}>();

const emit = defineEmits(['close']);
const store = useAppStore();

const title = computed(() => {
  if (props.subType === 'skills') return '星盘';
  if (props.subType === 'mcp') return '星桥';
  if (props.subType === 'plugins') return '星匣';
  if (props.subType === 'automations' || props.subType === 'workflows') return '星轨';
  return '模型管理';
});
const desc = computed(() => {
  if (props.subType === 'skills') return '已扫描的项目技能与用户扩展技能';
  if (props.subType === 'mcp') return '来自 mcp.json 的服务接口';
  if (props.subType === 'plugins') return '与 CLI 共用同一份 plugin.json 配置，开关状态两端同步';
  if (props.subType === 'automations' || props.subType === 'workflows') return '定时触发的星轨自动化回合；工作流保存在项目里，填好参数就能再跑一次';
  return '管理模型供应商与可用模型列表';
});

const refreshingSkills = ref(false);

type SourceFilterValue = 'all' | 'builtin' | 'user';
const sourceFilter = ref<SourceFilterValue>('all');

// 已移除的内置插件仍在插件列表里（status=removed），默认不展示；
// 为 false 时 list 只给在用插件，避免已移除项与在用项混排。
const showRemoved = ref(false);

const searchQuery = ref('');
watch(() => props.subType, () => { sourceFilter.value = 'all'; searchQuery.value = ''; showRemoved.value = false; });

function hitSearch(kw: string, fields: Array<string | undefined | null>): boolean {
  if (!kw) return true;
  const hay = fields.filter(Boolean).join(' ').toLowerCase();
  return kw.split(/\s+/).every(t => hay.includes(t));
}

const filteredSkills = computed(() => {
  const kw = searchQuery.value.trim().toLowerCase();
  return store.skills.filter(s => {
    if (sourceFilter.value !== 'all' && (s.source === 'builtin' ? 'builtin' : 'user') !== sourceFilter.value) return false;
    return hitSearch(kw, [s.name, s.id, s.short_id, s.description]);
  });
});
const removedPluginCount = computed(() => store.plugins.filter(p => p.status === 'removed').length);
const filteredPlugins = computed(() => {
  const kw = searchQuery.value.trim().toLowerCase();
  return store.plugins.filter(p => {
    if ((p.status === 'removed') !== showRemoved.value) return false;
    if (sourceFilter.value !== 'all' && (p.source === 'user' ? 'user' : 'builtin') !== sourceFilter.value) return false;
    return hitSearch(kw, [p.name, p.description, p.tools.join(' ')]);
  });
});
const filteredMcps = computed(() => {
  const kw = searchQuery.value.trim().toLowerCase();
  return store.mcps.filter(m => hitSearch(kw, [m.name]));
});

async function onRefreshSkills() {
  if (refreshingSkills.value) return;
  refreshingSkills.value = true;
  try {
    await store.refreshSkills();
  } finally {
    refreshingSkills.value = false;
  }
}

function onToggleSkill(s: SkillInfo, checked: boolean) {
  store.toggleSkill(s.id, checked);
}

async function onDeleteSkill(s: SkillInfo) {
  const label = s.name || s.id;
  const ok = await store.askConfirm(
    '删除技能',
    label,
    `将从磁盘删除技能「${label}」的目录，里面的文件会一并移除，且无法恢复。`,
    '删除',
  );
  if (ok) await store.deleteSkill(s.id);
}

async function onRestoreSkill(s: SkillInfo) {
  const ok = await store.askConfirm(
    '恢复内置版本',
    s.name || s.id,
    `将用内置源覆盖技能「${s.name || s.id}」，你在该技能文件里的改动会丢失。`,
    '恢复内置版本',
  );
  if (ok) await store.restoreSkill(s.id);
}

function onToggleMcp(m: McpInfo, checked: boolean) {
  store.toggleMcpServer(m.name, checked);
}

async function onRemoveMcp(m: McpInfo) {
  const ok = await store.askConfirm(
    '删除 MCP 服务',
    m.name,
    '将从 mcp.json 移除该服务配置，删除后需要重新添加才能恢复。',
    '删除',
  );
  if (ok) await store.removeMcpServer(m.name);
}

// 连接失败原因：仅展示已启用但未连接的服务的 last_error（旧后端不返回该字段，表现不变）
const MCP_ERR_MAX = 120;
function mcpErrorFull(m: McpInfo): string {
  if (!m.enabled || m.connected) return '';
  return (m.last_error || '').trim();
}
// 过长报错截断加省略号，完整内容由 title 承载，避免撑破卡片
function mcpErrorText(m: McpInfo): string {
  const err = mcpErrorFull(m);
  return err.length > MCP_ERR_MAX ? err.slice(0, MCP_ERR_MAX) + '…' : err;
}

const addForm = reactive({
  show: false,
  mode: 'stdio' as 'stdio' | 'http',
  name: '',
  command: 'npx',
  args: '',
  env: '',
  url: '',
  headers: '',
  enabled: true,
});

// 内置 MCP 服务（Exa / Tavily / 腾讯元宝 / 基元律动）：元数据来自后端预设目录，安装/连接状态
// 由 store.mcps 派生，mcp_status 事件刷新 mcps 后这里自动同步
type BuiltinCard = McpBuiltinInfo & { installed: boolean; connected: boolean };

const builtinCards = computed<BuiltinCard[]>(() =>
  store.mcpBuiltins.map((b) => {
    const server = store.mcps.find((m) => m.name === b.id);
    return { ...b, installed: !!server, connected: !!server?.connected };
  }),
);

type BuiltinKeyDialog = {
  id: string;
  title: string;
  apiKey: string;
  hint: string;
  placeholder: string;
  signupUrl: string;
  message?: string;
  busy?: boolean;
};

const keyDialog = ref<BuiltinKeyDialog | null>(null);
const keyDialogInput = ref<HTMLInputElement | null>(null);

function openKeyDialog(b: BuiltinCard, message = '') {
  keyDialog.value = {
    id: b.id,
    title: `启用「${b.title}」需要 API Key`,
    apiKey: '',
    hint: b.api_key_hint || '',
    placeholder: b.api_key_label || 'API Key',
    signupUrl: b.signup_url || '',
    message,
    busy: false,
  };
  void nextTick(() => {
    keyDialogInput.value?.focus();
  });
}

function closeKeyDialog() {
  keyDialog.value = null;
}

async function onEnableBuiltin(b: BuiltinCard) {
  // 需要 API Key / 注册且不能自动取 Key 的服务：弹出填写 Key 对话框
  // （获取 Key 指引 + 注册链接 + 输入框），由用户自行注册获取后再提交，绝不在包内预置任何密钥
  if (b.api_key_required && !b.auto_key) {
    openKeyDialog(b);
    return;
  }
  // auto_key 预设（基元律动）：先让后端从模型配置取 Key 并校验，不可用再弹对话框
  const res = await store.enableMcpBuiltin(b.id);
  if (res && !res.ok && res.need_key) {
    openKeyDialog(b, res.msg || '');
  }
}

async function submitKeyDialog() {
  const dialog = keyDialog.value;
  if (!dialog || dialog.busy) return;
  const key = dialog.apiKey.trim();
  if (!key) {
    dialog.message = '请先填写 API Key';
    return;
  }
  dialog.busy = true;
  const res = await store.enableMcpBuiltin(dialog.id, key);
  const current = keyDialog.value;
  if (!current || current.id !== dialog.id) return; // 等待期间对话框已关闭/切换
  if (res && !res.ok && res.need_key) {
    // Key 校验不通过：保留对话框并展示原因，让用户重新填写
    current.message = res.msg || 'API Key 无法使用，请重新填写';
    current.busy = false;
    return;
  }
  keyDialog.value = null;
}

function parseMcpHeaderLines(text: string): Record<string, string> | null {
  const headers: Record<string, string> = {};
  for (const line of text.split('\n')) {
    const t = line.trim();
    if (!t) continue;
    const idx = t.indexOf(':');
    if (idx <= 0) return null;
    headers[t.slice(0, idx).trim()] = t.slice(idx + 1).trim();
  }
  return headers;
}

function submitAddMcp() {
  const name = addForm.name.trim();
  if (!name) {
    store.notifyModal('表单校验', '请填写服务名');
    return;
  }
  if (addForm.mode === 'http') {
    const url = addForm.url.trim();
    if (!url) {
      store.notifyModal('表单校验', '请填写远程 MCP 地址');
      return;
    }
    const headers = parseMcpHeaderLines(addForm.headers);
    if (headers === null) {
      store.notifyModal('表单校验', '请求头格式应为 KEY: VALUE');
      return;
    }
    store.addMcpServer(
      name,
      '',
      [],
      undefined,
      addForm.enabled,
      url,
      Object.keys(headers).length ? headers : undefined,
    );
  } else {
    const command = addForm.command.trim();
    if (!command) {
      store.notifyModal('表单校验', '请填写启动命令');
      return;
    }
    const args = addForm.args.split(/\s+/).filter(Boolean);
    const env: Record<string, string> = {};
    for (const line of addForm.env.split('\n')) {
      const t = line.trim();
      if (!t) continue;
      const eq = t.indexOf('=');
      if (eq <= 0) {
        store.notifyModal('表单校验', '环境变量格式应为 KEY=VALUE: ' + t);
        return;
      }
      env[t.slice(0, eq).trim()] = t.slice(eq + 1).trim();
    }
    store.addMcpServer(name, command, args, Object.keys(env).length ? env : undefined, addForm.enabled);
  }
  addForm.show = false;
  addForm.name = '';
  addForm.args = '';
  addForm.env = '';
  addForm.url = '';
  addForm.headers = '';
}

function mcpStatusClass(m: McpInfo) {
  if (!m.enabled) return 'off';
  return m.connected ? 'ok' : 'wait';
}

function mcpStatusText(m: McpInfo) {
  if (!m.enabled) return '已禁用';
  return m.connected ? '已连接' : '已启用但未连接';
}

function mcpRowText(m: McpInfo): string {
  const head = `${mcpStatusText(m)} · 工具 ${m.tools_count ?? 0}`;
  const err = mcpErrorText(m);
  return err ? `${head} · 失败原因: ${err}` : head;
}

function pluginStatusText(p: PluginInfo) {
  switch (p.status) {
    case 'loaded': return '已加载';
    case 'disabled': return '已禁用';
    case 'failed': return p.error ? `加载失败: ${p.error}` : '加载失败';
    case 'overridden': return '已被同名用户插件覆盖';
    case 'pending_enable': return '已启用（重启后生效）';
    case 'pending_disable': return '已禁用（重启后生效）';
    case 'untrusted': return '未信任 —— 首次安装或内容已变化，需确认后加载';
    case 'removed': return '已移除 —— 随包文件未删除，可随时恢复';
    default: return p.status || '';
  }
}

// 加载失败时介绍位改成红字原因；其余状态仍显示描述
function pluginDescText(p: PluginInfo): string {
  if (p.status === 'failed') return pluginStatusText(p);
  return p.description || '无描述';
}

async function onDeletePlugin(p: PluginInfo) {
  // 内置插件走软移除（只记移除名单、停加载），随包文件仍在安装目录，故文案必须区分来源
  const builtin = p.source === 'builtin';
  const ok = await store.askConfirm(
    '删除插件',
    p.name,
    builtin
      ? `将把内置插件「${p.name}」从插件列表移除并停止加载，随包文件不会删除，可随时恢复。`
      : `将从磁盘删除插件「${p.name}」的目录，里面的文件会一并移除，且无法恢复。`,
    builtin ? '移除' : '删除',
  );
  if (ok) await store.deletePlugin(p.name);
}


watch(
  () => [props.visible, props.subType] as const,
  ([visible, type]) => {
    if (!visible) return;
    if (type === 'mcp') {
      store.refreshMcpServers();
      store.refreshMcpBuiltins();
    } else if (type === 'plugins') {
      store.refreshPlugins();
    } else if (type === 'automations' || type === 'workflows') {
      store.refreshAutomations();
      store.refreshWorkflows();
    }
  }
);

function switchAutoTab(tab: 'automations' | 'workflows') {
  store.openSubpage(tab);
}

const newProvider = reactive({ name: '', base_url: '', api_key: '', protocol: 'openai' });
const addingProvider = ref(false);

async function submitAddProvider() {
  if (!newProvider.name.trim() || !newProvider.base_url.trim()) {
    store.notifyModal('表单校验', '请填写供应商名称与 API 地址');
    return;
  }
  addingProvider.value = true;
  try {
    const res = await store.addProvider(newProvider.name.trim(), newProvider.base_url.trim(), newProvider.api_key.trim(), newProvider.protocol);
    if (res && res.ok) {
      newProvider.name = '';
      newProvider.base_url = '';
      newProvider.api_key = '';
      newProvider.protocol = 'openai';
    }
  } finally {
    addingProvider.value = false;
  }
}

const newModel = reactive({ provider_id: '', model_name: '', context_window: 32000, max_tokens: '' as number | '' });
const addingModel = ref(false);

const subpageRemoteModels = ref<{ id: string; model_type?: string; context_window?: number | null; supports_vision?: boolean | null; max_tokens?: number | null }[] | null>(null);
const subpageFetchingModels = ref(false);

async function fetchSubpageModels() {
  if (!newModel.provider_id) {
    store.notifyModal('获取模型列表', '请先选择供应商');
    return;
  }
  if (subpageFetchingModels.value) return;
  subpageFetchingModels.value = true;
  try {
    const res = await store.fetchProviderModels(newModel.provider_id);
    if (res?.ok) {
      subpageRemoteModels.value = res.models || [];
      if (!subpageRemoteModels.value.length) {
        store.notifyModal('获取模型列表', '服务端返回了空列表');
      }
    } else {
      store.notifyModal('获取模型列表', res?.msg || '未知错误');
    }
  } finally {
    subpageFetchingModels.value = false;
  }
}

function pickSubpageModel(event: Event) {
  const value = (event.target as HTMLSelectElement).value;
  if (!value) return;
  newModel.model_name = value;
  const entry = (subpageRemoteModels.value || []).find((m) => m.id === value);
  if (!entry) return;
  if (entry.context_window && entry.context_window > 0) {
    newModel.context_window = entry.context_window;
  }
  newModel.max_tokens = entry.max_tokens && entry.max_tokens > 0 ? entry.max_tokens : '';
}

async function submitAddModel() {
  if (!newModel.provider_id || !newModel.model_name.trim()) {
    store.notifyModal('表单校验', '请选择供应商并填写模型名称');
    return;
  }
  addingModel.value = true;
  try {
    const maxTokens = newModel.max_tokens === '' ? null : Number(newModel.max_tokens);
    const res = await store.addModel(newModel.provider_id, newModel.model_name.trim(), Number(newModel.context_window) || 0, false, true, '', maxTokens);
    if (res && res.ok) {
      newModel.model_name = '';
      newModel.max_tokens = '';
    }
  } finally {
    addingModel.value = false;
  }
}

const testingModelId = ref<string | null>(null);
const testResults = ref<Record<string, { status: 'testing' | 'ok' | 'fail'; msg: string }>>({});

async function testModelRow(m: ModelInfo) {
  testingModelId.value = m.id;
  testResults.value[m.id] = { status: 'testing', msg: '测试中…' };
  const res = await store.testModel(m.id);
  const friendly = res.ok ? null : parseModelTestError(res.msg);
  testResults.value[m.id] = {
    status: res.ok ? 'ok' : 'fail',
    msg: res.ok ? '连接成功' : (friendly?.title || res.msg),
  };
  testingModelId.value = null;
}
</script>

<style scoped>
#subpage {
  position: absolute;
  inset: 0;
  background: var(--bg0);
  z-index: 50;
  display: none;
  flex-direction: column;
}
#subpage.show {
  display: flex;
}
.sub-head {
  height: 52px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  padding: 0 20px;
  gap: 12px;
  background: var(--bg1);
  flex-shrink: 0;
}
.sub-back {
  background: var(--bg2);
  border: 1px solid var(--border);
  color: var(--text);
  border-radius: 8px;
  padding: 6px 14px;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.sub-back:hover {
  border-color: var(--accent);
  color: var(--accent);
}
.sub-head h2 {
  font-size: 15px;
  white-space: nowrap;
}
.sub-head .sub-desc {
  font-size: 12px;
  color: var(--text-faint);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sub-note {
  max-width: 960px;
  margin: 0 auto 14px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-faint);
}
.sub-body {
  flex: 1;
  overflow-y: auto;
  padding: 22px 26px;
  min-width: 0;
}
.sub-list {
  max-width: 960px;
  margin: 0 auto;
  background: var(--bg1);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}
.sub-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 58px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--border);
}
.sub-row:last-child {
  border-bottom: none;
}
.sub-row:hover {
  background: var(--xy-hover, rgba(127, 127, 127, 0.06));
}
.row-mark {
  color: var(--text-faint);
  flex-shrink: 0;
}
.row-main {
  min-width: 0;
  flex: 1;
}
.row-name {
  font-size: 13.5px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.row-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-dim);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.row-sub.ok { color: var(--green); }
.row-sub.wait { color: var(--orange); }
.row-sub.off { color: var(--text-faint); }
.row-sub.bad { color: var(--red); }
.row-side {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}
.row-text-btn {
  border: none;
  background: transparent;
  color: var(--accent);
  font-size: 12px;
  padding: 4px 2px;
  cursor: pointer;
  font-family: inherit;
  white-space: nowrap;
}
.row-text-btn:hover { text-decoration: underline; }
.row-text-btn.danger { color: var(--text-dim); }
.row-text-btn.danger:hover { color: var(--red); text-decoration: none; }
.row-text-btn.solid {
  background: var(--accent);
  color: #fff;
  border-radius: 6px;
  padding: 4px 8px;
  font-weight: 600;
}
.row-text-btn.solid:hover { text-decoration: none; }
.row-trash {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  color: var(--text-faint);
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
}
.row-trash:hover {
  color: var(--red);
  background: rgba(220, 38, 38, 0.08);
}
.sub-row .switch { margin-left: 0; }
.sub-toolbar {
  max-width: 960px;
  margin: 0 auto 14px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}
.toolbar-spacer {
  flex: 1;
}
.auto-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  max-width: 100%;
}
.auto-tabs {
  display: inline-flex;
  align-items: center;
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 2px;
  gap: 2px;
  align-self: flex-start;
}
.auto-tabs .seg-btn {
  border: none;
  background: transparent;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1;
  padding: 5px 14px;
  border-radius: 6px;
  cursor: pointer;
  transition: 0.15s;
  font-family: inherit;
}
.auto-tabs .seg-btn:hover {
  color: var(--text);
}
.auto-tabs .seg-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.sub-search {
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 6px 10px;
  color: var(--text);
  font-size: 12px;
  width: 180px;
  outline: none;
  font-family: inherit;
  transition: 0.15s;
}
.sub-search:focus {
  border-color: var(--accent);
}
.src-filter {
  display: inline-flex;
  align-items: center;
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 2px;
  gap: 2px;
}
.src-filter .seg-btn {
  border: none;
  background: transparent;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1;
  padding: 5px 12px;
  border-radius: 6px;
  cursor: pointer;
  transition: 0.15s;
  font-family: inherit;
}
.src-filter .seg-btn:hover {
  color: var(--text);
}
.src-filter .seg-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.sub-empty {
  max-width: 960px;
  margin: 0 auto;
  color: var(--text-faint);
  font-size: 12.5px;
  padding: 20px 0;
  text-align: center;
}

.mcp-add-form {
  max-width: 960px;
  margin: 0 auto 12px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg1);
}
.maf-row {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}
.mcp-add-form input,
.mcp-add-form select {
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 7px 10px;
  color: var(--text);
  font-size: 12.5px;
  outline: none;
}
.mcp-add-form input:focus,
.mcp-add-form select:focus,
.maf-env:focus {
  border-color: var(--accent);
}
.maf-mode {
  min-width: 108px;
}
.maf-env {
  width: 100%;
  box-sizing: border-box;
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 7px 10px;
  color: var(--text);
  font-size: 12px;
  font-family: var(--mono);
  outline: none;
  resize: vertical;
  margin-bottom: 8px;
}
.maf-hint {
  font-size: 11.5px;
  color: var(--text-dim);
  line-height: 1.5;
  margin-bottom: 8px;
}
.maf-actions {
  align-items: center;
  margin-bottom: 0;
}
.maf-check {
  font-size: 12px;
  color: var(--text-dim);
  display: flex;
  align-items: center;
  gap: 5px;
}
.maf-confirm {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.mcp-builtin-block {
  max-width: 960px;
  margin: 0 auto 12px;
}
.mcp-builtin-head {
  font-size: 12px;
  color: var(--text-dim);
  margin-bottom: 6px;
}
.mcp-builtin-hint {
  margin-left: 6px;
  font-size: 11.5px;
  color: var(--text-faint);
}
.mcp-builtin-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg1);
  margin-bottom: 8px;
}
.mcp-builtin-info {
  flex: 1;
  min-width: 220px;
}
.mcp-builtin-desc {
  font-size: 12px;
  color: var(--text-dim);
  line-height: 1.5;
}
.mcp-builtin-quota {
  font-size: 11.5px;
  color: var(--text-faint);
}
.mcp-builtin-side {
  display: flex;
  align-items: center;
  gap: 6px;
}
.mcp-builtin-state {
  font-size: 12px;
}
.mcp-builtin-state.ok {
  color: var(--green);
}
.mcp-builtin-state.wait {
  color: var(--orange);
}
.mcp-key-mask {
  position: fixed;
  inset: 0;
  z-index: 5500;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: var(--xy-modal-mask, rgba(0, 0, 0, 0.36));
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}
.mcp-key-dialog {
  width: min(480px, calc(100vw - 32px));
  background: var(--xy-card, var(--bg1));
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 16px;
  box-shadow: var(--xy-shadow-pop, 0 16px 40px rgba(0, 0, 0, 0.32));
  padding: 18px 20px 16px;
  color: var(--xy-text, var(--text));
  outline: none;
}
.mcp-key-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.mcp-key-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}
.mcp-key-close {
  width: 26px;
  height: 26px;
  margin: -2px -6px 0 0;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text-faint);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.mcp-key-close:hover {
  background: var(--bg3);
  color: var(--text);
}
.mcp-key-msg {
  margin: 10px 0 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--orange);
}
.mcp-key-hint {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-dim);
}
.mcp-key-input {
  width: 100%;
  box-sizing: border-box;
  margin-top: 12px;
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  color: var(--text);
  font-size: 13px;
  outline: none;
}
.mcp-key-input:focus {
  border-color: var(--accent);
}
.mcp-key-signup {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}
.mcp-key-url {
  font-size: 11.5px;
  color: var(--text-faint);
  word-break: break-all;
}
.mcp-key-foot {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.switch {
  position: relative;
  display: inline-block;
  width: 34px;
  height: 18px;
  margin-left: auto;
  cursor: pointer;
  flex-shrink: 0;
}
.switch input {
  opacity: 0;
  width: 0;
  height: 0;
  position: absolute;
}
.switch-track {
  position: absolute;
  inset: 0;
  background: var(--bg3);
  border: 1px solid var(--border);
  border-radius: 99px;
  transition: 0.15s;
}
.switch-track::before {
  content: '';
  position: absolute;
  width: 12px;
  height: 12px;
  left: 2px;
  top: 2px;
  background: var(--text-faint);
  border-radius: 50%;
  transition: 0.15s;
}
.switch input:checked + .switch-track {
  background: var(--accent);
  border-color: transparent;
}
.switch input:checked + .switch-track::before {
  transform: translateX(16px);
  background: #fff;
}

.chip-btn {
  background: var(--bg3);
  border: 1px solid var(--border);
  color: var(--text-dim);
  border-radius: 6px;
  padding: 4px 10px;
  font-size: 12px;
  cursor: pointer;
  transition: 0.15s;
  display: inline-flex;
  align-items: center;
}
.chip-btn:hover {
  border-color: var(--text-faint);
  color: var(--text);
}
.chip-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.chip-btn.danger:hover {
  border-color: var(--red);
  color: var(--red);
  background: rgba(248, 81, 73, 0.1);
}

.btn {
  border-radius: 8px;
  padding: 6px 14px;
  font-size: 12.5px;
  border: 1px solid var(--border);
  background: var(--bg3);
  color: var(--text);
  transition: 0.15s;
  display: inline-flex;
  align-items: center;
  cursor: pointer;
}
.btn:hover {
  border-color: var(--text-faint);
}
.btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.btn.primary {
  background: var(--accent);
  border: none;
  color: #fff;
  font-weight: 600;
}

.mini-spin {
  display: inline-block;
  width: 9px;
  height: 9px;
  border: 2px solid var(--accent);
  border-top-color: transparent;
  border-radius: 50%;
  animation: mini-spin 0.8s linear infinite;
  margin-right: 5px;
  vertical-align: -1px;
}
@keyframes mini-spin {
  to { transform: rotate(360deg); }
}

.models-page {
  max-width: 760px;
  margin: 0 auto;
}
.model-section-title {
  font-size: 12px;
  color: var(--text-faint);
  letter-spacing: 1px;
  text-transform: uppercase;
  margin: 18px 0 8px;
}
.model-section-title:first-child {
  margin-top: 0;
}
.model-form {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  background: var(--bg1);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
}
.model-form input,
.model-form select {
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--text);
  padding: 6px 9px;
  font-size: 12.5px;
  outline: none;
  transition: 0.15s;
  font-family: inherit;
}
.model-form input:focus,
.model-form select:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-soft);
}
.model-groups {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.model-group-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-dim);
  margin-bottom: 6px;
}
.model-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--bg2);
  border: 1px solid var(--border);
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.model-row .m-name {
  font-weight: 600;
  font-size: 12.5px;
}
.model-row .m-active {
  font-size: 10.5px;
  color: var(--green);
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.model-row .m-active-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--green);
}
.model-row .m-test-result {
  font-size: 11px;
  color: var(--text-faint);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  white-space: nowrap;
}
.model-row .m-test-result.ok { color: var(--green); }
.model-row .m-test-result.fail { color: var(--red); }
.model-row-actions {
  margin-left: auto;
  display: flex;
  gap: 6px;
  flex-shrink: 0;
  white-space: nowrap;
}
.model-row-actions .chip-btn {
  flex-shrink: 0;
  white-space: nowrap;
}
</style>
