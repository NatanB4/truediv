// Mapas da sessão e do período escolhidos: histórico do banco, o mapa em andamento do estado e os totais.
import { computed, ref, shallowRef, watch } from 'vue';
import { withOlder } from '../olderMaps.js';
import { perTime } from '../format.js';
import { cumulativeProfit, keyOf, periodConfidence, periodRuns, sumPeriod } from './periodTotals.js';

export const clock = (iso) => new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });

const NOTHING = { runs: [], total: 0, totals: null, older: null };

export function useRunHistory(api, live, sessions, mapsRange, wholeActive) {
  // A última resposta do motor: a lista (os 500 mapas mais recentes), quantos o período tem e os totais de todos.
  const message = shallowRef(NOTHING);
  // Sessão e período dos dados em `message`: até o motor responder ao pedido novo, a lista
  // mostra "Carregando…" em vez dos mapas do pedido anterior.
  const historyKey = ref(null);
  const wantedKey = computed(() => `${sessions.scope.value}|${mapsRange.value}`);
  const history = computed(() => (historyKey.value === wantedKey.value ? message.value : NOTHING));
  const selected = ref(null);
  const loading = ref(false);
  // As duas mensagens trazem o mapa em andamento: vale a que chegou por último (o motor as manda em ordem).
  const stateIsNewer = ref(true);
  watch(
    () => live.current,
    () => (stateIsNewer.value = true),
    { flush: 'sync' },
  );
  const period = computed(() => {
    const { runs, totals } = history.value;
    if (totals) return periodRuns(history.value, live, stateIsNewer.value);
    // Motor antigo: na sessão ativa, o mapa em andamento vem do estado (tempo correndo); o resto, do banco.
    const current = sessions.isActive.value && historyKey.value === wantedKey.value ? live.current : null;
    const rows = current?.active ? [current, ...runs.filter((run) => keyOf(run) !== keyOf(current))] : runs;
    return { rows, parts: rows, added: 0 };
  });
  const runs = computed(() => withOlder(period.value.rows, history.value.older));
  // Mapas do período no banco: a lista traz só os 500 mais recentes, e o MapLog avisa quando há mais.
  const historyTotal = computed(() => (history.value.total ?? history.value.runs.length) + period.value.added);
  // Sem o primeiro estado do motor ou com o pedido novo ainda a caminho.
  const waiting = computed(() => !live.alive || historyKey.value !== wantedKey.value);
  const selectedRun = computed(() => runs.value.find((run) => keyOf(run) === selected.value) || null);
  const chronological = computed(() => [...runs.value].reverse());

  // Todos os mapas do período, pela conta do motor; o mapa em andamento por cima (periodTotals.js).
  const summed = computed(() => sumPeriod(period.value.parts, history.value.totals));
  const totals = computed(() => {
    const session = wholeActive.value ? live.session : null;
    // Com a pausa no Hideout, o motor manda o tempo e o Div/h com Hideout já descontados em stats.session.
    const real = wholeActive.value ? live.stats?.session : null;
    return {
      ...summed.value,
      // Taxa que o motor diz que não existe (null) não é refeita aqui com outro tempo.
      realPerHour: real ? (real.div_per_hour_real ?? null) : session ? perTime(session.rate_divine, session.rate_real_seconds) : null,
      realRateSeconds: (real ?? session)?.rate_real_seconds ?? null, // o tempo dos mapas que estão na taxa
      realRateLevel: (real ?? session)?.rate_level ?? null,
      sessionSeconds: real?.seconds ?? (session ? session.session_seconds : null),
    };
  });

  const confidence = computed(() => periodConfidence(period.value.parts, history.value.totals));
  const cumulative = computed(() => cumulativeProfit(chronological.value, summed.value.loot, (run) => `${run.name} ${clock(run.started_at)}`));

  function load({ keepSelection = false } = {}) {
    if (!keepSelection) selected.value = null;
    if (sessions.scope.value === null) return; // sessão ativa ainda não chegou no estado
    loading.value = true;
    api.command('history', { range: mapsRange.value, session: sessions.scope.value });
  }
  watch(wantedKey, () => load());
  // Resposta do motor ao pedido de histórico; false se for de um pedido que a tela já trocou.
  function onHistory(answer) {
    const key = `${answer.session}|${answer.range}`;
    if (key !== wantedKey.value) return false; // resposta de um pedido que a tela já trocou
    message.value = answer;
    historyKey.value = key;
    stateIsNewer.value = false;
    loading.value = false;
    return true;
  }
  return { historyTotal, selected, loading, runs, waiting, selectedRun, totals, confidence, cumulative, load, onHistory };
}
