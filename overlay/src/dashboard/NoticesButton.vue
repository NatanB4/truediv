<script setup>
// Caixa de avisos da sessão e saúde da captura (W1). O balão do Breu some em segundos;
// aqui o aviso fica até ser resolvido ou dispensado, com o botão que resolve.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { BellIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { REASONS } from '../capture.js';
import { useDialog } from './dialog.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // state.notices: { open, items: [{ id, at, phase, reason, action, run, count }] }
  notices: { type: Object, default: null },
  // Resposta do capture_health: { session, week } (ou null até chegar).
  health: { type: Object, default: null },
  sessionId: { type: Number, default: null },
  buttonClass: { type: [String, Array], default: '' },
});
const emit = defineEmits(['request-health', 'open-run', 'dismiss']);

const SEEN_KEY = 'truediv.noticesSeen';
const open = ref(false);
const panel = ref(null);
const button = ref(null);
const seen = ref(JSON.parse(localStorage.getItem(SEEN_KEY) || '{}'));
const items = computed(() => props.notices?.items || []);
const seenAt = computed(() => seen.value[props.sessionId] || '');
const unseen = computed(() => items.value.filter((item) => (item.at || '') > seenAt.value).length);

const heading = ref(null);
async function toggle() {
  open.value = !open.value;
  if (!open.value) return;
  emit('request-health');
  markSeen();
  await nextTick();
  heading.value?.focus(); // o teclado entra no painel; ao fechar, volta para o sino
}
function close() {
  if (!open.value) return;
  open.value = false;
  button.value?.focus();
}
function markSeen() {
  const latest = items.value.reduce((max, item) => ((item.at || '') > max ? item.at : max), seenAt.value);
  seen.value = { ...seen.value, [props.sessionId]: latest };
  localStorage.setItem(SEEN_KEY, JSON.stringify(seen.value));
}
// Com o painel aberto, avisos novos já entram como vistos.
watch(items, () => open.value && markSeen());
useDialog(panel, { close, modal: () => false, returnTo: () => button.value });
function onOutside(event) {
  if (open.value && !panel.value?.contains(event.target) && !button.value?.contains(event.target)) open.value = false;
}
window.addEventListener('pointerdown', onOutside, true);
onBeforeUnmount(() => window.removeEventListener('pointerdown', onOutside, true));

const what = (code) => REASONS[code]?.[0] || code;
const todo = (code) => REASONS[code]?.[1] || 'abra o inventário no Hideout';
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }) : '');
function title(item) {
  if (item.phase === 'cells') return `${item.count} ${item.count === 1 ? 'item não lido' : 'itens não lidos'}`;
  const tries = item.attempts > 1 ? ` (${item.attempts} tentativas)` : '';
  if (item.phase === 'failed') return `Volta não lida: ${what(item.reason)}${tries}`;
  if (item.phase === 'base') return `Loot do mapa de fora: ${what(item.reason)}`;
  return item.run ? `Volta pendente: ${what(item.reason)}` : `Base incompleta: ${what(item.reason)}`;
}
const ACTIONS = { base: 'Escolher a base', label: 'Rotular itens' };
function hint(item) {
  if (item.action === 'wait') return `Some na próxima leitura completa · ${todo(item.reason)}`;
  if (item.action === 'after_map') return 'Quando o mapa acabar, a base dele se escolhe por aqui';
  if (item.phase === 'cells') return 'Diga qual item é cada recorte para o lucro do mapa ficar certo';
  return `O loot desse mapa ficou fora da conta · na próxima, ${todo(item.reason)}`;
}
function act(item) {
  open.value = false;
  emit('open-run', item.run, item.action);
}

const pct = (summary) => (summary?.rate == null ? null : Math.round(summary.rate * 100));
const healthLine = (summary, label) =>
  summary?.returns ? `${label}: ${summary.clean} de ${summary.returns} voltas lidas por completo (${pct(summary)}%)` : `${label}: nenhuma volta ainda`;
// Card some quando a semana está em dia (≥ 98% com voltas suficientes); só a frase curta fica.
const healthy = computed(() => props.health?.week?.healthy);
const reasons = computed(() => (props.health?.session?.returns ? props.health.session.reasons : props.health?.week?.reasons) || []);
</script>

<template>
  <span class="relative no-drag">
    <button
      ref="button"
      :class="[buttonClass, 'relative', open && 'text-white bg-white/10']"
      :title="unseen ? `${unseen} ${unseen === 1 ? 'aviso novo' : 'avisos novos'}` : 'Avisos e leitura do inventário'"
      :aria-label="unseen ? `Avisos: ${unseen} novos` : 'Avisos e leitura do inventário'"
      :aria-expanded="open"
      @click="toggle"
    >
      <BellIcon class="w-[18px] h-[18px]" />
      <span
        v-if="unseen"
        class="absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-amber-400 text-ink text-[10px] font-bold leading-4 text-center"
        aria-hidden="true"
        >{{ unseen > 9 ? '9+' : unseen }}</span
      >
    </button>
    <div
      v-if="open"
      ref="panel"
      role="dialog"
      aria-label="Avisos desta sessão"
      class="absolute right-0 top-10 z-[58] w-[400px] max-w-[calc(100vw-24px)] max-h-[70vh] flex flex-col rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl overflow-hidden"
    >
      <header class="flex items-center justify-between h-11 pl-4 pr-2 border-b border-white/[0.06] shrink-0">
        <h2 ref="heading" tabindex="-1" class="text-[14px] font-semibold text-slate-100 focus:outline-none">Avisos desta sessão</h2>
        <button
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          title="Fechar (Esc)"
          aria-label="Fechar"
          @click="close"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>
      <div class="flex-1 min-h-0 overflow-y-auto">
        <section class="px-4 py-3 flex flex-col gap-2 border-b border-white/[0.06]" aria-label="Leitura do inventário">
          <h3 class="text-[12px] font-semibold text-slate-200">Leitura do inventário</h3>
          <p v-if="!health" class="text-[12px] text-slate-300">{{ waitText('Carregando…') }}</p>
          <template v-else-if="healthy && !health.session.reasons.length">
            <p class="text-[13px] text-emerald-200">Leitura em dia: {{ health.week.clean }} de {{ health.week.returns }} voltas lidas nos últimos 7 dias.</p>
          </template>
          <template v-else>
            <p class="text-[13px] text-slate-200">{{ healthLine(health.session, 'Nesta sessão') }}</p>
            <p class="text-[12px] text-slate-300">{{ healthLine(health.week, 'Últimos 7 dias') }}</p>
            <ul v-if="reasons.length" class="flex flex-col gap-1.5 mt-1" aria-label="Motivos mais comuns">
              <li v-for="r in reasons" :key="r.code" class="text-[12px] leading-snug text-slate-300">
                <span class="text-slate-100">{{ what(r.code) }}</span> <span class="font-mono text-slate-300">({{ r.count }}×)</span> ·
                {{ todo(r.code) }}
              </li>
            </ul>
          </template>
        </section>
        <ul v-if="items.length" class="flex flex-col divide-y divide-white/[0.05]" aria-label="Avisos">
          <li v-for="item in items" :key="item.id" class="flex items-start gap-3 px-4 py-3">
            <span class="w-11 shrink-0 font-mono text-[12px] text-slate-300 pt-px">{{ clock(item.at) }}</span>
            <div class="flex-1 min-w-0 flex flex-col gap-1">
              <p class="text-[13px] leading-snug text-slate-100">
                {{ title(item) }}<span v-if="item.run?.name" class="text-slate-300"> · {{ item.run.name }}</span>
              </p>
              <p class="text-[12px] leading-snug text-slate-300">{{ hint(item) }}</p>
              <button
                v-if="ACTIONS[item.action] && item.run"
                class="self-start mt-1 h-7 px-2.5 rounded-md text-[12px] font-medium bg-gold/20 text-gold hover:bg-gold/30"
                @click="act(item)"
              >
                {{ ACTIONS[item.action] }}
              </button>
            </div>
            <button
              class="w-7 h-7 shrink-0 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              title="Dispensar"
              :aria-label="`Dispensar: ${title(item)}`"
              @click="emit('dismiss', item.id)"
            >
              <XMarkIcon class="w-4 h-4" />
            </button>
          </li>
        </ul>
        <p v-else class="px-4 py-6 text-center text-[13px] text-slate-300">Nenhum aviso nesta sessão.</p>
      </div>
    </div>
  </span>
</template>
