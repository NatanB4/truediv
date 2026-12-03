<script setup>
import { computed, inject, ref, watch } from 'vue';
import { ChevronLeftIcon, ChevronRightIcon } from '@heroicons/vue/24/outline';
import { InformationCircleIcon, SparklesIcon } from '@heroicons/vue/16/solid';
import { div, duration, entriesText, signed, staleText } from '../format.js';
import { runLeagueMark } from '../league.js';
import { unpricedText } from '../quotes.js';
import { mapRateText } from '../rates.js';
import { costOnly } from '../coverage.js';
import { JACKPOT_TITLE, isJackpot } from './stats.js';
import CostBadge from './CostBadge.vue';
import InfoPopover from './InfoPopover.vue';
import { LEGEND, LEGEND_LABEL } from '../confidence.js';
import Uncertain from '../components/Uncertain.vue';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  runs: { type: Array, default: () => [] },
  selected: { type: String, default: null },
  live: Boolean,
  // Instantes (ms) dos mapas jackpot do período, de stats.periods[range].by_map[].jackpot_runs.
  jackpots: { type: Set, default: () => new Set() },
  // Abaixo de 1100 px: Entradas e Mortes viram marcas ao lado do nome.
  compact: Boolean,
  // Período mostrado: o estado vazio diz o motivo e oferece o período maior.
  range: { type: String, default: 'session' },
  // state.league (W7): o mapa de outra liga, sem liga registrada ou sem confirmação ganha uma marca.
  league: { type: Object, default: null },
  loading: Boolean,
  // Mapas do período no banco (o histórico carrega só os mais recentes; os totais e estatísticas contam todos).
  total: { type: Number, default: 0 },
});
defineEmits(['select', 'range']);
const EMPTY = {
  session: { text: 'Nenhum mapa nesta sessão ainda.', action: 'Ver mapas de hoje', next: 'today' },
  today: { text: 'Nenhum mapa hoje.', action: 'Ver todos os mapas', next: 'all' },
  week: { text: 'Nenhum mapa nos últimos 7 dias.', action: 'Ver todos os mapas', next: 'all' },
  month: { text: 'Nenhum mapa nos últimos 30 dias.', action: 'Ver todos os mapas', next: 'all' },
  all: { text: 'Nenhum mapa gravado ainda. Eles aparecem aqui ao voltar de um mapa ao Hideout.' },
};
const empty = computed(() => EMPTY[props.range] || EMPTY.all);

const PAGE = 12;
// Histórico com teto (os mais recentes): o chip e o aviso dizem quantos o período tem de verdade.
const shownCount = computed(() => props.runs.length);
const truncated = computed(() => props.total > props.runs.length);
const count = (n) => n.toLocaleString('pt-BR');
const page = ref(0);
const pages = computed(() => Math.max(1, Math.ceil(props.runs.length / PAGE)));
const visible = computed(() => props.runs.slice(page.value * PAGE, (page.value + 1) * PAGE));
watch(
  () => props.runs.length,
  () => (page.value = Math.min(page.value, pages.value - 1)),
);

const keyOf = (run) => `${run.started_at}|${run.seed}`;
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }) : '');
const day = (iso) => (iso ? new Date(iso).toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' }) : '');
// Mapa ativo sem loot lido ainda: o saldo é só o custo de entrada, não um prejuízo.
// O estado vem do motor (`run.state`): depois de uma volta lida sem drops o mapa já é zero confirmado.
const pending = costOnly;
// Div/h com pouco mapa é extrapolação: "—" abaixo de 5 min e "~" até 10 min (régua v2, item 16).
// O mapa "?" e o que espera a volta não têm Div/h (a mesma regra dos cards) e dizem por que ficam de fora.
const rate = (run) => mapRateText(run);

const cols = computed(() =>
  props.compact
    ? 'grid-cols-[minmax(0,2fr)_repeat(2,minmax(0,1fr))_minmax(0,1.4fr)_repeat(2,minmax(0,1fr))]'
    : 'grid-cols-[minmax(0,2fr)_repeat(4,minmax(0,1fr))_minmax(0,1.4fr)_repeat(2,minmax(0,1fr))]',
);
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between px-4 h-11 border-b border-white/[0.06]">
      <div class="flex items-center gap-2">
        <h2 class="text-[14px] font-semibold text-slate-100">Mapas</h2>
        <span v-if="!loading" class="px-2 rounded bg-white/[0.06] text-[11px] font-mono text-slate-300">{{
          truncated ? `${count(shownCount)} de ${count(total)}` : runs.length
        }}</span>
        <span class="inline-flex self-center -my-1"><InfoPopover :label="LEGEND_LABEL" :items="LEGEND" /></span>
      </div>
      <span v-if="live" class="flex items-center gap-1 text-[11px] text-slate-300">
        <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>Ao vivo
      </span>
    </header>
    <!-- Largura mínima com rolagem horizontal própria: em janela estreita os cabeçalhos não se sobrepõem. -->
    <div class="flex-1 min-h-0 overflow-x-auto flex flex-col">
      <div :class="[compact ? 'min-w-[520px]' : 'min-w-[680px]', 'flex-1 min-h-0 flex flex-col']">
        <div :class="['grid gap-2 items-end px-4 py-2 label border-b border-white/[0.06]', cols]">
          <span>Mapa / hora</span>
          <template v-if="!compact"><span class="text-right">Entradas</span><span class="text-right">Mortes</span></template>
          <span class="text-right">Loot</span><span class="text-right" data-guide="cost-header">Custo</span><span class="text-right">Lucro</span>
          <span class="text-right whitespace-normal leading-tight">Div/h em mapa</span><span class="text-right">Duração</span>
        </div>
        <div class="flex-1 overflow-y-auto min-h-0">
          <button
            v-for="run in visible"
            :key="keyOf(run)"
            :class="[
              'w-full grid gap-2 items-center px-4 py-2 text-left border-b border-white/[0.04] transition-colors',
              cols,
              selected === keyOf(run) ? 'bg-gold/[0.08] shadow-[inset_2px_0_0_#e8b75a]' : 'hover:bg-white/[0.03]',
            ]"
            @click="$emit('select', selected === keyOf(run) ? null : keyOf(run))"
          >
            <span class="min-w-0">
              <span class="flex items-center gap-1 text-[13px] text-slate-100 min-w-0">
                <span class="truncate">{{ run.name }}</span>
                <span v-if="isJackpot(jackpots, run)" class="inline-flex shrink-0 text-gold" :title="JACKPOT_TITLE" role="img" :aria-label="JACKPOT_TITLE">
                  <SparklesIcon class="w-3.5 h-3.5" />
                </span>
                <template v-if="compact">
                  <span v-if="run.entries > 1" class="shrink-0 font-mono text-[11px] text-slate-300" :title="entriesText(run.entries)">×{{ run.entries }}</span>
                  <span v-if="run.stale_entries?.length" class="shrink-0 font-mono text-[11px] text-amber-300" :title="staleText(run)">!</span>
                  <span v-if="run.deaths" class="shrink-0 font-mono text-[11px] text-rose-300" :title="`${run.deaths} morte(s)`">☠{{ run.deaths }}</span>
                </template>
                <span v-if="run.active" class="shrink-0 ml-1 text-[11px] text-emerald-300">● agora</span>
              </span>
              <span class="block font-mono text-[11px] text-slate-300"
                ><span class="whitespace-nowrap"
                  >{{ day(run.started_at) }} {{ clock(run.started_at) }}<span v-if="run.area_level != null" aria-hidden="true"> ·</span></span
                ><template v-if="run.area_level != null"
                  >{{ ' ' }}<span class="whitespace-nowrap">nível {{ run.area_level }}</span></template
                ><template v-if="runLeagueMark(run, league)"
                  >{{ ' · '
                  }}<span :class="['whitespace-nowrap', runLeagueMark(run, league).warn && 'text-amber-200']" :title="runLeagueMark(run, league).title">{{
                    runLeagueMark(run, league).text
                  }}</span></template
                ></span
              >
            </span>
            <template v-if="!compact">
              <span class="text-right font-mono text-[12px] text-slate-300" :title="run.entries > 1 ? entriesText(run.entries) : ''">
                {{ run.entries > 1 ? `×${run.entries}` : '1'
                }}<span v-if="run.stale_entries?.length" class="ml-1 text-amber-300" :title="staleText(run)">!</span>
              </span>
              <span :class="['text-right font-mono text-[12px]', run.deaths ? 'text-rose-300' : 'text-slate-300']">{{ run.deaths || '—' }}</span>
            </template>
            <span class="text-right font-mono text-[12px] text-slate-300">
              {{ div(run.loot_divine)
              }}<span
                v-if="run.unpriced_items"
                class="ml-1 text-amber-200"
                :title="unpricedText(run.unpriced_items)"
                role="img"
                :aria-label="unpricedText(run.unpriced_items)"
                >+?</span
              >
            </span>
            <span :class="['flex items-center justify-end gap-1 font-mono text-[12px]', run.cost_divine ? 'text-rose-300' : 'text-slate-300']">
              <CostBadge :check="run.cost_check" data-guide="cost" />{{ run.cost_divine ? div(run.cost_divine) : '—' }}
            </span>
            <span v-if="pending(run)" class="text-right text-[12px] text-slate-300 whitespace-nowrap" title="O loot é lido na volta ao Hideout"
              >em andamento</span
            >
            <span v-else :class="['text-right font-mono text-[13px] font-semibold', run.profit_divine < 0 ? 'text-rose-300' : 'text-emerald-300']"
              ><Uncertain :confidence="run.confidence">{{ signed(run.profit_divine) }}</Uncertain></span
            >
            <span :class="['text-right font-mono text-[12px]', rate(run).state === 'firm' ? 'text-slate-200' : 'text-slate-300']" :title="rate(run).title">{{
              rate(run).text
            }}</span>
            <span class="text-right font-mono text-[12px] text-slate-300">{{ duration(run.seconds) }}</span>
          </button>
          <div v-if="!runs.length" class="py-16 px-6 flex flex-col items-center gap-2 text-center text-[13px] text-slate-300">
            <template v-if="loading">{{ waitText('Carregando…') }}</template>
            <template v-else>
              <span>{{ empty.text }}</span>
              <button
                v-if="empty.next"
                class="h-7 px-3 rounded-md text-[12px] bg-white/[0.06] text-slate-200 hover:bg-white/10 transition-colors"
                @click="$emit('range', empty.next)"
              >
                {{ empty.action }}
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>
    <p v-if="truncated && !loading" class="flex items-start gap-2 px-4 py-2 border-t border-white/[0.06] text-[12px] leading-snug text-slate-300" role="note">
      <InformationCircleIcon class="mt-px w-4 h-4 shrink-0 text-slate-400" aria-hidden="true" />
      <span
        >Mostrando os {{ count(shownCount) }} mapas mais recentes de {{ count(total) }}. O lucro, o Div/h e as estatísticas contam todos; escolha um período
        menor para abrir os mais antigos.</span
      >
    </p>
    <footer v-if="pages > 1" class="flex items-center justify-center gap-1 py-2 border-t border-white/[0.06]">
      <button
        class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:bg-white/10 disabled:opacity-30"
        :disabled="page === 0"
        aria-label="Página anterior"
        @click="page--"
      >
        <ChevronLeftIcon class="w-4 h-4" />
      </button>
      <span class="px-2 font-mono text-[12px] text-slate-300">{{ page + 1 }} / {{ pages }}</span>
      <button
        class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:bg-white/10 disabled:opacity-30"
        :disabled="page >= pages - 1"
        aria-label="Próxima página"
        @click="page++"
      >
        <ChevronRightIcon class="w-4 h-4" />
      </button>
    </footer>
  </section>
</template>
