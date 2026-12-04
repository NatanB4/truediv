import { list, number } from '../format.js';
import { isSingular, t } from '../i18n/index.js';
// Por que a tabela de drops está vazia ou menor que o histórico. O motor manda `outside` com a resposta
// (truediv/map_drops.py, left_out): quantos mapas do pedido entraram (`counted`) e quantos ficaram de fora, por motivo.
// Só funções puras, testadas em tools/map_drops_checks.mjs. Campo que falta, motor antigo ou motivo que esta tela não
// conhece: a frase nunca diz "nenhum mapa gravado" nem "os N mapas", só o que dá para afirmar.

import { REASONS as CONFIDENCE_REASONS } from '../confidence.js';

const UNKNOWN = 'unknown'; // no protocolo: a tabela dos mapas sem liga registrada (league.js)

const say = (one, many = one) => [one, many];
// label: na lista de motivos ("2 em andamento"); alone: sem o número ("1 mapa de fora: ficou aberto"), se mudar;
// all: quando é o motivo de todos ("O único mapa está em andamento").
const REASONS = {
  partial: {
    get label() {
      return say(t('dashboard.maps.exclusions.partialProfitEntryCaptured'));
    },
    get all() {
      return say(t('dashboard.maps.exclusions.partialProfitEntryCaptured2'), t('dashboard.maps.exclusions.partialProfitEntryCaptured3'));
    },
  },
  open: {
    get label() {
      return say(t('dashboard.maps.exclusions.progress'));
    },
    get all() {
      return say(t('dashboard.maps.exclusions.progress2'), t('dashboard.maps.exclusions.progress3'));
    },
  },
  unfinished: {
    get label() {
      return say(t('dashboard.maps.exclusions.leftOpen'), t('dashboard.maps.exclusions.leftOpen2'));
    },
    get alone() {
      return say(t('dashboard.maps.exclusions.leftOpen3'), t('dashboard.maps.exclusions.leftOpen4'));
    },
    get all() {
      return say(t('dashboard.maps.exclusions.leftOpen3'), t('dashboard.maps.exclusions.leftOpen4'));
    },
  },
  unreadable: { counted: CONFIDENCE_REASONS.unreadable },
  other_league: {
    get label() {
      return say(t('dashboard.maps.exclusions.anotherLeague'));
    },
    get all() {
      return say(t('dashboard.maps.exclusions.anotherLeague2'), t('dashboard.maps.exclusions.anotherLeague3'));
    },
  },
  no_league: {
    get label() {
      return say(t('dashboard.maps.exclusions.recordedLeague'));
    },
    get all() {
      return say(t('dashboard.maps.exclusions.recordedLeague2'), t('dashboard.maps.exclusions.recordedLeague3'));
    },
  },
};
// Na tabela dos mapas sem liga registrada, "outra liga" é qualquer mapa que tem liga.
const WITH_LEAGUE = {
  get label() {
    return say(t('dashboard.maps.exclusions.recordedLeague4'));
  },
  get all() {
    return say(t('dashboard.maps.exclusions.recordedLeague5'), t('dashboard.maps.exclusions.recordedLeague6'));
  },
};
const textsOf = (reason, league) => (reason === 'other_league' && league === UNKNOWN ? WITH_LEAGUE : REASONS[reason]);

const isCount = (value) => Number.isInteger(value) && value >= 0;
const mapsText = (n) => `${number(n)} ${isSingular(n) ? t('common.map') : t('common.maps')}`;
const pick = ([one, many], n) => (isSingular(n) ? one : many);

// { rows: [[motivo, quantos]], total, sure }. `sure`: todos os campos conhecidos vieram e nada além deles conta mapas.
function read(outside) {
  const rows = [];
  if (!outside || typeof outside !== 'object') return { rows, total: 0, sure: false };
  let sure = isCount(outside.counted);
  for (const reason of Object.keys(REASONS)) {
    if (!isCount(outside[reason])) sure = false;
    else if (outside[reason]) rows.push([reason, outside[reason]]);
  }
  for (const [key, value] of Object.entries(outside)) {
    if (key !== 'counted' && !Object.hasOwn(REASONS, key) && typeof value === 'number' && value !== 0) sure = false;
  }
  return { rows, total: rows.reduce((sum, [, n]) => sum + n, 0), sure };
}

// Os motivos depois dos dois-pontos. `said`: a frase já disse o total, e um motivo só não repete o número.
function reasonsText(rows, league, said) {
  if (said && rows.length === 1) {
    const [[reason, n]] = rows;
    const { alone, label, counted } = textsOf(reason, league);
    if (counted) return counted(n);
    return pick(alone ?? label, n);
  }
  return list(
    rows.map(([reason, n]) => {
      const { label, counted } = textsOf(reason, league);
      return counted ? counted(n) : `${number(n)} ${pick(label, n)}`;
    }),
  );
}

function outsideSummary({ rows, total }, league) {
  const showTotal = rows.length > 1 || !textsOf(rows[0][0], league).counted;
  return `${showTotal ? t('dashboard.maps.exclusions.excluded', { value1: mapsText(total) }) : ''}${reasonsText(rows, league, true)}`;
}

// De onde são os mapas, com a preposição pedida ("n" ou "d"): "nesta sessão", "do período", "desta sessão no período"...
function scope({ range, session }, of) {
  const inSession = session !== 'all' && session !== undefined && session !== null;
  if (range === 'all') return inSession ? t(of === 'n' ? 'dashboard.maps.exclusions.inSession' : 'dashboard.maps.exclusions.fromSession') : '';
  if (inSession) return t(of === 'n' ? 'dashboard.maps.exclusions.inSessionPeriod' : 'dashboard.maps.exclusions.fromSessionPeriod');
  return t(of === 'n' ? 'dashboard.maps.exclusions.inPeriod' : 'dashboard.maps.exclusions.fromPeriod');
}

function emptyTitle(reply, { rows, total, sure }) {
  const { league, outside } = reply;
  if (!sure || outside.counted > 0) {
    const some = total ? t('dashboard.maps.exclusions.least', { value1: outsideSummary({ rows, total }, league) }) : '';
    return t('dashboard.maps.exclusions.mapsIncludedTablePeriod', { some });
  }
  if (!total) return t('dashboard.maps.exclusions.mapsRecorded', { value1: scope(reply, 'n') });
  const where = scope(reply, 'd');
  if (rows.length > 1) return t('dashboard.maps.exclusions.noneMapsIncluded', { value1: mapsText(total), where, value3: reasonsText(rows, league, false) });
  const { all, counted } = textsOf(rows[0][0], league);
  if (counted) return t('dashboard.maps.exclusions.countedInScope', { counted: counted(total), scope: scope(reply, 'n') });
  const why = pick(all, total);
  return isSingular(total)
    ? t('dashboard.maps.exclusions.map', { where, why })
    : t('dashboard.maps.exclusions.manyMaps', { maps: mapsText(total), where, why });
}

// A regra da tabela (CLOSED_CONFIRMED_SQL do motor), com a liga que a resposta diz ser a dela.
function ruleText(league) {
  const whose = league === UNKNOWN ? t('dashboard.maps.exclusions.recordedLeague7') : league ? t('dashboard.maps.exclusions.league', { league }) : '';
  return t('dashboard.maps.exclusions.tableIncludesMapsClosedAllEntries', { whose });
}

// `reply`: { maps, outside, range, session, league } do motor. `empty`: { title, detail } com a tabela vazia, senão null;
// `note`: a linha dos mapas de fora com a tabela cheia, '' sem nada a dizer.
export function outsideTexts(reply) {
  const found = read(reply.outside);
  if (!reply.maps?.length) return { empty: { title: emptyTitle(reply, found), detail: ruleText(reply.league) }, note: '' };
  if (!found.total) return { empty: null, note: '' };
  return {
    empty: null,
    note: t('dashboard.maps.exclusions.summaryNote', {
      qualifier: found.sure ? '' : t('dashboard.maps.exclusions.least2'),
      summary: outsideSummary(found, reply.league),
    }),
  };
}
