<script setup>
import { inject } from 'vue';
import { date } from '../format.js';
import { t } from '../i18n/index.js';
import { DATABASE_RECOVERY } from './useDatabaseRecovery.js';
import { pill } from './ui.js';

const recovery = inject(DATABASE_RECOVERY, null);
const titles = {
  corrupt: 'dashboard.recovery.corrupt',
  newer: 'dashboard.recovery.newer',
  missing: 'dashboard.recovery.missing',
  empty: 'dashboard.recovery.empty',
};
</script>

<template>
  <p v-if="recovery?.problem.value?.kind === 'backup_integrity'" role="alert" class="text-[12px]">
    {{ t('engine.recovery.migration_backup_invalid') }}
  </p>
  <p v-else-if="recovery?.problem.value && recovery.failure.value === 'engine.recovery.healthy'" role="alert" class="text-[12px]">
    {{ t('engine.recovery.healthy') }}
  </p>
  <section v-else-if="recovery?.problem.value" class="flex flex-col gap-2 text-[12px]">
    <p role="alert">{{ t(titles[recovery.problem.value.kind]) }}</p>
    <div class="flex flex-wrap items-center gap-2">
      <button v-if="recovery.problem.value.kind === 'newer'" type="button" :class="pill(true)" @click="recovery.openRelease">
        {{ t('dashboard.recovery.getLatest') }}
      </button>
      <button
        v-if="recovery.problem.value.backups.length"
        type="button"
        :class="pill(recovery.problem.value.kind !== 'newer')"
        :disabled="!!recovery.busy.value"
        @click="recovery.run('restore')"
      >
        {{ t(recovery.busy.value === 'restore' ? 'dashboard.backupsSection.restoring' : 'dashboard.recovery.restoreLatest') }}
      </button>
      <button type="button" :class="pill(false)" :disabled="!!recovery.busy.value" @click="recovery.run('new-db')">
        {{ t(recovery.busy.value === 'new-db' ? 'dashboard.recovery.working' : 'dashboard.recovery.startEmpty') }}
      </button>
    </div>
    <p v-if="recovery.failure.value" role="alert">{{ t(recovery.failure.value) }}</p>
    <details v-if="recovery.problem.value.backups.length">
      <summary class="cursor-pointer">{{ t('dashboard.recovery.compatibleBackups') }}</summary>
      <ul class="mt-1 max-h-32 overflow-y-auto">
        <li v-for="backup in recovery.problem.value.backups" :key="backup.name">
          <time :datetime="backup.at">{{ date(backup.at, { dateStyle: 'medium', timeStyle: 'short' }) }}</time>
          <span class="ml-2 break-all opacity-75">{{ backup.name }}</span>
        </li>
      </ul>
    </details>
    <p v-else>{{ t('dashboard.recovery.noCompatibleBackups') }}</p>
    <details v-if="recovery.detail.value">
      <summary class="cursor-pointer">{{ t('dashboard.recovery.terminal') }}</summary>
      <p class="mt-1 whitespace-pre-wrap break-words select-text">{{ recovery.detail.value }}</p>
    </details>
  </section>
</template>
