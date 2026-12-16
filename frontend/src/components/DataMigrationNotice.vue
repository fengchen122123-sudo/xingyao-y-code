<template>
  <aside
    v-if="store.migrationReminder.visible"
    class="migration-notice"
    role="status"
    aria-live="polite"
    data-test="data-migration-notice"
  >
    <div class="mn-head">
      <div class="mn-icon">
        <AppIcon name="folder" :size="15" />
      </div>
      <div class="mn-title">可以迁移星瑶数据了</div>
      <button
        type="button"
        class="mn-close"
        title="关闭提醒"
        aria-label="关闭提醒"
        data-test="migration-notice-close"
        @click="store.dismissMigrationReminder('close')"
      >
        <AppIcon name="x" :size="14" />
      </button>
    </div>
    <p class="mn-body">
      星瑶现在使用 .ycode。迁移到 .xingyaocode 后，原来的会话和设置会保留。你也可以继续使用当前目录，稍后在「设置 → 系统设置 → 数据目录」迁移。
    </p>
    <div class="mn-actions">
      <button
        type="button"
        class="mn-btn primary"
        data-test="migration-notice-start"
        @click="store.openMigrationPreflight()"
      >
        立即迁移
      </button>
      <button
        type="button"
        class="mn-btn ghost"
        data-test="migration-notice-dismiss"
        @click="store.dismissMigrationReminder('dismiss_version')"
      >
        本版本不再提醒
      </button>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { useAppStore } from '../stores/appStore';
import AppIcon from './AppIcon.vue';

const store = useAppStore();
</script>

<style scoped>
.migration-notice {
  position: fixed;
  right: 18px;
  bottom: 38px;
  z-index: 4200;
  width: 392px;
  max-width: calc(100vw - 24px);
  padding: 14px 16px;
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 14px;
  background: var(--xy-card, var(--bg1));
  color: var(--text);
  box-shadow: var(--xy-shadow-pop, 0 12px 32px rgba(0, 0, 0, 0.28));
  pointer-events: auto;
  animation: mn-slide-in 0.2s cubic-bezier(0.16, 1, 0.3, 1);
}

@keyframes mn-slide-in {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

.mn-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.mn-icon {
  width: 24px;
  height: 24px;
  border-radius: 7px;
  display: grid;
  place-items: center;
  background: var(--xy-accent-soft, var(--accent-soft));
  color: var(--xy-accent, var(--accent));
  flex-shrink: 0;
}

.mn-title {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text);
}

.mn-close {
  width: 24px;
  height: 24px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-faint);
  cursor: pointer;
}

.mn-close:hover {
  background: var(--bg3);
  color: var(--text);
}

.mn-body {
  margin: 0 0 12px;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-dim);
}

.mn-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mn-btn {
  height: 30px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg2);
  color: var(--text);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.mn-btn:hover {
  background: var(--bg3);
}

.mn-btn.primary {
  border-color: var(--accent);
  background: var(--accent);
  color: #fff;
}

.mn-btn.primary:hover {
  filter: brightness(1.06);
}

.mn-btn.ghost {
  border-color: transparent;
  background: transparent;
  color: var(--text-faint);
}

.mn-btn.ghost:hover {
  background: var(--bg2);
  color: var(--text);
}

@media (max-width: 620px) {
  .migration-notice {
    left: 12px;
    right: 12px;
    bottom: 34px;
    width: auto;
    max-width: none;
  }
}
</style>
