<script setup>
// ⓘ button with a popover: opens on click, Enter, or Space. Closes on Esc, outside click, or
// another click on the button. Fixed position so scrolling within the panels does not clip it.
import { nextTick, onBeforeUnmount, ref, useId } from 'vue';
import { InformationCircleIcon } from '@heroicons/vue/16/solid';
import { placePopover } from './popoverPlace.js';

const props = defineProps({
  label: { type: String, required: true },
  // [[term, explanation]] or plain text.
  items: { type: Array, default: null },
  text: { type: String, default: '' },
  // Function returning the element the popover must not cover (the number it explains).
  keep: { type: Function, default: null },
});

const id = useId();
const contentId = useId();
const button = ref(null);
const panel = ref(null);
const open = ref(false);
const style = ref({});
const WIDTH = 280;

function place() {
  const { left, top } = placePopover({
    box: button.value.getBoundingClientRect(),
    size: { width: WIDTH, height: panel.value?.offsetHeight || 0 },
    view: { width: window.innerWidth, height: window.innerHeight },
    keep: props.keep?.()?.getBoundingClientRect(),
  });
  style.value = { left: `${left}px`, top: `${top}px`, width: `${WIDTH}px` };
}

function onKey(event) {
  if (event.key !== 'Escape') return;
  event.stopImmediatePropagation(); // Esc closes only the popover, leaving the dialog underneath open.
  event.preventDefault();
  close();
  button.value?.focus();
}
function onPointer(event) {
  if (!panel.value?.contains(event.target) && !button.value?.contains(event.target)) close();
}
// Page scrolled: the popover follows the button. If the button moves outside the window, it closes.
function onScroll() {
  if (!button.value) return close();
  const { top, bottom } = button.value.getBoundingClientRect();
  return bottom < 0 || top > window.innerHeight ? close() : place();
}
async function toggle() {
  if (open.value) return close();
  open.value = true;
  window.addEventListener('keydown', onKey, true);
  window.addEventListener('pointerdown', onPointer, true);
  window.addEventListener('resize', close);
  window.addEventListener('scroll', onScroll, true);
  place();
  await nextTick();
  place();
}
function close() {
  open.value = false;
  window.removeEventListener('keydown', onKey, true);
  window.removeEventListener('pointerdown', onPointer, true);
  window.removeEventListener('resize', close);
  window.removeEventListener('scroll', onScroll, true);
}
onBeforeUnmount(close);
</script>

<template>
  <button
    ref="button"
    type="button"
    :class="[
      'w-6 h-6 shrink-0 inline-flex items-center justify-center rounded-md transition-colors',
      open ? 'text-slate-100 bg-white/10' : 'text-slate-400 hover:text-slate-100 hover:bg-white/[0.06]',
    ]"
    :aria-label="label"
    :aria-expanded="open"
    :aria-controls="id"
    :aria-describedby="open ? contentId : undefined"
    @click.stop="toggle"
  >
    <InformationCircleIcon class="w-3.5 h-3.5" />
  </button>
  <Teleport to="body">
    <div
      v-if="open"
      :id="id"
      ref="panel"
      role="dialog"
      :aria-label="label"
      class="ds12 fixed z-[80] px-3 py-3 rounded-lg bg-[#161b25] ring-1 ring-white/15 shadow-2xl text-[12px] leading-relaxed text-slate-300 normal-case tracking-normal font-normal whitespace-normal text-left"
      :style="style"
    >
      <!-- This content is the button description. In the dialog, the screen reader would read only the aria-label. -->
      <dl v-if="items" :id="contentId" class="flex flex-col gap-2">
        <div v-for="[term, meaning] in items" :key="term">
          <dt class="inline font-semibold text-slate-100">{{ term }}:</dt>
          {{ ' ' }}
          <dd class="inline">{{ meaning }}</dd>
        </div>
      </dl>
      <p v-else :id="contentId">{{ text }}</p>
    </div>
  </Teleport>
</template>
