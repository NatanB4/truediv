// Preferências locais da interface, no localStorage compartilhado pelas duas janelas
// (mesma origem). O evento `storage` mantém a outra janela em dia (settingsSync.js: uma não apaga a escolha da outra).
import { ref, watch } from 'vue';
import { createReplica } from './settingsSync.js';

const STORAGE = 'truediv.settings';
// Opacidade do fundo do overlay (Storybook): mínimo de 40%; abaixo de 70% as letras ganham contorno automático.
export const OPACITY_MIN = 0.4;
export const OUTLINE_BELOW = 0.7;
export const BASE_FONT_PX = 13;
// Escala do usuário até 160%: 13 px em 100% (9 px em 70%, 21 px em 160%).
export const FONT_MAX = 1.6;
// Movimento no app: "full" segue o sistema; "reduced" aplica as regras de prefers-reduced-motion.
export const MOTIONS = ['full', 'reduced'];
const THEMES = ['black', 'original'];
const DEFAULTS_VERSION = 1;
const DEFAULTS = {
  opacity: 0.88,
  fontScale: 1,
  theme: 'black',
  motion: 'full',
  defaultsVersion: 0,
  lootTipDismissed: false,
  showMascot: true,
  mascotMuted: {},
  // Breu: sons opcionais, aviso de inventário quase cheio e guia da primeira sessão.
  mascotSound: false,
  mascotVolume: 0.3,
  // Sons da interface (uiSounds.js): ligados, no volume do designer.
  uiSound: true,
  uiVolume: 0.55,
  freeCellsLimit: 6,
  guide: 'new',
  guideStep: 0,
  // Sessão em que o Breu foi silenciado pelo balão (vale até a sessão mudar).
  mascotSilencedSession: null,
};
export const FREE_CELLS_MAX = 20;
// Guia: new (nunca visto), running (na tela da dashboard), paused (no mapa ou janela fechada), done.
const GUIDE_STATES = ['new', 'running', 'paused', 'done'];

// Só número (ou texto com número): `true` não vira 100% nem lista vira valor.
const finite = (value, fallback) =>
  (typeof value === 'number' || (typeof value === 'string' && value.trim() !== '')) && Number.isFinite(Number(value)) ? Number(value) : fallback;

// O que está gravado, com os padrões no que falta e dentro das faixas.
function normalize(saved) {
  const settings = { ...DEFAULTS, ...saved };
  delete settings._at; // a hora de cada escolha é da gravação, não da tela
  // Preferência antiga fora da faixa nova volta para dentro dela.
  settings.opacity = Math.min(1, Math.max(OPACITY_MIN, finite(settings.opacity, DEFAULTS.opacity) || DEFAULTS.opacity));
  settings.fontScale = Math.min(FONT_MAX, Math.max(0.7, finite(settings.fontScale, DEFAULTS.fontScale) || DEFAULTS.fontScale));
  settings.theme = THEMES.includes(settings.theme) ? settings.theme : DEFAULTS.theme;
  settings.showMascot = settings.showMascot !== false;
  settings.mascotSound = settings.mascotSound === true;
  settings.mascotVolume = Math.min(1, Math.max(0, finite(settings.mascotVolume, DEFAULTS.mascotVolume)));
  settings.uiSound = settings.uiSound !== false;
  settings.uiVolume = Math.min(1, Math.max(0, finite(settings.uiVolume, DEFAULTS.uiVolume)));
  settings.freeCellsLimit = Math.min(FREE_CELLS_MAX, Math.max(0, Math.round(finite(settings.freeCellsLimit, DEFAULTS.freeCellsLimit))));
  if (!GUIDE_STATES.includes(settings.guide)) settings.guide = DEFAULTS.guide;
  settings.guideStep = Math.max(0, Math.floor(finite(settings.guideStep, 0)));
  if (!Number.isInteger(settings.mascotSilencedSession)) settings.mascotSilencedSession = null;
  settings.motion = MOTIONS.includes(settings.motion) ? settings.motion : DEFAULTS.motion;
  // Tipos de dica que o usuário escondeu ("Não mostrar de novo"): { kind: true }.
  const muted = settings.mascotMuted;
  settings.mascotMuted = muted && typeof muted === 'object' && !Array.isArray(muted) ? muted : {};
  return settings;
}

// Leitura bloqueada (sem permissão de storage) não impede a abertura: é como nada gravado.
function read() {
  try {
    return localStorage.getItem(STORAGE);
  } catch {
    return null;
  }
}

// Um ref por janela: os componentes da mesma janela veem a mesma mudança na hora (o evento
// `storage` só chega às outras janelas).
let shared = null;

export function useSettings() {
  if (shared) return shared;
  const replica = createReplica({ read, write: (text) => localStorage.setItem(STORAGE, text) });
  // Migra uma única vez para os padrões v1.2 (Grafite, 88%, 13 px); depois a escolha salva vale. A hora 1 perde de qualquer
  // escolha que a outra janela já tenha feito.
  if (Number(replica.doc().defaultsVersion) !== DEFAULTS_VERSION) {
    const { theme, opacity, fontScale } = DEFAULTS;
    replica.change({ theme, opacity, fontScale, defaultsVersion: DEFAULTS_VERSION }, 1);
  }
  shared = ref(normalize(replica.doc()));
  const known = {}; // o que já foi gravado ou recebido, por chave: só o que sai disto é escolha desta janela
  const note = (keys) => keys.forEach((key) => (known[key] = JSON.stringify(shared.value[key])));
  note(Object.keys(shared.value));
  // Chaves que a outra janela gravou: entram na tela e não voltam para o disco.
  function adopt(keys) {
    const fresh = normalize(replica.doc());
    for (const key of keys) shared.value[key] = fresh[key];
    note(keys);
  }
  watch(
    shared,
    (value) => {
      const changed = Object.keys(value).filter((key) => JSON.stringify(value[key]) !== known[key]);
      if (!changed.length) return;
      note(changed);
      adopt(replica.change(Object.fromEntries(changed.map((key) => [key, value[key]]))));
    },
    { deep: true },
  );
  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE && event.newValue != null) adopt(replica.receive(event.newValue));
  });
  return shared;
}
