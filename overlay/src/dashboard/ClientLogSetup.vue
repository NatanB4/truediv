<script setup>
import { t } from '../i18n/index.js';

// First-use Client.txt step: shown when automatic search failed to find the file (or it
// exists but is empty). Explains what it does, how to find it (Steam and GGG client), and offers
// to search again or pick the file. The response stays here. Only on success (the card disappears) does it go up to
// StartupCheck, which takes focus with it.
import { computed, nextTick, ref, useId } from 'vue';
import { clientLogNeed, installHint, useClientLog } from '../clientLog.js';

const emit = defineEmits(['note']);
const { status, busy, search, choose, recheck } = useClientLog();
const titleId = useId();
const need = computed(() => clientLogNeed(status.value));
const install = computed(() => installHint(status.value));
const result = ref(null); // { ok, message }
// With no clue where the game is, picking the file is the primary path. With a clue (game folder found
// or empty file), search or check again after opening the game.
const chooseFirst = computed(() => need.value === 'missing' && !install.value);
const retry = computed(() =>
  need.value === 'empty'
    ? { label: t('dashboard.clientLogSetup.check'), busyLabel: t('dashboard.clientLogSetup.checking'), call: recheck }
    : { label: t('dashboard.clientLogSetup.search'), busyLabel: t('dashboard.clientLogSetup.searching'), call: search },
);
// The primary action comes first (on screen and in Tab order).
const buttons = computed(() => {
  const list = [
    { id: 'retry', label: retry.value.label, call: retry.value.call, primary: !chooseFirst.value },
    { id: 'choose', label: t('dashboard.clientLogSetup.chooseFile'), call: choose, primary: chooseFirst.value },
  ];
  return chooseFirst.value ? list.reverse() : list;
});
const stillEmpty = () => t('dashboard.clientLogSetup.clientTxtStillEmptyOpenGame');
const nowReady = () => t('dashboard.clientLogSetup.clientTxtNowDataReAll');

// No `disabled` during the search: the button should retain keyboard focus (aria-disabled + guard here).
async function act(call) {
  if (busy.value) return;
  const wasEmpty = need.value === 'empty';
  result.value = null;
  const reply = await call();
  await nextTick();
  const message = reply.message || (wasEmpty ? (need.value ? stillEmpty() : nowReady()) : '');
  if (!message) return;
  if (!need.value) emit('note', message);
  else result.value = { ok: reply.ok ?? !need.value, message };
}

const primary = 'h-8 px-4 rounded-md bg-gold/90 text-ink font-semibold hover:bg-gold aria-disabled:opacity-50 aria-disabled:cursor-wait';
const secondary = 'h-8 px-4 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100 aria-disabled:opacity-50';
</script>

<template>
  <section
    v-if="need"
    class="rounded-lg bg-amber-400/[0.06] ring-1 ring-amber-300/20 p-4 flex flex-col gap-3 text-[12px] text-slate-300"
    :aria-labelledby="titleId"
  >
    <h2 :id="titleId" class="text-[14px] font-semibold text-slate-100">
      {{ need === 'empty' ? t('dashboard.clientLogSetup.clientTxtStillEmpty') : t('dashboard.clientLogSetup.whereClientTxt') }}
    </h2>
    <p>{{ t('dashboard.clientLogSetup.truedivReadsGameSClientTxt') }}</p>

    <template v-if="need === 'missing'">
      <p>{{ t('dashboard.clientLogSetup.weCouldnTFindFileUsual') }}</p>
      <div class="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-4">
        <div class="flex flex-col gap-1">
          <h3 class="font-semibold text-slate-100">Steam</h3>
          <ol class="list-decimal pl-4 flex flex-col gap-0.5">
            <li>{{ t('dashboard.clientLogSetup.libraryRightClick') }} <strong class="text-slate-100">Path of Exile 2</strong>.</li>
            <li>{{ t('dashboard.clientLogSetup.manageBrowseLocalFiles') }}</li>
            <li>
              {{ t('dashboard.clientLogSetup.openFolder') }} <strong class="text-slate-100">logs</strong
              >{{ t('dashboard.clientLogSetup.clickAddressBarCopyCtrlC') }}
            </li>
            <li>
              {{ t('dashboard.clientLogSetup.hereClick') }} <strong class="text-slate-100">{{ t('dashboard.clientLogSetup.chooseFile') }}</strong>{{
                t('dashboard.clientLogSetup.pasteAddressCtrlVChoose')
              }}
              <strong class="text-slate-100">Client.txt</strong>.
            </li>
          </ol>
        </div>
        <div class="flex flex-col gap-1">
          <h3 class="font-semibold text-slate-100">{{ t('dashboard.clientLogSetup.gggClient') }}</h3>
          <ol class="list-decimal pl-4 flex flex-col gap-0.5">
            <li>
              {{ t('dashboard.clientLogSetup.rightClickGameShortcutChoose') }}
              <strong class="text-slate-100">{{ t('dashboard.clientLogSetup.openFileLocation') }}</strong>.
            </li>
            <li>
              {{ t('dashboard.clientLogSetup.openFolder') }} <strong class="text-slate-100">logs</strong
              >{{ t('dashboard.clientLogSetup.clickAddressBarCopyCtrlC') }}
            </li>
            <li>
              {{ t('dashboard.clientLogSetup.hereClick') }} <strong class="text-slate-100">{{ t('dashboard.clientLogSetup.chooseFile') }}</strong>{{
                t('dashboard.clientLogSetup.pasteAddressCtrlVChoose')
              }}
              <strong class="text-slate-100">Client.txt</strong>.
            </li>
          </ol>
        </div>
      </div>
      <p>{{ t('dashboard.clientLogSetup.epicOrCustom') }}</p>
      <p v-if="install" class="text-amber-200">
        {{ t('dashboard.clientLogSetup.weFoundGame') }} <span class="break-all">{{ install }}</span>{{
          t('dashboard.clientLogSetup.butWithoutClientTxtOpenGame')
        }}
      </p>
    </template>
    <p v-else class="text-amber-200">{{ t('dashboard.clientLogSetup.fileExistsButGameHasnT') }}</p>

    <p class="text-slate-400 break-all">{{ t('dashboard.clientLogSetup.searched', { path: status.path }) }}</p>
    <div class="flex flex-wrap gap-2">
      <button
        v-for="button in buttons"
        :key="button.id"
        :class="button.primary ? primary : secondary"
        :aria-disabled="Boolean(busy)"
        :aria-busy="button.id === 'retry' && busy === 'search'"
        @click="act(button.call)"
      >
        {{ button.id === 'retry' && busy === 'search' ? retry.busyLabel : button.label }}
      </button>
    </div>
    <p :class="!result?.message ? 'sr-only' : ['text-[12px]', result.ok === false ? 'text-amber-200' : 'text-slate-300']" role="status">
      {{ result?.message }}
    </p>
  </section>
</template>
