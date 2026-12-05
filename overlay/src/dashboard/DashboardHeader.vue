<script setup>
import { t } from '../i18n/index.js';

// Dashboard header: engine state, tabs, session, period, strategies, notices, and window.
import { onMounted, ref } from 'vue';
import { BanknotesIcon, Cog6ToothIcon, MinusIcon, Square2StackIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import CaptureStatus from '../components/CaptureStatus.vue';
import LeagueChip from './LeagueChip.vue';
import NoticesButton from './NoticesButton.vue';
import OverlayToggle from './OverlayToggle.vue';
import ReadingRecordStatus from './ReadingRecordStatus.vue';
import ViewTabs from './ViewTabs.vue';
import { useOverlayVisibility } from '../useOverlayVisibility.js';
import { ranges, SHORT_RANGES } from './dashboardRanges.js';
import { sessionName } from './sessions.js';

defineProps({
  live: { type: Object, required: true },
  statusText: { type: String, required: true },
  captureStale: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
  showSettings: { type: Boolean, default: false },
  captureHealth: { type: Object, default: null },
  otherSessions: { type: Array, default: () => [] },
});
const view = defineModel('view', { type: String, required: true });
const session = defineModel('session', { required: true });
const range = defineModel('range', { type: String, required: true });
const emit = defineEmits(['costs', 'settings', 'league', 'open-run', 'gear']);
const api = window.truediv;
const overlayVisible = useOverlayVisibility(api);
const gearButton = ref(null);
// Focus returns to the gear button when Settings closes.
onMounted(() => emit('gear', gearButton.value));
const winButton = 'w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10 transition-colors';
</script>

<template>
  <header
    class="drag grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 pl-4 pr-2 py-1.5 border-b border-white/[0.06] shrink-0 min-[1440px]:grid-cols-[auto_minmax(0,1fr)_auto] min-[1440px]:h-12 min-[1440px]:py-0"
  >
    <div class="col-start-1 row-start-1 flex items-center gap-2 min-w-0">
      <img v-if="live.divine_icon" :src="live.divine_icon" alt="" class="w-[18px] h-[18px] object-contain translate-y-px shrink-0" />
      <span class="shrink-0 text-[14px] font-semibold tracking-wide text-slate-100">TrueDiv</span>
      <span
        class="ml-1 mr-2 shrink-0 flex items-center gap-2 pl-2 pr-3 py-1 whitespace-nowrap rounded-full bg-white/[0.05] ring-1 ring-white/10 text-[11px] text-slate-300"
        :title="statusText"
      >
        <span
          :class="['w-1.5 h-1.5 rounded-full', live.location === 'map' ? 'bg-emerald-400 animate-pulse' : live.alive ? 'bg-sky-400' : 'bg-slate-500']"
        ></span>
        <span>{{ statusText }}</span>
      </span>
      <ReadingRecordStatus :live="live" />
      <CaptureStatus class="no-drag ml-1 max-w-[220px] text-[11px] max-[1100px]:hidden" :capture="live.capture" :stale="captureStale" variant="chip" />
    </div>
    <div
      class="no-drag col-start-1 col-span-2 row-start-2 flex items-center gap-2 min-w-0 overflow-x-auto px-1 py-0.5 min-[1440px]:col-start-2 min-[1440px]:col-span-1 min-[1440px]:row-start-1 min-[1440px]:justify-center-safe"
    >
      <ViewTabs v-model:view="view" class="shrink-0" />
      <label v-if="live.session_info" class="sr-only" for="session-picker">{{ t('dashboard.dashboardHeader.displayedSession') }}</label>
      <select
        v-if="live.session_info"
        id="session-picker"
        data-guide="session"
        v-model="session"
        class="h-9 shrink-0 max-w-[200px] max-[1100px]:max-w-[140px] truncate rounded-lg bg-black/30 ring-1 ring-white/[0.06] px-2 text-[13px] text-slate-200"
        :title="t('dashboard.dashboardHeader.displayedSessionPlayPeriodStrategy')"
      >
        <option value="active">{{ t('dashboard.dashboardHeader.active', { name: sessionName(live.session_info) }) }}</option>
        <option v-for="s in otherSessions" :key="s.id" :value="s.id">{{ sessionName(s) }}</option>
        <option value="all">{{ t('dashboard.dashboardHeader.allSessions') }}</option>
      </select>
      <nav class="flex shrink-0 items-center h-9 rounded-lg bg-black/30 p-1 ring-1 ring-white/[0.06]" :aria-label="t('dashboard.dashboardHeader.period')">
        <button
          v-for="[key, label] in ranges()"
          :key="key"
          :aria-pressed="range === key"
          :class="[
            'h-7 px-3 max-[1099px]:px-2 whitespace-nowrap rounded-md text-[13px] transition-colors',
            range === key ? 'bg-white/10 text-slate-100' : 'text-slate-300 hover:text-slate-200',
          ]"
          :title="compact && SHORT_RANGES[key] ? label : undefined"
          :aria-label="compact && SHORT_RANGES[key] ? label : undefined"
          @click="range = key"
        >
          {{ compact ? SHORT_RANGES[key] || label : label }}
        </button>
      </nav>
    </div>
    <div class="no-drag col-start-2 row-start-1 flex items-center gap-1 min-[1440px]:col-start-3">
      <button
        class="h-9 pl-2 pr-3 mr-1 rounded-md flex shrink-0 items-center gap-2 whitespace-nowrap text-[13px] text-slate-300 hover:text-white hover:bg-white/10"
        :title="t('dashboard.dashboardHeader.strategiesEntryCosts')"
        data-guide="strategies"
        @click="emit('costs')"
      >
        <BanknotesIcon class="w-4 h-4 shrink-0" />{{ t('dashboard.dashboardHeader.strategies') }}
      </button>
      <LeagueChip :button-class="winButton" :league="live.league" @open="emit('league')" />
      <OverlayToggle :visible="overlayVisible" @toggle="api.setOverlayVisible($event)" />
      <NoticesButton
        :button-class="winButton"
        :notices="live.notices"
        :health="captureHealth"
        :session-id="live.session_info?.id ?? null"
        @request-health="api.command('capture_health', {})"
        @open-run="(run, action) => emit('open-run', run, action)"
        @dismiss="api.command('notice_dismiss', { id: $event })"
      />
      <button
        ref="gearButton"
        :class="[winButton, 'mr-1', showSettings && 'text-white bg-white/10']"
        :title="t('settings.title')"
        :aria-label="t('settings.title')"
        data-guide="settings"
        @click="emit('settings')"
      >
        <Cog6ToothIcon class="w-[18px] h-[18px]" />
      </button>
      <button
        :class="winButton"
        :title="t('dashboard.dashboardCloseDialog.minimize')"
        :aria-label="t('dashboard.dashboardCloseDialog.minimize')"
        @click="api.minimize()"
      >
        <MinusIcon class="w-4 h-4" />
      </button>
      <button
        :class="winButton"
        :title="t('dashboard.dashboardHeader.maximize')"
        :aria-label="t('dashboard.dashboardHeader.maximize')"
        @click="api.toggleMaximize()"
      >
        <Square2StackIcon class="w-4 h-4" />
      </button>
      <button
        :class="[winButton, 'hover:!bg-rose-500/30 hover:!text-rose-200']"
        :title="t('dashboard.dashboardHeader.closeMinimize')"
        :aria-label="t('dashboard.dashboardHeader.closeMinimize')"
        @click="api.close()"
      >
        <XMarkIcon class="w-4 h-4" />
      </button>
    </div>
  </header>
</template>

<style scoped>
.drag {
  -webkit-app-region: drag;
}
.no-drag {
  -webkit-app-region: no-drag;
}
</style>
