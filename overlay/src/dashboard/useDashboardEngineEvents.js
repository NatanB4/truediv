import { onBeforeUnmount, onMounted, ref } from 'vue';
import { engineMessageText } from '../engineTexts.js';
import { trackGuideSession } from '../mascot-guide.js';

export function useDashboardEngineEvents(api) {
  const cellReply = ref(null);
  const profileSaveReply = ref(null);
  const notice = ref(null);
  const footerEvent = ref(null);
  let noticeTimer;
  let restoredPending = false;

  function flash(value, kind) {
    notice.value = {
      get text() {
        return engineMessageText(value);
      },
      kind,
    };
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => (notice.value = null), 4000);
  }

  function connect({
    engine,
    locks,
    unreadable,
    sessions,
    drops,
    replies,
    live,
    uiSettings,
    history,
    pushNotice,
    clearBaseUndo,
    requestDrops,
    showSettings,
    backups,
    priceReliability,
  }) {
    const { load, onHistory } = history;
    onMounted(() => {
      api.onEngine((message) => {
        if (message.cell_request_id && (message.type === 'notice' || message.type === 'error')) cellReply.value = message;
        if (message.profile_request_id && (message.code === 'engine.cost.profile_saved' || message.type === 'error')) profileSaveReply.value = message;
        engine.onMessage(message);
        locks.onMessage(message);
        priceReliability.onMessage(message);
        if (unreadable.onMessage(message)) return;
        if (sessions.onMessage(message) || drops.onMessage(message) || replies.onMessage(message)) return;
        if (message.type === 'state') {
          trackGuideSession(uiSettings.value, message);
          Object.assign(live, message, { alive: true });
          if (Object.hasOwn(message, 'message') || typeof message.code === 'string') footerEvent.value = message;
          if (restoredPending) {
            // First state from the new engine with the restored database: reload history, sessions, and statistics.
            restoredPending = false;
            load();
            sessions.refresh();
            sessions.requestStats();
          }
        } else if (message.type === 'history') onHistory(message);
        else if (message.type === 'notice' || message.type === 'error') {
          if (message.type === 'notice' && message.base_reset) clearBaseUndo(message.base_reset);
          if (message.undo) pushNotice({ event: message, undo: message.undo });
          else if (engineMessageText(message)) flash(message, message.type);
          if (message.type === 'notice') {
            load({ keepSelection: true });
            sessions.requestStats();
            requestDrops();
          }
        } else if (message.type === 'backup_restored') {
          // The engine restarts with the restored database. The notice stays in the footer and Settings closes.
          showSettings.value = false;
          backups.value = null;
          flash(message, 'notice');
          restoredPending = true;
        } else if (message.type === 'zoom') flash(message, 'notice');
        else if (message.type === 'log' && !engine.status.value.dbWait?.matches(message)) footerEvent.value = message;
      });
      api.command('state');
      sessions.refresh();
      load();
    });
  }

  onBeforeUnmount(() => clearTimeout(noticeTimer));
  return { cellReply, profileSaveReply, notice, footerEvent, flash, connect };
}
