import { isSingular, t } from './i18n/index.js';
// League in use (W7): the one the player picked, never a guess. The engine sends in `state.league`
// { id, name, confirmed, chosen_by, listed, available: [{ id, name, fetched_at }], session: [{ league, maps }] }
// and on each map, `league` (null = map predating league tracking) and `league_confirmed`.
// Pure functions only: same wording in the header, notices, and filters.
import { list } from './format.js';
import { olderOf } from './olderMaps.js';

export const noLeague = () => t('dashboard.league.recordedLeague');
// In the protocol: the group of maps with no recorded league and "the league in use".
export const UNKNOWN = 'unknown';
export const CURRENT = 'current';

export const activeLeagueId = (league) => (league?.retired ? null : (league?.id ?? null));
export const leagueLabel = (league) => league || noLeague();
const nameOf = (league) => league?.name || league?.id || '';

// Header chip: { text, tone: 'ok' | 'warn', title }; null with an engine predating W7.
export function leagueChip(league) {
  if (!league) return null;
  const name = nameOf(league);
  if (!name) {
    return { text: t('dashboard.league.chooseLeague'), tone: 'warn', title: t('dashboard.league.leagueUseItemsPricesUntilChoose') };
  }
  if (league.retired || league.listed === false) {
    return { text: name, tone: 'warn', title: t('dashboard.league.removedPriceServerListLeagueEnded', { name }) };
  }
  if (!league.confirmed) {
    return {
      text: t('dashboard.league.confirm', { name }),
      tone: 'warn',
      title: t('dashboard.league.pricesButHavenTConfirmedPlay', { name }),
    };
  }
  return { text: name, tone: 'ok', title: t('dashboard.league.currentLeagueClickSwitch', { name }) };
}

// Full-width banner warnings: unconfirmed league, league removed from the server list, and session with maps
// from more than one league.
export function leagueWarnings(league) {
  if (!league) return [];
  const name = nameOf(league);
  const warnings = [];
  if (!name) {
    warnings.push({ kind: 'missing', text: t('dashboard.league.leagueUseSoItemsPricesChoose'), action: t('dashboard.league.chooseLeague') });
  } else if (league.retired || league.listed === false) {
    warnings.push({
      kind: 'unlisted',
      text: t('dashboard.league.removedPriceServerListDidLeague', { name }),
      action: t('dashboard.league.chooseLeague'),
    });
  } else if (!league.confirmed) {
    warnings.push({
      kind: 'unconfirmed',
      text: t('dashboard.league.pricesComeLeaguePlayUntilConfirm', { name }),
      action: t('dashboard.league.confirm2', { name }),
      other: t('dashboard.league.sAnotherLeague'),
    });
  }
  const played = (league.session || []).map((row) => row.league);
  if (mixKind(played) === 'mixed') {
    warnings.push({
      kind: 'mixed',
      text: t('dashboard.league.sessionMapsSoTotalsCombineDifferent', { value1: list([...new Set(played)].map(leagueLabel)) }),
    });
  }
  return warnings;
}

// How leagues are mixed in a set of maps: 'none' (just one), 'mixed' (two or more known leagues:
// different economies), or 'legacy' (one known league alongside maps from before
// league tracking, which may or may not be from the same economy).
export function mixKind(leagues) {
  const distinct = [...new Set((leagues || []).map((league) => league ?? null))];
  const known = distinct.filter((league) => league !== null).length;
  if (known > 1) return 'mixed';
  return known === 1 && distinct.length > 1 ? 'legacy' : 'none';
}

// "A", "A and B", "A, B and C".
export { list as listText } from './format.js';

// Marker next to a map whose league needs attention: unrecorded, unconfirmed, or different from the league in use.
// { text, title, warn } or null (map in the confirmed league in use, or payload predating W7).
export function runLeagueMark(run, league) {
  if (!run || !('league' in run)) return null;
  if (!run.league)
    return {
      text: t('dashboard.league.recordedLeague2'),
      title: t('dashboard.league.mapRecordedLeagueOlderMapPlayed'),
      warn: false,
    };
  if (!run.league_confirmed) {
    return {
      // For the league in use, the name is already in the footer and banner, so the marker is short.
      text: league?.id && run.league === league.id ? t('dashboard.league.unconfirmedLeague') : t('dashboard.league.unconfirmed', { league: run.league }),
      title: t('dashboard.league.mapSPricesWhichHadnT', { league: run.league }),
      warn: true,
    };
  }
  if (league?.id && run.league !== league.id)
    return { text: run.league, title: t('dashboard.league.mapPlayedDifferentLeagueCurrentOne', { league: run.league }), warn: false };
  return null;
}

// Leagues for maps in a list, in order of appearance (null = unrecorded). List from an old engine: [].
export function leaguesOf(runs) {
  const found = [];
  for (const run of runs || []) {
    if (!run || !('league' in run)) continue;
    if (!found.includes(run.league ?? null)) found.push(run.league ?? null);
  }
  return found;
}

// Map list note when it combines leagues: { text, short, warn }; null for a single league.
// `short`: one-line version inside the Profit card (full `text` goes in title).
// `warn`: the total definitely combines different economies (with old maps, it only might: informational).
export function mixedNote(runs) {
  const leagues = leaguesOf(runs);
  // The total also counts maps that did not fit in the list (olderMaps.js).
  for (const { league } of olderOf(runs).leagues) if (!leagues.includes(league ?? null)) leagues.push(league ?? null);
  const kind = mixKind(leagues);
  if (kind === 'mixed')
    return {
      warn: true,
      text: t('dashboard.league.mapsSoTotalCombinesDifferentEconomies', { value1: list(leagues.map(leagueLabel)) }),
      short: t('dashboard.league.combinesDifferentEconomies', { value1: list(leagues.map(leagueLabel)) }),
    };
  if (kind === 'legacy')
    return {
      warn: false,
      text: t('dashboard.league.someMapsRecordedLeagueOlderMaps'),
      short: t('dashboard.league.includesMapsRecordedLeague'),
    };
  return null;
}

// Stats league tabs: one per league with maps in scope, with the one in use first (even without maps).
// `buckets`: stats.leagues ([{ league, runs }]); `shown`: stats.league ('unknown' = no recorded league);
// `inUse`: id of the league in use. Returns [{ key, label, runs, active, current }]; key goes in the `stats` command.
export function leagueTabs(buckets, shown, inUse) {
  const rows = (buckets || []).map((row) => ({ id: row.league ?? null, runs: row.runs, out: row.left_out }));
  if (inUse && !rows.some((row) => row.id === inUse)) rows.unshift({ id: inUse, runs: 0 });
  rows.sort((a, b) => (b.id === inUse) - (a.id === inUse));
  const shownId = shown === UNKNOWN ? null : shown;
  return rows.map((row) => ({
    key: row.id === null ? UNKNOWN : row.id === inUse ? CURRENT : row.id,
    label: leagueLabel(row.id),
    runs: row.runs,
    ...(row.out > 0 && { left_out: row.out }), // only "?" maps: the league has maps, and the count is 0
    current: row.id === inUse,
    active: row.id === (shownId ?? null),
  }));
}

// Receipt text: "League: A" or "Leagues: A (3 maps) and B (2 maps)"; '' if no data.
export function receiptLeagues(leagues) {
  if (!leagues?.length) return '';
  if (leagues.length === 1) return leagueLabel(leagues[0].league);
  return list(leagues.map((row) => `${leagueLabel(row.league)} (${row.maps} ${isSingular(row.maps) ? t('common.map') : t('common.maps')})`));
}

// Selector options: leagues from the server and, if omitted, the league in use.
export function leagueOptions(league) {
  const options = (league?.available || []).map((row) => ({ id: row.id, name: row.name || row.id, fetched_at: row.fetched_at ?? null, listed: true }));
  if (league?.id && !options.some((row) => row.id === league.id)) {
    options.unshift({ id: league.id, name: nameOf(league), fetched_at: null, listed: false });
  }
  return options;
}
