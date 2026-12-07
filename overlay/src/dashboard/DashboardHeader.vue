<script setup>
import { t } from '../i18n/index.js';

// Dashboard header: engine state, tabs, session, period, strategies, notices, and window.
import { computed, onMounted, ref } from 'vue';
import { ChevronDownIcon } from '@heroicons/vue/16/solid';
import { BanknotesIcon, Cog6ToothIcon, MinusIcon, Square2StackIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import CaptureStatus from '../components/CaptureStatus.vue';
import LeagueChip from './LeagueChip.vue';
import NoticesButton from './NoticesButton.vue';
import OverlayToggle from './OverlayToggle.vue';
import ReadingRecordStatus from './ReadingRecordStatus.vue';
import ViewTabs from './ViewTabs.vue';
import { useOverlayVisibility } from '../useOverlayVisibility.js';
import { ranges } from './dashboardRanges.js';
import { sessionName } from './sessions.js';

const props = defineProps({
  live: { type: Object, required: true },
  statusText: { type: String, required: true },
  captureStale: { type: Boolean, default: false },
  showSettings: { type: Boolean, default: false },
  captureHealth: { type: Object, default: null },
  otherSessions: { type: Array, default: () => [] },
});
const view = defineModel('view', { type: String, required: true });
const session = defineModel('session', { required: true });
const range = defineModel('range', { type: String, required: true });
const displayedSessionName = computed(() => {
  const record = session.value === 'active' ? props.live.session_info : props.otherSessions.find(({ id }) => id === session.value);
  return record ? sessionName(record) : '';
});
const periods = computed(ranges);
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
    class="drag grid h-12 shrink-0 grid-cols-[fit-content(10rem)_minmax(0,1fr)_auto] items-center gap-x-2 border-b border-white/[0.06] pl-3 pr-2 min-[1100px]:grid-cols-[fit-content(13rem)_minmax(0,1fr)_auto] min-[1280px]:grid-cols-[fit-content(17rem)_minmax(0,1fr)_auto] min-[1440px]:grid-cols-[fit-content(20rem)_minmax(0,1fr)_auto]"
  >
    <div class="flex min-w-0 items-center gap-1 min-[1100px]:gap-2">
      <img v-if="live.divine_icon" :src="live.divine_icon" alt="" class="w-[18px] h-[18px] object-contain translate-y-px shrink-0" />
      <span class="shrink-0 text-[14px] font-semibold tracking-wide text-slate-100">TrueDiv</span>
      <span
        class="flex min-w-0 items-center gap-1 rounded-full bg-white/[0.05] px-1.5 py-1 text-[11px] text-slate-300 ring-1 ring-white/10 min-[1100px]:gap-1.5 min-[1100px]:px-2"
        :title="statusText"
      >
        <span
          :class="['size-1.5 shrink-0 rounded-full', live.location === 'map' ? 'bg-emerald-400 animate-pulse' : live.alive ? 'bg-sky-400' : 'bg-slate-500']"
        ></span>
        <span class="truncate">{{ statusText }}</span>
      </span>
      <ReadingRecordStatus :live="live" class="flex-nowrap!" />
      <CaptureStatus class="no-drag ml-1 max-w-[220px] text-[11px] max-[1100px]:hidden" :capture="live.capture" :stale="captureStale" variant="chip" />
    </div>
    <div class="no-drag @container min-w-0">
      <div class="flex min-w-0 items-center justify-center gap-1.5 min-[960px]:gap-2">
        <ViewTabs v-model:view="view" class="shrink-0" />
        <div v-if="live.session_info" class="relative w-52" :class="session === 'all' ? 'min-w-max' : 'min-w-0'">
          <label class="sr-only" for="session-picker">{{ t('dashboard.dashboardHeader.displayedSession') }}</label>
          <select
            id="session-picker"
            data-guide="session"
            v-model="session"
            class="peer absolute inset-0 z-10 size-full cursor-pointer opacity-0"
            :title="
              session === 'all'
                ? t('dashboard.dashboardHeader.allSessions')
                : displayedSessionName || t('dashboard.dashboardHeader.displayedSessionPlayPeriodStrategy')
            "
          >
            <option value="active">{{ sessionName(live.session_info) }} · {{ t('dashboard.dashboardHeader.active') }}</option>
            <option v-for="s in otherSessions" :key="s.id" :value="s.id">{{ sessionName(s) }}</option>
            <option value="all">{{ t('dashboard.dashboardHeader.allSessions') }}</option>
          </select>
          <!-- Keep the native menu and focus behavior. Only the session name can be shortened on the closed control. -->
          <span
            aria-hidden="true"
            class="flex h-9 items-center gap-1.5 rounded-lg bg-black/30 px-2 text-[13px] text-slate-200 ring-1 ring-white/[0.06] peer-focus-visible:outline-2 peer-focus-visible:outline-gold"
          >
            <span v-if="session === 'all'" class="whitespace-nowrap">{{ t('dashboard.dashboardHeader.allSessions') }}</span>
            <template v-else>
              <span class="min-w-4 truncate">{{ displayedSessionName }}</span>
              <span v-if="session === 'active'" class="shrink-0 whitespace-nowrap text-slate-300">· {{ t('dashboard.dashboardHeader.active') }}</span>
            </template>
            <ChevronDownIcon class="ml-auto size-3.5 shrink-0" />
          </span>
        </div>
        <label class="sr-only @min-[38rem]:hidden" for="period-picker">{{ t('dashboard.dashboardHeader.period') }}</label>
        <select
          id="period-picker"
          v-model="range"
          class="h-9 shrink-0 rounded-lg bg-black/30 px-2 text-[13px] text-slate-200 ring-1 ring-white/[0.06] @min-[38rem]:hidden"
          :title="t('dashboard.dashboardHeader.period')"
        >
          <option v-for="[key, label] in periods" :key="key" :value="key">{{ label }}</option>
        </select>
        <nav
          class="hidden h-9 shrink-0 items-center rounded-lg bg-black/30 p-1 ring-1 ring-white/[0.06] @min-[38rem]:flex"
          :aria-label="t('dashboard.dashboardHeader.period')"
        >
          <button
            v-for="[key, label] in periods"
            :key="key"
            :aria-pressed="range === key"
            :class="[
              'h-7 whitespace-nowrap rounded-md px-3 text-[13px] transition-colors',
              range === key ? 'bg-white/10 text-slate-100' : 'text-slate-300 hover:text-slate-200',
            ]"
            @click="range = key"
          >
            {{ label }}
          </button>
        </nav>
      </div>
    </div>
    <div class="no-drag flex items-center gap-0.5 min-[960px]:gap-1">
      <button
        class="mr-1 flex h-9 shrink-0 items-center gap-2 whitespace-nowrap rounded-md pl-2 pr-3 text-[13px] text-slate-300 hover:bg-white/10 hover:text-white max-[1280px]:w-8 max-[1280px]:justify-center max-[1280px]:p-0"
        :title="t('dashboard.dashboardHeader.strategiesEntryCosts')"
        data-guide="strategies"
        @click="emit('costs')"
      >
        <BanknotesIcon class="size-4 shrink-0" aria-hidden="true" />
        <span class="max-[1280px]:sr-only">{{ t('dashboard.dashboardHeader.strategies') }}</span>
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
