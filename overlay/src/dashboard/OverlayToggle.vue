<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { EyeIcon, EyeSlashIcon } from '@heroicons/vue/24/outline';

const props = defineProps({ visible: Boolean });
const emit = defineEmits(['toggle']);
const label = computed(() => (props.visible ? t('dashboard.overlayToggle.hideOverlay') : t('dashboard.overlayToggle.showOverlay')));
</script>

<template>
  <button
    type="button"
    class="h-8 shrink-0 px-2 rounded-md flex items-center gap-1.5 whitespace-nowrap text-[12px] text-slate-200 bg-white/[0.06] hover:bg-white/10 hover:text-white"
    data-guide="overlay"
    :title="label"
    @click="emit('toggle', !visible)"
  >
    <component :is="visible ? EyeSlashIcon : EyeIcon" class="w-4 h-4" />
    {{ label }}
  </button>
</template>
