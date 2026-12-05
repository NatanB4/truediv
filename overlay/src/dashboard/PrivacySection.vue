<script setup>
import { t } from '../i18n/index.js';

import { nextTick, ref, useId } from 'vue';

// Settings › Privacy: optional submission of the labeled crop (off by default).
// On first enable, the consent text appears before it takes effect.
const props = defineProps({
  labelUpload: Boolean,
});
const emit = defineEmits(['label-upload']);

const CONSENT_KEY = 'truediv.labelUploadConsent';
const switchId = useId();
const consentId = useId();
const asking = ref(false);
const consentText = ref(null);

async function toggle() {
  if (props.labelUpload) return emit('label-upload', false);
  if (localStorage.getItem(CONSENT_KEY) === '1') return emit('label-upload', true);
  asking.value = true;
  await nextTick();
  consentText.value?.focus(); // Focus on the text instead of "yes": nothing turns on without an explicit choice.
}
// The buttons look the same: consent does not steer toward "yes".
const choice =
  'h-8 px-3 rounded-md text-[12px] text-slate-200 ring-1 ring-white/10 hover:bg-white/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70';
function agree() {
  localStorage.setItem(CONSENT_KEY, '1');
  asking.value = false;
  emit('label-upload', true);
}
</script>

<template>
  <section class="flex flex-col gap-4">
    <h3 class="text-[13px] font-semibold text-slate-100">{{ t('dashboard.privacySection.privacy') }}</h3>
    <p class="text-[12px] leading-snug text-slate-300">{{ t('dashboard.privacySection.localReadingPreviews') }}</p>
    <div class="flex items-start justify-between gap-4">
      <div class="flex flex-col gap-1 min-w-0">
        <label :for="switchId" class="text-[13px] text-slate-200">{{ t('dashboard.privacySection.sendLabeledCrops') }}</label>
        <span class="text-[12px] leading-snug text-slate-300">{{ t('dashboard.privacySection.identifyUnreadItemCellCropHelps') }}</span>
      </div>
      <button
        :id="switchId"
        role="switch"
        :aria-checked="labelUpload"
        :aria-describedby="asking ? consentId : undefined"
        :class="[
          'relative shrink-0 w-10 h-6 rounded-full transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70',
          labelUpload ? 'bg-emerald-500/80' : 'bg-white/15',
        ]"
        @click="toggle"
      >
        <span
          :class="[
            'absolute top-1 left-1 w-4 h-4 rounded-full bg-white shadow transition-transform motion-reduce:transition-none',
            labelUpload && 'translate-x-4',
          ]"
        ></span>
      </button>
    </div>
    <div
      v-if="asking"
      :id="consentId"
      class="flex flex-col gap-3 rounded-lg bg-white/[0.03] ring-1 ring-white/10 p-3"
      role="group"
      :aria-label="t('dashboard.privacySection.consentSendCrops')"
    >
      <p ref="consentText" tabindex="-1" class="text-[12px] leading-relaxed text-slate-300 focus:outline-none">
        {{ t('dashboard.privacySection.eachUnreadItemLabelSendsCell') }}
      </p>
      <div class="flex justify-end gap-2">
        <button :class="choice" @click="asking = false">{{ t('dashboard.privacySection.now') }}</button>
        <button :class="choice" @click="agree">{{ t('dashboard.privacySection.acceptTurn') }}</button>
      </div>
    </div>
  </section>
</template>
