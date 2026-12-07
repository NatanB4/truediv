<script setup>
import { ref } from 'vue';

defineProps({ src: { type: String, default: null } });
const failedSource = ref(null);
</script>

<template>
  <img
    v-if="src && src !== failedSource"
    :key="src"
    :src="src"
    alt=""
    class="size-[1.25em] shrink-0 object-contain"
    @error="failedSource = $event.currentTarget.getAttribute('src')"
  />
  <span v-else class="grid size-[1.25em] shrink-0 place-items-center rounded-sm bg-black/30 font-semibold leading-none text-slate-400" aria-hidden="true">
    ?
  </span>
</template>
