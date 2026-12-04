import { t } from './i18n/index.js';
// Client.txt on the dashboard: state from the main process (electron/client-log-setup.cjs) and what
// to show. Pure functions (tested in tools/client_log_test.mjs) and state shared by the first-use step
// (StartupCheck) and the Capture section of Settings.
import { ref } from 'vue';

// What the player needs to do: 'missing' (file does not exist), 'empty' (exists but the game has never
// written to it), or null (all good, or the main process has yet to respond).
export function clientLogNeed(status) {
  if (!status || typeof status.path !== 'string') return null;
  if (!status.exists) return 'missing';
  return status.size === 0 ? 'empty' : null;
}

// Game folder found without Client.txt (the game has never run there), for the "open the game once" tip.
export function installHint(status) {
  const installs = status?.search?.installs;
  return Array.isArray(installs) && typeof installs[0] === 'string' ? installs[0] : null;
}

// One line about the path in use, for Settings.
export function clientLogState(status) {
  if (!status) return { ok: null, text: t('settings.clientLog.checking') };
  const need = clientLogNeed(status);
  if (status.source === 'env') return { ok: !need, text: t('settings.clientLog.setTruedivClientLogTakesPrecedence') };
  if (need === 'missing') return { ok: false, text: t('settings.clientLog.fileFoundPath') };
  if (need === 'empty') return { ok: false, text: t('settings.clientLog.fileEmptyOpenGameOnceCome') };
  return { ok: true, text: status.source === 'default' ? t('settings.clientLog.defaultSteamPath') : t('settings.clientLog.found') };
}

const api = typeof window !== 'undefined' ? window.truediv : null;
const status = ref(null);
const busy = ref(''); // 'search' | 'choose' | ''
let started = false;

async function refresh() {
  const next = await api?.clientLogStatus?.();
  if (next) status.value = next;
}

async function run(kind, call) {
  busy.value = kind;
  try {
    return (await call()) || {};
  } finally {
    busy.value = '';
    await refresh();
  }
}

// Recheck on return to the window (the player opened the game or switched the file externally).
export function useClientLog() {
  if (!started && api?.clientLogStatus) {
    started = true;
    api.onClientLog?.((next) => (status.value = next));
    refresh();
    window.addEventListener('focus', refresh);
  }
  return {
    status,
    busy,
    refresh,
    search: () => run('search', () => api.findClientLog()),
    // Recheck only the file in use (the empty one the game may have filled).
    recheck: () => run('search', async () => ({})),
    choose: () => run('choose', () => api.chooseClientLog()),
  };
}
