// Números do período na vista Mapas (G1). A lista do `history` traz só os mapas mais recentes; os números vêm do motor
// (truediv/period_totals.py) e contam todos os mapas, menos o que está em andamento: ele muda a cada segundo e vem
// também no `state`. Aqui ele entra uma vez só, com a versão mais nova das duas mensagens, e entram os mapas que
// começaram depois da resposta do motor. Motor antigo (sem `totals`): a soma da lista, como antes.
import { combineConfidence } from '../confidence.js';
import { inSeal, rateTotals } from '../coverage.js';
import { perTime } from '../format.js';
import { ALL_SESSIONS } from './sessions.js';

export const keyOf = (run) => `${run.started_at}|${run.seed}`;

// Mapa que não dá para somar (truediv/run_check.py): o motor já o tira de tudo. Se um número não finito chegar mesmo
// assim (vira null no caminho), o mapa fica fora da soma: null somaria 0 no lucro e o tempo inteiro no Div/h.
const sound = (run) => [run.loot_divine, run.cost_divine, run.profit_divine, run.seconds].every(Number.isFinite);

// `history`: a mensagem do motor; `live`: o último `state`; `stateIsNewer`: o `state` chegou depois do `history`.
// Devolve { rows, parts, added }: a lista que a tela mostra, os mapas a somar por cima dos totais do motor e quantos
// deles o motor ainda não tinha contado.
export function periodRuns({ runs, totals, session }, live, stateIsNewer) {
  // O `state` só fala dos mapas da sessão ativa: vale se ela é a que os totais conhecem e está no que foi pedido.
  const follows = stateIsNewer && live.session_info?.id === totals.active && [ALL_SESSIONS, totals.active].includes(session);
  const fromState = new Map();
  for (const run of follows ? [...(live.runs || []), live.current] : []) if (run && sound(run)) fromState.set(keyOf(run), run);
  const listed = new Set(runs.map(keyOf));
  // Número acima de `known`: começou depois do `history`. Até `known`, já está na soma (ou é de antes do período).
  const added = [...fromState.values()].filter((run) => run.number > totals.known && !listed.has(keyOf(run))).sort((a, b) => b.number - a.number);
  const openKey = totals.open ? keyOf(totals.open) : null;
  const open = fromState.get(openKey);
  return {
    // Sem nada do `state`, a mesma lista: a tela não refaz a soma do loot a cada segundo.
    rows: added.length || open ? [...added, ...runs.map((run) => (keyOf(run) === openKey ? open || run : run))] : runs,
    parts: totals.open ? [...added, open || totals.open] : added,
    added: added.length,
  };
}

// Soma dos números de `parts` por cima de `base` (os totais do motor; null = do zero).
export function sumPeriod(parts, base = null) {
  const sum = (field, start = 0) => parts.reduce((total, run) => total + run[field], start);
  const seconds = sum('seconds', base?.map_seconds);
  const count = (base?.runs ?? 0) + parts.length;
  // Div/h em mapa: só os mapas que entram na taxa, com o lucro e o tempo dos mesmos mapas (coverage.js).
  const rates = rateTotals(parts, base ? { profit: base.rate_divine, seconds: base.rate_map_seconds, level: base.rate_level, ...base.coverage } : undefined);
  return {
    loot: sum('profit_divine', base?.loot_divine),
    gross: sum('loot_divine', base?.gross_divine),
    cost: sum('cost_divine', base?.cost_divine),
    seconds,
    count,
    average: count ? seconds / count : 0,
    perHour: perTime(rates.profit, rates.seconds),
    rateSeconds: rates.seconds,
    rateLevel: rates.level, // "approx": a taxa sai marcada "~"
    leftOut: rates.left_out, // mapas "?" fora da taxa
    coverage: rates,
    deaths: sum('deaths', base?.deaths),
  };
}

// Só com um mapa esperando a volta, sem dúvida nenhuma nele, ainda não há selo (null).
export const periodConfidence = (parts, base = null) => combineConfidence(parts.filter(inSeal), base?.confidence ?? null);

const NOISE = 1e-9; // diferença de arredondamento entre a soma do motor e a da lista, não um mapa

// Lucro acumulado, do mapa mais antigo da lista ao mais novo. Com mapas fora da lista, a curva parte do acumulado
// deles e termina sempre em `total`, o lucro mostrado ao lado.
export function cumulativeProfit(chronological, total, label) {
  const older = total - chronological.reduce((sum, run) => sum + run.profit_divine, 0);
  let sum = Math.abs(older) < NOISE ? 0 : older;
  return chronological.map((run, index) => {
    sum += run.profit_divine;
    return { value: index === chronological.length - 1 ? total : sum, label: label(run) };
  });
}
