// "Não foi drop", devolver e o aviso com "Desfazer" (o comando de desfazer vem pronto do motor).
import { ref, watch } from 'vue';
import { createClickGuard } from './clickGuard.js';
import { popUndo, pushUndo } from './undoQueue.js';

// `run`: () => mapa escolhido. `onExclude(item)`: antes de tirar (fecha o painel do item).
// `newSession`: () => começa a sessão do aviso da abertura ("Começar nova"); false = já há um pedido a caminho.
export function useLootUndo({ api, run, onExclude, newSession, guard = createClickGuard() }) {
  const notice = ref(null);
  const backlog = ref([]); // desfazer anteriores ainda válidos (fila do A1)
  const focus = ref(null); // item que volta com "Desfazer": o card dele recebe o foco

  function notDrop(item) {
    if (!run()) return;
    onExclude(item);
    api.command('loot_exclude', { started_at: run().started_at, seed: run().seed, item_id: item.id });
  }
  // Item tirado que o jogador devolve pela lista "Tirados do loot" (depois que o aviso sumiu).
  function restore(item) {
    if (!run()) return;
    focus.value = item.id;
    api.command('loot_restore', { started_at: run().started_at, seed: run().seed, item_id: item.id });
  }

  // Alto 1 da revisão: o aviso anterior volta embaixo do cursor; o 2º clique de um duplo clique em
  // "Desfazer" desfaria a exclusão de antes também. A trava vale a cada troca de aviso.
  watch(notice, () => guard.hold());
  function undo({ cmd, ...extra }) {
    if (!notice.value || guard.blocked()) return; // aviso expirado ainda saindo da tela: o botão não vale mais
    const fresh = cmd === 'session_new';
    if (fresh && !newSession()) return;
    ({ current: notice.value, backlog: backlog.value } = popUndo({ backlog: backlog.value }));
    focus.value = extra.item_id ?? null;
    if (!fresh) api.command(cmd, extra);
  }
  function push(next) {
    ({ current: notice.value, backlog: backlog.value } = pushUndo({ current: notice.value, backlog: backlog.value }, next));
  }
  function clear() {
    notice.value = null;
    backlog.value = [];
  }
  return { notice, backlog, focus, notDrop, restore, undo, push, clear };
}
