<script setup>
import { t } from '../../i18n/index.js';

import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import PixelIcon from '../../components/PixelIcon.vue';
import { groupedSections, searchSettings } from './settingsIndex.js';
import { playUiSound } from '../../uiSounds.js';
import { version } from '../../../package.json';

defineProps({
  activeId: { type: String, required: true },
  titleId: { type: String, required: true },
});

const emit = defineEmits(['select-section', 'select-result']);

const query = ref('');
const searchOpen = ref(false);
const highlightedIndex = ref(0);
const searchInput = ref(null);
const searchRoot = ref(null);
const listboxId = useId();
const groups = computed(groupedSections);

const results = computed(() => searchSettings(query.value));
const optionId = (index) => `${listboxId}-opt-${index}`;

watch(query, (value) => {
  highlightedIndex.value = 0;
  searchOpen.value = value.trim().length > 0;
});

function closeDropdown() {
  searchOpen.value = false;
}

function clearSearch({ keepFocus = true } = {}) {
  query.value = '';
  searchOpen.value = false;
  highlightedIndex.value = 0;
  if (keepFocus) nextTick(() => searchInput.value?.focus());
}

function chooseResult(result) {
  if (!result) return;
  searchOpen.value = false;
  query.value = '';
  highlightedIndex.value = 0;
  emit('select-result', result);
}

function onSearchKey(event) {
  if (event.key === 'Escape') {
    if (searchOpen.value || query.value) {
      event.preventDefault();
      event.stopPropagation();
      clearSearch({ keepFocus: true });
    }
    return;
  }

  if (event.key === 'ArrowDown') {
    if (!results.value.length) return;
    event.preventDefault();
    if (!searchOpen.value) {
      searchOpen.value = true;
      highlightedIndex.value = 0;
    } else {
      highlightedIndex.value = (highlightedIndex.value + 1) % results.value.length;
    }
    return;
  }

  if (event.key === 'ArrowUp') {
    if (!results.value.length) return;
    event.preventDefault();
    if (!searchOpen.value) {
      searchOpen.value = true;
      highlightedIndex.value = results.value.length - 1;
    } else {
      highlightedIndex.value = (highlightedIndex.value - 1 + results.value.length) % results.value.length;
    }
    return;
  }

  if (event.key === 'Enter' && searchOpen.value && results.value.length) {
    event.preventDefault();
    chooseResult(results.value[highlightedIndex.value]);
  }
}

function onOutsidePointer(event) {
  if (searchOpen.value && searchRoot.value && !searchRoot.value.contains(event.target)) {
    searchOpen.value = false;
  }
}

// Focus left search (Tab): the list does not remain open over the content.
function onFocusOut(event) {
  if (!searchRoot.value?.contains(event.relatedTarget)) searchOpen.value = false;
}

onMounted(() => window.addEventListener('pointerdown', onOutsidePointer, true));
onBeforeUnmount(() => window.removeEventListener('pointerdown', onOutsidePointer, true));

defineExpose({
  isSearchOpen: () => searchOpen.value,
  hasQuery: () => query.value.length > 0,
  closeSearch: () => clearSearch({ keepFocus: true }),
  closeDropdown,
  focusSearch: () => {
    searchInput.value?.focus();
    if (query.value.trim()) searchOpen.value = true;
  },
});
</script>

<template>
  <aside class="w-60 shrink-0 flex flex-col bg-[#111114] border-r">
    <div class="p-3 border-b space-y-2.5">
      <div class="flex items-center justify-between px-1">
        <span :id="titleId" class="font-serif text-[21px] leading-none text-[#f4f4f5]">{{ t('settings.title') }}</span>
        <span class="font-mono text-[10px] px-1.5 py-0.5 rounded-full bg-[#18181c] ring-1 ring-white/[0.08] text-[#a1a1aa]">{{
          t('settings.appVersion', { version })
        }}</span>
      </div>
      <div ref="searchRoot" class="relative" @keydown="onSearchKey" @focusout="onFocusOut">
        <PixelIcon name="search" class="w-3.5 h-3.5 text-[#71717a] absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" aria-hidden="true" />
        <input
          ref="searchInput"
          v-model="query"
          type="text"
          role="combobox"
          :placeholder="t('settings.sidebar.searchSettingsCtrlK')"
          :aria-label="t('settings.sidebar.searchSettings')"
          aria-autocomplete="list"
          :aria-expanded="searchOpen"
          :aria-controls="listboxId"
          :aria-activedescendant="searchOpen && results.length ? optionId(highlightedIndex) : undefined"
          class="w-full h-8 pl-8 pr-7 rounded-full bg-[#18181c] ring-1 ring-white/[0.08] text-[12px] text-[#f4f4f5] placeholder:text-[#71717a] shadow-[inset_0_1px_2px_rgba(0,0,0,0.6)] focus:outline-none focus:ring-white/30"
          @focus="query.trim() && (searchOpen = true)"
        />
        <button
          v-if="query"
          type="button"
          :aria-label="t('settings.sidebar.clearSearch')"
          class="absolute right-2 top-1/2 -translate-y-1/2 text-[#71717a] hover:text-[#f4f4f5]"
          @click="
            playUiSound('close');
            clearSearch({ keepFocus: true });
          "
        >
          <PixelIcon name="close" class="w-3.5 h-3.5" aria-hidden="true" />
        </button>

        <Transition name="t-dropdown">
          <div
            v-if="searchOpen"
            :id="listboxId"
            role="listbox"
            tabindex="-1"
            :aria-label="t('settings.sidebar.searchResults')"
            class="absolute left-0 top-[calc(100%+6px)] z-50 w-[380px] max-h-80 overflow-y-auto rounded-xl bg-[#18181c] ring-1 ring-white/[0.12] shadow-[0_18px_40px_rgba(0,0,0,0.75)] p-1.5 space-y-0.5"
          >
            <template v-if="results.length">
              <button
                v-for="(res, idx) in results"
                :id="optionId(idx)"
                :key="res.id"
                type="button"
                role="option"
                tabindex="-1"
                :aria-selected="idx === highlightedIndex"
                :class="[
                  'relative w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-left transition-colors',
                  idx === highlightedIndex ? 'bg-[#222228] text-[#f4f4f5]' : 'text-[#d4d4d8] hover:bg-white/[0.05]',
                ]"
                @mouseenter="highlightedIndex = idx"
                @mousedown.prevent
                @click="chooseResult(res)"
              >
                <span v-if="idx === highlightedIndex" class="absolute left-0.5 top-2 bottom-2 w-[3px] rounded-full bg-[#f4f4f5]" aria-hidden="true"></span>
                <PixelIcon :name="res.section.icon" class="w-4 h-4 shrink-0 text-[#a1a1aa]" aria-hidden="true" />
                <div class="min-w-0 flex-1">
                  <div class="text-[12.5px] leading-snug truncate">{{ res.label }}</div>
                  <div class="text-[10.5px] text-[#71717a] truncate">{{ res.section.label }}</div>
                </div>
              </button>
            </template>
            <div v-else class="px-3 py-4 text-center text-xs text-[#71717a]">{{ t('settings.sidebar.settingsFound', { query }) }}</div>
          </div>
        </Transition>
      </div>
    </div>

    <nav class="flex-1 overflow-y-auto p-2 space-y-3" :aria-label="t('settings.sidebar.settingsSections')">
      <template v-for="(grp, gIdx) in groups" :key="grp.group">
        <div v-if="gIdx > 0" class="divider-h my-1"></div>
        <div class="space-y-1">
          <div class="px-2.5 pt-1 text-[11px] font-medium text-[#71717a]">
            {{ grp.group }}
          </div>
          <button
            v-for="item in grp.items"
            :key="item.id"
            type="button"
            :aria-current="activeId === item.id ? 'page' : undefined"
            :class="[
              'w-full flex items-center gap-2.5 px-2.5 h-8 rounded-lg text-[12.5px] transition-colors text-left',
              activeId === item.id
                ? 'bg-white text-[#09090b] font-medium shadow-[0_1px_4px_rgba(0,0,0,0.5)]'
                : 'text-[#a1a1aa] hover:bg-[#18181c] hover:text-white',
            ]"
            @click="emit('select-section', item.id)"
          >
            <PixelIcon :name="item.icon" class="w-4 h-4 shrink-0" aria-hidden="true" />
            <span class="truncate">{{ item.label }}</span>
          </button>
        </div>
      </template>
    </nav>
  </aside>
</template>
