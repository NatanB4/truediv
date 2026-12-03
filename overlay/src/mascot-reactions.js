// Reações sem fala do Breu aos eventos do overlay. São gestos pequenos
// (tipo `react` no frames.json), só no Hideout, nunca com balão ou revelação na tela, um por vez
// e sem fila. A memória é um objeto simples que o chamador guarda e devolve.

// Base suja: item no cursor, em movimento ou sob o tooltip. Nada se perdeu ainda.
const BASE_DIRTY = new Set(['mouse_over_items', 'unread_items', 'blank_cells']);
// Prioridade, da mais importante para a menos.
export const REACTIONS = ['concern', 'puzzled', 'downcast', 'pleased', 'watch'];
// Entre duas reações. A volta sem leitura (`concern`) fura; olhar a leitura (`watch`) não conta.
export const REACTION_GAP_MS = 20_000;

export function emptyReactionMemory() {
  return { seen: {}, lastAt: null, primed: false };
}

/**
 * Reações que cabem agora, cada uma com uma chave estável (a mesma chave reage uma vez só):
 * - concern  captura pendente: a volta do mapa não foi lida (falhou ou ficou esperando);
 * - puzzled  base incompleta: a leitura da base saiu suja;
 * - downcast run ruim: mapa fechado no prejuízo sem a fala de consolo (`lossKey`);
 * - pleased  loot bom: o mapa atual ficou no lucro (uma vez por mapa);
 * - watch    o motor está lendo a volta.
 */
export function reactionCandidates(state, { lossKey = null } = {}) {
  if (!state?.alive) return [];
  const list = [];
  const capture = state.capture || {};
  const run = state.current?.active ? state.current : null;
  const runKey = run ? (run.started_at ?? run.number) : 'none';
  const mark = capture.at || capture.base_at || '';
  const returnMissing = capture.phase === 'failed' || (capture.phase === 'pending' && capture.return_pending === true);
  if (returnMissing) list.push({ gesture: 'concern', key: `concern:${runKey}:${capture.phase}:${capture.reason || ''}:${mark}` });
  else if (capture.phase === 'pending' && BASE_DIRTY.has(capture.reason)) list.push({ gesture: 'puzzled', key: `puzzled:${runKey}:${capture.reason}:${mark}` });
  if (lossKey != null) list.push({ gesture: 'downcast', key: `downcast:${lossKey}` });
  if (run && capture.phase === 'done' && Number(run.profit_divine) > 0) list.push({ gesture: 'pleased', key: `pleased:${runKey}` });
  if (capture.phase === 'reading') list.push({ gesture: 'watch', key: `watch:${runKey}:${run?.entries ?? 0}` });
  return list.sort((a, b) => REACTIONS.indexOf(a.gesture) - REACTIONS.indexOf(b.gesture));
}

/**
 * Decide a reação de agora.
 * @param options now (ms), enabled (mascote ligado e não silenciado), busy (revelação na tela ou
 *                guia ou overlay oculto), talking (balão ou aviso em pose), lossKey (mapa no prejuízo
 *                que ficou sem fala) e celebrated (mapas com jackpot: já comemoraram).
 * @returns { reaction: { gesture, key } | null, memory }
 */
export function nextReaction(state, memory = emptyReactionMemory(), options = {}) {
  const { now = Date.now(), enabled = true, busy = false, talking = false, lossKey = null, celebrated = [] } = options;
  const next = { ...memory, seen: { ...memory.seen } };
  // O jackpot já comemorou: sem "loot bom" por cima.
  for (const key of celebrated) next.seen[`pleased:${key}`] = true;
  const found = reactionCandidates(state, { lossKey }).filter((item) => !next.seen[item.key]);
  const drop = (items) => items.forEach((item) => (next.seen[item.key] = true));

  // Primeiro estado: o que já estava assim ao abrir o app não é novidade.
  if (!next.primed && state?.alive) {
    next.primed = true;
    drop(found);
    return { reaction: null, memory: next };
  }
  if (!found.length) return { reaction: null, memory: next };
  if (!enabled) {
    drop(found);
    return { reaction: null, memory: next };
  }
  // Olhar a leitura só vale na hora; o resto espera o Hideout livre (sem balão nem revelação).
  const waiting = state.location !== 'hideout' || busy || talking;
  if (waiting) {
    drop(found.filter((item) => item.gesture === 'watch'));
    return { reaction: null, memory: next };
  }
  const gapOpen = next.lastAt == null || now - next.lastAt >= REACTION_GAP_MS;
  const pick = found.find((item) => gapOpen || item.gesture === 'concern' || item.gesture === 'watch');
  // Uma por vez, sem fila: o que não sai agora é descartado.
  drop(found);
  if (!pick) return { reaction: null, memory: next };
  if (pick.gesture !== 'watch') next.lastAt = now;
  return { reaction: pick, memory: next };
}
