<script setup>
// Botão ⓘ com popover: abre no clique, no Enter ou no Espaço; fecha com Esc, clique fora ou
// outro clique no botão. Posição fixa, então não é cortado pela rolagem dos painéis.
import { nextTick, onBeforeUnmount, ref, useId } from 'vue';
import { InformationCircleIcon } from '@heroicons/vue/16/solid';
import { placePopover } from './popoverPlace.js';

const props = defineProps({
  label: { type: String, required: true },
  // [[termo, explicação]] ou texto simples.
  items: { type: Array, default: null },
  text: { type: String, default: '' },
  // Função que devolve o elemento que o popover não pode tapar (o número que ele explica).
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
  event.stopImmediatePropagation(); // Esc fecha só o popover, não o diálogo por baixo
  event.preventDefault();
  close();
  button.value?.focus();
}
function onPointer(event) {
  if (!panel.value?.contains(event.target) && !button.value?.contains(event.target)) close();
}
// A página rolou: o popover segue o botão; com o botão fora da janela, fecha.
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
      <!-- A descrição do botão é este conteúdo: no diálogo, o leitor de tela leria só o aria-label. -->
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
