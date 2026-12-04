import { t } from './i18n/index.js';
// Regra única dos números (motor: truediv/coverage.py). Cada mapa traz `state` e `confidence.level`:
// - waiting: a entrada em andamento ainda não tem a volta lida (no mapa, ou leitura pendente);
// - partial: alguma entrada ficou sem leitura (o loot é um piso, "lucro parcial");
// - confirmed: todas as entradas lidas (loot zero aqui é zero confirmado).
// Os totais somam todos os mapas. As taxas (Div/h) deixam de fora só o mapa de lucro "?" (leitura incompleta ou mais
// da metade do loot sem preço: o motor decide o nível) e o que espera a volta, com o lucro e o tempo dos mesmos mapas.
// O mapa "~" entra, e a taxa sai marcada "~". Sem mapa nenhum, a taxa não existe.
import { perTime, list } from './format.js';

export const isConfirmed = (run) => run?.state === 'confirmed';

// O mapa entra no Div/h? A mesma conta de `coverage.Figures.in_rate`.
export const inRate = (run) => isConfirmed(run) && run.confidence?.level !== 'unknown';

// O mapa conta no selo de um conjunto (período ou sessão)? A mesma regra de `coverage.in_seal`: o que espera a volta não é
// firme ainda, e a dúvida dele ("~" ou "?") conta, porque o que ele já trouxe está no total.
export const inSeal = (run) => run?.state !== 'waiting' || run.confidence?.level !== 'firm';

// Mapa aguardando a primeira leitura: o saldo dele é só o custo de entrada, não um prejuízo.
// Depois de uma volta lida sem drops o mapa é `confirmed` e mostra o resultado (zero confirmado).
export const costOnly = (run) => run?.state === 'waiting' && !run.loot?.length;

const STATES = ['confirmed', 'partial', 'waiting'];
// A marca de uma taxa quando entra mais um mapa: "approx" ("~") se algum é "~", e null sem mapa nenhum.
const withLevel = (level, run) => (level === 'approx' || run.confidence?.level === 'approx' ? 'approx' : 'firm');

// Numerador e denominador do Div/h em mapa de uma lista de mapas, a marca dele (`level`), quantos mapas entraram
// (`counted`), quantos "?" ficaram de fora (`left_out`) e quantos há em cada estado.
// `start`: a conta já feita pelo motor para os outros mapas do período (mesmos campos).
export function rateTotals(runs, start = {}) {
  const totals = { profit: 0, seconds: 0, confirmed: 0, partial: 0, waiting: 0, counted: 0, left_out: 0, level: null, ...start };
  for (const run of runs || []) {
    if (!STATES.includes(run.state)) continue;
    totals[run.state] += 1;
    if (run.state === 'waiting') continue; // ainda sem resultado: nem entra nem é "?"
    if (!inRate(run)) {
      totals.left_out += 1;
      continue;
    }
    totals.counted += 1;
    totals.profit += run.profit_divine;
    totals.seconds += run.seconds;
    totals.level = withLevel(totals.level, run);
  }
  return totals;
}

// Quantos mapas sustentam o Div/h. Nunca "confirmados": o "?" lido também é, e fica fora da conta.
const using = (n) => (n > 1 ? t('common.coverage.usesCountedMaps', { n }) : n ? t('common.coverage.usesCountedMap') : t('common.coverage.mapsCounted'));

// { short, title } quando nem todo mapa entra nas taxas; null se todos entram (nada a avisar).
// `coverage`: { counted, left_out, waiting } do motor (state.session.coverage, recibo) ou de rateTotals.
export function coverageNote(coverage) {
  if (!coverage) return null;
  const { counted = coverage.confirmed ?? 0, left_out: left = coverage.partial ?? 0, waiting = 0 } = coverage;
  if (!left && !waiting) return null;
  const parts = [];
  if (left) parts.push(t('common.coverage.incompleteProfit', { left }));
  if (waiting) parts.push(t('common.coverage.awaitingReturnCapture', { waiting }));
  return {
    short: t('common.coverage.counted', { counted }),
    title: t('common.coverage.divHExcluded', { value1: using(counted), value2: list(parts) }),
  };
}

// Div/h de um mapa na tabela: o de lucro "?" e o que espera a volta não têm taxa e dizem por quê.
export const rateWaiting = () => t('common.coverage.waitingReturnCapture');
export const ratePartial = () => t('common.coverage.partialProfitOneEntryCapturedSo');
export const rateUnknown = () => t('common.coverage.incompleteProfitMapExcludedDivH');
export function rateBlocked(run) {
  if (inRate(run)) return '';
  if (run?.state === 'waiting') return rateWaiting();
  return isConfirmed(run) ? rateUnknown() : ratePartial();
}

// O Div/h de um mapa só, igual na tabela, no overlay e na barra mínima: { value, level, blocked }. `value` null = não
// existe (`blocked` diz por quê; vazio: falta tempo de mapa); `level` "approx" = a taxa sai marcada "~".
export function mapRate(run) {
  const blocked = rateBlocked(run);
  if (blocked) return { value: null, level: null, blocked };
  return { value: perTime(run.profit_divine, run.seconds), level: withLevel(null, run), blocked };
}
