<script setup>
import { t } from '../i18n/index.js';

// App startup prompt: continue the previous session or start a new one from zero.
// Initial focus and Esc take the safe path (continue). Tab stays trapped in the dialog.
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue';
import LocalizedText from '../components/LocalizedText.vue';
import Uncertain from '../components/Uncertain.vue';
import { REASONS } from '../confidence.js';
import { signed } from '../format.js';
import { useDialog } from './dialog.js';
import { useSessionPrompt } from './useSessionPrompt.js';
import { sessionName } from './sessions.js';

const props = defineProps({
  // Previous session data from the engine.
  prompt: { type: Object, required: true },
  // Engine state (useEngineHealth). Without a responsive engine the dialog is not a dead end: the main button and Esc
  // exit without an answer, and "Try again" appears when the supervisor gives up (engineTexts.js, sessionPromptView).
  engine: { type: Object, required: true },
  restarting: Boolean,
});
const emit = defineEmits(['answer', 'retry', 'dismiss']);
// `remember`: "Don't ask again" checkbox. `view`: notice and buttons.
const { remember, view, proceed, startNew, release } = useSessionPrompt({ engine: () => props.engine, restarting: () => props.restarting, emit });
onBeforeUnmount(release);

const panel = ref(null);
const titleId = useId();
const textId = useId();
// Gave up with focus on a blocked button: move focus to the exit.
const retryButton = ref(null);
watch(
  () => props.engine.gaveUp,
  async (on) => {
    if (!on) return;
    await nextTick();
    retryButton.value?.focus();
  },
  { immediate: true },
);
useDialog(panel, { close: proceed });
const reason = computed(() => (props.prompt.unreadable > 0 ? REASONS.unreadable(props.prompt.unreadable) : ''));
const confidence = computed(() => ({ level: reason.value ? 'unknown' : props.prompt.profit_level }));
const question = computed(() =>
  t('dashboard.sessionPrompt.continueQuestion', {
    maps: t('common.count.maps', { count: props.prompt.maps }),
  }),
);
</script>

<template>
  <div class="modal absolute inset-0 z-[70] flex items-center justify-center p-6 bg-black/55">
    <div
      ref="panel"
      role="alertdialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      :aria-describedby="textId"
      class="modal-panel w-[440px] max-w-full flex flex-col gap-4 rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl p-5 text-[13px]"
    >
      <h2 :id="titleId" class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.sessionPrompt.previousSession') }}</h2>
      <p :id="textId" class="text-slate-300">
        <LocalizedText :message="question">
          <template #name
            ><strong class="text-slate-100">{{ sessionName(prompt) }}</strong></template
          >
          <template #profit>
            <LocalizedText :message="t('dashboard.sessionPrompt.div')">
              <template #value1>
                <Uncertain :confidence="confidence">{{ signed(prompt.profit_divine) }}</Uncertain>
              </template>
            </LocalizedText>
          </template>
          <template #unreadable>
            <template v-if="reason">{{ t('dashboard.sessionPrompt.unreadableDetail', { reason }) }}</template>
          </template>
        </LocalizedText>
      </p>
      <label class="flex items-center gap-2 text-slate-300 cursor-pointer select-none">
        <input v-model="remember" type="checkbox" class="accent-gold w-4 h-4" />
        {{ t('dashboard.sessionPrompt.donTAsk') }}
      </label>
      <span class="text-[12px] text-slate-300 -mt-2">{{ t('dashboard.sessionPrompt.changeLaterSettingsSessions') }}</span>
      <p :class="view.text ? 'text-[12px] text-amber-200 whitespace-pre-line break-words select-text' : 'sr-only'" role="status">
        {{ view.text }}
      </p>
      <div class="flex justify-end gap-2">
        <button
          v-if="view.retry"
          ref="retryButton"
          type="button"
          class="mr-auto h-8 px-3 rounded-md text-[13px] font-medium bg-amber-300/20 text-amber-50 hover:bg-amber-300/30 aria-disabled:opacity-50"
          :aria-disabled="view.retry.locked"
          @click="!view.retry.locked && emit('retry')"
        >
          {{ view.retry.label }}
        </button>
        <button
          class="h-8 px-3 rounded-md text-[13px] text-slate-200 bg-white/[0.06] ring-1 ring-white/10 hover:bg-white/10 aria-disabled:opacity-50"
          :aria-disabled="view.fresh.locked"
          @click="startNew()"
        >
          {{ view.fresh.label }}
        </button>
        <button
          data-autofocus
          class="h-8 px-3 rounded-md text-[13px] font-medium bg-gold/90 text-ink hover:bg-gold aria-disabled:opacity-50"
          :aria-disabled="view.proceed.locked"
          @click="proceed()"
        >
          {{ view.proceed.label }}
        </button>
      </div>
    </div>
  </div>
</template>
