<script setup>
import { t } from '../i18n/index.js';

// Dashboard side panel below the header (h-12), which stays clickable.
// Slides in from the right (wrap with <Transition name="drawer">). Keyboard and focus are handled in dialog.js.
import { onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { useDialog } from './dialog.js';

const props = defineProps({
  title: { type: String, required: true },
  // When it pushes the main area aside, the panel is non-modal: no backdrop, and the rest stays clickable.
  pushed: Boolean,
});
const emit = defineEmits(['close']);

const titleId = useId();
const panel = ref(null);
useDialog(panel, { close: () => emit('close'), modal: () => !props.pushed });

const backdrop = ref(null);

// What is under the pointer through the dark backdrop (narrow window).
function underBackdrop(event) {
  if (!backdrop.value || event.target !== backdrop.value) return event.target;
  backdrop.value.style.pointerEvents = 'none';
  const below = document.elementFromPoint(event.clientX, event.clientY);
  backdrop.value.style.pointerEvents = '';
  return below;
}

// Clicking outside closes it, with or without a dark backdrop. Exceptions: another loot item (switches the item
// on click) and open dialogs or popovers (including the panel's). The window drag bar
// does not close it: it is the Windows frame, and the click never reaches the page. The buttons
// in the bar (no-drag) close it as usual.
function onPointerDown(event) {
  const target = underBackdrop(event);
  if (!target || panel.value?.contains(target)) return;
  if (target.closest('[data-item-row]')) return;
  // "Not a drop" and its confirmation: closing here would shift the card before the click.
  if (target.closest('[data-not-drop], [data-not-drop-confirm] button')) return;
  if (target.closest('[role="dialog"], [role="tooltip"]')) return;
  emit('close');
}

// Narrow window: clicking the backdrop over a loot item opens that item directly.
function onBackdrop(event) {
  if (props.pushed) return;
  const card = underBackdrop(event)?.closest('[data-not-drop], [data-not-drop-confirm] button, [data-item-row]');
  if (!card) return;
  card.focus({ preventScroll: true });
  card.click();
}

onMounted(() => window.addEventListener('pointerdown', onPointerDown, true));
onBeforeUnmount(() => window.removeEventListener('pointerdown', onPointerDown, true));
</script>

<template>
  <div
    ref="backdrop"
    :class="['drawer absolute inset-x-0 top-12 bottom-0 z-50 flex justify-end', pushed ? 'pointer-events-none' : 'bg-black/40']"
    @click.self="onBackdrop"
  >
    <aside
      ref="panel"
      role="dialog"
      :aria-modal="pushed ? 'false' : 'true'"
      :aria-labelledby="titleId"
      class="drawer-panel pointer-events-auto w-[340px] h-full flex flex-col bg-ink ring-1 ring-white/10 shadow-2xl"
    >
      <header class="flex items-center gap-2 h-12 pl-3 pr-2 border-b border-white/[0.06] shrink-0">
        <slot name="lead" />
        <h2 :id="titleId" class="flex-1 min-w-0 pl-1 text-[14px] font-semibold text-slate-100 truncate">{{ title }}</h2>
        <button
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          :title="t('dashboard.drawer.closeEsc')"
          :aria-label="t('dashboard.dashboardCloseDialog.close')"
          @click="emit('close')"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>
      <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-5 text-[13px]">
        <slot />
      </div>
    </aside>
  </div>
</template>

<style>
/* Opening: the panel slides in from the right and the backdrop darkens. Entry eases out (250 ms), and exit
   eases in and is shorter (167 ms): Windows motion tokens, defined in .dash (style.css). */
.drawer-enter-active {
  transition: background-color var(--motion-enter);
}
.drawer-leave-active {
  transition: background-color var(--motion-exit);
}
.drawer-enter-active .drawer-panel {
  transition: transform var(--motion-enter);
}
.drawer-leave-active .drawer-panel {
  transition: transform var(--motion-exit);
}
.drawer-enter-from,
.drawer-leave-to {
  background-color: transparent !important;
}
.drawer-enter-from .drawer-panel,
.drawer-leave-to .drawer-panel {
  transform: translateX(100%);
}
</style>
