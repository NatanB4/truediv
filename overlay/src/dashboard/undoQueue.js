// Fila do "Desfazer" (A1 do QA de abuso da interface): duas exclusões seguidas não perdem o desfazer da primeira.
// O aviso mostra a mais recente; desfeita ela, a anterior volta para o aviso. Quando o aviso some sozinho,
// a fila esvazia (os itens tirados continuam na lista "Tirados do loot", com "Devolver").
export const UNDO_KEEP = 5;

// Só o "não foi drop" entra na fila: o aviso da abertura ("Começar nova") e desfazer absolutos (tablet)
// voltariam embaixo do cursor e fariam outra coisa.
const queueable = (notice) => notice?.undo?.cmd === 'loot_restore' && !notice.opening;

export function pushUndo({ current, backlog }, next) {
  const kept = queueable(current) ? [...backlog, current].slice(-UNDO_KEEP) : backlog;
  return { current: next, backlog: kept };
}

export function popUndo({ backlog }) {
  return { current: backlog[backlog.length - 1] || null, backlog: backlog.slice(0, -1) };
}
