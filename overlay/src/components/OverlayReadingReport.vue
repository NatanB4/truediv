<script setup>
import { computed, shallowRef } from 'vue';
import ReadingReport from './ReadingReport.vue';

const props = defineProps({
  run: { type: Object, default: null },
  available: Boolean,
});
const open = defineModel('open', { type: Boolean, required: true });
const pinned = shallowRef(null);
const latest = computed(() => props.run?.reading_records?.slice(0, 1) ?? []);

function visibility(visible) {
  pinned.value = visible ? latest.value : null;
  open.value = visible;
}
</script>

<template>
  <ReadingReport
    v-if="open || (available && latest.length)"
    class="mx-3 rounded-xl bg-white/[0.02] px-3 py-2 ring-1 ring-white/[0.07]"
    :records="pinned || latest"
    overlay
    @visibility="visibility"
  />
</template>
