<script setup>
import { t } from '../i18n/index.js';

// Painel lateral da dashboard, abaixo do cabeçalho (h-12), que continua clicável.
// Entra pela direita (envolva com <Transition name="drawer">); teclado e foco em dialog.js.
import { onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { useDialog } from './dialog.js';

const props = defineProps({
  title: { type: String, required: true },
  // Empurrando a área principal, o painel não é modal: sem fundo, o resto continua clicável.
  pushed: Boolean,
});
const emit = defineEmits(['close']);

const titleId = useId();
const panel = ref(null);
useDialog(panel, { close: () => emit('close'), modal: () => !props.pushed });

const backdrop = ref(null);

// O que está sob o ponteiro, atravessando o fundo escuro (janela estreita).
function underBackdrop(event) {
  if (!backdrop.value || event.target !== backdrop.value) return event.target;
  backdrop.value.style.pointerEvents = 'none';
  const below = document.elementFromPoint(event.clientX, event.clientY);
  backdrop.value.style.pointerEvents = '';
  return below;
}

// Clique fora fecha, com ou sem fundo escuro. Exceções: outro item do loot (troca o item,
// no clique) e diálogos ou popovers abertos (os do painel incluídos). A barra de arrastar
// da janela não fecha: é a moldura do Windows e o clique não chega à página. Os botões
// da barra (no-drag) fecham normalmente.
function onPointerDown(event) {
  const target = underBackdrop(event);
  if (!target || panel.value?.contains(target)) return;
  if (target.closest('[data-item-row]')) return;
  // "Não foi drop" e a confirmação dele: fechar aqui deslocaria o card antes do clique.
  if (target.closest('[data-not-drop], [data-not-drop-confirm] button')) return;
  if (target.closest('[role="dialog"], [role="tooltip"]')) return;
  emit('close');
}

// Janela estreita: o clique no fundo que caiu num item do loot abre esse item direto.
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
/* Abertura: o painel desliza da direita e o fundo escurece. Entrada desacelera (250 ms) e saída
   acelera e é mais curta (167 ms): tokens de movimento do Windows, definidos em .dash (style.css). */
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
