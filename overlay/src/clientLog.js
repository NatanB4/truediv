import { t } from './i18n/index.js';
// Client.txt na dashboard: estado vindo do processo principal (electron/client-log-setup.cjs) e o que
// mostrar. Funções puras (testadas em tools/client_log_test.mjs) e o estado compartilhado entre o passo
// de primeiro uso (StartupCheck) e a seção Captura das Configurações.
import { ref } from 'vue';

// O que o jogador precisa fazer: 'missing' (arquivo não existe), 'empty' (existe, mas o jogo nunca
// escreveu nele) ou null (tudo certo, ou ainda sem resposta do processo principal).
export function clientLogNeed(status) {
  if (!status || typeof status.path !== 'string') return null;
  if (!status.exists) return 'missing';
  return status.size === 0 ? 'empty' : null;
}

// Pasta do jogo achada sem o Client.txt (o jogo nunca rodou ali), para a dica "abra o jogo uma vez".
export function installHint(status) {
  const installs = status?.search?.installs;
  return Array.isArray(installs) && typeof installs[0] === 'string' ? installs[0] : null;
}

// Uma linha sobre o caminho em uso, para as Configurações.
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

// Ao voltar para a janela (o jogador abriu o jogo ou trocou o arquivo por fora), confere de novo.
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
    // Só confere de novo o arquivo em uso (o vazio que o jogo já pode ter preenchido).
    recheck: () => run('search', async () => ({})),
    choose: () => run('choose', () => api.chooseClientLog()),
  };
}
