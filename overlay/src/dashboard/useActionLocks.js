import { t } from '../i18n/index.js';
import { engineMessageText } from '../engineTexts.js';
// Actions that must not repeat (delete strategy, start session, back up or restore the database): one request at a time until the
// engine responds; on no response, the timeout unlocks and warns. Tested in tools/dashboard_interactions_test.mjs.
import { reactive, ref } from 'vue';
import { undoText } from './captureDialog.js';
import { createClickGuard, createPending } from './clickGuard.js';

export const noAnswer = () => t('dashboard.useActionLocks.truedivDidnTRespondCheckEngine');
const copyNoAnswer = () => t('dashboard.useActionLocks.truedivDidnTConfirmBackupTime');
export const restoreNoAnswer = () => t('dashboard.useActionLocks.truedivDidnTRespondRestoreRequest');
const BACKUP_TIMEOUT = { backup_now: copyNoAnswer(), backup_restore: restoreNoAnswer() };
const KIND_OF = { profile_delete: 'profile', session_new: 'session', backup_restore: 'backup' };
const LIMIT_MS = { profile: 8000, session: 8000, backup: 60_000 }; // backup and restore read the entire database

// `flash(text, type)`: footer notice. `ask(text)`: system confirmation. `current`: () => active session id.
export function useActionLocks({ api, flash, ask, current, timers = globalThis, guard = createClickGuard() }) {
  // What is waiting for a response: strategy id, previous session, backup command. `false` = nothing.
  const busy = reactive({ profile: false, session: false, backup: false });
  const restoring = ref(null); // backup being restored (name): survives closing and reopening Settings
  const copyFeedback = ref(null);
  let copyId = null; // the latest request can respond after the timeout releases the button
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

  // B10 (UI abuse QA): the second click of a double-click on the trash icon opened another confirmation after the first.
  function deleteProfile(id) {
    if (guard.blocked() || busy.profile !== false) return;
    const ok = ask(t('dashboard.useActionLocks.removeStrategyCompletedMapsKeepTheir', { value1: undoText(t('dashboard.useActionLocks.strategy')) }));
    guard.hold(); // count from the end of the dialog: ignore any click queued while it was open
    if (ok && start('profile', id)) api.command('profile_delete', { id, confirm: true });
  }

  // true when the request was sent. `confirmed`: the startup notice ("Start new") is already the player's choice.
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

  // A command error unlocks only its own request: `undelivered` (command did not reach the engine) or `cmd` (engine says which
  // command it is answering). No name: if the engine has already named one, the response belongs to no request (the timeout unlocks); if
  // the engine never names commands, restore the old buttons. Backup confirmation is identified by the request.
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
  // The engine that was responding crashed or restarted: nothing is on its way.
  function reset(keepCopy = false) {
    if (!keepCopy) copyId = null;
    for (const kind of Object.keys(busy)) if (!keepCopy || busy[kind] !== 'backup_now') done(kind);
  }

  return { busy, restoring, copyFeedback, deleteProfile, newSession, backup, onMessage, reset };
}
