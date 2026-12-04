// Maps in the period that do not fit in the `history` list (engine `history.older`, truediv/period_totals.py): their loot by
// item and their leagues. The loot panel (quotes.js) and league note (league.js) aggregate the map list map by map;
// here the list carries what it is missing so the sum covers the entire period.
const OLDER = new WeakMap();
const NONE = { maps: 0, loot: [], leagues: [] };

export function withOlder(runs, older) {
  if (older?.maps) OLDER.set(runs, older);
  return runs;
}

export const olderOf = (runs) => (runs && OLDER.get(runs)) || NONE;
