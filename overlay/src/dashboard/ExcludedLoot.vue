<script setup>
import { itemLabel } from '../itemLabels.js';
import { t } from '../i18n/index.js';

// Items the player removed from this map's loot ("not a drop"), with "Restore" (A1 from UI abuse QA):
// the "Undo" notice disappears after a few seconds. This list stays as long as the map remains selected.
import { ref, useId } from 'vue';
import { createClickGuard } from './clickGuard.js';

defineProps({
  // [{ id, name, icon }] from the map payload (`excluded`).
  items: { type: Array, default: () => [] },
});
const emit = defineEmits(['restore']);
const open = ref(false);
const listId = useId();
// The restored item disappears and the one below moves up into its place. The second click of a double-click does not restore another item.
const guard = createClickGuard();
function restore(item) {
  if (guard.blocked()) return;
  guard.hold();
  emit('restore', item);
}
</script>

<template>
  <div v-if="items.length" class="px-4 py-2 border-b border-white/[0.06] text-[12px]">
    <button type="button" class="text-slate-300 hover:text-white" :aria-expanded="open" :aria-controls="listId" @click="open = !open">
      <span aria-hidden="true">{{ open ? '▾' : '▸' }}</span> {{ t('dashboard.excludedLoot.removedMapSLoot', { length: items.length }) }}
    </button>
    <ul v-show="open" :id="listId" class="mt-1 flex flex-col gap-1" :aria-label="t('dashboard.excludedLoot.itemsRemovedMapSLoot')">
      <li v-for="item in items" :key="item.id" class="flex items-center gap-2 min-w-0">
        <img v-if="item.icon" :src="item.icon" alt="" class="w-5 h-5 object-contain shrink-0" />
        <span class="flex-1 min-w-0 truncate text-slate-200">{{ itemLabel(item) }}</span>
        <button
          type="button"
          class="shrink-0 h-7 px-2 rounded-md text-gold hover:bg-gold/15"
          :aria-label="t('dashboard.excludedLoot.returnLoot', { name: itemLabel(item) })"
          @click="restore(item)"
        >
          {{ t('dashboard.excludedLoot.return') }}
        </button>
      </li>
    </ul>
  </div>
</template>
