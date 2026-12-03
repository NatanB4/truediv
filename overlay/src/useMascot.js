// Liga a lógica pura (mascot.js e mascot-reactions.js) ao Vue: guarda a memória, decide a fala
// e a reação sem fala a cada mudança do estado, fecha o balão no tempo e calcula a pose. Usado em App.vue.
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { cueGesture } from './mascot-gestures.js';
import { FREE_CELLS_MAX } from './settings.js';
import { DEFAULT_CONFIG, emptyMemory, markIgnored, markRead, mascotPose, nextTip, tipStillValid } from './mascot.js';
import { emptyReactionMemory, nextReaction } from './mascot-reactions.js';

const TICK_MS = 1_000;

/**
 * @param getState  () => estado do motor (o `state` reativo do App.vue).
 * @param settings  ref das configurações (showMascot, mascotMuted, lootTipDismissed).
 * @param context   () => ({ mode, busy }) do overlay agora.
 * @param options   { config (parcial de DEFAULT_CONFIG), clock: () => ms }.
 */
export function useMascot(getState, settings, context = () => ({}), options = {}) {
  const config = { ...DEFAULT_CONFIG, ...options.config };
  const clock = options.clock || (() => Date.now());
  const tip = shallowRef(null);
  // Gesto da fala ou reação: { gesture, key, at }.
  const cue = shallowRef(null);
  const happyUntil = ref(0);
  const now = ref(clock());
  let memory = emptyMemory();
  let lastActivity = clock();
  // Resultado do mapa chega quando a revelação assenta, ainda com ela na tela: espera ela sair.
  let pendingResult = null;
  // Reações sem fala (loot bom, run ruim, captura pendente, base incompleta).
  let reactions = emptyReactionMemory();
  let unspokenLoss = null; // mapa no prejuízo que ficou sem a fala de consolo
  const celebrated = new Set(); // mapas com jackpot: já comemoraram
  let held = false; // mouse sobre o balão: o tempo da fala não vence
  const silenced = computed(() => {
    const id = getState().session_info?.id;
    return id != null && settings.value.mascotSilencedSession === id;
  });

  // Limiar do inventário quase cheio (configurações da dashboard), dentro de 0 a FREE_CELLS_MAX.
  const freeCellsLimit = () => {
    const value = Number(settings.value.freeCellsLimit);
    return Number.isFinite(value) && settings.value.freeCellsLimit !== '' ? Math.min(FREE_CELLS_MAX, Math.max(0, Math.round(value))) : config.freeCellsLimit;
  };

  function decide() {
    now.value = clock();
    const { mode = 'extended', busy = false } = context();
    // Jackpot sai junto com a revelação fora do mínimo; o resto espera a revelação sair.
    // Resultado do mapa espera o Hideout (nada fala no mapa).
    const ready = pendingResult && getState().location !== 'map' && (!busy || (pendingResult.outcome === 'jackpot' && mode !== 'minimal'));
    const mapResult = ready ? pendingResult : null;
    if (mapResult) pendingResult = null;
    const result = nextTip(getState(), memory, {
      now: now.value,
      config: { ...config, freeCellsLimit: freeCellsLimit() },
      enabled: settings.value.showMascot && !silenced.value,
      muted: settings.value.mascotMuted,
      lootTipDismissed: settings.value.lootTipDismissed,
      mode,
      busy,
      mapResult,
    });
    memory = result.memory;
    // Fala calada (só a pose) não tira da tela um balão aberto.
    if (result.tip?.silent && tip.value?.text) return;
    if (mapResult?.outcome === 'loss' && result.tip?.kind !== 'loss') unspokenLoss = mapResult.key;
    if (result.tip) {
      tip.value = result.tip;
      held = false; // balão novo: o mouse ainda não está nele
      cue.value = { gesture: cueGesture(result.tip.kind), key: result.tip.key, at: now.value };
      lastActivity = now.value;
    }
    react();
  }

  // Reação sem fala: só no Hideout, sem balão nem revelação na tela, nunca com o Breu silenciado.
  function react() {
    const result = nextReaction(getState(), reactions, {
      now: now.value,
      enabled: settings.value.showMascot && !silenced.value,
      busy: Boolean(context().busy),
      talking: Boolean(tip.value),
      lossKey: unspokenLoss,
      celebrated: [...celebrated],
    });
    reactions = result.memory;
    if (unspokenLoss != null && reactions.seen[`downcast:${unspokenLoss}`]) unspokenLoss = null;
    if (result.reaction) cue.value = { gesture: result.reaction.gesture, key: `react:${result.reaction.key}`, at: now.value };
  }

  // Relógio: fecha o balão vencido (sumir sozinho conta como "ignorado") e atualiza o sono.
  // Com o mouse sobre o balão o tempo não vence: quem está lendo não perde a fala. Vale por
  // até 20 s e nunca no mapa (um `mouseleave` perdido não pode deixar o balão preso na tela).
  function tick() {
    now.value = clock();
    if (tip.value) {
      const holding = held && tip.value.text && getState().location !== 'map' && now.value - tip.value.shownAt < config.holdMaxMs;
      const at = holding ? Math.min(now.value, tip.value.expiresAt - 1) : now.value;
      if (!tipStillValid(tip.value, getState(), at)) {
        // Só conta como ignorada a fala que o jogador viu (com balão).
        if (at >= tip.value.expiresAt && !tip.value.silent) memory = markIgnored(memory, tip.value.kind);
        tip.value = null;
      }
    }
    react(); // a reação que esperava o balão ou a revelação sair
  }

  // Atividade do motor (local, mapa, entradas, sessão) acorda o mascote e pode gerar fala.
  // Fontes separadas: o Vue compara item a item. Um getter que devolve array novo dispararia a
  // cada `state` do motor (~1 s), zerando o relógio do sono.
  watch(
    [
      () => getState().alive,
      () => getState().location,
      () => getState().current?.started_at,
      () => getState().current?.entries,
      () => getState().current?.incomplete,
      () => getState().current?.stale_entries?.length,
      () => getState().session_info?.id,
      () => getState().runs?.length,
      () => getState().baseline_read_at,
      () => getState().free_cells_at,
      // Captura do inventário: lendo, lida, pendente ou falha (reações sem fala).
      () => getState().capture?.phase,
      () => getState().capture?.reason,
      () => getState().capture?.return_pending,
      () => getState().capture?.at,
    ],
    (_, before) => {
      lastActivity = clock();
      detectLoss(before);
      tick();
      decide();
    },
  );
  watch(
    () => Boolean(context().busy),
    (busy) => {
      if (!busy) decide();
    },
  );
  watch(
    () => settings.value.showMascot,
    (on) => {
      if (!on) tip.value = null;
    },
  );
  const timer = setInterval(tick, TICK_MS);
  onBeforeUnmount(() => clearInterval(timer));
  decide();

  // Silenciado nesta sessão: parado no idle até a próxima sessão.
  const pose = computed(() =>
    silenced.value
      ? 'idle'
      : mascotPose({
          tip: tip.value,
          alive: getState().alive,
          idleSeconds: (now.value - lastActivity) / 1000,
          happy: now.value < happyUntil.value,
          sleepSeconds: config.sleepSeconds,
        }),
  );

  // Prejuízo: só quando o jogador troca de mapa, com o lucro final do mapa que acabou.
  function detectLoss(before) {
    const state = getState();
    if (!before || before[6] !== state.session_info?.id) {
      pendingResult = null; // sessão trocada: o resultado anterior não fala mais
      return;
    }
    const previous = before[2];
    const current = state.current?.started_at;
    if (!previous || !current || previous === current) return;
    const finished = (state.runs || []).find((run) => run.started_at === previous);
    if (finished && finished.profit_divine < 0) pendingResult = { key: previous, outcome: 'loss' };
  }

  // Jackpot na revelação do loot (o prejuízo vem de detectLoss).
  function reportMapResult(key, outcome) {
    lastActivity = clock();
    if (outcome === 'jackpot') {
      happyUntil.value = clock() + config.happyMs;
      celebrated.add(key);
    }
    pendingResult = { key, outcome };
    decide();
  }
  // "Silenciar o Breu nesta sessão" (balão): vale até a sessão mudar.
  function silence() {
    settings.value.mascotSilencedSession = getState().session_info?.id ?? null;
    tip.value = null;
  }
  function close() {
    if (tip.value) memory = markRead(memory, tip.value.kind);
    tip.value = null;
  }
  // Mouse sobre o balão (MascotTip, `@hold`): a fala espera; ao sair, fica mais um instante.
  function hold(on) {
    held = Boolean(on);
    if (!held && tip.value?.text) tip.value = { ...tip.value, expiresAt: Math.max(tip.value.expiresAt, clock() + config.holdGraceMs) };
  }
  function mute(kind) {
    settings.value.mascotMuted = { ...settings.value.mascotMuted, [kind]: true };
    // A base do loot já tem preferência própria (a dashboard mostra a mesma dica).
    if (kind === 'loot-base') settings.value.lootTipDismissed = true;
    tip.value = null;
  }

  return { tip, cue, pose, silenced, close, mute, silence, hold, reportMapResult, decide };
}
