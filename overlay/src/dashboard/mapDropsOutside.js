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
    label: say('com lucro parcial (entrada sem leitura)'),
    all: say('está com lucro parcial (entrada sem leitura)', 'estão com lucro parcial (entrada sem leitura)'),
  },
  open: { label: say('em andamento'), all: say('está em andamento', 'estão em andamento') },
  unfinished: {
    label: say('que ficou aberto', 'que ficaram abertos'),
    alone: say('ficou aberto', 'ficaram abertos'),
    all: say('ficou aberto', 'ficaram abertos'),
  },
  unreadable: { counted: CONFIDENCE_REASONS.unreadable },
  other_league: { label: say('de outra liga'), all: say('é de outra liga', 'são de outra liga') },
  no_league: { label: say('sem liga registrada'), all: say('está sem liga registrada', 'estão sem liga registrada') },
};
// Na tabela dos mapas sem liga registrada, "outra liga" é qualquer mapa que tem liga.
const WITH_LEAGUE = { label: say('com liga registrada'), all: say('tem liga registrada', 'têm liga registrada') };
const textsOf = (reason, league) => (reason === 'other_league' && league === UNKNOWN ? WITH_LEAGUE : REASONS[reason]);

const isCount = (value) => Number.isInteger(value) && value >= 0;
const number = (n) => n.toLocaleString('pt-BR');
const mapsText = (n) => `${number(n)} ${n === 1 ? 'mapa' : 'mapas'}`;
const pick = ([one, many], n) => (n === 1 ? one : many);
const list = (parts) => (parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} e ${parts.at(-1)}`);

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
  return `${showTotal ? `${mapsText(total)} de fora: ` : ''}${reasonsText(rows, league, true)}`;
}

// De onde são os mapas, com a preposição pedida ("n" ou "d"): "nesta sessão", "do período", "desta sessão no período"...
function scope({ range, session }, of) {
  const inSession = session !== 'all' && session !== undefined && session !== null;
  if (range === 'all') return inSession ? ` ${of}esta sessão` : '';
  return inSession ? ` ${of}esta sessão no período` : ` ${of}o período`;
}

function emptyTitle(reply, { rows, total, sure }) {
  const { league, outside } = reply;
  if (!sure || outside.counted > 0) {
    const some = total ? ` Pelo menos ${outsideSummary({ rows, total }, league)}.` : '';
    return `Nenhum mapa entrou nesta tabela no período.${some}`;
  }
  if (!total) return `Nenhum mapa gravado${scope(reply, 'n')}.`;
  const where = scope(reply, 'd');
  if (rows.length > 1) return `Nenhum dos ${mapsText(total)}${where} entrou: ${reasonsText(rows, league, false)}.`;
  const { all, counted } = textsOf(rows[0][0], league);
  if (counted) return `${counted(total)}${scope(reply, 'n')}.`;
  const why = pick(all, total);
  return total === 1 ? `O único mapa${where} ${why}.` : `Os ${mapsText(total)}${where} ${why}.`;
}

// A regra da tabela (CLOSED_CONFIRMED_SQL do motor), com a liga que a resposta diz ser a dela.
function ruleText(league) {
  const whose = league === UNKNOWN ? ' sem liga registrada,' : league ? ` da liga ${league},` : '';
  return `Só entram na tabela mapas${whose} fechados e com todas as entradas lidas.`;
}

// `reply`: { maps, outside, range, session, league } do motor. `empty`: { title, detail } com a tabela vazia, senão null;
// `note`: a linha dos mapas de fora com a tabela cheia, '' sem nada a dizer.
export function outsideTexts(reply) {
  const found = read(reply.outside);
  if (!reply.maps?.length) return { empty: { title: emptyTitle(reply, found), detail: ruleText(reply.league) }, note: '' };
  if (!found.total) return { empty: null, note: '' };
  return { empty: null, note: `${found.sure ? '' : 'Pelo menos '}${outsideSummary(found, reply.league)}.` };
}
