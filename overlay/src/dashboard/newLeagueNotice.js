const SEEN_LEAGUES = 'truediv.seenLeagues';

export function newLeagueNotice(storage) {
  let saved;
  try {
    saved = JSON.parse(storage.getItem(SEEN_LEAGUES));
  } catch {
    saved = null;
  }
  let seen = Array.isArray(saved) ? new Set(saved) : null;
  let offered = null;
  function remember(ids) {
    seen = new Set([...(seen ?? []), ...ids]);
    storage.setItem(SEEN_LEAGUES, JSON.stringify([...seen]));
  }
  return {
    observe(league) {
      if (!league || !['ok', 'cached', 'empty'].includes(league.list)) return null;
      const rows = league.available;
      // An existing list establishes which leagues were already available on installation or upgrade.
      if (!seen && !rows.length) return null;
      if (!seen) remember(rows.map(({ id }) => id));
      if (league.id && !seen.has(league.id)) remember([league.id]);
      if (!offered || offered.id === league.id || !rows.some(({ id }) => id === offered.id)) {
        offered = rows.find(({ id }) => !seen.has(id)) ?? null;
        if (offered) remember([offered.id]);
      }
      return offered;
    },
    dismiss() {
      offered = null;
    },
  };
}
