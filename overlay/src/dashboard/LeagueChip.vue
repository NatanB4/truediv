<script setup>
import { t } from '../i18n/index.js';

// Current league (W7), always visible and one click away from confirmation or change. Two forms:
// - `icon`: header button (the name does not fit in the header, so it goes in the title), with an
//   amber dot while the league needs attention (unconfirmed or absent from the server list). Only in a
//   window at least 1280 px wide. Below that the header has no room for the 36 px button (the status chip
//   would move below the tabs), and the league stays in the footer and banner;
// - `line`: full name in the footer ("League: Runes of Aldur"), at any width.
// The league is never chosen silently: without player confirmation, both forms show a warning.
import { computed } from 'vue';
import { GlobeAmericasIcon } from '@heroicons/vue/24/outline';
import { leagueChip } from '../league.js';

const props = defineProps({
  // Engine state.league. Null with a pre-W7 engine (nothing is shown).
  league: { type: Object, default: null },
  variant: { type: String, default: 'icon' },
  buttonClass: { type: String, default: '' },
});
defineEmits(['open']);
const chip = computed(() => leagueChip(props.league));
</script>

<template>
  <button
    v-if="chip && variant === 'icon'"
    type="button"
    data-guide="league"
    :class="[buttonClass, 'relative max-[1279px]:hidden', chip.tone === 'warn' && '!text-amber-300']"
    :title="chip.title"
    :aria-label="t('dashboard.leagueChip.description', { text: chip.text, title: chip.title })"
    @click="$emit('open')"
  >
    <GlobeAmericasIcon class="w-[18px] h-[18px]" aria-hidden="true" />
    <span v-if="chip.tone === 'warn'" class="absolute top-1 right-1 w-2 h-2 rounded-full bg-amber-400" aria-hidden="true"></span>
  </button>
  <button
    v-else-if="chip"
    type="button"
    class="shrink-0 max-w-[50%] truncate rounded px-1 text-slate-300 hover:text-white hover:bg-white/10"
    :title="chip.title"
    @click="$emit('open')"
  >
    {{ t('dashboard.leagueChip.league') }} <span :class="chip.tone === 'warn' ? 'text-amber-200' : 'text-slate-100'">{{ chip.text }}</span>
  </button>
</template>
