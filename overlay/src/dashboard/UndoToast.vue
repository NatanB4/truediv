<script setup>
import { t } from '../i18n/index.js';
import { engineMessageText } from '../engineTexts.js';

// Notice with "Undo" for a few seconds (e.g. an item marked "not a drop").
// It sits in the lower-right corner, outside the map table and pagination (near loot), announces via screen reader, and does not steal focus. Hovering pauses the timer.
import { onBeforeUnmount, onMounted, watch } from 'vue';

const SECONDS = 8;
const props = defineProps({
  // { text, undo, action? }: `undo` is the command sent back by the event. `action` is the button label.
  notice: { type: Object, required: true },
  // Earlier undo actions are queued (A1): after undoing this one, the previous one returns to the notice.
  more: { type: Number, default: 0 },
});
const emit = defineEmits(['undo', 'close']);

let timer = null;
let hovering = false;
const start = () => {
  clearTimeout(timer);
  if (hovering) return; // The timer pauses on hover or focus (even when the notice changes).
  timer = setTimeout(() => emit('close'), SECONDS * 1000);
};
const pause = () => {
  hovering = true;
  clearTimeout(timer);
};
const resume = () => {
  hovering = false;
  start();
};
onMounted(start);
watch(() => props.notice, start);
onBeforeUnmount(pause);
</script>

<template>
  <div
    role="status"
    class="absolute right-4 bottom-10 z-[55] flex items-center gap-3 pl-4 pr-2 py-2 rounded-lg bg-[#1a2130] ring-1 ring-white/15 shadow-xl text-[13px] text-slate-100"
    @mouseenter="pause"
    @mouseleave="resume"
    @focusin="pause"
    @focusout="resume"
  >
    <span
      >{{ notice.event ? engineMessageText(notice.event) : notice.text
      }}<span v-if="more" class="text-slate-400"> {{ t('dashboard.undoToast.moreUndo', { more }) }}</span></span
    >
    <button
      type="button"
      class="h-7 px-3 rounded-md font-medium text-gold hover:bg-gold/15 focus-visible:ring-2 focus-visible:ring-gold/60"
      @click="emit('undo', notice.undo)"
    >
      {{ notice.action || t('common.undo') }}
    </button>
  </div>
</template>
