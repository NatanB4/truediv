import { list, number } from '../format.js';
import { isSingular, t } from '../i18n/index.js';
// Why the drops table is empty or smaller than the history. The engine sends `outside` with its response
// (truediv/map_drops.py, left_out): how many requested maps were included (`counted`) and how many were excluded, by reason.
// Pure functions only, tested in tools/map_drops_checks.mjs. For a missing field, old engine, or reason this screen does not
// know, the sentence never says "no maps recorded" or "all N maps"; it says only what can be established.

import { REASONS as CONFIDENCE_REASONS } from '../confidence.js';

const UNKNOWN = 'unknown'; // in the protocol: the table for maps with no recorded league (league.js)

const say = (one, many = one) => [one, many];
// label: in the reason list ("2 in progress"); alone: without the number ("1 map excluded: stayed open"), if different;
// all: when this is the reason for every map ("The only map is in progress").
const REASONS = {
  // Includes returns that already credited visible loot but still have cells to review.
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
// In the table for maps with no recorded league, "another league" means any map that has a league.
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

// { rows: [[reason, count]], total, sure }. `sure`: all known fields arrived and nothing else counts maps.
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

// Reasons after the colon. `said`: the sentence already gave the total, and a sole reason does not repeat the number.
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

// Where the maps come from, using the requested Portuguese preposition ("n" for "in" or "d" for "from"): "in this session", "from the period", "from this session in the period"...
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

// The table rule (the engine's CLOSED_CONFIRMED_SQL), with the league the response says it covers.
function ruleText(league) {
  const whose = league === UNKNOWN ? t('dashboard.maps.exclusions.recordedLeague7') : league ? t('dashboard.maps.exclusions.league', { league }) : '';
  return t('dashboard.maps.exclusions.tableIncludesMapsClosedAllEntries', { whose });
}

// `reply`: { maps, outside, range, session, league } from the engine. `empty`: { title, detail } for an empty table, otherwise null;
// `note`: the line about excluded maps when the table is populated, '' when there is nothing to say.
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
