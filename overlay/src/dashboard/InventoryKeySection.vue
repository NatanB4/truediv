<script setup>
import { t } from '../i18n/index.js';

// L1: manually configurable inventory key. TrueDiv sends the key only after the player
// confirms that it opens the inventory in their game. It never sends Esc or Enter. It does not read the game files.
import { computed, ref, useId } from 'vue';
import { inventoryKeyName } from '../engineHealth.js';
import { keyRiskAcknowledgement } from '../keyRisk.js';
import KeyRiskNotice from './KeyRiskNotice.vue';

const props = defineProps({
  // state.health.inventory_key: { key, confirmed, paused }
  current: { type: Object, default: null },
  fallback: { type: String, default: 'I' },
});
const emit = defineEmits(['save']);

const keyId = useId();
const confirmId = useId();
const riskId = useId();
const typed = ref(props.current?.key || props.fallback);
const confirmed = ref(false);
const name = computed(() => inventoryKeyName(typed.value));
const canSave = computed(() => Boolean(name.value) && confirmed.value);

// Pressing the key in the field also works (Tab and Esc keep their normal window behavior).
// Modifiers and dead keys do not become text (B6 from UI abuse QA: the field would end up as "Shift" or "Dead"), and
// Ctrl/⌘ + key works as usual (paste, copy). Pasted values go through the same validation.
const IGNORED = new Set(['Shift', 'Control', 'Alt', 'AltGraph', 'Meta', 'CapsLock', 'Dead', 'Process', 'Unidentified']);
function onKey(event) {
  // Ctrl/⌘ + key works as usual (paste). AltGr arrives as Ctrl + Alt on Windows and goes through the rule below.
  const shortcut = (event.ctrlKey || event.metaKey) && !event.altKey;
  if (event.key === 'Tab' || event.key === 'Escape' || shortcut) return;
  event.preventDefault();
  if (IGNORED.has(event.key)) return;
  if (event.key === 'Backspace' || event.key === 'Delete') typed.value = '';
  else if (inventoryKeyName(event.key)) typed.value = inventoryKeyName(event.key);
  else if (event.key.length === 1) typed.value = event.key; // Invalid character: the notice explains why.
  // Arrow keys, PageUp, and other named keys do not become text ("Arr", "Pag").
}
function save() {
  if (!canSave.value) return;
  emit('save', { key: name.value, confirmed: true });
  confirmed.value = false;
}
</script>

<template>
  <section class="flex flex-col gap-2">
    <span class="label">{{ t('dashboard.inventoryKeySection.inventoryKey') }}</span>
    <p class="text-[12px] text-slate-300">
      <template v-if="current?.confirmed">
        {{ t('dashboard.inventoryKeySection.confirmed') }} <strong class="text-slate-100">{{ current.key }}</strong>{{
          current.paused ? t('dashboard.inventoryKeySection.paused') : t('dashboard.inventoryKeySection.truedivUsesOpenCloseInventoryReturn')
        }}
      </template>
      <template v-else>{{ t('dashboard.inventoryKeySection.unconfirmedTruedivDoesSendKeyReads') }}</template>
    </p>
    <div class="flex items-center gap-2">
      <label :for="keyId" class="text-[12px] text-slate-300">{{ t('dashboard.inventoryKeySection.key') }}</label>
      <input
        :id="keyId"
        v-model="typed"
        class="w-14 h-8 rounded-md bg-white/[0.06] ring-1 ring-white/10 text-center text-slate-100 uppercase"
        maxlength="3"
        autocomplete="off"
        :aria-invalid="!name"
        @keydown="onKey"
      />
      <span :class="!name ? 'text-[12px] text-amber-300/90' : 'sr-only'" role="status"
        ><template v-if="!name">{{ t('dashboard.inventoryKeySection.useLetterNumberF1F12') }}</template></span
      >
    </div>
    <!-- Applies both to players about to enable it and to players with the key already saved. Stays next to both buttons. -->
    <KeyRiskNotice :id="riskId" />
    <label :for="confirmId" class="flex items-start gap-2 text-[12px] text-slate-300">
      <input :id="confirmId" v-model="confirmed" type="checkbox" class="mt-0.5" :aria-describedby="riskId" />
      <span>{{ t('dashboard.inventoryKeySection.iCheckedKeyBindingsConfirmedKey', { KEY_RISK_ACK: keyRiskAcknowledgement() }) }}</span>
    </label>
    <div class="flex gap-2">
      <button
        class="h-8 px-4 rounded-md bg-gold/90 text-ink text-[12px] font-semibold hover:bg-gold disabled:opacity-40 disabled:cursor-not-allowed"
        :disabled="!canSave"
        :aria-describedby="riskId"
        @click="save"
      >
        {{ t('dashboard.inventoryKeySection.saveKey') }}
      </button>
      <button
        v-if="current?.confirmed"
        class="px-3 h-8 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100 text-[12px]"
        :aria-describedby="riskId"
        @click="emit('save', { key: null, confirmed: true })"
      >
        {{ t('dashboard.inventoryKeySection.doSendKey') }}
      </button>
    </div>
  </section>
</template>
