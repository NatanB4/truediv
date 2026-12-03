// Liga em uso (W7): a que o jogador escolheu, nunca uma adivinhada. O motor manda em `state.league`
// { id, name, confirmed, chosen_by, listed, available: [{ id, name, fetched_at }], session: [{ league, maps }] }
// e, em cada mapa, `league` (null = mapa de antes do registro) e `league_confirmed`.
// Só funções puras: os textos são os mesmos no cabeçalho, nos avisos e nos filtros.
import { olderOf } from './olderMaps.js';

export const NO_LEAGUE = 'Liga não registrada';
// No protocolo: o grupo dos mapas sem liga registrada e "a liga em uso".
export const UNKNOWN = 'unknown';
export const CURRENT = 'current';

export const leagueLabel = (league) => league || NO_LEAGUE;
const nameOf = (league) => league?.name || league?.id || '';

// Chip do cabeçalho: { text, tone: 'ok' | 'warn', title }; null com motor anterior à W7.
export function leagueChip(league) {
  if (!league) return null;
  const name = nameOf(league);
  if (!name) {
    return { text: 'Escolher a liga', tone: 'warn', title: 'Nenhuma liga em uso: os itens ficam sem cotação até você escolher a sua.' };
  }
  if (!league.confirmed) {
    return {
      text: `${name} · confirmar`,
      tone: 'warn',
      title: `As cotações em uso são de ${name}, mas você ainda não confirmou que joga nessa liga. Clique para confirmar ou trocar.`,
    };
  }
  if (league.listed === false) {
    return { text: name, tone: 'warn', title: `${name} saiu da lista do servidor de cotações (liga encerrada?). Clique para escolher outra.` };
  }
  return { text: name, tone: 'ok', title: `Liga em uso: ${name}. Clique para trocar.` };
}

// Avisos de faixa inteira: liga sem confirmação, liga que saiu da lista do servidor e sessão com mapas
// de mais de uma liga.
export function leagueWarnings(league) {
  if (!league) return [];
  const name = nameOf(league);
  const warnings = [];
  if (!name) {
    warnings.push({ kind: 'missing', text: 'Nenhuma liga em uso: os itens ficam sem cotação. Escolha a liga em que você joga.', action: 'Escolher a liga' });
  } else if (league.listed === false) {
    warnings.push({
      kind: 'unlisted',
      text: `${name} saiu da lista do servidor de cotações (a liga acabou?): os preços dela não são mais atualizados. Escolha a liga em que você joga agora.`,
      action: 'Escolher a liga',
    });
  } else if (!league.confirmed) {
    warnings.push({
      kind: 'unconfirmed',
      text: `Os preços em uso são de ${name}. É a liga em que você joga? Até confirmar, o lucro dos mapas fica marcado como estimativa.`,
      action: `Confirmar ${name}`,
      other: 'É outra liga',
    });
  }
  const played = (league.session || []).map((row) => row.league);
  if (mixKind(played) === 'mixed') {
    warnings.push({
      kind: 'mixed',
      text: `Esta sessão tem mapas de ${listText([...new Set(played)].map(leagueLabel))}: os totais dela somam economias diferentes.`,
    });
  }
  return warnings;
}

// Como as ligas de um conjunto de mapas se misturam: 'none' (uma só), 'mixed' (duas ou mais ligas
// conhecidas: economias diferentes) ou 'legacy' (uma liga conhecida junto com mapas de antes do
// registro da liga, que podem ser da mesma economia ou não).
export function mixKind(leagues) {
  const distinct = [...new Set((leagues || []).map((league) => league ?? null))];
  const known = distinct.filter((league) => league !== null).length;
  if (known > 1) return 'mixed';
  return known === 1 && distinct.length > 1 ? 'legacy' : 'none';
}

// "A", "A e B", "A, B e C".
export function listText(names) {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} e ${names[names.length - 1]}`;
}

// Marca ao lado de um mapa cuja liga pede atenção: não registrada, não confirmada ou outra que a em uso.
// { text, title, warn } ou null (mapa da liga em uso, confirmada, ou payload anterior à W7).
export function runLeagueMark(run, league) {
  if (!run || !('league' in run)) return null;
  if (!run.league)
    return {
      text: 'liga não registrada',
      title: 'Mapa sem liga registrada (antigo ou feito sem liga escolhida): não dá para saber de qual economia era o preço.',
      warn: false,
    };
  if (!run.league_confirmed) {
    return {
      // Na liga em uso o nome já está no rodapé e na faixa: a marca fica curta.
      text: league?.id && run.league === league.id ? 'liga não confirmada' : `${run.league} · não confirmada`,
      title: `Os preços deste mapa são de ${run.league}, liga que você não tinha confirmado na hora.`,
      warn: true,
    };
  }
  if (league?.id && run.league !== league.id) return { text: run.league, title: `Mapa feito em ${run.league}, não na liga em uso.`, warn: false };
  return null;
}

// Ligas dos mapas de uma lista, na ordem em que aparecem (null = não registrada). Lista de motor antigo: [].
export function leaguesOf(runs) {
  const found = [];
  for (const run of runs || []) {
    if (!run || !('league' in run)) continue;
    if (!found.includes(run.league ?? null)) found.push(run.league ?? null);
  }
  return found;
}

// Nota da lista de mapas quando ela junta ligas: { text, short, warn }; null se é de uma liga só.
// `short`: a versão de uma linha que vai dentro do card Lucro (o `text` inteiro fica no title).
// `warn`: o total soma economias diferentes com certeza (com mapas antigos, só pode somar: é informação).
export function mixedNote(runs) {
  const leagues = leaguesOf(runs);
  // O total conta também os mapas que não couberam na lista (olderMaps.js).
  for (const { league } of olderOf(runs).leagues) if (!leagues.includes(league ?? null)) leagues.push(league ?? null);
  const kind = mixKind(leagues);
  if (kind === 'mixed')
    return {
      warn: true,
      text: `Estes mapas são de ${listText(leagues.map(leagueLabel))}: o total soma economias diferentes.`,
      short: `Soma economias diferentes: ${listText(leagues.map(leagueLabel))}`,
    };
  if (kind === 'legacy')
    return {
      warn: false,
      text: 'Parte destes mapas não tem liga registrada (antigos ou feitos sem liga escolhida): o total pode somar economias diferentes.',
      short: 'Inclui mapas sem liga registrada',
    };
  return null;
}

// Abas de liga das estatísticas: uma por liga com mapas no escopo, a em uso primeiro (mesmo sem mapas).
// `buckets`: stats.leagues ([{ league, runs }]); `shown`: stats.league ('unknown' = sem liga registrada);
// `inUse`: id da liga em uso. Devolve [{ key, label, runs, active, current }]; key vai no comando `stats`.
export function leagueTabs(buckets, shown, inUse) {
  const rows = (buckets || []).map((row) => ({ id: row.league ?? null, runs: row.runs, out: row.left_out }));
  if (inUse && !rows.some((row) => row.id === inUse)) rows.unshift({ id: inUse, runs: 0 });
  rows.sort((a, b) => (b.id === inUse) - (a.id === inUse));
  const shownId = shown === UNKNOWN ? null : shown;
  return rows.map((row) => ({
    key: row.id === null ? UNKNOWN : row.id === inUse ? CURRENT : row.id,
    label: leagueLabel(row.id),
    runs: row.runs,
    ...(row.out > 0 && { left_out: row.out }), // só de mapas "?": a liga tem mapas, e a conta é 0
    current: row.id === inUse,
    active: row.id === (shownId ?? null),
  }));
}

// Texto do recibo: "Liga: A" ou "Ligas: A (3 mapas) e B (2 mapas)"; '' sem dado.
export function receiptLeagues(leagues) {
  if (!leagues?.length) return '';
  if (leagues.length === 1) return leagueLabel(leagues[0].league);
  return listText(leagues.map((row) => `${leagueLabel(row.league)} (${row.maps} ${row.maps === 1 ? 'mapa' : 'mapas'})`));
}

// Opções do seletor: as ligas do servidor e, se ficou de fora, a que está em uso.
export function leagueOptions(league) {
  const options = (league?.available || []).map((row) => ({ id: row.id, name: row.name || row.id, fetched_at: row.fetched_at ?? null, listed: true }));
  if (league?.id && !options.some((row) => row.id === league.id)) {
    options.unshift({ id: league.id, name: nameOf(league), fetched_at: null, listed: false });
  }
  return options;
}
