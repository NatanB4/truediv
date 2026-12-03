<script setup>
// Vista "Estatísticas": no topo, três vereditos (no lugar dos KPIs da sessão) e para onde vai
// o tempo; embaixo, o detalhe por mapa (e nível), por estratégia (com "ainda é ruído?") e por
// nível. Tudo do período escolhido no cabeçalho.
// A partir de 1280 px os painéis ficam lado a lado; abaixo disso empilham. Os painéis crescem
// com o conteúdo e só a vista rola (sem rolagem dentro de rolagem).
import { computed, inject } from 'vue';
import LevelStats from './LevelStats.vue';
import MapStats from './MapStats.vue';
import StrategyCompare from './StrategyCompare.vue';
import TimeSplit from './TimeSplit.vue';
import { TOO_SHORT } from '../rates.js';
import {
  MIN_RUNS,
  SMALL_SAMPLE,
  someTooShort,
  leftOutText,
  levelNoise,
  levelText,
  noiseText,
  profitText,
  profitTitle,
  rateLabel,
  strategyNoise,
  verdicts,
} from './stats.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // stats.periods[range] ou null enquanto o motor não mandou.
  period: { type: Object, default: null },
});

const verdict = computed(() => verdicts(props.period));
const mapContext = computed(() => {
  const map = verdict.value.map;
  return map ? `com ${map.strategy}${map.level != null ? ` · ${levelText(map.level)}` : ''}` : '';
});
const waiting = computed(() => !props.period);
const leftOut = computed(() => leftOutText(props.period?.overall));
const empty = `Aparece com ${MIN_RUNS} mapas neste período`;
const card = 'h-24 min-w-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 pt-3 pb-3 flex flex-col';
</script>

<template>
  <div class="flex-1 min-h-0 overflow-y-auto flex flex-col gap-4">
    <div class="grid grid-cols-3 gap-4 shrink-0">
      <article :class="card">
        <div class="label">{{ verdict.best?.uncertain ? 'Provável melhor estratégia' : 'Melhor estratégia' }}</div>
        <template v-if="verdict.best">
          <div class="mt-1 flex items-baseline gap-2 min-w-0">
            <span :class="['num-display text-[24px] leading-7 truncate', verdict.best.uncertain ? 'text-slate-400' : 'text-slate-100']">{{
              verdict.best.name
            }}</span>
            <span class="shrink-0 font-mono text-[13px] text-slate-300" :title="verdict.best.rate.title || undefined">{{
              rateLabel(verdict.best.value, verdict.best.rate.text)
            }}</span>
          </div>
          <div v-if="verdict.best.uncertain && verdict.best.noise" class="mt-auto text-[12px] text-slate-300 truncate">{{ noiseText(verdict.best.noise) }}</div>
          <div v-else class="mt-auto text-[12px] text-slate-300 truncate">
            {{ verdict.best.note }}<template v-if="verdict.best.small"> · amostra pequena (menos de {{ SMALL_SAMPLE }} mapas)</template>
          </div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{
            waiting
              ? waitText('Carregando as estatísticas…')
              : someTooShort(period?.strategies)
                ? TOO_SHORT
                : `Exige ${MIN_RUNS} mapas na mesma estratégia e Div/h calculável neste período.`
          }}
        </div>
      </article>

      <article :class="card">
        <div class="label">{{ verdict.map?.uncertain ? 'Provável melhor mapa' : 'Melhor mapa' }}</div>
        <template v-if="verdict.map">
          <div class="mt-1 flex items-baseline gap-2 min-w-0">
            <span :class="['num-display text-[24px] leading-7 truncate', verdict.map.uncertain ? 'text-slate-400' : 'text-slate-100']">{{
              verdict.map.name
            }}</span>
            <span class="shrink-0 font-mono text-[13px] text-slate-300" :title="verdict.map.rate.title || undefined">{{
              rateLabel(verdict.map.value, verdict.map.rate.text)
            }}</span>
          </div>
          <!-- Com ruído, o aviso vem primeiro (nunca é cortado); o contexto segue e fica no title. -->
          <div
            v-if="verdict.map.uncertain && verdict.map.noise"
            class="mt-auto text-[12px] text-slate-300 truncate"
            :title="`${noiseText(verdict.map.noise)} · ${mapContext}`"
          >
            <span class="text-slate-300">{{ noiseText(verdict.map.noise) }}</span> · {{ mapContext }}
          </div>
          <div v-else class="mt-auto text-[12px] text-slate-300 truncate">{{ mapContext }}</div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{
            waiting
              ? waitText('Carregando as estatísticas…')
              : someTooShort(period?.by_map)
                ? TOO_SHORT
                : `Exige ${MIN_RUNS} mapas do mesmo tipo, nível e estratégia, com Div/h calculável neste período.`
          }}
        </div>
      </article>

      <article :class="card">
        <div class="label">Lucro típico por mapa</div>
        <template v-if="verdict.typical">
          <div class="mt-1 flex items-baseline gap-2">
            <span class="num-display text-[24px] leading-7 text-slate-100" :title="profitTitle(period.overall, 'p50')">{{
              profitText(period.overall, 'p50')
            }}</span>
            <span class="text-[12px] text-slate-300">div</span>
          </div>
          <div class="mt-auto text-[12px] text-slate-300 truncate" :title="profitTitle(period.overall, 'p25')">
            metade dos mapas entre {{ profitText(period.overall, 'p25') }} e {{ profitText(period.overall, 'p75')
            }}<template v-if="leftOut"> · {{ leftOut }}</template>
          </div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{ waiting ? waitText('Carregando as estatísticas…') : empty }}<template v-if="!waiting && leftOut"> · {{ leftOut }}</template>
        </div>
      </article>
    </div>

    <TimeSplit :time="period?.time ?? null" :waiting="waiting" />

    <div class="shrink-0 flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] xl:items-start">
      <div class="flex flex-col gap-4">
        <MapStats :rows="period?.by_map || []" :waiting="waiting" />
        <LevelStats :rows="period?.by_level || []" :noise="levelNoise(period)" :waiting="waiting" />
      </div>
      <StrategyCompare :strategies="period?.strategies || []" :noise="strategyNoise(period)" :waiting="waiting" />
    </div>
  </div>
</template>
