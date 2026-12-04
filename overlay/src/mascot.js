// Lógica das falas do Breu (mascote), sem acesso à interface ou ao DOM
// (testes em tools/mascot_test.mjs).
//
// Recebe o mesmo estado do motor que o overlay já mostra (mensagem `state`) e, no fim
// de cada mapa, o resultado da revelação. Decide a fala de agora; a memória é um
// objeto simples que o chamador guarda e devolve na próxima chamada.
import { t } from './i18n/index.js';
import { TIP_LINE_KEYS, TIP_POSES } from './mascot-texts.js';
import { inventoryAlmostFull } from './capture.js';

export const MASCOT_POSES = ['idle', 'tip', 'alert', 'sleep', 'happy'];
// Prioridade: inventário não lido > base velha > jackpot > prejuízo > demais.
export const TIP_KINDS = ['inventory-unread', 'stale-baseline', 'jackpot', 'inventory-full', 'loss', 'new-session', 'multi-entry', 'loot-base'];
export const ALERT_KINDS = new Set(['inventory-unread', 'stale-baseline', 'inventory-full']);
// Avisos que o overlay também mostra em texto (indicador da captura, faixa de base velha): quando
// o intervalo entre falas barra o balão, eles ainda aparecem como pose, e o texto explica.
const TEXT_BACKED = new Set(['inventory-unread', 'stale-baseline']);
// No mínimo o overlay é para o mapa: só avisos e sessão nova (a revelação já comemora o jackpot).
const MINIMAL_KINDS = new Set([...ALERT_KINDS, 'new-session']);

// Números do anti-spam (configuráveis por `options.config`).
export const DEFAULT_CONFIG = {
  minGapMs: 600_000, // no máximo 1 fala não pedida a cada 10 min; o jackpot (1 por mapa) é a exceção
  afterSpeechMs: 60_000, // respiro depois de qualquer balão (o do jackpot também): dica não emenda em fala
  tipTtlMs: 5_000, // o balão some sozinho; fala comprida ganha tempo de leitura (abaixo)
  tipCharMs: 50, // + 50 ms por caractere acima de 30 (60 caracteres: 6,5 s)
  tipMaxMs: 8_000,
  holdGraceMs: 1_500, // depois que o mouse sai de cima do balão, a fala ainda fica esse tempo
  holdMaxMs: 20_000, // o mouse segura o balão por no máximo 20 s, e nunca no mapa
  sleepSeconds: 300, // sem novidade, dorme
  happyMs: 4_000, // `happy` volta para `idle`
  ignoreLimit: 2, // aviso ignorado 2 vezes seguidas: calado até o fim da sessão
  lossEvery: 3, // prejuízo: no máximo 1 fala a cada 3 mapas no prejuízo
  freeCellsLimit: 6, // inventário quase cheio: até 6 células livres (configurável)
  // Teto por sessão das falas que se repetem: depois disso o gatilho fica calado até a próxima sessão.
  sessionCap: { 'multi-entry': 2, 'inventory-full': 3, loss: 3 },
};

// Tempo do balão: o mínimo e mais um pouco por caractere, para dar tempo de ler a fala comprida.
export function tipDuration(text, config = DEFAULT_CONFIG) {
  return Math.min(config.tipMaxMs, config.tipTtlMs + Math.max(0, String(text || '').length - 30) * config.tipCharMs);
}

export function emptyMemory() {
  return {
    seen: {},
    posed: {},
    lastAt: null, // última fala que conta no intervalo de 10 min
    lastSpokeAt: null, // último balão de qualquer tipo (respiro)
    lastLine: {},
    ignored: {},
    count: {},
    lossSeq: 0,
    resultKey: null,
    sessionId: null,
    primed: false,
  };
}

function copy(memory) {
  return {
    ...memory,
    seen: { ...memory.seen },
    posed: { ...memory.posed },
    lastLine: { ...memory.lastLine },
    ignored: { ...memory.ignored },
    count: { ...memory.count },
  };
}

// Gatilhos presentes agora, cada um com uma chave estável (a mesma chave fala uma vez só).
export function candidates(
  state,
  { lootTipDismissed = false, mapResult = null, lossSeq = 0, lossEvery = DEFAULT_CONFIG.lossEvery, freeCellsLimit = DEFAULT_CONFIG.freeCellsLimit } = {},
) {
  if (!state?.alive) return [];
  const list = [];
  const run = state.current;
  if (run?.active) {
    const runKey = run.started_at ?? run.number;
    if (run.incomplete) list.push({ kind: 'inventory-unread', key: `inventory-unread:${runKey}` });
    if (run.stale_entries?.length) list.push({ kind: 'stale-baseline', key: `stale-baseline:${runKey}` });
    // Só na segunda entrada; da terceira em diante, silêncio.
    if (run.entries === 2) list.push({ kind: 'multi-entry', key: `multi-entry:${runKey}` });
  }
  if (mapResult?.outcome === 'jackpot') list.push({ kind: 'jackpot', key: `jackpot:${mapResult.key}` });
  // Inventário quase cheio: no Hideout, antes do mapa, pela última leitura (uma vez por leitura).
  if (inventoryAlmostFull(state, freeCellsLimit)) {
    list.push({ kind: 'inventory-full', key: `inventory-full:${state.free_cells_at}` });
  }
  if (mapResult?.outcome === 'loss' && (lossSeq - 1) % lossEvery === 0) list.push({ kind: 'loss', key: `loss:${mapResult.key}` });
  const session = state.session_info;
  if (session?.id != null && !state.runs?.length) list.push({ kind: 'new-session', key: `session:${session.id}` });
  // Base do loot: na primeira leitura do inventário da sessão (`baseline_read_at` do motor).
  // Motor sem o campo: a regra antiga (antes do primeiro mapa, no Hideout, dica não dispensada).
  if ('baseline_read_at' in state) {
    const ready = !('capture' in state) || (state.location === 'hideout' && state.capture?.phase === 'base');
    if (ready && state.baseline_read_at && !state.runs?.length) list.push({ kind: 'loot-base', key: `loot-base:${session?.id}` });
  } else if (!lootTipDismissed && !state.runs?.length && state.location === 'hideout') {
    list.push({ kind: 'loot-base', key: 'loot-base' });
  }
  return list.sort((a, b) => TIP_KINDS.indexOf(a.kind) - TIP_KINDS.indexOf(b.kind));
}

// Sorteia uma variação sem repetir a última usada naquele gatilho.
function pickLineKey(kind, last, random) {
  const lines = TIP_LINE_KEYS[kind];
  const pool = lines.length > 1 ? lines.filter((line) => line !== last) : lines;
  return pool[Math.min(pool.length - 1, Math.floor(random() * pool.length))];
}

/**
 * Decide a fala de agora.
 * @param state   mensagem `state` do motor (com `alive`).
 * @param memory  memória devolvida pela chamada anterior (ou emptyMemory()).
 * @param options now (ms), config (parcial de DEFAULT_CONFIG), enabled (mascote ligado),
 *                muted ({ kind: true }), mode ('extended' | 'compact' | 'minimal'),
 *                busy (revelação do loot na tela: adia), lootTipDismissed,
 *                mapResult ({ key, outcome: 'jackpot' | 'loss' | 'normal' }, no fim do mapa)
 *                e random (() => [0, 1)).
 * @returns { tip, memory }. tip = { kind, key, level, pose, text, silent, shownAt, expiresAt }
 *          ou null. `silent`: aviso calado pelo usuário; só a pose `alert`, sem balão.
 */
export function nextTip(state, memory = emptyMemory(), options = {}) {
  const { now = Date.now(), enabled = true, muted = {}, mode = 'extended', busy = false, lootTipDismissed = false, random = Math.random } = options;
  let { mapResult = null } = options;
  const config = { ...DEFAULT_CONFIG, ...options.config };
  const next = copy(memory);

  // Sessão trocada: os avisos calados voltam a falar e a contagem de prejuízo zera.
  const sessionId = state?.session_info?.id ?? null;
  if (sessionId !== next.sessionId) {
    if (next.sessionId !== null) {
      Object.assign(next, { ignored: {}, count: {}, lossSeq: 0 });
      // Resultado do mapa da sessão anterior não fala na sessão nova.
      if (mapResult) next.resultKey = mapResult.key;
      mapResult = null;
    }
    next.sessionId = sessionId;
  }
  if (mapResult && mapResult.key !== next.resultKey) {
    next.resultKey = mapResult.key;
    if (mapResult.outcome === 'loss') next.lossSeq += 1;
  }
  const found = candidates(state, {
    lootTipDismissed,
    mapResult,
    lossSeq: next.lossSeq,
    lossEvery: config.lossEvery,
    freeCellsLimit: config.freeCellsLimit,
  }).filter((item) => !next.seen[item.key]);

  // Primeiro estado: a sessão que já estava aberta não é "sessão nova".
  if (!next.primed && state?.alive) {
    next.primed = true;
    for (const item of found) if (item.kind === 'new-session') next.seen[item.key] = true;
  }
  // Com a revelação na tela só o jackpot fala (fora do mínimo, onde os dois disputariam espaço);
  // o resto espera ela sair.
  const fresh = found.filter((item) => !next.seen[item.key] && (!busy || (item.kind === 'jackpot' && mode !== 'minimal')));
  if (!fresh.length) return { tip: null, memory: next };

  // No mapa, nenhum balão: a fala fica guardada e sai na volta ao Hideout, se ainda valer.
  // Um aviso pode aparecer só como pose (sem texto), uma vez por gatilho.
  if (state.location === 'map') {
    const alert = enabled && fresh.find((item) => ALERT_KINDS.has(item.kind) && !muted[item.kind] && !next.posed[item.key]);
    if (!alert) return { tip: null, memory: next };
    next.posed[alert.key] = true;
    return {
      tip: { kind: alert.kind, key: alert.key, level: 'alert', pose: 'alert', text: '', silent: true, shownAt: now, expiresAt: now + config.tipTtlMs },
      memory: next,
    };
  }

  // Uma fala por vez, sem fila: o que não sai agora é descartado.
  for (const item of fresh) next.seen[item.key] = true;
  if (!enabled) return { tip: null, memory: next };
  const gapOpen = next.lastAt == null || now - next.lastAt >= config.minGapMs;
  // Respiro: logo depois de um balão (o do jackpot não conta no intervalo, mas ocupa a tela), só
  // aviso fala. Dica nessa hora é descartada, como as que o intervalo barra.
  const breathing = next.lastSpokeAt != null && now - next.lastSpokeAt < config.afterSpeechMs;
  // Fala calada (só a pose): aviso ignorado 2 vezes seguidas, base velha fora do mínimo (a faixa
  // em texto já avisa) ou aviso com texto no overlay barrado pelo intervalo (uma dica recente não
  // cala um aviso: ele vira pose). Não abre balão, então não respeita nem ocupa o intervalo.
  const isSilent = (item) =>
    (ALERT_KINDS.has(item.kind) && (next.ignored[item.kind] || 0) >= config.ignoreLimit) ||
    (item.kind === 'stale-baseline' && mode !== 'minimal') ||
    (TEXT_BACKED.has(item.kind) && !gapOpen);
  // Teto por sessão: o gatilho que já falou o bastante fica de fora.
  const capped = (item) => (next.count[item.kind] || 0) >= (config.sessionCap?.[item.kind] ?? Infinity);
  const pick = fresh.find(
    (item) =>
      !muted[item.kind] &&
      !capped(item) &&
      (mode !== 'minimal' || MINIMAL_KINDS.has(item.kind)) &&
      // Só o jackpot fura o intervalo (e é um por mapa, pela chave).
      (isSilent(item) || item.kind === 'jackpot' || (gapOpen && !(breathing && !ALERT_KINDS.has(item.kind)))),
  );
  if (!pick) return { tip: null, memory: next };

  const level = ALERT_KINDS.has(pick.kind) ? 'alert' : 'tip';
  const base = { kind: pick.kind, key: pick.key, level, pose: TIP_POSES[pick.kind], shownAt: now, expiresAt: now + config.tipTtlMs };
  if (isSilent(pick)) return { tip: { ...base, text: '', silent: true }, memory: next };
  const lineKey = pickLineKey(pick.kind, next.lastLine[pick.kind], random);
  const text = t(lineKey);
  next.lastLine[pick.kind] = lineKey;
  next.count[pick.kind] = (next.count[pick.kind] || 0) + 1;
  base.expiresAt = now + tipDuration(text, config);
  // O jackpot é exceção: não conta no intervalo das falas não pedidas.
  if (pick.kind !== 'jackpot') next.lastAt = now;
  next.lastSpokeAt = now;
  return { tip: { ...base, text, silent: false }, memory: next };
}

// O balão sumiu sozinho (ninguém clicou): conta como aviso ignorado.
export function markIgnored(memory, kind) {
  if (!ALERT_KINDS.has(kind)) return memory;
  return { ...memory, ignored: { ...memory.ignored, [kind]: (memory.ignored[kind] || 0) + 1 } };
}

// O usuário fechou o balão: leu, então a sequência de "ignorado" zera.
export function markRead(memory, kind) {
  return { ...memory, ignored: { ...memory.ignored, [kind]: 0 } };
}

// A fala aberta continua valendo? Some quando expira ou quando o aviso sai do estado.
export function tipStillValid(tip, state, now = Date.now()) {
  if (!tip || now >= tip.expiresAt) return false;
  if (!['inventory-unread', 'stale-baseline', 'multi-entry', 'loot-base'].includes(tip.kind)) return true;
  return candidates(state).some((item) => item.key === tip.key);
}

// Pose: a da fala aberta > feliz (jackpot) > dormindo (ocioso ou motor parado) > parado.
export function mascotPose({ tip = null, alive = true, idleSeconds = 0, happy = false, sleepSeconds = DEFAULT_CONFIG.sleepSeconds } = {}) {
  if (tip) return tip.pose;
  if (happy) return 'happy';
  if (!alive || idleSeconds >= sleepSeconds) return 'sleep';
  return 'idle';
}
