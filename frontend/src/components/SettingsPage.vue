<template>
  <div class="settings-page" :class="{ 'settings-page--mobile': isMobile }">
    <aside class="settings-nav">
      <div class="settings-nav-top">
        <button class="back-workspace" data-test="back-workspace-btn" @click="attemptCloseSettings"><AppIcon name="arrow-left" :size="14" /> 返回工作区</button>
      </div>
      <div class="settings-nav-scroll" data-test="settings-nav-scroll">
        <div class="nav-section nav-section--first">基础</div>
        <button data-test="system-settings-nav" class="nav-item" :class="{ active: activeSection === 'system' }" @click="activeSection = 'system'"><span class="nav-ico"><AppIcon name="settings" :size="14" /></span>系统设置</button>
        <button class="nav-item" :class="{ active: activeSection === 'models' }" @click="activeSection = 'models'"><span class="nav-ico"><AppIcon name="file" :size="14" /></span>模型配置</button>
        <button data-test="permission-nav" class="nav-item" :class="{ active: activeSection === 'permissions' }" @click="activeSection = 'permissions'"><span class="nav-ico"><AppIcon name="shield" :size="14" /></span>权限管理</button>

        <div class="nav-section">星瑶</div>
        <button data-test="appearance-nav" class="nav-item" :class="{ active: activeSection === 'appearance' }" @click="activeSection = 'appearance'"><span class="nav-ico"><AppIcon name="settings" :size="14" /></span>外观与主题</button>
        <button data-test="persona-nav" class="nav-item" :class="{ active: activeSection === 'persona' }" @click="activeSection = 'persona'"><span class="nav-ico"><AppIcon name="message-square-plus" :size="14" /></span>人设设置</button>
        <button data-test="growth-nav" class="nav-item" :class="{ active: activeSection === 'growth' }" @click="activeSection = 'growth'"><span class="nav-ico"><AppIcon name="brain" :size="14" /></span>记忆与成长</button>
        <button data-test="pet-nav" class="nav-item" :class="{ active: activeSection === 'pet' }" @click="activeSection = 'pet'"><span class="nav-ico"><AppIcon name="orbit" :size="14" /></span>桌面宠物</button>

        <div class="nav-section">数据与集成</div>
        <button data-test="feishu-nav" class="nav-item" :class="{ active: activeSection === 'feishu' }" @click="activeSection = 'feishu'"><span class="nav-ico"><AppIcon name="message-square-plus" :size="14" /></span>飞书集成</button>
        <button data-test="remote-access-nav" class="nav-item" :class="{ active: activeSection === 'remote-access' }" @click="openRemoteAccess()"><span class="nav-ico"><AppIcon name="layers" :size="14" /></span>远程访问</button>
        <button data-test="session-archive-nav" class="nav-item" :class="{ active: activeSection === 'session-archive' }" @click="activeSection = 'session-archive'"><span class="nav-ico"><AppIcon name="box" :size="14" /></span>会话归档</button>
        <button data-test="token-statistics-nav" class="nav-item" :class="{ active: activeSection === 'tokens' }" @click="activeSection = 'tokens'"><span class="nav-ico"><AppIcon name="chart" :size="14" /></span>Token 统计</button>

        <div class="nav-section">高级</div>
        <button data-test="hooks-nav" class="nav-item" :class="{ active: activeSection === 'hooks' }" @click="activeSection = 'hooks'"><span class="nav-ico"><AppIcon name="zap" :size="14" /></span>钩子 Hooks</button>
        <button data-test="decision-nav" class="nav-item" :class="{ active: activeSection === 'decision' }" @click="activeSection = 'decision'"><span class="nav-ico"><AppIcon name="brain" :size="14" /></span>决策模型（JEV）</button>
        <button data-test="plugins-nav" class="nav-item" :class="{ active: activeSection === 'plugins' }" @click="activeSection = 'plugins'"><span class="nav-ico"><AppIcon name="layers" :size="14" /></span>插件设置</button>
        <button v-for="p in pluginNavItems" :key="p.name" :data-test="`plugin-nav-${p.name}`" class="nav-item" :class="{ active: activePluginName === p.name }" @click="openPluginSection(p.name)"><span class="nav-ico"><AppIcon name="layers" :size="14" /></span>{{ p.name }}</button>
        <div class="nav-section">关于</div>
        <button data-test="about-nav" class="nav-item" :class="{ active: activeSection === 'about' }" @click="activeSection = 'about'"><span class="nav-ico"><AppIcon name="info" :size="14" /></span>关于</button>
        <button data-test="contact-nav" class="nav-item" :class="{ active: activeSection === 'contact' }" @click="activeSection = 'contact'"><span class="nav-ico"><AppIcon name="message-square-plus" :size="14" /></span>联系我们</button>
        <div class="nav-section">法律</div>
        <button data-test="disclaimer-nav" class="nav-item" :class="{ active: activeSection === 'disclaimer' }" @click="activeSection = 'disclaimer'"><span class="nav-ico"><AppIcon name="shield" :size="14" /></span>免责条款</button>
        <div class="nav-spacer"></div>
        <div class="settings-user"><span class="avatar">Y</span><span>星瑶Code</span><AppIcon name="settings" :size="13" /></div>
      </div>
    </aside>

    <main class="settings-main">
      <template v-if="activeSection === 'models'">
      <header class="settings-header">
        <div>
          <h1>模型配置</h1>
          <p>CLI 与 GUI 共用同一份厂商、模型和 API 配置。</p>
        </div>
        <button class="icon-button" title="刷新模型配置" @click="store.openModelSettings()"><AppIcon name="refresh" :size="14" /></button>
      </header>

      <section class="model-settings-card">
        <aside class="provider-list" v-if="!isMobile || !mobileDetail">
          <div class="list-label">已配置厂商</div>
          <button
            v-for="provider in store.providers"
            :key="provider.id"
            :data-test="`provider-${provider.id}`"
            class="provider-item"
            :class="{ active: selectedKind === 'provider' && selectedId === provider.id }"
            @click="selectProvider(provider.id)"
          >
            <span class="provider-logo cube"><AppIcon name="hexagon" :size="13" /></span>
            <span class="provider-name" :title="provider.name">{{ shortLabel(provider.name) }}</span>
            <span class="provider-state ready"></span>
          </button>
          <div v-if="!store.providers.length" class="provider-empty">暂无已配置厂商</div>

          <button
            data-test="add-provider-toggle"
            class="add-provider-row"
            :class="{ active: showAddProviders }"
            @click="showAddProviders = !showAddProviders"
          >
            <span class="add-provider-label"><AppIcon name="plus" :size="13" /> 添加厂商</span><span><AppIcon :name="showAddProviders ? 'chevron-up' : 'chevron-down'" :size="13" /></span>
          </button>

          <div v-if="showAddProviders" class="add-provider-choices">
            <div class="list-label">预置厂商</div>
            <button
              v-for="preset in store.modelPresets"
              :key="preset.id"
              :data-test="`preset-${preset.id}`"
              class="provider-item"
              :class="{ active: selectedKind === 'preset' && selectedId === preset.id }"
              @click="selectPreset(preset.id)"
            >
              <span class="provider-logo">{{ preset.name.slice(0, 1) }}</span>
              <span class="provider-name">{{ preset.name }}</span>
              <span class="provider-state" :class="{ ready: configuredPresetIds.has(preset.id) }"></span>
            </button>
            <button
              data-test="add-custom-provider"
              class="add-provider-row custom-provider-row"
              :class="{ active: selectedKind === 'custom' }"
              @click="startCustomProvider"
            ><span class="add-provider-label"><AppIcon name="plus" :size="13" /> 添加自定义厂商</span></button>
          </div>

          <button
            data-test="secondary-entry"
            class="secondary-entry-row"
            :class="{ active: selectedKind === 'secondary' }"
            @click="selectSecondary"
          >
            <span class="provider-logo"><AppIcon name="layers" :size="13" /></span>
            <span class="provider-name">副模型</span>
            <span class="provider-state" :class="{ ready: !!secondaryModelId }"></span>
          </button>
        </aside>

        <div class="provider-detail" v-if="!isMobile || mobileDetail">
          <button v-if="isMobile" class="mobile-detail-back" @click="closeMobileDetail"><AppIcon name="arrow-left" :size="14" /> 返回列表</button>
          <template v-if="selectedPreset">
            <div class="detail-title-row">
              <div>
                <h2>{{ selectedPreset.name }}</h2>
                <p>预置厂商信息由 CLI 共享目录维护，只需填写 API Key。</p>
              </div>
              <span class="protocol-badge">{{ protocolLabel(selectedPreset.protocol) }}</span>
            </div>
            <label class="field-label">Base URL</label>
            <div class="readonly-field">{{ selectedPreset.base_url }}</div>
            <label class="field-label">API Key</label>
            <div class="key-field">
              <textarea
                v-model="presetApiKey"
                data-test="preset-api-key"
                rows="3"
                :class="{ 'key-masked': !showPresetKey }"
                placeholder="一行一个 API Key，可配置多个"
              ></textarea>
              <button @click="showPresetKey = !showPresetKey">{{ showPresetKey ? '隐藏' : '显示' }}</button>
            </div>
            <p class="modal-field-hint">预置厂商仅预填名称与接口地址；添加后通过「获取模型列表」选择模型并自动填充参数。</p>
            <button class="primary-button" :disabled="saving" @click="savePreset">
              {{ configuredPresetIds.has(selectedPreset.id) ? '更新 API Key' : '保存并添加厂商' }}
            </button>
          </template>

          <template v-else-if="selectedProvider">
            <div class="detail-title-row">
              <div>
                <!-- 厂商名可任意长：只展示前 6 个字符，完整名字放进 title 作悬停气泡，
                     否则长标题会撑开标题行并压住右侧删除按钮 -->
                <h2 class="detail-title" :title="selectedProvider.name">{{ shortLabel(selectedProvider.name) }}</h2>
                <p>{{ selectedProvider.preset_id ? '预置厂商配置' : '自定义模型供应商' }}</p>
              </div>
              <button class="danger-icon" title="删除厂商" @click="store.deleteProvider(selectedProvider)"><AppIcon name="trash" :size="16" /></button>
            </div>

            <template v-if="selectedProvider.preset_id">
              <label class="field-label">Base URL</label>
              <div class="readonly-field">{{ selectedProvider.base_url }}</div>
              <label class="field-label">API 格式</label>
              <div class="readonly-field">{{ protocolLabel(selectedProvider.protocol || 'openai') }}</div>
            </template>
            <template v-else>
              <label class="field-label">名称</label>
              <input v-model="providerForm.name" class="text-field" />
              <label class="field-label">Base URL</label>
              <input v-model="providerForm.base_url" class="text-field mono" />
              <label class="field-label">API 格式</label>
              <select v-model="providerForm.protocol" class="text-field">
                <option v-for="protocol in store.modelProtocols" :key="protocol.id" :value="protocol.id">
                  {{ protocol.label }}
                </option>
              </select>
            </template>

            <label class="field-label">API Key</label>
            <div class="key-field">
              <textarea
                v-model="providerForm.api_key"
                data-test="provider-api-key"
                rows="3"
                :class="{ 'key-masked': !showProviderKey }"
                :placeholder="selectedProvider.has_api_key ? '已配置；一行一个 Key，留空表示不修改' : '一行一个 API Key，可配置多个'"
              ></textarea>
              <button
                class="icon-button"
                title="复制 API Key"
                data-test="copy-provider-key"
                :disabled="!selectedProvider.has_api_key && !providerForm.api_key"
                @click="copyProviderKey"
              ><AppIcon :name="keyCopied ? 'check' : 'copy'" :size="14" /></button>
              <button data-test="toggle-provider-key" @click="toggleProviderKey">{{ showProviderKey ? '隐藏' : '显示' }}</button>
            </div>
            <button class="secondary-button" :disabled="saving" @click="saveProvider">保存厂商配置</button>

            <div class="model-list-header">
              <div>
                <h3>模型列表</h3>
                <span>{{ selectedProvider.models?.length || 0 }} 个模型</span>
              </div>
              <div class="model-list-actions">
                <button data-test="add-model" class="secondary-button compact" @click="openModelModal()"><AppIcon name="plus" :size="12" /> 添加模型</button>
              </div>
            </div>
            <div v-if="!selectedProvider.models?.length" class="empty-models">该厂商暂无模型</div>
            <div v-else class="configured-models">
              <div v-for="model in selectedProvider.models" :key="model.id" class="configured-model-item">
                <div class="configured-model-row">
                  <div class="model-main">
                    <span class="mono model-id" :title="model.name">{{ model.name }}</span>
                    <span class="model-meta-ctx">{{ formatContext(model.context_window) }}</span>
                    <span :class="['vision-tag', { on: model.supports_vision }]">
                      {{ model.supports_vision ? '多模态' : '纯文本' }}
                    </span>
                  </div>
                  <span
                    v-if="testResults[model.id] && testResults[model.id].status !== 'fail'"
                    class="test-result"
                    :class="testResults[model.id].status"
                  >
                    <AppIcon
                      v-if="testResults[model.id].status === 'ok'"
                      name="check"
                      :size="12"
                      :stroke-width="2.25"
                    />
                    <AppIcon
                      v-else-if="testResults[model.id].status === 'testing'"
                      name="loader"
                      :size="12"
                      class="icon-spin"
                    />
                    {{ testResults[model.id].msg }}
                  </span>
                  <div class="row-actions">
                    <button :disabled="testingId === model.id" @click="testModel(model)">
                      {{ testingId === model.id ? '测试中…' : '测试' }}
                    </button>
                    <button @click="openModelModal(model)">编辑</button>
                    <button class="danger" @click="store.deleteModel(model)">删除</button>
                  </div>
                </div>

                <div
                  v-if="testResults[model.id]?.status === 'fail'"
                  class="model-error-banner"
                  data-test="model-error-banner"
                >
                  <div class="error-banner-content">
                    <AppIcon name="triangle-alert" :size="13" class="error-banner-icon" />
                    <span class="error-banner-title">{{ testResults[model.id].friendly?.title || '连接失败' }}</span>
                    <span
                      v-if="testResults[model.id].friendly?.detail"
                      class="error-banner-desc"
                      :title="testResults[model.id].friendly?.detail"
                    >
                      — {{ testResults[model.id].friendly?.detail }}
                    </span>
                  </div>
                  <div class="error-banner-actions">
                    <button
                      class="banner-action-btn"
                      data-test="copy-test-error"
                      title="复制完整报错信息"
                      @click="copyTestError(model.id)"
                    >
                      <AppIcon :name="copiedErrorId === model.id ? 'check' : 'copy'" :size="11" />
                      <span>{{ copiedErrorId === model.id ? '已复制' : '复制报错' }}</span>
                    </button>
                    <button
                      class="banner-action-btn close-btn"
                      data-test="dismiss-test-error"
                      title="关闭此条提示"
                      @click="dismissTestResult(model.id)"
                    >
                      <AppIcon name="x" :size="12" />
                    </button>
                  </div>
                </div>
              </div>
            </div>

          </template>

          <template v-else-if="selectedKind === 'secondary'">
            <div class="detail-title-row">
              <div>
                <h2>副模型</h2>
                <p>用于识图 / 记忆压缩 / 子 Agent 等后台任务，独立于主模型。</p>
              </div>
            </div>
            <label class="field-label">副模型</label>
            <select v-model="secondaryModelId" class="text-field" data-test="secondary-model" @change="onSecondaryModelChange">
              <option value="">无（不启用副模型）</option>
              <option v-for="m in store.models" :key="m.id" :value="m.id">
                {{ m.name }}（{{ m.provider_name }}）
              </option>
            </select>
            <div class="role-row">
              <label class="role-choice">
                <input v-model="secondaryRoles.vision" type="checkbox" data-test="secondary-role-vision" @change="onSecondaryRolesChange" />
                <span><b>识图</b><small>用于需要理解图片的任务</small></span>
              </label>
              <label class="role-choice">
                <input v-model="secondaryRoles.compression" type="checkbox" data-test="secondary-role-compression" @change="onSecondaryRolesChange" />
                <span><b>压缩</b><small>用于对话记忆压缩</small></span>
              </label>
              <label class="role-choice">
                <input v-model="secondaryRoles.subagent" type="checkbox" data-test="secondary-role-subagent" @change="onSecondaryRolesChange" />
                <span><b>子 Agent</b><small>用于子 Agent 调度</small></span>
              </label>
            </div>
          </template>

          <template v-else-if="selectedKind === 'custom'">
            <div class="detail-title-row">
              <div><h2>添加自定义厂商</h2><p>配置 API endpoint、密钥和真实请求格式。</p></div>
            </div>
            <label class="field-label">名称</label>
            <input v-model="customForm.name" data-test="custom-name" class="text-field" placeholder="如：团队网关" />
            <label class="field-label">Base URL</label>
            <input v-model="customForm.base_url" data-test="custom-base-url" class="text-field mono" placeholder="https://api.example.com/v1" />
            <label class="field-label">API Key</label>
            <div class="key-field">
              <textarea
                v-model="customForm.api_key"
                data-test="custom-api-key"
                rows="3"
                :class="{ 'key-masked': !showCustomKey }"
                placeholder="一行一个 API Key，可配置多个"
              ></textarea>
              <button @click="showCustomKey = !showCustomKey">{{ showCustomKey ? '隐藏' : '显示' }}</button>
            </div>
            <label class="field-label">API 格式</label>
            <select v-model="customForm.protocol" class="text-field">
              <option v-for="protocol in store.modelProtocols" :key="protocol.id" :value="protocol.id">
                {{ protocol.label }}
              </option>
            </select>
            <button class="primary-button" :disabled="saving" @click="saveCustomProvider">添加厂商</button>
          </template>

          <div v-else class="empty-detail">从左侧选择一个厂商开始配置</div>
        </div>
      </section>
      </template>
      <template v-else-if="activeSection === 'permissions'">
        <header class="settings-header settings-header--narrow">
          <div>
            <h1>权限管理</h1>
            <p>与 CLI 的 /permission、/whitelist 共享同一份配置与存储。</p>
          </div>
          <button class="icon-button" title="刷新白名单" @click="loadPermRules"><AppIcon name="refresh" :size="14" /></button>
        </header>

        <section class="perm-settings-card">
          <div class="perm-row">
            <div>
              <h3>当前权限模式</h3>
              <p>{{ formatPermMode(store.permissionMode) }}（可在输入框旁切换；新建普通对话或项目会话时沿用当前档位；完全访问放行工作区内外普通操作，计划模式放开只读沙盒但禁止任何写入与变更，安装目录与凭据写入始终受保护）</p>
            </div>
          </div>

          <div class="perm-whitelist">
            <div class="whitelist-head">
              <h3>项目持久化白名单</h3>
              <div class="whitelist-actions">
                <button
                  data-test="add-permission-rule"
                  class="secondary-button compact"
                  @click="showPermRuleForm = !showPermRuleForm"
                >手动添加</button>
                <button
                  data-test="clear-permission-rules"
                  class="secondary-button compact"
                  :disabled="permClearing"
                  @click="clearPermRules"
                >清空本项目规则</button>
              </div>
            </div>
            <p class="whitelist-tip">按项目目录持久化保存；命令按前缀匹配，文件按精确路径匹配。</p>
            <div v-if="showPermRuleForm" class="wl-form">
              <select v-model="permRuleType" data-test="permission-rule-type" class="text-field">
                <option value="command">命令前缀</option>
                <option value="write">写入文件</option>
                <option value="edit">修改文件</option>
              </select>
              <input
                v-model="permRuleValue"
                data-test="permission-rule-value"
                class="text-field wl-value-input"
                :placeholder="permRuleType === 'command' ? '例如 git status' : '输入精确文件路径'"
                @keydown.enter.prevent="savePermRule"
              >
              <button
                data-test="save-permission-rule"
                class="primary-button compact"
                :disabled="permSaving || !permRuleValue.trim()"
                @click="savePermRule"
              >保存</button>
            </div>
            <div v-if="permRules && (permRules.commands.length || permRules.write_files.length || permRules.edit_files.length)">
              <div v-if="permRules.commands.length" class="wl-label">命令前缀规则</div>
              <div v-for="(c, i) in permRules.commands" :key="'c' + i" class="wl-item">
                <span class="mono">{{ c }}</span>
                <button :data-test="`remove-permission-command-${i}`" class="wl-remove" @click="removePermRule('command', c)">删除</button>
              </div>
              <div v-if="permRules.write_files.length" class="wl-label">放行写入的文件</div>
              <div v-for="(p, i) in permRules.write_files" :key="'w' + i" class="wl-item">
                <span class="mono">{{ p }}</span>
                <button :data-test="`remove-permission-write-${i}`" class="wl-remove" @click="removePermRule('write', p)">删除</button>
              </div>
              <div v-if="permRules.edit_files.length" class="wl-label">放行修改的文件</div>
              <div v-for="(p, i) in permRules.edit_files" :key="'e' + i" class="wl-item">
                <span class="mono">{{ p }}</span>
                <button :data-test="`remove-permission-edit-${i}`" class="wl-remove" @click="removePermRule('edit', p)">删除</button>
              </div>
            </div>
            <div v-else class="wl-empty">暂无持久化规则</div>
          </div>
        </section>
      </template>
      <template v-else-if="activeSection === 'hooks'">
        <header class="settings-header settings-header--narrow">
          <div>
            <h1>钩子 Hooks</h1>
            <p>用户级与项目级生命周期钩子（支持手动配置，信任确认后生效）。</p>
          </div>
        </header>

        <HooksSettings />
      </template>
      <template v-else-if="activeSection === 'contact'">
        <header class="settings-header">
          <div>
            <h1>联系我们</h1>
            <p>有任何问题或建议，欢迎通过以下方式与我们取得联系。</p>
          </div>
        </header>

        <div class="contact-cards">
          <section class="contact-card">
            <div class="contact-card-icon">
              <AppIcon name="mail" :size="22" />
            </div>
            <h3>邮箱</h3>
            <p class="contact-desc">发送邮件与我们沟通</p>
            <div class="contact-mail-list">
              <div v-for="mail in contactEmails" :key="mail" class="contact-mail-item">
                <div class="contact-value mono" data-test="contact-email">{{ mail }}</div>
                <button
                  data-test="copy-email"
                  class="primary-button contact-copy-btn"
                  :class="{ copied: copiedEmail === mail }"
                  @click="copyEmail(mail)"
                >
                  <AppIcon :name="copiedEmail === mail ? 'check' : 'pencil'" :size="13" />
                  {{ copiedEmail === mail ? '已复制' : '复制邮箱' }}
                </button>
              </div>
            </div>
          </section>

          <section class="contact-card">
            <div class="contact-card-icon">
              <AppIcon name="qr" :size="22" />
            </div>
            <h3>飞书群</h3>
            <p class="contact-desc">扫码加入官方飞书群</p>
            <div class="contact-qr-wrap" @click="enlargedQr = { src: qrcodeFeishu, alt: '飞书群二维码' }">
              <img :src="qrcodeFeishu" alt="飞书群二维码" class="contact-qr" data-test="contact-feishu-qr" />
            </div>
            <p class="contact-expiry">该二维码 1 年内有效</p>
          </section>
        </div>
      </template>
      <template v-else-if="activeSection === 'about'">
        <header class="settings-header settings-header--narrow">
          <div>
            <h1>关于</h1>
            <p>{{ store.agentName }} —— 你的 AI 编程搭档。</p>
          </div>
        </header>

        <section class="perm-settings-card">
          <div class="perm-row">
            <div>
              <h3>版本</h3>
              <p>当前版本：<span class="mono" data-test="about-version">{{ store.version || '未知' }}</span></p>
            </div>
            <button
              data-test="check-update"
              class="primary-button perm-action"
              :class="{
                'install-action-btn': store.updateState.status === 'downloaded'
              }"
              :disabled="store.updateState.status === 'checking' || store.updateState.status === 'installing'"
              @click="handleAboutUpdateClick"
            >{{ aboutUpdateBtnText }}</button>
          </div>
        </section>

        <section class="perm-settings-card" data-test="about-changelog">
          <div class="changelog-head">
            <h3>更新内容</h3>
            <button
              v-if="changelogEntries.length > 1"
              data-test="changelog-history-btn"
              class="secondary-button compact"
              @click="showChangelogHistory = true"
            >查看历史更新内容</button>
          </div>
          <div v-if="currentEntry" class="changelog-current">
            <div class="changelog-version">
              <span class="mono">v{{ currentEntry.version }}</span>
              <span v-if="currentEntry.date" class="changelog-date">{{ currentEntry.date }}</span>
            </div>
            <ul class="changelog-notes">
              <li v-for="(note, i) in currentEntry.notes" :key="i">{{ note }}</li>
            </ul>
          </div>
          <p v-else-if="changelogLoaded" class="changelog-empty">本版本暂无更新说明。</p>
          <p v-else class="changelog-empty">更新内容加载中…</p>
        </section>
      </template>
      <template v-else-if="activeSection === 'disclaimer'">
        <header class="settings-header settings-header--narrow">
          <div>
            <h1>免责条款</h1>
            <p>使用本软件前，请阅读并理解以下条款。继续使用本软件，即视为你已阅读并接受本条款。</p>
          </div>
        </header>

        <section class="perm-settings-card disclaimer-card" data-test="disclaimer-doc">
          <div class="disclaimer-meta">
            <span class="mono" data-test="disclaimer-version">{{ disclaimerVersion }}</span>
            <span>更新日期 {{ disclaimerUpdatedAt }}</span>
            <span>适用于本软件全部发行版本</span>
            <span
              class="disclaimer-status"
              :class="isDisclaimerVersionAccepted(store.disclaimerAcceptedVersion, disclaimerVersion) ? 'disclaimer-status--accepted' : 'disclaimer-status--pending'"
            >
              {{ isDisclaimerVersionAccepted(store.disclaimerAcceptedVersion, disclaimerVersion) ? `已同意本版本 (${store.disclaimerAcceptedVersion})` : '待确认最新条款' }}
            </span>
          </div>

          <article
            v-for="(clause, i) in disclaimerClauses"
            :key="i"
            class="disclaimer-clause"
            :class="{ 'disclaimer-clause--key': clause.key }"
          >
            <h3>
              {{ clause.title }}
              <span
                v-if="clause.key"
                data-test="disclaimer-key-tag"
                class="disclaimer-key-tag"
              >重大利害条款</span>
            </h3>
            <ol class="disclaimer-list">
              <li v-for="(item, j) in clause.items" :key="j">{{ item }}</li>
            </ol>
          </article>

          <footer class="disclaimer-foot">
            <p>本条款是软件使用条款的组成部分。若你不同意其中任何内容，请停止使用本软件。</p>
            <p>如对条款有疑问，可通过「联系我们」中的邮箱与我们沟通。</p>
          </footer>
        </section>
      </template>
      <template v-else-if="activeSection === 'session-archive'">
        <header class="settings-header settings-header--narrow">
          <div>
            <h1>会话归档</h1>
            <p>归档的会话不会出现在会话列表里，数据完整保留，可随时恢复。</p>
          </div>
          <div class="archive-head-actions">
            <button
              v-if="orderedArchivedSessions.length"
              class="secondary-button compact"
              data-test="session-archive-batch-toggle"
              :title="archiveBatchMode ? '退出批量管理' : '多选批量恢复或删除'"
              @click="toggleArchiveBatchMode"
            >{{ archiveBatchMode ? '退出批量' : '批量管理' }}</button>
            <button class="icon-button" title="刷新归档会话" @click="store.loadArchivedSessions()"><AppIcon name="refresh" :size="14" /></button>
          </div>
        </header>

        <section class="perm-settings-card archive-settings-card" data-test="session-archive-page">
          <div v-if="archiveBatchMode" class="archive-batch-bar" data-test="session-archive-batch-bar">
            <label class="archive-check">
              <input type="checkbox" data-test="session-archive-select-all" :checked="archiveAllSelected" @change="toggleArchiveSelectAll" />
              <span>全选</span>
            </label>
            <span class="archive-batch-count" data-test="session-archive-selected-count">已选 {{ archiveSelected.length }} 项</span>
            <div class="archive-batch-actions">
              <button
                class="secondary-button compact"
                data-test="session-archive-batch-restore"
                title="取消归档，恢复到会话列表"
                :disabled="!archiveSelected.length || archiveBusy"
                @click="batchRestoreArchived"
              >恢复选中</button>
              <button
                class="archive-del-btn archive-del-btn--confirm archive-batch-delete"
                data-test="session-archive-batch-delete"
                title="永久删除选中的归档会话"
                :disabled="!archiveSelected.length || archiveBusy"
                @click="batchDeleteArchived"
              >删除选中</button>
            </div>
          </div>
          <div v-if="!orderedArchivedSessions.length" class="wl-empty" data-test="session-archive-empty">暂无归档会话</div>
          <div
            v-for="g in archiveGroups"
            :key="g.key"
            class="archive-group"
            :data-archive-group="g.key"
            data-test="session-archive-group"
          >
            <div class="archive-group-head">
              <label v-if="archiveBatchMode" class="archive-check archive-check--group">
                <input
                  type="checkbox"
                  data-test="session-archive-group-select"
                  :checked="archiveGroupSelectState(g.key) === 'all'"
                  :indeterminate.prop="archiveGroupSelectState(g.key) === 'some'"
                  :title="`选择「${g.label}」下全部 ${g.sessions.length} 项`"
                  @change="toggleArchiveGroupSelect(g.key)"
                />
              </label>
              <button
                class="archive-group-toggle"
                data-test="session-archive-group-toggle"
                :title="archiveGroupCollapsed(g.key) ? `展开 ${g.path}` : `收起 ${g.path}`"
                @click="toggleArchiveGroup(g.key)"
              >
                <AppIcon :name="archiveGroupCollapsed(g.key) ? 'chevron-right' : 'chevron-down'" :size="13" />
                <span class="archive-group-name" data-test="session-archive-group-name">{{ g.label }}</span>
                <span class="mono archive-group-path" data-test="session-archive-group-path" :title="g.path">{{ g.path }}</span>
                <span class="archive-group-count" data-test="session-archive-group-count">{{ g.sessions.length }}</span>
              </button>
            </div>
            <template v-if="!archiveGroupCollapsed(g.key)">
              <div
                v-for="s in g.sessions"
                :key="s.name"
                class="archive-row"
                :class="{ confirming: archiveConfirmName === s.name, picked: archiveBatchMode && archiveSelected.includes(s.name) }"
                :data-archived-name="s.name"
                data-test="session-archive-item"
              >
                <label v-if="archiveBatchMode" class="archive-check">
                  <input type="checkbox" data-test="session-archive-select" :checked="archiveSelected.includes(s.name)" @change="toggleArchiveSelect(s.name)" />
                </label>
                <div class="archive-main" :class="{ 'archive-main--pick': archiveBatchMode }" @click="archiveBatchMode && toggleArchiveSelect(s.name)">
                  <div class="archive-title" :title="s.name">{{ s.display_name || s.name }}</div>
                  <div class="archive-meta">
                    <span data-test="session-archive-time" :title="`归档于 ${s.archived_at || ''}`">{{ relativeTime(s.archived_at) }}</span>
                    <span class="archive-sep">·</span>
                    <span data-test="session-archive-count">{{ s.count || 0 }} 条消息</span>
                    <span class="archive-sep">·</span>
                    <span class="mono archive-workdir" data-test="session-archive-workdir" :title="s.workdir || ''">{{ s.workdir || '未知目录' }}</span>
                  </div>
                </div>
                <div v-if="!archiveBatchMode" class="archive-actions">
                  <button
                    class="secondary-button compact"
                    data-test="session-archive-copy-id"
                    :title="s.session_uuid
                      ? '复制此会话 ID，可贴到其它对话让 Agent 按 ID 读取'
                      : '该会话暂无会话 ID'"
                    @click="copyArchivedSessionId(s)"
                  >{{ copiedArchiveId === s.name ? '已复制' : '复制 ID' }}</button>
                  <button
                    class="secondary-button compact"
                    data-test="session-archive-restore-btn"
                    title="取消归档，恢复到会话列表"
                    @click="restoreArchivedSession(s.name)"
                  >恢复</button>
                  <button
                    v-if="archiveConfirmName !== s.name"
                    class="archive-del-btn"
                    data-test="session-archive-delete-btn"
                    title="删除此对话"
                    @click="askArchiveDelete(s.name)"
                  ><AppIcon name="x" :size="13" /></button>
                  <button
                    v-else
                    class="archive-del-btn archive-del-btn--confirm"
                    data-test="session-archive-delete-confirm"
                    title="点击确认删除"
                    @click="confirmArchiveDelete(s.name)"
                  >确认</button>
                </div>
              </div>
            </template>
          </div>
        </section>
      </template>
      <template v-else-if="activePluginName">
        <header class="settings-header">
          <div>
            <h1>{{ activePluginName }}</h1>
            <p>插件设置页：内容与配置项由插件自己声明。</p>
          </div>
          <button class="icon-button" :title="`刷新 ${activePluginName} 设置页`" :data-test="`plugin-nav-refresh-${activePluginName}`" @click="pluginReloadKey += 1"><AppIcon name="refresh" :size="14" /></button>
        </header>
        <section class="plugin-nav-card" :data-test="`plugin-nav-page-${activePluginName}`">
          <PluginSettingsPanel :name="activePluginName" :reload-key="pluginReloadKey" />
        </section>
      </template>
      <PluginsSettings v-else-if="activeSection === 'plugins'" />
      <TokenUsageSettingsLegacy v-else-if="activeSection === 'tokens'" />
      <SystemSettings v-else-if="activeSection === 'system'" />
      <PersonaSettings v-else-if="activeSection === 'persona'" />
      <GrowthSettings v-else-if="activeSection === 'growth'" />
      <DecisionSettings v-else-if="activeSection === 'decision'" />
      <FeishuSettings v-else-if="activeSection === 'feishu'" />
      <PetSettings v-else-if="activeSection === 'pet'" />

      <template v-else-if="activeSection === 'remote-access'">
        <header class="settings-header">
          <div>
            <h1>远程访问</h1>
            <p>通过云中转或局域网连接手机端与协作节点。</p>
          </div>
        </header>
        <div class="remote-access-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            class="remote-access-tab"
            :class="{ active: remoteAccessTab === 'cloud-relay' }"
            :aria-selected="remoteAccessTab === 'cloud-relay' ? 'true' : 'false'"
            data-test="remote-access-tab-cloud"
            @click="remoteAccessTab = 'cloud-relay'"
          >云中转</button>
          <button
            type="button"
            role="tab"
            class="remote-access-tab"
            :class="{ active: remoteAccessTab === 'lan-peers' }"
            :aria-selected="remoteAccessTab === 'lan-peers' ? 'true' : 'false'"
            data-test="remote-access-tab-lan"
            @click="remoteAccessTab = 'lan-peers'"
          >局域网协作</button>
        </div>
        <CloudRelaySettings v-if="remoteAccessTab === 'cloud-relay'" />
        <LanPeersSettings v-else />
      </template>

      <div v-show="activeSection === 'appearance'" class="appearance-section">
        <header class="settings-header">
          <div>
            <h1>外观与主题</h1>
            <p>管理与自定义 GUI 界面主题（与 CLI 主题独立）。</p>
          </div>
        </header>

        <AppGlassCard />

        <ChatLayoutWidthCard />

        <section class="appearance-settings-card">
          <GuiThemeSettings ref="themeEditorRef" />
        </section>

        <section class="appearance-settings-card" data-test="appearance-bg-convert">
          <BackgroundConvert />
        </section>
      </div>
    </main>

    <div v-if="enlargedQr" class="qr-enlarge-mask" @click="enlargedQr = null">
      <img :src="enlargedQr.src" :alt="enlargedQr.alt" class="qr-enlarge-img" />
    </div>

    <div v-if="modelModal.show" class="modal-mask">
      <form data-test="model-modal" class="model-modal" @submit.prevent="saveModel">
        <div class="modal-head"><h3>{{ modelModal.model_id ? '编辑模型' : '添加模型' }}</h3><button type="button" @click="closeModelModal">×</button></div>
        <label class="field-label">模型 ID</label>
        <input v-model="modelModal.name" class="text-field mono" placeholder="模型 ID" @input="applyManualDefaults" />
        <button type="button" class="secondary-button" data-test="fetch-models" :disabled="fetchingModels" @click="fetchRemoteModels">
          {{ fetchingModels ? '获取中…' : (remoteModels && remoteModels.length ? `重新获取（${remoteModels.length} 个）` : '获取模型列表') }}
        </button>
        <SearchableSelect
          v-if="remoteModels && remoteModels.length"
          :model-value="modelModal.name"
          :options="remoteModelOptions"
          :placeholder="`共 ${remoteModels.length} 个模型，点选自动填充`"
          search-placeholder="搜索模型 ID…"
          empty-hint="没有匹配的模型"
          data-test="remote-model-select"
          @select="applyRemoteModel"
        />
        <div class="modal-field-row">
          <div class="modal-field">
            <label class="field-label">上下文窗口</label>
            <input v-model.number="modelModal.context_window" class="text-field" type="number" min="1" @input="editedContext = true" />
          </div>
          <div class="modal-field">
            <label class="field-label">最大输出</label>
            <input v-model.number="modelModal.max_tokens" class="text-field" type="number" min="0" placeholder="留空使用默认" />
          </div>
        </div>
        <p class="modal-field-hint">留空使用模型家族默认输出上限。</p>
        <label class="vision-choice">
          <input v-model="modelModal.supports_vision" data-test="model-supports-vision" type="checkbox" @change="editedVision = true" />
          <span><b>是否支持多模态</b><small>启用后允许向该模型发送图片内容</small></span>
        </label>
        <label class="vision-choice">
          <input v-model="modelModal.supports_function_calling" data-test="model-supports-function-calling" type="checkbox" />
          <span><b>是否支持工具调用</b><small>关闭后将不参与工具调用与电脑操控</small></span>
        </label>
        <label class="field-label">电脑操控协议</label>
        <select v-model="modelModal.computer_protocol" data-test="model-computer-protocol" class="text-field">
          <option value="">自动（多模态与工具调用都开启即可操控）</option>
          <option value="none">无（不具备电脑操控）</option>
          <option value="generic">通用视觉工具协议（generic）</option>
          <option value="native_openai">OpenAI 原生 Computer Use（native_openai）</option>
        </select>
        <p class="modal-field-hint">选「自动」时，开启多模态与工具调用即自动启用。</p>
        <p v-if="computerProtocolError" data-test="model-computer-protocol-error" class="modal-field-error">
          {{ computerProtocolError }}
        </p>
        <div class="modal-actions">
          <button type="button" class="secondary-button" @click="closeModelModal">取消</button>
          <button type="submit" class="primary-button" :disabled="saving">保存</button>
        </div>
      </form>
    </div>

    <div v-if="showChangelogHistory" class="modal-mask" @click.self="showChangelogHistory = false">
      <div data-test="changelog-history-modal" class="changelog-modal">
        <div class="modal-head"><h3>历史更新内容</h3><button type="button" @click="showChangelogHistory = false">×</button></div>
        <div class="changelog-history-list">
          <div v-for="entry in changelogEntries" :key="entry.version" class="changelog-history-item">
            <div class="changelog-version">
              <span class="mono">v{{ entry.version }}</span>
              <span v-if="entry.date" class="changelog-date">{{ entry.date }}</span>
            </div>
            <ul class="changelog-notes">
              <li v-for="(note, i) in entry.notes" :key="i">{{ note }}</li>
            </ul>
          </div>
          <p v-if="!changelogEntries.length" class="changelog-empty">暂无历史更新记录。</p>
        </div>
        <div class="modal-actions">
          <button type="button" class="primary-button" @click="showChangelogHistory = false">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/appStore';
import { formatPermMode } from '../utils/markdown';
import { shortLabel } from '../utils/shortLabel';
import type { ChangelogEntry, ComputerProtocolChoice, ModelInfo } from '../types/pywebview';
import TokenUsageSettingsLegacy from './TokenUsageSettingsLegacy.vue';
import GuiThemeSettings from './GuiThemeSettings.vue';
import SearchableSelect from './SearchableSelect.vue';
import BackgroundConvert from './BackgroundConvert.vue';
import AppGlassCard from './AppGlassCard.vue';
import ChatLayoutWidthCard from './ChatLayoutWidthCard.vue';
import SystemSettings from './SystemSettings.vue';
import PersonaSettings from './PersonaSettings.vue';
import GrowthSettings from './GrowthSettings.vue';
import DecisionSettings from './DecisionSettings.vue';
import FeishuSettings from './FeishuSettings.vue';
import CloudRelaySettings from './CloudRelaySettings.vue';
import LanPeersSettings from './LanPeersSettings.vue';
import PetSettings from './PetSettings.vue';
import PluginsSettings from './PluginsSettings.vue';
import PluginSettingsPanel from './PluginSettingsPanel.vue';
import HooksSettings from './HooksSettings.vue';
import { useIsMobile } from '../composables/useViewport';
import qrcodeFeishu from '../assets/qrcode-feishu.png';
import {
  DISCLAIMER_CLAUSES as disclaimerClauses,
  DISCLAIMER_UPDATED_AT as disclaimerUpdatedAt,
  DISCLAIMER_VERSION as disclaimerVersion,
  isDisclaimerVersionAccepted,
} from '../data/disclaimer';
import { parseModelTestError, type ParsedModelError } from '../utils/errorParser';

const store = useAppStore();
type SettingsSection =
  | 'models' | 'tokens' | 'tokens-legacy' | 'permissions' | 'hooks' | 'appearance'
  | 'pet' | 'bg-convert' | 'system' | 'persona' | 'growth' | 'decision' | 'feishu'
  | 'cloud-relay' | 'lan-peers' | 'remote-access' | 'session-archive' | 'plugins'
  | 'about' | 'contact' | 'disclaimer' | `plugin:${string}`;

const remoteAccessTab = ref<'cloud-relay' | 'lan-peers'>('cloud-relay');
const SECTION_ALIASES: Record<string, SettingsSection> = {
  'cloud-relay': 'remote-access',
  'lan-peers': 'remote-access',
  'tokens-legacy': 'tokens',
  'bg-convert': 'appearance',
};
function normalizeSection(section: string): SettingsSection {
  if (section === 'cloud-relay' || section === 'lan-peers') remoteAccessTab.value = section;
  return SECTION_ALIASES[section] || (section as SettingsSection);
}
const activeSection = ref<SettingsSection>(normalizeSection(store.settingsSection));
watch(() => store.settingsSection, (section) => { activeSection.value = normalizeSection(section); });
function openRemoteAccess() {
  activeSection.value = 'remote-access';
}

const PLUGIN_SECTION_PREFIX = 'plugin:';
const pluginNavItems = computed(() => (store.plugins || []).filter((p: any) => p && p.has_settings));
const activePluginName = computed(() =>
  activeSection.value.startsWith(PLUGIN_SECTION_PREFIX)
    ? activeSection.value.slice(PLUGIN_SECTION_PREFIX.length)
    : ''
);
const pluginReloadKey = ref(0);
function openPluginSection(name: string) {
  activeSection.value = `${PLUGIN_SECTION_PREFIX}${name}`;
}

watch(activeSection, (section) => {
  if (section === 'session-archive') void store.loadArchivedSessions();
}, { immediate: true });

/** 归档列表展示顺序：按 archived_at 倒序（后端已排好，前端再排一次以免快照顺序漂移） */
const orderedArchivedSessions = computed(() => {
  return (store.archivedSessions || []).slice().sort((a, b) => {
    const ta = a.archived_at || '';
    const tb = b.archived_at || '';
    if (ta === tb) return (a.name || '').localeCompare(b.name || '');
    return ta < tb ? 1 : -1;
  });
});

// ── 归档列表按归属目录折叠分组 ─────────────────────────────
// 归档会话攒多了单层平铺找不着，按 workdir 分成可折叠的目录组：
// 组头 = 目录名 + 完整路径 + 会话数；组顺序 = 组内最新归档时间倒序
// （orderedArchivedSessions 已按 archived_at 倒序，Map 插入顺序天然给出这个顺序），组内保持同一倒序。
type ArchiveSessionItem = (typeof store.archivedSessions)[number];
interface ArchiveDirGroup {
  key: string;
  label: string;
  path: string;
  sessions: ArchiveSessionItem[];
}

/** 路径末级目录名：兼容 Windows 反斜杠与 POSIX 斜杠，忽略末尾分隔符 */
function lastPathSegment(path: string) {
  const parts = path.split(/[\\/]+/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : '';
}

const archiveGroups = computed<ArchiveDirGroup[]>(() => {
  const groups = new Map<string, ArchiveDirGroup>();
  for (const s of orderedArchivedSessions.value) {
    const workdir = (s.workdir || '').trim();
    const isGlobal = !!s.is_global || workdir.toUpperCase() === 'GLOBAL';
    const key = isGlobal ? '__GLOBAL__' : (workdir || '__UNKNOWN__');
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        label: isGlobal ? '全局会话' : (lastPathSegment(workdir) || '未关联目录'),
        path: isGlobal ? 'GLOBAL' : (workdir || '未关联目录'),
        sessions: [],
      };
      groups.set(key, group);
    }
    group.sessions.push(s);
  }
  return [...groups.values()];
});

const collapsedArchiveGroups = ref<string[]>([]);

function archiveGroupCollapsed(key: string) {
  return collapsedArchiveGroups.value.includes(key);
}

function toggleArchiveGroup(key: string) {
  const idx = collapsedArchiveGroups.value.indexOf(key);
  if (idx >= 0) collapsedArchiveGroups.value.splice(idx, 1);
  else collapsedArchiveGroups.value.push(key);
}

const archiveConfirmName = ref('');

function askArchiveDelete(name: string) {
  archiveConfirmName.value = name;
}

function confirmArchiveDelete(name: string) {
  archiveConfirmName.value = '';
  void store.deleteSingleSession(name);
}

function restoreArchivedSession(name: string) {
  void store.unarchiveSession(name);
}

/** 复制归档会话的 UUID：贴到其它对话里即可让 Agent 按 ID 读取该会话。 */
async function copyArchivedSessionId(s: { name: string; session_uuid?: string }) {
  const uuid = (s.session_uuid || '').trim();
  if (!uuid) {
    store.notifyModal('复制会话 ID', '该会话暂无会话 ID，请重启应用后再试。');
    return;
  }
  try {
    await navigator.clipboard.writeText(uuid);
  } catch {
    // 剪贴板不可用时降级：回退到 execCommand（旧内核兼容）
    try {
      const ta = document.createElement('textarea');
      ta.value = uuid;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    } catch {
      store.notifyModal('复制会话 ID', '剪贴板不可用，请手动复制：' + uuid);
      return;
    }
  }
  copiedArchiveId.value = s.name;
  if (archiveCopyTimer) clearTimeout(archiveCopyTimer);
  archiveCopyTimer = setTimeout(() => {
    if (copiedArchiveId.value === s.name) copiedArchiveId.value = '';
  }, 2000);
}

const archiveBatchMode = ref(false);
const archiveSelected = ref<string[]>([]);
const archiveBusy = ref(false);
// 归档行「已复制 ID」的短暂反馈（2 秒后自动消失，复用按钮文案切换）
const copiedArchiveId = ref('');
let archiveCopyTimer: ReturnType<typeof setTimeout> | null = null;

const archiveAllSelected = computed(() => {
  const total = orderedArchivedSessions.value.length;
  return total > 0 && archiveSelected.value.length === total;
});

function toggleArchiveBatchMode() {
  archiveBatchMode.value = !archiveBatchMode.value;
  // 退出模式即清空勾选，避免下次进入时残留上一次的选择
  archiveSelected.value = [];
  // 顺带退出行内删除确认态，避免残留红色高亮
  archiveConfirmName.value = '';
}

function toggleArchiveSelect(name: string) {
  const idx = archiveSelected.value.indexOf(name);
  if (idx >= 0) archiveSelected.value.splice(idx, 1);
  else archiveSelected.value.push(name);
}

function toggleArchiveSelectAll() {
  archiveSelected.value = archiveAllSelected.value
    ? []
    : orderedArchivedSessions.value.map(s => s.name);
}

function archiveGroupSelectState(key: string): 'all' | 'some' | 'none' {
  const group = archiveGroups.value.find(g => g.key === key);
  if (!group || !group.sessions.length) return 'none';
  const picked = group.sessions.filter(s => archiveSelected.value.includes(s.name)).length;
  if (picked === 0) return 'none';
  return picked === group.sessions.length ? 'all' : 'some';
}

function toggleArchiveGroupSelect(key: string) {
  const group = archiveGroups.value.find(g => g.key === key);
  if (!group) return;
  const names = group.sessions.map(s => s.name);
  if (names.every(n => archiveSelected.value.includes(n))) {
    archiveSelected.value = archiveSelected.value.filter(n => !names.includes(n));
  } else {
    archiveSelected.value = [...new Set([...archiveSelected.value, ...names])];
  }
}

async function batchRestoreArchived() {
  const names = archiveSelected.value.slice();
  if (!names.length) return;
  archiveBusy.value = true;
  const done = await store.batchUnarchiveSessions(names);
  archiveBusy.value = false;
  if (done.length) archiveSelected.value = archiveSelected.value.filter(n => !done.includes(n));
}

async function batchDeleteArchived() {
  const names = archiveSelected.value.slice();
  if (!names.length) return;
  const ok = await store.askConfirm(
    '批量删除归档会话',
    `共 ${names.length} 个会话`,
    `确定要永久删除选中的 ${names.length} 个归档会话吗？对话记录会从数据库物理删除，无法恢复。`,
    '确认删除',
  );
  if (!ok) return;
  archiveBusy.value = true;
  const done = await store.batchDeleteArchivedSessions(names);
  archiveBusy.value = false;
  if (done.length) archiveSelected.value = archiveSelected.value.filter(n => !done.includes(n));
}

watch(orderedArchivedSessions, (list) => {
  const names = new Set(list.map(s => s.name));
  const kept = archiveSelected.value.filter(n => names.has(n));
  if (kept.length !== archiveSelected.value.length) archiveSelected.value = kept;
  if (!list.length && archiveBatchMode.value) {
    archiveBatchMode.value = false;
    archiveSelected.value = [];
  }
});

function relativeTime(archivedAt?: string) {
  if (!archivedAt) return '';
  const t = new Date(archivedAt.replace(' ', 'T')).getTime();
  if (isNaN(t)) return '';
  const diff = Math.max(0, Date.now() - t);
  const min = Math.floor(diff / 60000);
  if (min < 1) return '刚刚';
  if (min < 60) return `${min}分钟`;
  const hour = Math.floor(min / 60);
  if (hour < 24) return `${hour}小时`;
  const day = Math.floor(hour / 24);
  if (day < 30) return `${day}天`;
  const mon = Math.floor(day / 30);
  if (mon < 12) return `${mon}个月`;
  return `${Math.floor(mon / 12)}年`;
}
const isMobile = useIsMobile();
const mobileDetail = ref(false);
function openMobileDetail() { if (isMobile.value) mobileDetail.value = true; }
function closeMobileDetail() { mobileDetail.value = false; }

const selectedKind = ref<'preset' | 'provider' | 'custom' | 'secondary'>('provider');
const selectedId = ref(store.providers[0]?.id || '');
const showAddProviders = ref(false);
const presetApiKey = ref('');
const showPresetKey = ref(false);
const showProviderKey = ref(false);
const showCustomKey = ref(false);
const keyCopied = ref(false);
let keyCopyTimer: ReturnType<typeof setTimeout> | null = null;
const saving = ref(false);
const testingId = ref('');
interface TestResultState {
  status: 'testing' | 'ok' | 'fail';
  msg: string;
  friendly?: ParsedModelError;
}
const testResults = reactive<Record<string, TestResultState>>({});
const copiedErrorId = ref('');
let copiedErrorTimer: ReturnType<typeof setTimeout> | null = null;

const providerForm = reactive({ name: '', base_url: '', api_key: '', protocol: 'openai' });
const customForm = reactive({ name: '', base_url: '', api_key: '', protocol: 'openai' });

const secondaryModelId = computed({
  get: () => store.secondaryModelId,
  set: (v: string) => { store.secondaryModelId = v; },
});
const secondaryRoles = computed({
  get: () => store.secondaryModelRoles,
  set: (v: { vision: boolean; compression: boolean; subagent: boolean }) => { store.secondaryModelRoles = v; },
});

const modelModal = reactive({
  show: false,
  model_id: '',
  name: '',
  original_name: '',
  context_window: 128000,
  max_tokens: '' as number | '',
  supports_vision: false,
  // 电脑操控能力契约（设计 9.1）：generic 必须同时具备视觉与工具调用；
  // 缺省 ''（自动）= 视觉+工具调用双勾即可操控，无需逐个配置协议。
  // 工具调用新模型默认勾选（Agent 模型本就以工具调用驱动，用户要求默认支持）
  supports_function_calling: true,
  computer_protocol: '' as ComputerProtocolChoice,
});
const remoteModels = ref<{ id: string; model_type?: string; context_window?: number | null; supports_vision?: boolean | null; max_tokens?: number | null }[] | null>(null);
const fetchingModels = ref(false);
// 厂商返回的模型清单直接喂给可搜索下拉：43+ 条用原生 select 会把弹出列表拉出窗口
const remoteModelOptions = computed(() => (remoteModels.value || []).map((entry) => ({
  value: entry.id,
  label: entry.id,
  hint: entry.model_type || '',
})));

// 与后端 model_manager._validate_computer_combination 同一校验原因（Task 12，
// 2026-09-05 修订：工具调用未声明视为支持，显式关闭才是拒绝理由）
const COMPUTER_PROTOCOL_GENERIC_REASON = 'computer_protocol=generic 要求声明 supports_vision，且 supports_function_calling 未被显式关闭';

const computerProtocolError = computed(() => (
  modelModal.computer_protocol === 'generic'
  && !(modelModal.supports_vision && modelModal.supports_function_calling !== false)
)
  ? COMPUTER_PROTOCOL_GENERIC_REASON
  : '');

const themeEditorRef = ref<InstanceType<typeof GuiThemeSettings> | null>(null);

async function attemptCloseSettings() {
  if (themeEditorRef.value?.isDirty?.()) {
    const leave = await store.askConfirm(
      '未保存的主题修改', '', '离开设置页将丢失未保存的主题修改，确定离开？', '直接离开',
    );
    if (!leave) return;
  }
  store.closeModelSettings();
}

const selectedPreset = computed(() => selectedKind.value === 'preset'
  ? store.modelPresets.find(item => item.id === selectedId.value)
  : undefined);
const selectedProvider = computed(() => selectedKind.value === 'provider'
  ? store.providers.find(item => item.id === selectedId.value)
  : undefined);
const configuredPresetIds = computed(() => new Set(
  store.providers.map(item => item.preset_id).filter(Boolean) as string[],
));

watch(selectedProvider, (provider) => {
  if (!provider) return;
  providerForm.name = provider.name;
  providerForm.base_url = provider.base_url || '';
  providerForm.api_key = '';
  providerForm.protocol = provider.protocol || 'openai';
  showProviderKey.value = false;
}, { immediate: true });

async function revealProviderKey(): Promise<boolean> {
  const provider = selectedProvider.value;
  if (!provider) return false;
  if (providerForm.api_key) return true;
  if (!provider.has_api_key) return false;
  const key = await store.getProviderApiKey(provider.id);
  if (key === null || !key) return false;
  providerForm.api_key = key;
  return true;
}

async function toggleProviderKey() {
  if (showProviderKey.value) {
    showProviderKey.value = false;
    return;
  }
  if (await revealProviderKey()) showProviderKey.value = true;
}

async function copyProviderKey() {
  if (!(await revealProviderKey())) return;
  try {
    await navigator.clipboard.writeText(providerForm.api_key);
  } catch {
    // 剪贴板 API 不可用时静默失败
  }
  keyCopied.value = true;
  if (keyCopyTimer) clearTimeout(keyCopyTimer);
  keyCopyTimer = setTimeout(() => { keyCopied.value = false; }, 2000);
}

watch(
  () => [store.modelPresets.map(item => item.id), store.providers.map(item => item.id)],
  () => {
    if (selectedKind.value === 'custom' || selectedKind.value === 'secondary') return;
    const presetExists = selectedKind.value === 'preset'
      && store.modelPresets.some(item => item.id === selectedId.value);
    const providerExists = selectedKind.value === 'provider'
      && store.providers.some(item => item.id === selectedId.value);
    if (presetExists || providerExists) return;
    if (store.providers.length) {
      selectProvider(store.providers[0].id);
    } else {
      selectedKind.value = 'provider';
      selectedId.value = '';
    }
  },
  { immediate: true },
);

// 手机端把窗口拉宽到桌面尺寸时退出钻取态，避免详情被隐藏导致"卡"在列表
watch(isMobile, (mobile) => { if (!mobile) mobileDetail.value = false; });

function selectPreset(id: string) {
  selectedKind.value = 'preset';
  selectedId.value = id;
  presetApiKey.value = '';
  openMobileDetail();
}

function selectProvider(id: string) {
  selectedKind.value = 'provider';
  selectedId.value = id;
  showAddProviders.value = false;
  openMobileDetail();
}

function selectSecondary() {
  selectedKind.value = 'secondary';
  selectedId.value = '';
  showAddProviders.value = false;
  openMobileDetail();
}

function startCustomProvider() {
  if (selectedKind.value !== 'custom') {
    customForm.name = '';
    customForm.base_url = '';
    customForm.api_key = '';
    customForm.protocol = 'openai';
    showCustomKey.value = false;
  }
  selectedKind.value = 'custom';
  selectedId.value = '';
  openMobileDetail();
}

function protocolLabel(id: string) {
  return store.modelProtocols.find(item => item.id === id)?.label || id;
}

function formatContext(value: number) {
  if (value >= 1000000) return `${Math.round(value / 100000) / 10}M`;
  return `${Math.round(value / 1000)}K`;
}

async function savePreset() {
  if (!selectedPreset.value || !presetApiKey.value.trim()) {
    store.notifyModal('表单校验', '请填写 API Key');
    return;
  }
  saving.value = true;
  const existing = store.providers.find(item => item.preset_id === selectedPreset.value?.id);
  const result = existing
    ? await store.updateProvider(
        existing.id,
        selectedPreset.value.name,
        selectedPreset.value.base_url,
        presetApiKey.value.trim(),
        selectedPreset.value.protocol,
      )
    : await store.addPresetProvider(selectedPreset.value.id, presetApiKey.value.trim());
  saving.value = false;
  if (result?.ok) {
    presetApiKey.value = '';
    selectProvider(existing?.id || result.provider_id);
  }
}

async function saveCustomProvider() {
  if (!customForm.name.trim() || !customForm.base_url.trim()) {
    store.notifyModal('表单校验', '请填写名称和 Base URL');
    return;
  }
  saving.value = true;
  const result = await store.addProvider(
    customForm.name.trim(), customForm.base_url.trim(), customForm.api_key.trim(), customForm.protocol,
  );
  saving.value = false;
  if (result?.ok) selectProvider(result.provider_id);
}

async function saveProvider() {
  const provider = selectedProvider.value;
  if (!provider) return;
  saving.value = true;
  await store.updateProvider(
    provider.id,
    provider.preset_id ? provider.name : providerForm.name.trim(),
    provider.preset_id ? (provider.base_url || '') : providerForm.base_url.trim(),
    providerForm.api_key.trim(),
    provider.preset_id ? (provider.protocol || 'openai') : providerForm.protocol,
  );
  providerForm.api_key = '';
  showProviderKey.value = false;
  saving.value = false;
}

const editedContext = ref(false);
const editedVision = ref(false);

function applyManualDefaults(event: Event) {
  if (modelModal.model_id) return;
  const name = (event.target as HTMLInputElement).value.trim().toLowerCase().split('/').pop() || '';
  const defaults = store.modelDefaults[name];
  if (!editedContext.value) modelModal.context_window = defaults?.context_window ?? 128000;
  if (!editedVision.value) modelModal.supports_vision = defaults?.supports_vision ?? false;
}

function openModelModal(model?: ModelInfo) {
  editedContext.value = false;
  editedVision.value = false;
  modelModal.show = true;
  modelModal.model_id = model?.id || '';
  modelModal.name = model?.name || '';
  modelModal.original_name = model?.name || '';
  modelModal.context_window = model?.context_window || 128000;
  modelModal.max_tokens = model?.max_tokens || '';
  modelModal.supports_vision = model?.supports_vision || false;
  modelModal.supports_function_calling = model ? !!model.supports_function_calling : true;
  modelModal.computer_protocol = model?.computer_protocol || '';
  remoteModels.value = null;
}

async function fetchRemoteModels() {
  const provider = selectedProvider.value;
  if (!provider || fetchingModels.value) return;
  fetchingModels.value = true;
  const res = await store.fetchProviderModels(provider.id);
  fetchingModels.value = false;
  if (res?.ok) {
    remoteModels.value = res.models || [];
    if (!remoteModels.value.length) {
      store.notifyModal('获取模型列表', '服务端返回了空列表');
    }
  } else {
    store.notifyModal('获取模型列表', res?.msg || '未知错误');
  }
}

function applyRemoteModel(value: string) {
  if (!value) return;
  modelModal.name = value;
  const entry = (remoteModels.value || []).find((m) => m.id === value);
  if (!entry) return;
  if (entry.context_window && entry.context_window > 0) {
    modelModal.context_window = entry.context_window;
  }
  if (entry.max_tokens && entry.max_tokens > 0) {
    modelModal.max_tokens = entry.max_tokens;
  } else {
    modelModal.max_tokens = '';
  }
  if (entry.supports_vision !== undefined && entry.supports_vision !== null) {
    modelModal.supports_vision = entry.supports_vision;
  }
}

function closeModelModal() {
  modelModal.show = false;
}

async function saveModel() {
  const provider = selectedProvider.value;
  if (!provider || !modelModal.name.trim() || modelModal.context_window < 1) {
    store.notifyModal('表单校验', '请填写有效的模型 ID 和上下文窗口');
    return;
  }
  // 前端先阻止半有效 generic 保存并显示校验原因；后端仍会再次校验
  if (computerProtocolError.value) {
    store.notifyModal('表单校验', computerProtocolError.value);
    return;
  }
  saving.value = true;
  const maxTokens = modelModal.max_tokens === '' ? 0 : Number(modelModal.max_tokens);
  // 思考设置在编辑弹窗里已下线：一律传 null（后端语义 = 不落键、不改动既有配置），
  // 避免改上下文窗口这类无关操作意外覆盖用户已保存的思考档位。
  const reasoningChoice = null;
  let result;
  if (modelModal.model_id) {
    result = await store.updateModel(
      provider.id, modelModal.model_id, modelModal.name.trim(),
      Number(modelModal.context_window), modelModal.supports_vision,
      modelModal.supports_function_calling, modelModal.computer_protocol,
      maxTokens, reasoningChoice,
    );
  } else {
    result = await store.addModel(
      provider.id, modelModal.name.trim(), Number(modelModal.context_window), modelModal.supports_vision,
      modelModal.supports_function_calling, modelModal.computer_protocol,
      maxTokens, reasoningChoice,
    );
  }
  saving.value = false;
  if (result?.ok) closeModelModal();
}

async function testModel(model: ModelInfo) {
  testingId.value = model.id;
  testResults[model.id] = { status: 'testing', msg: '测试中…' };
  const result = await store.testModel(model.id);
  if (result.ok) {
    testResults[model.id] = { status: 'ok', msg: '连接成功' };
  } else {
    const friendly = parseModelTestError(result.msg);
    testResults[model.id] = {
      status: 'fail',
      msg: friendly.title,
      friendly,
    };
  }
  testingId.value = '';
}

function dismissTestResult(modelId: string) {
  delete testResults[modelId];
}

async function copyTestError(modelId: string) {
  const item = testResults[modelId];
  const text = item?.friendly?.raw || item?.msg || '';
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // 剪贴板不可用时降级
  }
  copiedErrorId.value = modelId;
  if (copiedErrorTimer) clearTimeout(copiedErrorTimer);
  copiedErrorTimer = setTimeout(() => {
    if (copiedErrorId.value === modelId) copiedErrorId.value = '';
  }, 2000);
}

async function onSecondaryModelChange() {
  await store.setSecondaryModel(secondaryModelId.value);
}

async function onSecondaryRolesChange() {
  await store.setSecondaryRoles({ ...secondaryRoles.value });
}

const permRules = ref<{ commands: string[]; write_files: string[]; edit_files: string[] } | null>(null);
const permClearing = ref(false);
type PermissionRuleType = 'command' | 'write' | 'edit';
const showPermRuleForm = ref(false);
const permRuleType = ref<PermissionRuleType>('command');
const permRuleValue = ref('');
const permSaving = ref(false);

async function loadPermRules() {
  try {
    const api = (window as any).pywebview?.api;
    if (!api?.get_permission_rules) return;
    const res = await api.get_permission_rules();
    if (res && res.ok) {
      permRules.value = {
        commands: (res.commands || []).map(String),
        write_files: (res.write_files || []).map(String),
        edit_files: (res.edit_files || []).map(String),
      };
    }
  } catch {
  }
}

async function clearPermRules() {
  const confirmed = await store.askConfirm(
    '清空项目白名单',
    '该操作会删除当前项目的全部持久化权限规则',
    '确定清空本项目规则吗？任务级临时授权不会受到影响。',
    '确认清空',
  );
  if (!confirmed) return;
  permClearing.value = true;
  try {
    const api = (window as any).pywebview?.api;
    if (!api?.clear_permission_rules) return;
    const res = await api.clear_permission_rules();
    if (res && res.ok) {
      store.notifyModal('权限管理', `已清空 ${res.removed || 0} 条持久化规则`);
      await loadPermRules();
    } else {
      store.notifyModal('权限管理', '清空失败: ' + (res && res.msg ? res.msg : '未知错误'));
    }
  } finally {
    permClearing.value = false;
  }
}

async function savePermRule() {
  const value = permRuleValue.value.trim();
  if (!value) return;
  permSaving.value = true;
  try {
    const api = (window as any).pywebview?.api;
    if (!api?.add_permission_rule) return;
    const res = await api.add_permission_rule(permRuleType.value, value);
    if (res?.ok) {
      permRuleValue.value = '';
      showPermRuleForm.value = false;
      await loadPermRules();
    } else {
      store.notifyModal('权限管理', '新增失败: ' + (res?.msg || '未知错误'));
    }
  } finally {
    permSaving.value = false;
  }
}

async function removePermRule(ruleType: PermissionRuleType, value: string) {
  const confirmed = await store.askConfirm(
    '删除白名单规则',
    '删除后相关操作将重新按当前权限模式判断',
    `确定删除规则「${value}」吗？`,
    '确认删除',
  );
  if (!confirmed) return;
  const api = (window as any).pywebview?.api;
  if (!api?.remove_permission_rule) return;
  const res = await api.remove_permission_rule(ruleType, value);
  if (res?.ok) {
    await loadPermRules();
  } else {
    store.notifyModal('权限管理', '删除失败: ' + (res?.msg || '未知错误'));
  }
}

watch(activeSection, (v) => {
  if (v === 'permissions') loadPermRules();
});

const aboutUpdateBtnText = computed(() => {
  if (store.updateState.status === 'checking') return '正在检查...';
  if (store.updateState.status === 'downloading') return `下载中 (${store.updateState.downloadProgress}%)`;
  if (store.updateState.status === 'downloaded') return '立即安装更新';
  if (store.updateState.status === 'available') return `更新至 v${store.updateState.latestVersion}`;
  return '检查更新';
});

function handleAboutUpdateClick() {
  if (store.updateState.status === 'downloaded') {
    store.handleInstallClick();
  } else if (store.updateState.status === 'available') {
    store.openUpdateModal();
  } else {
    store.checkUpdate(true);
  }
}

const changelogEntries = ref<ChangelogEntry[]>([]);
const changelogLoaded = ref(false);
const showChangelogHistory = ref(false);

const currentEntry = computed<ChangelogEntry | null>(() => {
  if (!changelogEntries.value.length) return null;
  return (
    changelogEntries.value.find((e) => e.version === store.version) ??
    changelogEntries.value[0]
  );
});

// ------------------------------------------------------------------
// 免责条款页（法律声明）
// ------------------------------------------------------------------
// 条款正文与版本号统一维护在 ../data/disclaimer.ts，设置页与首次使用
// 确认弹窗共用同一事实源。修改条款只需改该文件，并同步递增后端
// core/disclaimer_consent.py 的 DISCLAIMER_VERSION（否则已同意旧版本的
// 用户不会重新看到确认弹窗）。

const contactEmails = ['fchyjy@qq.com', 'fengchen122123@gmail.com'];
const copiedEmail = ref('');
const enlargedQr = ref<{ src: string; alt: string } | null>(null);
let emailCopyTimer: ReturnType<typeof setTimeout> | null = null;

async function copyEmail(mail: string) {
  try {
    await navigator.clipboard.writeText(mail);
  } catch {
    // 剪贴板 API 不可用时静默失败
  }
  copiedEmail.value = mail;
  if (emailCopyTimer) clearTimeout(emailCopyTimer);
  emailCopyTimer = setTimeout(() => { copiedEmail.value = ''; }, 2000);
}

onMounted(async () => {
  void store.refreshPlugins();
  // 直接读 window.pywebview 而非 store._api()：后者为空时会弹
  // "连接失败" 模态框，更新内容拉取失败不该打扰用户
  const api = window.pywebview?.api;
  if (!api) {
    changelogLoaded.value = true;
    return;
  }
  try {
    const res = await api.get_changelog();
    if (res && res.ok) changelogEntries.value = res.entries || [];
  } catch {
  } finally {
    changelogLoaded.value = true;
  }
});
</script>

<style scoped>
.settings-page {
  position: relative;
  flex: 1;
  min-width: 0;
  min-height: 0;
  z-index: 80;
  display: flex;
  padding: 0 8px 8px;
  background: var(--xy-bg, var(--bg0));
  color: var(--xy-text, var(--text));
}
.settings-nav {
  width: 224px;
  min-height: 0;
  overflow: hidden;
  padding: 0;
  background: var(--xy-sidebar, transparent);
  border-right: none;
  display: flex;
  flex-direction: column;
}
.settings-nav-top {
  flex-shrink: 0;
  padding: 8px 10px 6px;
}
.settings-nav-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 0 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.settings-nav-scroll > * { flex-shrink: 0; }
.back-workspace, .nav-item {
  width: 100%;
  min-height: 32px;
  border: 0;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  text-align: left;
  border-radius: 8px;
  padding: 6px 10px;
  transition: background .15s ease, color .15s ease;
}
.back-workspace {
  font-size: 13px;
  font-weight: 500;
  display: flex;
  align-items: center;
  gap: 8px;
}
.back-workspace:hover, .nav-item:hover {
  color: var(--xy-text, var(--text));
  background: var(--xy-hover, var(--bg2));
}
.nav-section {
  margin: 14px 10px 4px;
  color: var(--xy-text-3, var(--text-faint));
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
}
.nav-section--first { margin-top: 8px; }
.nav-item { display: flex; gap: 9px; align-items: center; font-size: 13px; }
.nav-item .nav-ico {
  display: inline-flex;
  align-items: center;
  color: var(--xy-text-3, var(--text-faint));
  transition: color .15s ease;
}
.nav-item:hover .nav-ico,
.nav-item.active .nav-ico {
  color: var(--xy-text, var(--text));
}
.nav-item.active {
  background: var(--xy-active, var(--bg3));
  color: var(--xy-text, var(--text));
  font-weight: 500;
}
.nav-spacer { flex: 1; min-height: 12px; }
.settings-user {
  display: flex;
  align-items: center;
  gap: 9px;
  margin-top: 6px;
  padding: 10px 8px 2px;
  border-top: 1px solid var(--xy-border, var(--border));
  color: var(--xy-text-2, var(--text-dim));
  font-size: 12.5px;
}
.settings-user span:nth-child(2) {
  flex: 1;
  font-weight: 500;
  color: var(--xy-text, var(--text));
}
.avatar {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: var(--xy-text, var(--text));
  color: var(--xy-canvas, var(--bg0));
  font-size: 11.5px;
  font-weight: 600;
}
.settings-main {
  flex: 1;
  min-width: 0;
  overflow: auto;
  padding: 32px 4vw 40px;
  border-radius: 16px;
  border: 1px solid var(--xy-border, var(--border));
  background: var(--xy-canvas, var(--bg1));
  box-shadow: var(--xy-shadow-sm, none);
}
:global(html[data-gui-theme-id="builtin.light"]) .settings-main,
:global(html[data-gui-theme-id="builtin.classic"]) .settings-main,
:global(html[data-gui-theme-id="builtin.dark"]) .settings-main,
:global(html:not([data-gui-theme-id])) .settings-main {
  --bg0: var(--xy-canvas);
  --bg1: var(--xy-card);
  --bg2: var(--xy-surface);
  --bg3: var(--xy-hover);
  --border: var(--xy-border);
}
.settings-main :deep(.usage-header h1),
.settings-main :deep(.settings-header h1) {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
}
.settings-header {
  max-width: 1080px;
  margin: 0 auto 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.settings-header--narrow { max-width: 860px; }
.remote-access-tabs {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  margin: 0 0 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg1);
}
.remote-access-tab {
  border: 0;
  background: transparent;
  color: var(--text-dim);
  font-size: 12.5px;
  padding: 5px 14px;
  border-radius: 8px;
  cursor: pointer;
}
.remote-access-tab:hover { color: var(--text); }
.remote-access-tab.active {
  background: var(--bg3);
  color: var(--text-bright, var(--text));
}
.settings-header h1 {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--xy-text, var(--text));
}
.settings-header p, .detail-title-row p {
  margin: 0;
  color: var(--xy-text-3, var(--text-faint));
  font-size: 12.5px;
}
.icon-button {
  width: 30px;
  height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  border: 1px solid var(--xy-border, var(--border));
  transition: background .15s ease, color .15s ease;
}
.icon-button:hover {
  background: var(--xy-hover, var(--bg2));
  color: var(--xy-text, var(--text));
}
.model-settings-card {
  max-width: 1080px;
  min-height: 580px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  border: 1px solid var(--xy-border, var(--border));
  border-radius: 14px;
  background: var(--xy-card, var(--bg1));
  overflow: hidden;
}
.provider-list {
  padding: 14px 10px;
  border-right: 1px solid var(--xy-border, var(--border));
  background: var(--xy-surface, var(--bg2));
  overflow-y: auto;
}
.list-label {
  padding: 4px 10px 8px;
  color: var(--xy-text-3, var(--text-faint));
  font-size: 11px;
  font-weight: 600;
}
.provider-empty { padding: 12px 10px; color: var(--xy-text-3, var(--text-faint)); font-size: 12px; }
.provider-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  text-align: left;
  transition: background .15s ease, color .15s ease, border-color .15s ease;
}
.provider-item:hover {
  background: var(--xy-hover, var(--bg3));
  color: var(--xy-text, var(--text));
}
.provider-item.active {
  background: var(--xy-card, var(--bg1));
  border-color: var(--xy-border, var(--border));
  color: var(--xy-text, var(--text));
  font-weight: 500;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
.provider-logo { width: 22px; height: 22px; display: grid; place-items: center; border-radius: 6px; background: var(--xy-accent-soft, var(--accent-soft)); color: var(--xy-accent, var(--accent)); font-size: 11px; }
.provider-logo.cube { background: transparent; color: var(--xy-text-3, var(--text-dim)); font-size: 16px; }
.provider-item.active .provider-logo.cube { color: var(--xy-text, var(--text)); }
.provider-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
.provider-state { width: 6px; height: 6px; border-radius: 50%; background: var(--xy-text-3, var(--text-faint)); }
.provider-state.ready { background: var(--xy-green, var(--green)); }
.add-provider-row {
  width: 100%;
  margin-top: 10px;
  padding: 8px 10px;
  border: 1px dashed var(--xy-border-strong, var(--border));
  border-radius: 8px;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  font-size: 12.5px;
  text-align: left;
  display: flex;
  align-items: center;
  justify-content: space-between;
  transition: border-color .15s ease, color .15s ease, background .15s ease;
}
.add-provider-label { display: inline-flex; align-items: center; gap: 6px; }
.add-provider-row:hover { border-color: var(--xy-accent, var(--accent)); color: var(--xy-accent, var(--accent)); }
.add-provider-row.active { border-color: var(--xy-accent, var(--accent)); color: var(--xy-accent, var(--accent)); background: var(--xy-accent-soft, var(--bg3)); }
.add-provider-choices { margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--xy-border, var(--border)); }
.custom-provider-row { margin-top: 10px; }
.secondary-entry-row {
  width: 100%;
  margin-top: 8px;
  padding: 7px 10px;
  border: 1px solid var(--xy-border, var(--border));
  border-radius: 8px;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  text-align: left;
  display: flex;
  align-items: center;
  gap: 9px;
  transition: border-color .15s ease, color .15s ease, background .15s ease;
}
.secondary-entry-row:hover, .secondary-entry-row.active {
  border-color: var(--xy-accent, var(--accent));
  color: var(--xy-accent, var(--accent));
  background: var(--xy-card, var(--bg1));
}
.secondary-entry-row .provider-logo { background: var(--xy-hover, var(--bg3)); color: var(--xy-text-2, var(--text-dim)); }
.secondary-entry-row.active .provider-logo { background: var(--xy-accent-soft, var(--accent-soft)); color: var(--xy-accent, var(--accent)); }
.secondary-entry-row .provider-name { font-size: 13px; }
.provider-detail { min-width: 0; padding: 28px 32px; overflow-y: auto; }
.detail-title-row { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; margin-bottom: 22px; }
.detail-title-row > div { min-width: 0; }
.detail-title-row h2 { margin: 0 0 6px; font-size: 18px; font-weight: 600; color: var(--xy-text, var(--text)); }
.detail-title-row h2.detail-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.protocol-badge, .vision-tag { align-self: flex-start; padding: 3px 8px; border: 1px solid var(--xy-border, var(--border)); border-radius: 7px; color: var(--xy-text-3, var(--text-faint)); font-size: 11px; }
.field-label { display: block; margin: 14px 0 6px; color: var(--xy-text-2, var(--text-dim)); font-size: 12px; font-weight: 500; }
.text-field, .readonly-field, .key-field {
  width: 100%;
  min-height: 38px;
  box-sizing: border-box;
  border: 1px solid var(--xy-border, var(--border));
  border-radius: 9px;
  background: var(--xy-surface, var(--bg2));
  color: var(--xy-text, var(--text));
  font-size: 13px;
  transition: border-color .15s ease, background .15s ease;
}
.text-field:focus,
.key-field:focus-within {
  border-color: var(--xy-accent, var(--accent));
  background: var(--xy-card, var(--bg1));
  outline: none;
}
.text-field { padding: 0 12px; }
.readonly-field { display: flex; align-items: center; padding: 0 12px; color: var(--xy-text-2, var(--text-dim)); }
.key-field { display: flex; align-items: center; overflow: hidden; }
.key-field input { flex: 1; min-width: 0; height: 36px; padding: 0 12px; border: 0; background: transparent; color: var(--xy-text, var(--text)); outline: 0; }
.key-field textarea { flex: 1; min-width: 0; min-height: 72px; padding: 9px 12px; border: 0; background: transparent; color: var(--xy-text, var(--text)); outline: 0; resize: vertical; font-family: var(--mono); font-size: 12.5px; line-height: 1.5; box-sizing: border-box; }
.key-field .key-masked { -webkit-text-security: disc; }
.key-field button, .row-actions button { border: 0; background: transparent; color: var(--xy-text-3, var(--text-faint)); font-size: 12px; }
.key-field button { padding: 0 12px; }
.key-field button:hover { color: var(--xy-text, var(--text)); }
.key-field .icon-button { width: auto; height: auto; border: 0; display: flex; align-items: center; padding: 0 10px; cursor: pointer; }
.key-field .icon-button:disabled { opacity: 0.4; cursor: default; }
.mono { font-family: var(--mono); }
.model-preview-title { margin: 22px 0 9px; color: var(--xy-text-2, var(--text-dim)); font-size: 12px; }
.preset-models, .configured-models { border: 1px solid var(--xy-border, var(--border)); border-radius: 10px; overflow: hidden; background: var(--xy-card, transparent); }
.configured-model-item { border-bottom: 1px solid var(--xy-border, var(--border)); }
.configured-model-item:last-child { border-bottom: 0; }
.preset-model-row, .configured-model-row { min-height: 44px; display: flex; align-items: center; gap: 12px; padding: 0 14px; font-size: 12.5px; }
.preset-model-row { border-bottom: 1px solid var(--xy-border, var(--border)); }
.preset-model-row:last-child { border-bottom: 0; }
.preset-model-row .mono { flex: 1; color: var(--xy-text, var(--text)); }
.vision-tag { padding: 2px 7px; flex-shrink: 0; white-space: nowrap; }
.vision-tag.on { color: var(--xy-green, var(--green)); border-color: color-mix(in srgb, var(--xy-green, var(--green)) 35%, var(--xy-border, var(--border))); }
.model-meta-ctx { flex-shrink: 0; white-space: nowrap; color: var(--xy-text-3, var(--text-dim)); font-family: var(--mono); font-size: 11.5px; }
.primary-button, .secondary-button {
  min-height: 34px;
  margin-top: 16px;
  padding: 0 14px;
  border-radius: 8px;
  border: 1px solid var(--xy-border, var(--border));
  font-size: 12.5px;
  font-weight: 500;
  transition: background .15s ease, border-color .15s ease, opacity .15s ease;
}
.primary-button { background: var(--xy-text, var(--text)); color: var(--xy-canvas, var(--bg0)); border-color: transparent; }
.primary-button:hover:not(:disabled) { opacity: 0.88; }
.secondary-button { background: var(--xy-card, var(--bg1)); color: var(--xy-text, var(--text)); }
.secondary-button:hover:not(:disabled) { background: var(--xy-hover, var(--bg3)); }
.secondary-button.compact { margin: 0; min-height: 30px; display: inline-flex; align-items: center; gap: 5px; font-size: 12px; }
.danger-icon {
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--xy-text-3, var(--text-faint));
}
.danger-icon:hover { background: var(--xy-rose-soft, rgba(220, 38, 38, 0.08)); color: var(--xy-rose, var(--red)); }
.row-actions .danger:hover { color: var(--xy-rose, var(--red)); }
.model-list-header { display: flex; align-items: center; justify-content: space-between; margin: 34px 0 10px; }
.model-list-actions { display: flex; align-items: center; gap: 8px; }
.model-list-header h3 { margin: 0 0 4px; font-size: 14px; }
.model-list-header span { color: var(--text-faint); font-size: 11px; }
.model-main { flex: 1; min-width: 0; display: flex; align-items: center; gap: 12px; }
.model-id { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.test-result {
  color: var(--text-faint);
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
  white-space: nowrap;
}
.test-result.ok { color: var(--green); }
.test-result.testing { color: var(--accent); }
.row-actions { display: flex; gap: 7px; flex-shrink: 0; white-space: nowrap; }
.row-actions button { flex-shrink: 0; white-space: nowrap; }
.row-actions button:hover { color: var(--accent); }

.model-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 14px;
  background: color-mix(in srgb, var(--red) 7%, var(--bg1));
  border-top: 1px dashed color-mix(in srgb, var(--red) 25%, var(--border));
  font-size: 11.5px;
  animation: banner-slide-down 0.18s ease-out;
}
@keyframes banner-slide-down {
  from { opacity: 0; transform: translateY(-3px); }
  to { opacity: 1; transform: translateY(0); }
}
.error-banner-content {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
}
.error-banner-icon {
  color: var(--red);
  flex-shrink: 0;
}
.error-banner-title {
  color: var(--red);
  font-weight: 600;
  flex-shrink: 0;
  white-space: nowrap;
}
.error-banner-desc {
  color: var(--text-dim);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.error-banner-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.banner-action-btn {
  border: 1px solid color-mix(in srgb, var(--red) 28%, var(--border));
  background: color-mix(in srgb, var(--bg2) 80%, transparent);
  color: var(--text-dim);
  border-radius: 5px;
  padding: 2px 7px;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  transition: all 0.15s;
  white-space: nowrap;
}
.banner-action-btn:hover {
  background: var(--bg2);
  color: var(--text);
  border-color: var(--text-faint);
}
.banner-action-btn.close-btn {
  padding: 2px 4px;
  border-color: transparent;
  background: transparent;
  color: var(--text-faint);
}
.banner-action-btn.close-btn:hover {
  color: var(--red);
  background: color-mix(in srgb, var(--red) 12%, transparent);
}
.empty-models, .empty-detail { padding: 48px 0; text-align: center; color: var(--text-faint); font-size: 12px; }
.modal-mask { position: fixed; inset: 0; z-index: 5000; display: grid; place-items: center; padding: 16px; background: var(--xy-modal-mask, rgba(0, 0, 0, .36)); backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px); }
.model-modal { width: min(560px, calc(100vw - 40px)); padding: 24px; box-sizing: border-box; border: 1px solid var(--xy-border-strong, var(--border)); border-radius: 16px; background: var(--xy-card, var(--bg2)); box-shadow: var(--xy-shadow-pop, 0 16px 40px rgba(0, 0, 0, .35)); }
.modal-field-row { display: flex; gap: 12px; }
.modal-field-row .modal-field { flex: 1; min-width: 0; }
.modal-head { display: flex; align-items: center; justify-content: space-between; }
.modal-head h3 { margin: 0; }
.modal-head button { border: 0; background: transparent; color: var(--text-dim); font-size: 20px; }

.contact-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; }
.contact-card { display: flex; flex-direction: column; align-items: center; text-align: center; padding: 24px 18px; background: var(--bg1); border: 1px solid var(--border); border-radius: 10px; transition: border-color 0.2s; }
.contact-card:hover { border-color: var(--text-faint); }
.contact-card-icon { width: 44px; height: 44px; border-radius: 10px; background: var(--bg2); display: flex; align-items: center; justify-content: center; color: var(--text-dim); margin-bottom: 14px; }
.contact-card h3 { margin: 0 0 4px; font-size: 15px; font-weight: 600; }
.contact-desc { margin: 0 0 14px; font-size: 12px; color: var(--text-dim); }
.contact-mail-list { display: flex; flex-direction: column; gap: 18px; width: 100%; }
.contact-mail-item { display: flex; flex-direction: column; align-items: center; }
.contact-value { font-size: 14px; padding: 8px 14px; background: var(--bg2); border-radius: 6px; margin-bottom: 14px; word-break: break-all; max-width: 100%; }
.contact-copy-btn { display: inline-flex; align-items: center; gap: 6px; padding: 7px 16px; font-size: 12px; }
.contact-copy-btn.copied { opacity: 0.85; }
.contact-qr-wrap { width: 170px; aspect-ratio: 2 / 3; height: auto; border-radius: 8px; overflow: hidden; background: #fff; display: flex; align-items: center; justify-content: center; margin-bottom: 10px; padding: 6px; cursor: zoom-in; transition: transform 0.15s; }
.contact-qr-wrap:hover { transform: scale(1.03); }
.contact-qr { width: 100%; height: 100%; object-fit: contain; }
.qr-enlarge-mask { position: fixed; inset: 0; z-index: 999; background: rgba(0, 0, 0, 0.7); display: flex; align-items: center; justify-content: center; cursor: zoom-out; }
.qr-enlarge-img { max-width: 80vw; max-height: 80vh; border-radius: 12px; box-shadow: 0 8px 40px rgba(0, 0, 0, 0.5); }
.contact-expiry { margin: 0; font-size: 11px; color: var(--text-faint); }

.changelog-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.changelog-head h3 { margin: 0; }
.changelog-version { display: flex; align-items: baseline; gap: 10px; margin-bottom: 8px; }
.changelog-version .mono { font-weight: 600; color: var(--accent); }
.changelog-date { font-size: 11.5px; color: var(--text-faint); }
.changelog-notes { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 5px; }
.changelog-notes li { font-size: 12.5px; line-height: 1.55; color: var(--text-dim); }
.changelog-empty { font-size: 12.5px; color: var(--text-faint); margin: 4px 0; }
.changelog-modal { width: min(620px, calc(100vw - 40px)); max-height: min(72vh, 640px); padding: 24px; box-sizing: border-box; border: 1px solid var(--xy-border-strong, var(--border)); border-radius: 16px; background: var(--xy-card, var(--bg2)); box-shadow: var(--xy-shadow-pop, 0 16px 40px rgba(0, 0, 0, .35)); display: flex; flex-direction: column; }
.changelog-history-list { flex: 1; min-height: 0; overflow-y: auto; margin-top: 14px; padding-right: 6px; display: flex; flex-direction: column; gap: 18px; }
.changelog-history-item { border-left: 2px solid var(--border); padding-left: 14px; }
.changelog-history-item:first-child { border-left-color: var(--accent); }
.changelog-modal .modal-actions { margin-top: 18px; display: flex; justify-content: flex-end; }
.vision-choice { margin-top: 20px; display: flex; align-items: flex-start; gap: 10px; padding: 13px; border: 1px solid var(--border); border-radius: 10px; color: var(--text); }
.vision-choice span { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.vision-choice small { color: var(--text-faint); }
.role-row { margin-top: 14px; display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }
.role-choice { display: flex; align-items: flex-start; gap: 9px; padding: 11px; border: 1px solid var(--border); border-radius: 10px; background: var(--bg1); color: var(--text); }
.role-choice span { display: flex; flex-direction: column; gap: 3px; font-size: 12px; }
.role-choice small { color: var(--text-faint); }
.modal-field-error { margin: 8px 0 0; color: var(--red); font-size: 12px; line-height: 1.6; }
.modal-actions { display: flex; justify-content: flex-end; gap: 10px; }

.perm-settings-card { max-width: 860px; margin: 0 auto; border: 1px solid var(--xy-border, var(--border)); border-radius: 14px; background: var(--xy-card, var(--bg1)); padding: 10px 26px 26px; }
.plugin-nav-card { max-width: 860px; margin: 0 auto; border: 1px solid var(--xy-border, var(--border)); border-radius: 14px; background: var(--xy-card, var(--bg1)); overflow: hidden; }
.plugin-nav-card :deep(.provider-detail) { padding: 24px 26px; }

.disclaimer-card { padding: 6px 32px 30px; }
.disclaimer-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; padding: 18px 0 2px; color: var(--text-faint); font-size: 12px; }
.disclaimer-meta .mono { color: var(--text-dim); }
.disclaimer-status { padding: 1px 8px; border-radius: 999px; font-size: 11px; line-height: 1.6; }
.disclaimer-status--accepted { background: rgba(34, 197, 94, 0.12); color: #22c55e; border: 1px solid rgba(34, 197, 94, 0.28); }
.disclaimer-status--pending { background: rgba(234, 179, 8, 0.12); color: #eab308; border: 1px solid rgba(234, 179, 8, 0.28); }
.disclaimer-clause { padding-top: 22px; }
.disclaimer-clause h3 { margin: 0 0 10px; font-size: 14px; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.disclaimer-clause--key { border-left: 2px solid var(--red); padding-left: 12px; }
.disclaimer-clause--key h3 { color: var(--red); }
.disclaimer-key-tag {
  padding: 1px 7px;
  border: 1px solid var(--red);
  border-radius: 999px;
  color: var(--red);
  font-size: 11px;
  font-weight: 400;
}
.disclaimer-list { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 8px; }
.disclaimer-list li { color: var(--text-dim); font-size: 12.5px; line-height: 1.85; }
.disclaimer-foot { margin-top: 26px; padding-top: 18px; border-top: 1px solid var(--border); }
.disclaimer-foot p { margin: 0 0 6px; color: var(--text-faint); font-size: 12px; line-height: 1.8; }

.appearance-section { width: 100%; min-width: 0; }
.appearance-section > :deep(.app-glass-card) { max-width: 1080px; margin-left: auto; margin-right: auto; }
.appearance-settings-card { width: 100%; min-width: 0; max-width: 1080px; margin: 0 auto; border: 1px solid var(--xy-border, var(--border)); border-radius: 14px; background: var(--xy-card, var(--bg1)); padding: 20px 24px; }
.perm-row { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 20px 0; border-bottom: 1px solid var(--border); }
.perm-row h3 { margin: 0 0 6px; font-size: 14px; }
.perm-row p { margin: 0; color: var(--text-faint); font-size: 12.5px; }
.perm-action { margin-top: 0; white-space: nowrap; }
.perm-whitelist { padding-top: 20px; }
.whitelist-head { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.whitelist-actions { display: flex; align-items: center; gap: 8px; }
.whitelist-head h3 { margin: 0; font-size: 14px; }
.whitelist-tip { margin: 8px 0 14px; color: var(--text-faint); font-size: 12px; line-height: 1.7; }
.wl-form { display: flex; gap: 8px; align-items: center; margin: 12px 0 16px; }
.wl-form select { flex: 0 0 130px; }
.wl-value-input { flex: 1; min-width: 0; }
.wl-label { margin: 14px 0 6px; color: var(--text-dim); font-size: 11.5px; font-weight: 600; }
.wl-item { padding: 8px 10px 8px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--bg2); color: var(--text-dim); font-size: 12px; margin-bottom: 6px; display: flex; align-items: center; gap: 10px; }
.wl-item > span { flex: 1; min-width: 0; word-break: break-all; }
.wl-remove { flex: none; border: 0; background: transparent; color: var(--red); cursor: pointer; padding: 4px 6px; }
.wl-empty { padding: 26px 0; text-align: center; color: var(--text-faint); font-size: 12px; }

.archive-settings-card { padding: 8px 24px 20px; }
.archive-head-actions { display: flex; align-items: center; gap: 10px; }
.archive-group + .archive-group { border-top: 1px solid var(--border); }
.archive-group-head { display: flex; align-items: center; gap: 10px; padding: 10px 0 8px; }
.archive-check--group { padding-left: 2px; }
.archive-group-toggle {
  display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0;
  padding: 0; border: 0; background: transparent; color: var(--text-dim);
  font: inherit; text-align: left; cursor: pointer;
}
.archive-group-toggle:hover .archive-group-name { color: var(--accent); }
.archive-group-name { flex: none; max-width: 40%; color: var(--text); font-size: 12.5px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.archive-group-path { flex: 1; min-width: 0; color: var(--text-faint); font-size: 11.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.archive-group-count { flex: none; margin-left: auto; padding: 1px 7px; border-radius: 999px; background: rgba(148, 163, 184, 0.16); color: var(--text-dim); font-size: 11px; line-height: 16px; }
.archive-row { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 14px 0; border-bottom: 1px solid var(--border); }
.archive-row:last-child { border-bottom: 0; }
.archive-row.confirming { background: rgba(239, 68, 68, 0.08); border-radius: 8px; padding-left: 8px; padding-right: 8px; }
.archive-row.picked { background: rgba(99, 102, 241, 0.08); border-radius: 8px; padding-left: 8px; padding-right: 8px; }
.archive-main { flex: 1; min-width: 0; }
.archive-main--pick { cursor: pointer; }
.archive-batch-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; padding: 12px 0; margin-bottom: 4px; border-bottom: 1px solid var(--border); }
.archive-batch-count { color: var(--text-dim); font-size: 12px; }
.archive-batch-actions { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.archive-batch-actions button:disabled, .archive-batch-delete:disabled { opacity: 0.45; cursor: not-allowed; }
.archive-check { display: inline-flex; align-items: center; gap: 6px; flex: none; color: var(--text-dim); font-size: 12px; cursor: pointer; user-select: none; }
.archive-check input { accent-color: var(--accent); cursor: pointer; }
.archive-batch-delete { height: 30px; padding: 0 12px; }
.archive-title { color: var(--text); font-size: 13.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.archive-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px; color: var(--text-faint); font-size: 11.5px; }
.archive-sep { color: var(--border); }
.archive-workdir { max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.archive-actions { flex: none; display: flex; align-items: center; gap: 8px; }
.archive-del-btn { display: flex; align-items: center; justify-content: center; width: 24px; height: 24px; padding: 0; border: 1px solid var(--border); border-radius: 7px; background: transparent; color: var(--text-faint); cursor: pointer; }
.archive-del-btn:hover { color: var(--red); border-color: var(--red); }
.archive-del-btn--confirm { width: auto; padding: 0 9px; border-color: var(--red); color: var(--red); font-size: 11.5px; }
.mobile-detail-back {
  display: none;
  align-items: center;
  gap: 6px;
  width: fit-content;
  margin-bottom: 14px;
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg2);
  color: var(--text);
}
@media (max-width: 900px) {
  .settings-nav { width: 170px; }
  .settings-main { padding: 28px 20px; }
  .model-settings-card { grid-template-columns: 220px minmax(0, 1fr); }
  .provider-detail { padding: 24px; }
}
@media (max-width: 768px) {
  .settings-page--mobile {
    flex-direction: column;
    padding: 0;
  }

  .settings-page--mobile .settings-nav {
    width: auto;
    flex-direction: row;
    align-items: center;
    gap: 6px;
    padding: 8px 10px;
    background: var(--xy-bg, var(--bg1));
    border-right: 0;
    border-bottom: 1px solid var(--xy-border, var(--border));
    overflow: hidden;
    flex: none;
  }
  .settings-page--mobile .settings-nav-top {
    padding: 0;
    flex-shrink: 0;
  }
  .settings-page--mobile .settings-nav-scroll {
    flex: 1;
    min-width: 0;
    min-height: auto;
    flex-direction: row;
    align-items: center;
    gap: 6px;
    padding: 0;
    overflow-x: auto;
    overflow-y: hidden; /* 横滑胶囊条只横向滚动，避免出现多余的纵向滚动条 */
    -webkit-overflow-scrolling: touch;
  }
  .settings-page--mobile .back-workspace { width: auto; flex: none; color: var(--xy-accent, var(--accent)); font-weight: 500; padding: 6px 6px; }
  .settings-page--mobile .nav-section,
  .settings-page--mobile .nav-spacer,
  .settings-page--mobile .settings-user { display: none; }
  .settings-page--mobile .nav-item {
    flex: none;
    /* 基础样式为纵向侧栏设计的 width:100% 必须复位，否则每个 chip 占满
       一整屏宽，7 个分区要横向拖 7 屏（width:100% + flex:none 不收缩） */
    width: auto;
    min-height: 28px;
    border: 1px solid var(--xy-border, var(--border));
    border-radius: 999px;
    padding: 4px 11px;
    font-size: 12px;
    background: var(--xy-canvas, transparent);
  }
  .settings-page--mobile .nav-item.active {
    background: var(--xy-text, var(--text));
    color: var(--xy-canvas, var(--bg0));
    border-color: transparent;
  }
  .settings-page--mobile .nav-item.active .nav-ico {
    color: var(--xy-canvas, var(--bg0));
  }

  .settings-page--mobile .settings-main {
    border: none;
    border-radius: 0;
    box-shadow: none;
    padding: 16px 14px 24px;
  }
  .settings-page--mobile .settings-header { margin-bottom: 14px; }
  .settings-page--mobile .settings-header h1 { font-size: 20px; letter-spacing: -0.02em; }
  .settings-page--mobile .settings-header p, .settings-page--mobile .detail-title-row p { font-size: 12px; }

  .settings-page--mobile .model-settings-card {
    grid-template-columns: minmax(0, 1fr);
    min-height: 0;
    max-width: none;
  }
  .settings-page--mobile .provider-list { border-right: 0; border-bottom: 0; padding: 12px 12px 14px; }
  .settings-page--mobile .provider-detail { padding: 18px 16px 22px; overflow-y: visible; }
  .settings-page--mobile .detail-title-row { flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }
  .settings-page--mobile .mobile-detail-back { display: inline-flex; }

  .settings-page--mobile .perm-settings-card { padding: 6px 16px 20px; }
  .settings-page--mobile .plugin-nav-card :deep(.provider-detail) { padding: 18px 16px 22px; }
  .settings-page--mobile .whitelist-head { align-items: flex-start; flex-direction: column; }
  .settings-page--mobile .wl-form { align-items: stretch; flex-direction: column; }
  .settings-page--mobile .wl-form select { flex-basis: auto; }
  .settings-page--mobile .appearance-settings-card {
    max-width: none;
    padding: 0;
    border: 0;
    border-radius: 0;
    background: transparent;
  }
}
</style>
