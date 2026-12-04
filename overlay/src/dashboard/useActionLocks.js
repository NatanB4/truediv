import { t } from '../i18n/index.js';
import { engineMessageText } from '../engineTexts.js';
// Ações que não podem repetir (excluir estratégia, começar sessão, cópia e restauração do banco): um pedido por vez até a
// resposta do motor; sem resposta, o prazo destrava e avisa. Testado em tools/dashboard_interactions_test.mjs.
import { reactive, ref } from 'vue';
import { undoText } from './captureDialog.js';
import { createClickGuard, createPending } from './clickGuard.js';

export const noAnswer = () => t('dashboard.useActionLocks.truedivDidnTRespondCheckEngine');
const copyNoAnswer = () => t('dashboard.useActionLocks.truedivDidnTConfirmBackupTime');
export const restoreNoAnswer = () => t('dashboard.useActionLocks.truedivDidnTRespondRestoreRequest');
const BACKUP_TIMEOUT = { backup_now: copyNoAnswer(), backup_restore: restoreNoAnswer() };
const KIND_OF = { profile_delete: 'profile', session_new: 'session', backup_restore: 'backup' };
const LIMIT_MS = { profile: 8000, session: 8000, backup: 60_000 }; // a cópia e a restauração leem o banco inteiro

// `flash(texto, tipo)`: aviso do rodapé. `ask(texto)`: confirmação do sistema. `current`: () => id da sessão ativa.
export function useActionLocks({ api, flash, ask, current, timers = globalThis, guard = createClickGuard() }) {
  // O que está esperando resposta: id da estratégia, sessão de antes, comando da cópia. `false` = nada.
  const busy = reactive({ profile: false, session: false, backup: false });
  const restoring = ref(null); // cópia que está sendo restaurada (nome): sobrevive a fechar e reabrir as Configurações
  const copyFeedback = ref(null);
  let copyId = null; // o pedido mais recente pode responder depois que o prazo liberar o botão
  const locks = Object.fromEntries(
    Object.entries(LIMIT_MS).map(([kind, timeoutMs]) => [
      kind,
      createPending({
        timeoutMs,
        timers,
        onTimeout: () => {
          const text = kind === 'backup' ? BACKUP_TIMEOUT[busy.backup] : noAnswer();
          if (busy[kind] === 'backup_now') copyFeedback.value = { text, kind: 'error' };
          busy[kind] = false;
          flash(text, 'error');
        },
      }),
    ]),
  );
  function start(kind, what) {
    if (!locks[kind].start()) return false;
    busy[kind] = what;
    return true;
  }
  function done(kind) {
    locks[kind].done();
    busy[kind] = false;
  }

  // B10 (QA de abuso da interface): o 2º clique de um duplo clique na lixeira abria outra confirmação depois da primeira.
  function deleteProfile(id) {
    if (guard.blocked() || busy.profile !== false) return;
    const ok = ask(t('dashboard.useActionLocks.removeStrategyCompletedMapsKeepTheir', { value1: undoText(t('dashboard.useActionLocks.strategy')) }));
    guard.hold(); // conta a partir do fim do diálogo: o clique enfileirado durante ele é ignorado
    if (ok && start('profile', id)) api.command('profile_delete', { id, confirm: true });
  }

  // true quando o pedido saiu. `confirmed`: o aviso da abertura ("Começar nova") já é a escolha do jogador.
  function newSession({ confirmed = false } = {}) {
    if (guard.blocked() || busy.session !== false) return false;
    const ok = confirmed || ask(t('dashboard.useActionLocks.startNewSessionScratchCurrentOne'));
    guard.hold();
    if (!ok || !start('session', current() ?? 'none')) return false;
    api.command('session_new');
    return true;
  }

  function backup(cmd, extra) {
    if (!start('backup', cmd)) return;
    restoring.value = cmd === 'backup_restore' ? (extra?.name ?? null) : null;
    if (cmd === 'backup_now') {
      copyFeedback.value = null;
      copyId = globalThis.crypto.randomUUID();
      api.command(cmd, { backup_id: copyId });
    } else api.command(cmd, extra);
  }

  function answerCopy(event) {
    const { backup_id: id, type } = event;
    if (copyId === null || id !== copyId) return;
    copyId = null;
    if (copyFeedback.value) {
      copyFeedback.value = engineMessageText(event)
        ? {
            get text() {
              return engineMessageText(event);
            },
            kind: type,
          }
        : null;
    }
    if (busy.backup === 'backup_now') done('backup');
  }

  // Erro do próprio comando destrava só o pedido dele: `undelivered` (o comando não chegou ao motor) ou `cmd` (o motor diz a
  // qual comando responde). Sem nome: num motor que já disse um nome, não é resposta de ninguém (o prazo destrava); num
  // motor que não diz, devolve os botões antigos. A cópia tem a confirmação identificada pelo pedido.
  let named = false;
  function onError(message) {
    const { undelivered, cmd } = message;
    if (typeof cmd === 'string') named = true;
    const name = undelivered ?? cmd;
    if (typeof name !== 'string') return named ? undefined : reset(true);
    if (name === 'backup_now') return answerCopy(message);
    const kind = KIND_OF[name];
    if (kind && (kind !== 'backup' || busy.backup === name)) done(kind);
  }
  function onMessage(message) {
    if (message.type === 'error') onError(message);
    else if (message.type === 'notice' || message.type === 'backups') answerCopy(message);
    else if (message.type === 'backup_restored' && busy.backup === 'backup_restore') done('backup');
    else if (message.type === 'state') {
      if (busy.profile !== false && message.profiles && !message.profiles.some((profile) => profile.id === busy.profile)) done('profile');
      if (busy.session !== false && message.session_info && message.session_info.id !== busy.session) done('session');
    }
  }
  // O motor que respondia caiu ou reiniciou: nada está a caminho.
  function reset(keepCopy = false) {
    if (!keepCopy) copyId = null;
    for (const kind of Object.keys(busy)) if (!keepCopy || busy[kind] !== 'backup_now') done(kind);
  }

  return { busy, restoring, copyFeedback, deleteProfile, newSession, backup, onMessage, reset };
}
