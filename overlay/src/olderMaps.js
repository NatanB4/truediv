// Mapas do período que não cabem na lista do `history` (`history.older` do motor, truediv/period_totals.py): o loot por
// item e as ligas deles. O painel de loot (quotes.js) e a nota de ligas (league.js) somam a lista de mapas mapa a mapa;
// a lista leva junto, aqui, o que falta nela para a soma ser a do período inteiro.
const OLDER = new WeakMap();
const NONE = { maps: 0, loot: [], leagues: [] };

export function withOlder(runs, older) {
  if (older?.maps) OLDER.set(runs, older);
  return runs;
}

export const olderOf = (runs) => (runs && OLDER.get(runs)) || NONE;
