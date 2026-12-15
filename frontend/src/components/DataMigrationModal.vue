<template>
  <div
    v-if="modal.open"
    class="modal-mask show"
    data-test="data-migration-modal"
    @click.self="onBackdropClick"
  >
    <div class="modal mig-modal">
      <div class="modal-head">
        <div class="mh-ico">
          <AppIcon :name="headIcon" :size="18" />
        </div>
        <div class="head-text">
          <h3>{{ headTitle }}</h3>
          <p>{{ headSub }}</p>
        </div>
        <button
          type="button"
          class="close-btn"
          title="关闭"
          data-test="migration-modal-close"
          @click="store.closeMigrationModal()"
        >
          <AppIcon name="x" :size="16" />
        </button>
      </div>

      <div class="modal-body">
        <p v-if="modal.error" class="mig-alert error" data-test="migration-modal-error">
          <AppIcon name="triangle-alert" :size="14" />
          <span>{{ modal.error }}</span>
        </p>
        <p v-if="modal.resultMsg" class="mig-alert success" data-test="migration-modal-result">
          <AppIcon name="check-circle" :size="14" />
          <span>{{ modal.resultMsg }}</span>
        </p>

        <!-- 1. 预检确认 -->
        <template v-if="modal.mode === 'preflight'">
          <div v-if="!preflight || preflight.status === 'checking'" class="mig-checking" data-test="migration-preflight-checking">
            <AppIcon name="loader" :size="16" class="spin" />
            <span>正在检查数据…</span>
          </div>
          <template v-else>
            <p class="mig-confirm-lead">
              迁移期间会暂停新任务。完成后星瑶会重启，验证成功才会清理已迁移的旧文件。
            </p>
            <div class="mig-kv-box">
              <div class="kv-row">
                <span class="kv-k">当前目录</span>
                <span class="kv-v mono" :title="preflight.current_dir">{{ preflight.current_dir }}</span>
              </div>
              <div class="kv-row">
                <span class="kv-k">目标目录</span>
                <span class="kv-v mono" :title="preflight.target_dir">{{ preflight.target_dir }}</span>
              </div>
              <div class="kv-row">
                <span class="kv-k">预计数据量</span>
                <span class="kv-v">{{ formatBytes(preflight.total_bytes || 0) }}（{{ preflight.file_count || 0 }} 个文件，{{ preflight.db_count || 0 }} 个数据库）</span>
              </div>
              <div class="kv-row">
                <span class="kv-k">空间需求</span>
                <span class="kv-v">需约 {{ formatBytes(preflight.required_bytes || 0) }} · 当前可用 {{ formatBytes(preflight.free_bytes || 0) }}</span>
              </div>
            </div>
            <div v-if="preflight.paused_features?.length" class="mig-note-box">
              <div class="note-title">迁移期间将暂时暂停</div>
              <ul>
                <li v-for="item in preflight.paused_features" :key="item">{{ item }}</li>
              </ul>
              <p v-if="preflight.cleanup_scope" class="note-sub">{{ preflight.cleanup_scope }}</p>
            </div>
            <div v-if="preflight.blocking_reasons?.length" class="mig-blockers" data-test="migration-preflight-blockers">
              <div class="blocker-title">暂不可开始迁移的原因</div>
              <ul>
                <li v-for="reason in preflight.blocking_reasons" :key="reason">{{ reason }}</li>
              </ul>
            </div>
          </template>
        </template>

        <!-- 2. 迁移进度 -->
        <template v-else-if="modal.mode === 'progress'">
          <div class="mig-progress-box" data-test="migration-progress-box">
            <div class="prog-head">
              <span>{{ modal.progress?.label || '正在准备迁移…' }}</span>
              <span v-if="typeof modal.progress?.percent === 'number'" class="mono">{{ modal.progress.percent }}%</span>
            </div>
            <div class="prog-bar-bg">
              <div
                class="prog-bar-fill"
                :class="{ indeterminate: typeof modal.progress?.percent !== 'number' }"
                :style="typeof modal.progress?.percent === 'number' ? { width: `${Math.max(0, Math.min(100, modal.progress.percent))}%` } : undefined"
              />
            </div>
            <p class="prog-sub">
              {{ modal.progress?.cancellable === false ? '正在执行原子切换校验，此阶段暂不可取消。' : '如需中止，可在切换前点击取消，原数据将保持完整。' }}
            </p>
          </div>
        </template>

        <!-- 3. 检查旧目录残留 -->
        <template v-else-if="modal.mode === 'remnants'">
          <div v-if="modal.busy && !remnants" class="mig-checking" data-test="remnants-checking">
            <AppIcon name="loader" :size="16" class="spin" />
            <span>正在检查旧目录…</span>
          </div>
          <template v-else-if="remnants && remnants.ok">
            <div v-if="!remnants.legacy_exists" class="mig-empty-done" data-test="remnants-empty">
              <AppIcon name="check-circle" :size="18" />
              <span>旧目录已清理完成，当前仅使用新目录。</span>
            </div>
            <template v-else>
              <div class="rem-summary-grid" data-test="remnants-summary">
                <div class="rem-stat"><b>{{ remnants.summary?.missing_count || 0 }}</b><span>缺失可补齐</span></div>
                <div class="rem-stat"><b>{{ remnants.summary?.identical_count || 0 }}</b><span>完全相同</span></div>
                <div class="rem-stat"><b>{{ remnants.summary?.conflict_count || 0 }}</b><span>同名冲突保留</span></div>
                <div class="rem-stat"><b>{{ remnants.summary?.legacy_db_count || 0 }}</b><span>旧数据库（受保护）</span></div>
                <div class="rem-stat"><b>{{ remnants.summary?.cache_group_count || 0 }}</b><span>运行缓存组</span></div>
                <div class="rem-stat"><b>{{ remnants.summary?.unknown_top_count || 0 }}</b><span>未知项（含 {{ remnants.summary?.unknown_file_count || 0 }} 文件）</span></div>
              </div>

              <p v-if="(remnants.summary?.legacy_db_count || 0) > 0" class="mig-alert info">
                <AppIcon name="info" :size="14" />
                <span>新目录已有正式数据库，不会用旧数据库覆盖或自动合并；仅对缺失的普通文件提供补齐。</span>
              </p>

              <details v-if="hasAnyRemnantPreview" class="rem-details">
                <summary>查看脱敏清单摘要</summary>
                <div class="rem-list-wrap">
                  <div v-if="remnants.items?.missing?.length" class="rem-group">
                    <div class="rem-group-title">缺失可补齐</div>
                    <ul><li v-for="p in remnants.items.missing" :key="p" class="mono">{{ p }}</li></ul>
                  </div>
                  <div v-if="remnants.items?.conflicts?.length" class="rem-group">
                    <div class="rem-group-title">同名不同内容（保留双方）</div>
                    <ul><li v-for="c in remnants.items.conflicts" :key="c.rel" class="mono">{{ c.rel }}（{{ c.reason }}）</li></ul>
                  </div>
                  <div v-if="remnants.items?.unknown?.length" class="rem-group">
                    <div class="rem-group-title">未识别项目</div>
                    <ul><li v-for="u in remnants.items.unknown" :key="u.rel" class="mono">{{ u.rel }}（{{ u.file_count }} 个文件）</li></ul>
                  </div>
                  <div v-if="remnants.items?.in_use?.length" class="rem-group">
                    <div class="rem-group-title">仍被占用</div>
                    <ul><li v-for="b in remnants.items.in_use" :key="b.rel" class="mono">{{ b.rel }}（{{ b.reason }}）</li></ul>
                  </div>
                </div>
              </details>

              <div class="rem-options">
                <label><input v-model="remOpts.copy_missing" type="checkbox" /> 补齐缺失的已知文件（不覆盖已有文件）</label>
                <label><input v-model="remOpts.clean_identical" type="checkbox" /> 清理经 SHA-256 核验与新目录完全相同的旧文件</label>
                <label><input v-model="remOpts.clean_caches" type="checkbox" /> 清理旧运行缓存与日志组</label>
                <label><input v-model="remOpts.preserve_unknown" type="checkbox" /> 将未知个人文件转存至新目录 legacy_preserved/ 后清理旧件</label>
              </div>
            </template>
          </template>
        </template>

        <!-- 4. 双目录冲突选择 -->
        <template v-else-if="modal.mode === 'conflict'">
          <p class="mig-confirm-lead">
            检测到旧目录（.ycode）与新目录（.xingyaocode）均存在独立业务数据。系统已保留两份目录，不会自动合并或删除。请确认下次启动要使用的目录：
          </p>
          <div class="mig-kv-box">
            <div class="kv-row"><span class="kv-k">旧目录</span><span class="kv-v mono">{{ status?.legacy_dir }}</span></div>
            <div class="kv-row"><span class="kv-k">新目录</span><span class="kv-v mono">{{ status?.target_dir }}</span></div>
          </div>
        </template>

        <!-- 5. 异常恢复 -->
        <template v-else-if="modal.mode === 'recovery'">
          <p class="mig-confirm-lead">
            {{ status?.detail || status?.notice || '检测到未完成或异常的数据迁移记录，请在安全核验后执行恢复。' }}
          </p>
        </template>
      </div>

      <div class="modal-foot">
        <template v-if="modal.mode === 'preflight'">
          <button
            type="button"
            class="btn"
            data-test="migration-preflight-cancel"
            @click="store.cancelMigrationPreflight()"
          >
            取消
          </button>
          <button
            v-if="preflight && preflight.status === 'blocked'"
            type="button"
            class="btn"
            data-test="migration-preflight-retry"
            @click="store.openMigrationPreflight()"
          >
            稍后重试
          </button>
          <button
            type="button"
            class="btn primary"
            data-test="migration-preflight-confirm"
            :disabled="modal.busy || !preflight || !preflight.can_start"
            @click="store.confirmStartDataMigration()"
          >
            开始迁移
          </button>
        </template>

        <template v-else-if="modal.mode === 'progress'">
          <button
            v-if="modal.progress?.in_progress"
            type="button"
            class="btn danger"
            data-test="migration-progress-cancel"
            :disabled="modal.progress?.cancellable === false"
            @click="store.cancelDataMigration()"
          >
            取消迁移
          </button>
          <button type="button" class="btn" @click="store.closeMigrationModal()">关闭</button>
        </template>

        <template v-else-if="modal.mode === 'remnants'">
          <button type="button" class="btn" data-test="remnants-close" @click="store.closeMigrationModal()">关闭</button>
          <button
            v-if="remnants?.ok && remnants?.legacy_exists && remnants?.plan_id"
            type="button"
            class="btn primary"
            data-test="remnants-apply"
            :disabled="modal.busy"
            @click="store.applyLegacyRemnantsPlan(remOpts)"
          >
            执行处理
          </button>
        </template>

        <template v-else-if="modal.mode === 'conflict'">
          <button type="button" class="btn" @click="store.closeMigrationModal()">取消</button>
          <button
            type="button"
            class="btn"
            data-test="conflict-choose-legacy"
            :disabled="modal.busy"
            @click="store.resolveDualDirConflict('legacy')"
          >
            继续用旧目录
          </button>
          <button
            type="button"
            class="btn primary"
            data-test="conflict-choose-new"
            :disabled="modal.busy"
            @click="store.resolveDualDirConflict('new')"
          >
            使用新目录
          </button>
        </template>

        <template v-else-if="modal.mode === 'recovery'">
          <button type="button" class="btn" @click="store.closeMigrationModal()">取消</button>
          <button
            type="button"
            class="btn primary"
            data-test="recovery-run"
            :disabled="modal.busy"
            @click="store.recoverInterruptedMigration()"
          >
            安全恢复
          </button>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive } from 'vue';
import { useAppStore } from '../stores/appStore';
import AppIcon from './AppIcon.vue';

const store = useAppStore();
const modal = computed(() => store.migrationModal);
const preflight = computed(() => modal.value.preflight);
const remnants = computed(() => modal.value.remnants);
const status = computed(() => store.dataMigrationStatus);

const remOpts = reactive({
  copy_missing: true,
  clean_identical: true,
  clean_caches: false,
  preserve_unknown: false,
});

const headIcon = computed(() => {
  if (modal.value.mode === 'conflict' || modal.value.mode === 'recovery') return 'triangle-alert';
  if (modal.value.mode === 'remnants') return 'shield';
  return 'folder';
});

const headTitle = computed(() => {
  switch (modal.value.mode) {
    case 'progress':
      return '正在迁移用户数据';
    case 'remnants':
      return '检查旧目录残留';
    case 'conflict':
      return '核对并选择数据目录';
    case 'recovery':
      return '恢复未完成的数据迁移';
    default:
      return '迁移星瑶数据目录';
  }
});

const headSub = computed(() => {
  switch (modal.value.mode) {
    case 'remnants':
      return '只补齐缺失的普通文件并清理已核验项，绝不覆盖新目录正式数据库。';
    case 'conflict':
      return '两侧数据均已安全保留，不会自动覆盖。';
    default:
      return '从 ~/.ycode 迁移至 ~/.xingyaocode，保留历史会话、设置与凭据。';
  }
});

const hasAnyRemnantPreview = computed(() => {
  const it = remnants.value?.items;
  if (!it) return false;
  return Boolean(
    it.missing?.length ||
    it.conflicts?.length ||
    it.unknown?.length ||
    it.in_use?.length
  );
});

function formatBytes(bytes: number): string {
  const n = Math.max(0, Number(bytes) || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function onBackdropClick() {
  if (modal.value.mode === 'progress' && modal.value.progress?.in_progress) return;
  store.closeMigrationModal();
}
</script>

<style scoped>
.modal-mask {
  position: fixed;
  inset: 0;
  padding: 16px;
  background: var(--xy-modal-mask, rgba(0, 0, 0, 0.36));
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 5450;
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}

.mig-modal {
  width: 540px;
  max-width: calc(100vw - 24px);
  max-height: calc(100vh - 32px);
  display: flex;
  flex-direction: column;
  background: var(--xy-card, var(--bg1));
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 16px;
  box-shadow: var(--xy-shadow-pop, 0 16px 40px rgba(0, 0, 0, 0.35));
  overflow: hidden;
}

.modal-head {
  padding: 18px 20px 12px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.mh-ico {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--xy-accent-soft, var(--accent-soft));
  color: var(--xy-accent, var(--accent));
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.head-text {
  flex: 1;
  min-width: 0;
}

.head-text h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.head-text p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--text-faint);
}

.close-btn {
  border: 0;
  background: transparent;
  color: var(--text-faint);
  padding: 4px;
  border-radius: 6px;
  cursor: pointer;
}

.close-btn:hover {
  background: var(--bg3);
  color: var(--text);
}

.modal-body {
  padding: 4px 20px 18px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 13px;
}

.mig-confirm-lead {
  margin: 0;
  line-height: 1.55;
  color: var(--text);
}

.mig-checking {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 18px 12px;
  color: var(--text-dim);
}

.spin {
  animation: mig-spin 1s linear infinite;
}

@keyframes mig-spin {
  to {
    transform: rotate(360deg);
  }
}

.mig-kv-box {
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kv-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
}

.kv-k {
  color: var(--text-faint);
  flex-shrink: 0;
}

.kv-v {
  color: var(--text);
  text-align: right;
  word-break: break-all;
}

.mig-note-box,
.mig-blockers {
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 12.5px;
}

.mig-note-box {
  border: 1px solid var(--border);
  background: var(--bg2);
}

.mig-blockers {
  border: 1px solid color-mix(in srgb, var(--red, #ef4444) 35%, transparent);
  background: color-mix(in srgb, var(--red, #ef4444) 8%, transparent);
}

.note-title,
.blocker-title {
  font-weight: 600;
  margin-bottom: 4px;
}

.mig-note-box ul,
.mig-blockers ul {
  margin: 0;
  padding-left: 16px;
}

.note-sub {
  margin: 8px 0 0;
  color: var(--text-faint);
}

.mig-alert {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  padding: 9px 11px;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.5;
}

.mig-alert.error {
  border: 1px solid color-mix(in srgb, var(--red, #ef4444) 35%, transparent);
  background: color-mix(in srgb, var(--red, #ef4444) 10%, transparent);
  color: var(--red, #ef4444);
}

.mig-alert.success {
  border: 1px solid color-mix(in srgb, var(--green, #22c55e) 35%, transparent);
  background: color-mix(in srgb, var(--green, #22c55e) 10%, transparent);
  color: var(--green, #22c55e);
}

.mig-alert.info {
  border: 1px solid var(--border);
  background: var(--bg2);
  color: var(--text-dim);
}

.mig-progress-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 0;
}

.prog-head {
  display: flex;
  justify-content: space-between;
  font-size: 12.5px;
}

.prog-bar-bg {
  height: 8px;
  border-radius: 999px;
  background: var(--bg3);
  overflow: hidden;
}

.prog-bar-fill {
  height: 100%;
  background: var(--accent);
  transition: width 0.2s ease;
}

.prog-bar-fill.indeterminate {
  width: 40%;
  animation: mig-indet 1.2s ease-in-out infinite;
}

@keyframes mig-indet {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(300%); }
}

.prog-sub {
  margin: 0;
  font-size: 12px;
  color: var(--text-faint);
}

.mig-empty-done {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px;
  border-radius: 10px;
  background: var(--bg2);
  color: var(--green, #22c55e);
}

.rem-summary-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.rem-stat {
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--bg2);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rem-stat b {
  font-size: 15px;
}

.rem-stat span {
  font-size: 11.5px;
  color: var(--text-faint);
}

.rem-details {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 8px 10px;
  background: var(--bg2);
}

.rem-details summary {
  cursor: pointer;
  font-size: 12.5px;
  color: var(--text-dim);
}

.rem-list-wrap {
  margin-top: 8px;
  max-height: 140px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.rem-group-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-faint);
  margin-bottom: 2px;
}

.rem-group ul {
  margin: 0;
  padding-left: 16px;
  font-size: 11.5px;
}

.rem-options {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.rem-options label {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}

.modal-foot {
  padding: 12px 20px 16px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.btn {
  height: 34px;
  padding: 0 14px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--bg2);
  color: var(--text);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}

.btn:hover:not(:disabled) {
  background: var(--bg3);
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn.primary {
  border-color: var(--accent);
  background: var(--accent);
  color: #fff;
}

.btn.danger {
  border-color: var(--red, #ef4444);
  color: var(--red, #ef4444);
}

@media (max-width: 620px) {
  .rem-summary-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .kv-row {
    flex-direction: column;
    gap: 2px;
  }
  .kv-v {
    text-align: left;
  }
}
</style>
