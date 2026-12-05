// Maps from the selected session and period: database history, in-progress map from state, and totals.
import { computed, ref, shallowRef, watch } from 'vue';
import { withOlder } from '../olderMaps.js';
import { perTime, clock } from '../format.js';
export { clock } from '../format.js';
import { cumulativeProfit, keyOf, periodConfidence, periodRuns, sumPeriod } from './periodTotals.js';
import { ALL_SESSIONS } from './sessions.js';

const NOTHING = { runs: [], total: 0, totals: null, older: null };

export function useRunHistory(api, live, sessions, mapsRange, wholeActive, onMapChanged = () => {}) {
  // Latest engine response: the list (500 newest maps), the number in the period, and totals for all of them.
  const message = shallowRef(NOTHING);
  // Session and period of the data in `message`: until the engine answers the new request, the list
  // shows "Loading…" in place of the maps from the previous request.
  const historyKey = ref(null);
  const wantedKey = computed(() => `${sessions.scope.value}|${mapsRange.value}`);
  const history = computed(() => (historyKey.value === wantedKey.value ? message.value : NOTHING));
  const selected = ref(null);
  const loading = ref(false);
  // Both messages have the in-progress map: use the one that arrived last (the engine sends them in order).
  const stateIsNewer = ref(true);
  watch(
    () => live.current,
    () => (stateIsNewer.value = true),
    { flush: 'sync' },
  );
  const period = computed(() => {
    const { runs, totals } = history.value;
    if (totals) return periodRuns(history.value, live, stateIsNewer.value);
    // Old engine: in the active session, the in-progress map comes from state (clock running); the rest comes from the database.
    const current = sessions.isActive.value && historyKey.value === wantedKey.value ? live.current : null;
    const rows = current?.active ? [current, ...runs.filter((run) => keyOf(run) !== keyOf(current))] : runs;
    return { rows, parts: rows, added: 0 };
  });
  const runs = computed(() => withOlder(period.value.rows, history.value.older));
  const incompleteRuns = computed(() => history.value.incomplete_runs ?? []);
  // Maps in the period from the database: the list has only the latest 500, and MapLog warns if there are more.
  const historyTotal = computed(() => (history.value.total ?? history.value.runs.length) + period.value.added);
  // Before the engine's first state, or while a new request is still pending.
  const waiting = computed(() => !live.alive || historyKey.value !== wantedKey.value);
  const selectedRun = computed(() => runs.value.find((run) => keyOf(run) === selected.value) || null);
  const chronological = computed(() => [...runs.value].reverse());

  // All maps in the period by the engine's count, with the in-progress map added on top (periodTotals.js).
  const summed = computed(() => sumPeriod(period.value.parts, history.value.totals));
  const totals = computed(() => {
    const session = wholeActive.value ? live.session : null;
    // When Hideout pause is on, the engine sends time and Div/h with Hideout already adjusted in stats.session.
    const real = wholeActive.value ? live.stats?.session : null;
    return {
      ...summed.value,
      // A rate the engine says does not exist (null) is not recalculated here with a different time.
      realPerHour: real ? (real.div_per_hour_real ?? null) : session ? perTime(session.rate_divine, session.rate_real_seconds) : null,
      realRateSeconds: (real ?? session)?.rate_real_seconds ?? null, // time for maps included in the rate
      realRateLevel: (real ?? session)?.rate_level ?? null,
      sessionSeconds: real?.seconds ?? (session ? session.session_seconds : null),
    };
  });

  const confidence = computed(() => periodConfidence(period.value.parts, history.value.totals));
  const cumulative = computed(() => cumulativeProfit(chronological.value, summed.value.loot, (run) => `${run.name} ${clock(run.started_at)}`));

  function load({ keepSelection = false } = {}) {
    if (!keepSelection) selected.value = null;
    if (sessions.scope.value === null) return; // active session has yet to arrive in state
    loading.value = true;
    api.command('history', { range: mapsRange.value, session: sessions.scope.value });
  }
  watch(wantedKey, () => load());
  const runSignature = computed(() =>
    live.runs
      .map(
        (run) =>
          `${run.started_at}|${run.entries}|${run.loot_divine}|${run.cost_divine}|${run.loot?.length ?? 0}|${run.incomplete}|${run.unknown_pending ?? 0}|${run.active}|${run.state}`,
      )
      .join(','),
  );
  // Retention can evict a preview in a different session even when that session's maps are unchanged.
  watch([runSignature, () => live.reading_records_revision], ([runsNow, recordsNow], [runsBefore, recordsBefore]) => {
    const mapsChanged = runsNow !== runsBefore;
    if (recordsNow !== recordsBefore || (mapsChanged && (sessions.isActive.value || sessions.scope.value === ALL_SESSIONS))) {
      load({ keepSelection: true });
    }
    if (mapsChanged) onMapChanged();
  });
  // Engine response to the history request; false if it is for a request the screen already replaced.
  function onHistory(answer) {
    const key = `${answer.session}|${answer.range}`;
    if (key !== wantedKey.value) return false; // response to a request the screen already replaced
    message.value = answer;
    historyKey.value = key;
    stateIsNewer.value = false;
    loading.value = false;
    return true;
  }
  return { historyTotal, selected, loading, runs, incompleteRuns, waiting, selectedRun, totals, confidence, cumulative, load, onHistory };
}
