// Regras de exibição das estatísticas da Sprint 5 (o cálculo é do motor, campo `stats`).
import { signed, signedRate, writable } from '../format.js';
import { RATE_MIN_SECONDS, markedRate, outText } from '../rates.js';

// Abaixo disso o motor manda os campos null: a faixa e a comparação ainda não dizem nada.
export const MIN_RUNS = 5;
// Estratégia vencedora com menos mapas que isso ganha o aviso "amostra pequena".
export const SMALL_SAMPLE = 10;
export const JACKPOT_TITLE = 'Jackpot: mapa fora da curva';
export const PAUSE_TITLE = 'Pausa no Hideout ligada: o tempo no Hideout não conta na sessão nem no Div/h com Hideout';
export const NO_STRATEGY = 'Sem estratégia';

// Glossário único (dashboard, overlay e configurações usam os mesmos termos).
export const GLOSSARY = [
  ['~', 'estimativa. Algum valor da conta é incerto ou ficou de fora. No Div/h, também pode indicar menos de 10 min de mapa.'],
  ['Mediana', 'lucro do mapa do meio: metade dos mapas lucrou mais, metade menos.'],
  ['Faixa típica', 'onde cai a metade do meio dos mapas.'],
  ['Jackpot', 'mapa fora da curva, bem acima do normal.'],
  ['Sem jackpot', 'lucro mediano sem os jackpots: o que a estratégia rende normalmente.'],
  ['Div/h em mapa', 'lucro por hora contando só o tempo dentro dos mapas.'],
  ['Div/h com Hideout', 'lucro por hora contando também o tempo no Hideout. É a métrica que decide a melhor estratégia.'],
];

export const enough = (group) => (group?.runs || 0) >= MIN_RUNS;
export const strategyName = (row) => row?.profile_name || NO_STRATEGY;

export function missingText(runs) {
  const done = runs || 0;
  const left = Math.max(0, MIN_RUNS - done);
  return left === 1 ? `Falta 1 mapa (${done} de ${MIN_RUNS})` : `Faltam ${left} mapas (${done} de ${MIN_RUNS})`;
}
// Mapas "?" que o motor deixou fora das contas da linha (`left_out`); vazio quando não há. Sem dizer isso, "faltam 5" com
// mapas feitos pareceria perda de mapas.
export const leftOutShort = (row) => (row?.left_out > 0 ? ` · ${row.left_out} fora (?)` : '');
export const leftOutText = (row) => outText(row?.left_out);

// Os percentis e o Div/h vêm do mesmo conjunto de mapas. A marca do lucro independe da duração da taxa.
export const markEstimate = (text, level) => (level === 'approx' ? `~${text}` : text);
export const profitText = (row, key) => (writable(row?.[key]) ? markEstimate(signed(row[key]), row.rate_level) : '—');
export const profitTitle = (row, key) =>
  row?.rate_level === 'approx' && writable(row[key]) ? 'Lucro estimado (~): algum mapa da conta tem lucro estimado' : undefined;

// Métrica de decisão: Div/h com Hideout; sem ela, Div/h em mapa.
const MIN_SPAN = 1e-5;
const REAL = 'div_per_hour_real';
const SECONDS = { [REAL]: 'real_seconds', div_per_hour_map: 'map_seconds' };
// O Div/h de uma linha como a tela o escreve ({ text, title, state }): "—" com menos de 5 min na conta e "~" até 10 min ou com
// mapa estimado, como nos cards. Motor que não manda o tempo da linha: a taxa vale como veio.
export function rowRate(row, key) {
  const rate = markedRate(row?.[key], row?.[SECONDS[key]] ?? Infinity, row?.rate_level, row?.left_out);
  return row?.[key] == null && !(row?.[SECONDS[key]] < RATE_MIN_SECONDS) ? { ...rate, title: '' } : rate;
}
// Só a taxa que a tabela mostra decide: ordem, barras, vencedor e veredito não usam uma que ela esconde.
const usable = (row, key) => (writable(row?.[key]) && rowRate(row, key).state !== 'none' ? row[key] : null);
export const decision = (row) => usable(row, REAL) ?? usable(row, 'div_per_hour_map');
const decisionKey = (row) => (usable(row, REAL) == null && usable(row, 'div_per_hour_map') != null ? 'div_per_hour_map' : REAL);
export const decisionRate = (row) => rowRate(row, decisionKey(row));
// Linha com amostra cuja taxa existe no motor e fica escondida por falta de tempo.
const tooShort = (row) => enough(row) && decision(row) == null && Object.keys(SECONDS).some((key) => writable(row[key]));
export const someTooShort = (rows) => Boolean(rows?.some(tooShort));
// O teste do motor ("diferença real" ou "ainda é ruído") é entre as duas primeiras pela taxa dele. Se uma delas está escondida,
// ele fala de outra dupla: não vale. `rows`: as linhas do mesmo grupo; `id`: o que o motor manda em `first` e `second`.
const ident = (x) => (x && typeof x === 'object' ? JSON.stringify([x.area, x.area_level ?? null, x.profile_id ?? null]) : String(x ?? null));
function pairNoise(noise, rows, id) {
  const hidden = (rows || []).filter(tooShort).map((row) => ident(id(row)));
  return noise && !hidden.includes(ident(noise.first)) && !hidden.includes(ident(noise.second)) ? noise : null;
}
export const strategyNoise = (stats) => pairNoise(stats?.noise, stats?.strategies, (row) => row.profile_id);
export const mapNoise = (stats) => pairNoise(stats?.map_noise, stats?.by_map, (row) => row);
export const levelNoise = (stats) => pairNoise(stats?.level_noise, stats?.by_level, (row) => row.level);
// Taxa que aparece como 0.00 (resto de soma) vale zero numa comparação: dividir por ela daria "9009009009009008000% acima".
const RATE_FLOOR = 0.005;
export function leadPercent(first, second) {
  if (!(first >= RATE_FLOOR) || !(second >= RATE_FLOOR)) return null;
  const percent = Math.round((first / second - 1) * 100);
  return writable(percent) ? percent : null;
}
// Largura de escala para barras e faixas: resto de soma não vira a escala inteira.
export const spanOf = (lo, hi) => (hi - lo >= MIN_SPAN ? hi - lo : 1);

// Momento das runs jackpot em ms: o histórico compara pelo instante, não pelo texto do ISO.
export function jackpotMoments(stats) {
  const moments = new Set();
  for (const group of stats?.by_map || []) {
    for (const iso of group.jackpot_runs || []) {
      const time = new Date(iso).getTime();
      if (!Number.isNaN(time)) moments.add(time);
    }
  }
  return moments;
}

export const isJackpot = (moments, run) => moments.has(new Date(run.started_at).getTime());

const byDecision = (a, b) => {
  const [x, y] = [enough(a) ? decision(a) : null, enough(b) ? decision(b) : null];
  if (x == null && y == null) return (b.runs || 0) - (a.runs || 0);
  if (x == null) return 1;
  if (y == null) return -1;
  return y - x;
};

// Agrupa por mapa (e nível) e ordena pelo rendimento: grupos pela maior Div/h, linhas pela Div/h,
// e as linhas sem amostra no fim do grupo.
export function groupByMap(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    // Mapa × nível: o mesmo mapa em níveis diferentes vira grupos separados.
    const key = `${row.area || row.area_name || '?'}|${row.area_level ?? ''}`;
    if (!groups.has(key)) groups.set(key, { area: key, name: row.area_name || row.area || 'Mapa', level: row.area_level ?? null, rows: [] });
    groups.get(key).rows.push(row);
  }
  const list = [...groups.values()];
  for (const group of list) group.rows.sort(byDecision);
  return list.sort((a, b) => byDecision(a.rows[0], b.rows[0]));
}

export const rankStrategies = (rows) => [...(rows || [])].sort(byDecision);

// Os três vereditos do topo da vista.
// "ainda é ruído (faltam ~14 mapas)": o mesmo texto no card, no painel e no "Por nível".
export function noiseText(noise) {
  if (noise?.maps_needed == null) return 'ainda é ruído (medianas empatadas)';
  if (noise.over_limit) return 'ainda é ruído (faltam mais de 500 mapas)';
  return `ainda é ruído (faltam ~${noise.maps_needed} ${noise.maps_needed === 1 ? 'mapa' : 'mapas'})`;
}
// Com os intervalos de 95% das duas primeiras se cruzando, ninguém é coroado.
export const isNoise = (noise) => noise?.status === 'noise';

// A linha embaixo da melhor estratégia. Nunca um número que a tabela logo abaixo desminta: fala só das que têm amostra, com
// o valor de verdade da segunda e o nome da taxa (quem tem menos de 5 mapas não entra na conta).
function verdictNote(strategies, ranked) {
  const [first, second] = ranked;
  if (!first) return null;
  if (!second) {
    const others = strategies.filter((row) => row !== first && enough(row)).length;
    if (others) return others === 1 ? 'A outra com amostra ainda não tem Div/h' : 'As outras com amostra ainda não têm Div/h';
    return 'Única estratégia com amostra';
  }
  const lead = leadPercent(decision(first), decision(second));
  if (lead != null) {
    const level = [first, second].some((row) => decisionRate(row).state !== 'firm') ? 'approx' : 'firm';
    return `${markEstimate(`${lead}%`, level)} acima de ${strategyName(second)}`;
  }
  // Só as com amostra e taxa na tela: de uma escondida por falta de tempo não se sabe se passa, e a de menos de 5 mapas pode passar.
  const which = ranked.length === 2 ? 'A outra com amostra e Div/h não passa de' : 'As outras com amostra e Div/h não passam de';
  return `${which} ${rateLabel(decision(second), decisionRate(second).text)} ${decisionKey(second) === REAL ? 'com Hideout' : 'em mapa'}`;
}

export function verdicts(stats) {
  const ranked = rankStrategies(stats?.strategies).filter((row) => enough(row) && decision(row) != null);
  const [first] = ranked;
  const [noise, mapTest] = [strategyNoise(stats), mapNoise(stats)];
  // Sem o teste da dupla que está na tela, a primeira é só a provável.
  const unsure = (test, sent) => isNoise(test) || Boolean(sent && !test);
  const best = first && {
    uncertain: unsure(noise, stats?.noise),
    noise,
    name: strategyName(first),
    value: decision(first),
    rate: decisionRate(first),
    small: (first.runs || 0) < SMALL_SAMPLE,
    note: verdictNote(stats?.strategies || [], ranked),
  };
  const maps = (stats?.by_map || []).filter((row) => enough(row) && decision(row) != null).sort(byDecision);
  const map = maps[0] && {
    name: maps[0].area_name || maps[0].area,
    strategy: strategyName(maps[0]),
    level: maps[0].area_level ?? null,
    value: decision(maps[0]),
    rate: decisionRate(maps[0]),
    uncertain: unsure(mapTest, stats?.map_noise),
    noise: mapTest,
  };
  const overall = stats?.overall;
  const typical = enough(overall) && writable(overall.p50) && { value: overall.p50, low: overall.p25, high: overall.p75 };
  return { best, map, typical };
}

// Marcas "redondas" do eixo (3 a 5) cobrindo [lo, hi], sempre com o zero. Faixa que não é finita, ou menor que a menor
// casa da marca (resto de soma, como 5,55e-17), fica só com o zero.
export function axisTicks(lo, hi) {
  const span = hi - lo;
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || !Number.isFinite(span) || span < MIN_SPAN) return [0];
  const raw = span / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => span / s <= 4) || power * 10;
  const first = Math.ceil(lo / step - 1e-9);
  const count = Math.min(6, Math.floor(hi / step + 1e-9) - first + 1);
  return Array.from({ length: count }, (_, i) => Number(((first + i) * step).toFixed(6)));
}

export const percent = (rate) => (rate == null || !writable(Number(rate)) ? '—' : `${Math.round(rate * 100)}%`);
// `text`: a taxa já escrita com a marca dela (rowRate).
export const rateLabel = (value, text = signedRate(value)) => (value == null || !writable(Number(value)) ? '—' : `${text} div/h`);

// Nível da área: "nível 79". Runs antigas não têm (null).
export const levelText = (level) => (level == null ? 'nível ?' : `nível ${level}`);
