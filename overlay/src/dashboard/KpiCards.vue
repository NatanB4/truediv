<script setup>
// Cards do topo na vista Mapas, na ordem de leitura: Lucro | Div/h em mapa | Tempo e mapas | Inventário.
import { computed, ref } from 'vue';
import { PauseIcon } from '@heroicons/vue/16/solid';
import { div, durationWords, signed } from '../format.js';
import { markedRate } from '../rates.js';
import { coverageNote } from '../coverage.js';
import Sparkline from './Sparkline.vue';
import ConfidenceBadge from './ConfidenceBadge.vue';
import InfoPopover from './InfoPopover.vue';
import { LEGEND, LEGEND_LABEL } from '../confidence.js';
import Uncertain from '../components/Uncertain.vue';
import { PAUSE_TITLE } from './stats.js';

const props = defineProps({
  totals: { type: Object, required: true },
  cumulative: { type: Array, default: () => [] },
  inventory: { type: Number, default: null },
  inventoryUnpriced: Boolean,
  pauseHideout: Boolean,
  // Abaixo de 1100 px: cards mais baixos, número de 24 px e sparkline de 32 px.
  compact: Boolean,
  // Tempo de sessão e Div/h com Hideout só existem na sessão ativa com o período "Tudo".
  inSession: Boolean,
  // Inventário de agora: só faz sentido ao lado dos números da sessão ativa.
  showInventory: Boolean,
  // Dados do período ainda a caminho: os números ficam apagados, sem fingir que são zero.
  waiting: Boolean,
  // Confiança do lucro dos mapas mostrados (null sem mapas).
  confidence: { type: Object, default: null },
  // Mapas de ligas diferentes somados (league.js mixedNote: { text, short, warn }) ou null.
  mixed: { type: Object, default: null },
});
const SESSION_ONLY = 'Aparece com a sessão ativa e o período "Tudo".';
// Carregando: nenhum número aparece, para não passar por dado real.
const shown = (waiting, text) => (waiting ? '—' : text);
// Taxa com pouco tempo é extrapolação (régua v2, item 16): "—" < 5 min, "~" até 10 min. O tempo e a marca são os dos mapas que
// estão na conta (nunca a confiança da sessão).
const mapRate = computed(() => markedRate(props.totals.perHour, props.totals.rateSeconds, props.totals.rateLevel, props.totals.leftOut));
// Mapas fora do Div/h (lucro parcial ou aguardando a leitura): o card diz quantos sustentam a taxa.
const coverage = computed(() => coverageNote(props.totals.coverage));
const realRate = computed(() => markedRate(props.totals.realPerHour, props.totals.realRateSeconds, props.totals.realRateLevel, props.totals.leftOut));
const inventoryNote = computed(() => {
  if (props.waiting || !props.inventoryUnpriced) return '';
  return props.inventory == null ? 'Nenhum item com cotação' : 'Subtotal dos itens com cotação';
});

// A legenda abre sem tapar este cartão, se couber na janela.
const profitCard = ref(null);

const card = (compact) => ['min-w-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 flex flex-col', compact ? 'pt-3 pb-2' : 'min-h-28 pt-3 pb-3'];
const big = (compact) => ['num-display leading-none', compact ? 'text-[24px]' : 'text-[28px]'];
// Valor nunca quebra ("5 min 34 s" a 200% de zoom); o rótulo é que encurta, com reticências.
const row = 'flex items-baseline justify-between gap-2 whitespace-nowrap [&>:first-child]:min-w-0 [&>:first-child]:truncate';
</script>

<template>
  <div
    :class="[
      'grid gap-4',
      showInventory ? 'grid-cols-[1.2fr_1.2fr_1fr_0.8fr]' : 'grid-cols-[1.2fr_1.2fr_1fr]',
      'shrink-0 transition-opacity motion-reduce:transition-none',
      waiting && 'opacity-40',
    ]"
    :aria-busy="waiting"
  >
    <article ref="profitCard" :class="[card(compact), '@container']">
      <div class="flex flex-wrap items-baseline justify-between gap-x-2 min-w-0">
        <span class="inline-flex items-center gap-1"
          ><span class="label">Lucro</span
          ><span class="inline-flex self-center -my-1"><InfoPopover :label="LEGEND_LABEL" :items="LEGEND" :keep="() => profitCard" /></span
        ></span>
        <span v-if="!waiting" class="font-mono text-[11px] text-slate-300 truncate">loot {{ div(totals.gross) }} · custo {{ div(totals.cost) }}</span>
      </div>
      <div class="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1 min-w-0">
        <span :class="[big(compact), waiting ? 'text-slate-400' : totals.loot < 0 ? 'text-rose-300' : 'text-emerald-300']"
          ><Uncertain :confidence="waiting ? null : confidence" mark-size="0.6em">{{ shown(waiting, signed(totals.loot)) }}</Uncertain></span
        >
        <span class="text-[12px] text-slate-300">div</span>
        <!-- Card estreito (< 300 px): o selo desce para uma linha própria, sem passar do card. -->
        <ConfidenceBadge
          v-if="!waiting && confidence"
          class="ml-auto self-center max-w-full @max-[300px]:ml-0 @max-[300px]:basis-full"
          :confidence="confidence"
        />
      </div>
      <!-- Ligas somadas: uma linha aqui, junto do lucro que ela qualifica (antes era uma faixa a mais no topo). -->
      <p
        v-if="!waiting && mixed"
        role="status"
        :class="['mt-1 text-[11px] leading-tight truncate', mixed.warn ? 'text-amber-200' : 'text-slate-300']"
        :title="mixed.text"
      >
        {{ mixed.short }}
      </p>
      <div v-if="waiting" class="mt-auto" :style="{ height: `${compact ? 32 : 28}px` }"></div>
      <Sparkline
        v-else
        class="mt-auto"
        :points="cumulative"
        color="#34d399"
        :height="compact ? 32 : 28"
        zero
        :format="(v) => `${signed(v)} div`"
        :end-label="(v) => (v === 0 ? '0' : signed(v))"
      />
    </article>

    <article :class="card(compact)">
      <div class="label">Div/h em mapa</div>
      <div class="mt-2 flex items-baseline gap-2">
        <span :class="[big(compact), 'text-slate-100']" :title="mapRate.title">{{ shown(waiting, mapRate.text) }}</span>
        <span class="text-[12px] text-slate-300">div/h</span>
      </div>
      <div class="mt-auto flex items-center gap-1 text-[12px] text-slate-300" :title="pauseHideout ? PAUSE_TITLE : 'Conta também o tempo no Hideout'">
        Div/h com Hideout
        <span v-if="waiting" class="font-mono text-slate-300">—</span>
        <span v-else-if="!inSession && totals.realPerHour == null" class="text-[11px] text-slate-300" :title="SESSION_ONLY">só na sessão ativa</span>
        <span v-else class="font-mono text-slate-200" :title="realRate.title">{{ realRate.text }}</span>
        <PauseIcon v-if="pauseHideout" class="w-3 h-3" aria-hidden="true" />
      </div>
    </article>

    <article :class="[card(compact), 'justify-between text-[12px] leading-4']">
      <div :class="row">
        <span class="label" title="Tempo em mapa">{{ compact ? 'Em mapa' : 'Tempo em mapa' }}</span><span class="font-mono text-slate-200">{{
          shown(waiting, durationWords(totals.seconds))
        }}</span>
      </div>
      <div :class="row">
        <span class="label flex items-center gap-1" title="Tempo de sessão">
          {{ compact ? 'Sessão' : 'Tempo de sessão' }}
          <span v-if="pauseHideout" class="text-slate-400" :title="PAUSE_TITLE" role="img" :aria-label="PAUSE_TITLE"><PauseIcon class="w-3 h-3" /></span>
        </span>
        <span v-if="waiting" class="font-mono text-slate-300">—</span>
        <span v-else-if="!inSession && totals.sessionSeconds == null" class="text-[11px] text-slate-300" :title="SESSION_ONLY">só na sessão ativa</span>
        <span v-else class="font-mono text-slate-200">{{ totals.sessionSeconds == null ? '—' : durationWords(totals.sessionSeconds) }}</span>
      </div>
      <div :class="row">
        <span class="label">Mapas</span
        ><span class="font-mono text-slate-100"
          >{{ shown(waiting, totals.count)
          }}<span v-if="!waiting && coverage" class="ml-1 text-[11px] text-amber-300" :title="coverage.title">· {{ coverage.short }}</span></span
        >
      </div>
      <div :class="row">
        <span class="label" title="Média por mapa">Média/mapa</span
        ><span class="font-mono text-slate-200">{{ shown(waiting, durationWords(totals.average)) }}</span>
      </div>
      <div :class="row">
        <span class="label">Mortes</span
        ><span :class="['font-mono', totals.deaths ? 'text-rose-300' : 'text-slate-300']">{{ shown(waiting, totals.deaths) }}</span>
      </div>
    </article>

    <article v-if="showInventory" :class="card(compact)">
      <div class="label">Inventário</div>
      <div class="mt-2 flex items-baseline gap-2">
        <span :class="[big(compact), 'text-slate-100']" :title="inventoryNote || undefined">
          {{ inventory == null || waiting ? '—' : div(inventory) }}<template v-if="inventoryNote"> ?</template>
        </span>
        <span v-if="!inventoryNote || inventory != null" class="text-[12px] text-slate-300">div</span>
      </div>
      <div class="mt-auto text-[11px] leading-snug text-slate-300">Última grade lida no Hideout</div>
    </article>
  </div>
</template>
