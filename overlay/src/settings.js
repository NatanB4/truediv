// Local UI preferences in localStorage, shared by the two windows
// (same origin). The `storage` event keeps the other window up to date (settingsSync.js: neither overwrites the other's choice).
import { ref, watch } from 'vue';
import { MASCOT_MODES } from './mascot-visibility.js';
import { createReplica } from './settingsSync.js';
import { LANGUAGES, initialRendererLanguage, setLanguage } from './i18n/index.js';
import { LEGACY_LANGUAGE } from './i18n/languages.js';

const STORAGE = 'truediv.settings';
// Overlay background opacity (Storybook): at least 40%; below 70%, text gets an automatic outline.
export const OPACITY_MIN = 0.4;
export const OUTLINE_BELOW = 0.7;
export const BASE_FONT_PX = 13;
// User scale up to 160%: 13 px at 100% (9 px at 70%, 21 px at 160%).
export const FONT_MAX = 1.6;
// Motion in the app: "full" follows the system; "reduced" applies prefers-reduced-motion rules.
export const MOTIONS = ['full', 'reduced'];
const THEMES = ['black', 'original'];
const DEFAULTS_VERSION = 3;
const DEFAULTS = {
  opacity: 0.88,
  fontScale: 1,
  theme: 'black',
  motion: 'full',
  defaultsVersion: 0,
  lootTipDismissed: false,
  mascotMode: 'guide',
  mascotMuted: {},
  // Breu: optional sounds, near-full inventory warning, and first-session guide.
  mascotSound: false,
  mascotVolume: 0.3,
  // UI sounds (uiSounds.js): on, at the designer's volume.
  uiSound: true,
  uiVolume: 0.55,
  freeCellsLimit: 6,
  guide: 'new',
  guideStep: 0,
  guideSessionId: null,
  mascotFirstSessionId: null,
  mascotFirstSessionEnded: false,
  // Session in which Breu was muted from the bubble (applies until the session changes).
  mascotSilencedSession: null,
};
export const FREE_CELLS_MAX = 20;
// Guide: new (never seen), running (on the dashboard), paused (in a map or window closed), done.
const GUIDE_STATES = ['new', 'running', 'paused', 'done'];

// Numbers only (or text containing a number): `true` does not become 100%, and a list is not a value.
const finite = (value, fallback) =>
  (typeof value === 'number' || (typeof value === 'string' && value.trim() !== '')) && Number.isFinite(Number(value)) ? Number(value) : fallback;

// The saved values, using defaults where missing and keeping them within range.
function normalize(saved) {
  const settings = { ...DEFAULTS, ...saved };
  settings.language = LANGUAGES.includes(settings.language) ? settings.language : initialRendererLanguage();
  delete settings._at; // Each choice takes its timestamp from the write, rather than the screen.
  delete settings.showMascot;
  // Old preference outside the new range is clamped to it.
  settings.opacity = Math.min(1, Math.max(OPACITY_MIN, finite(settings.opacity, DEFAULTS.opacity) || DEFAULTS.opacity));
  settings.fontScale = Math.min(FONT_MAX, Math.max(0.7, finite(settings.fontScale, DEFAULTS.fontScale) || DEFAULTS.fontScale));
  settings.theme = THEMES.includes(settings.theme) ? settings.theme : DEFAULTS.theme;
  if (!MASCOT_MODES.includes(settings.mascotMode)) settings.mascotMode = DEFAULTS.mascotMode;
  settings.mascotSound = settings.mascotSound === true;
  settings.mascotVolume = Math.min(1, Math.max(0, finite(settings.mascotVolume, DEFAULTS.mascotVolume)));
  settings.uiSound = settings.uiSound !== false;
  settings.uiVolume = Math.min(1, Math.max(0, finite(settings.uiVolume, DEFAULTS.uiVolume)));
  settings.freeCellsLimit = Math.min(FREE_CELLS_MAX, Math.max(0, Math.round(finite(settings.freeCellsLimit, DEFAULTS.freeCellsLimit))));
  if (!GUIDE_STATES.includes(settings.guide)) settings.guide = DEFAULTS.guide;
  settings.guideStep = Math.max(0, Math.floor(finite(settings.guideStep, 0)));
  if (!Number.isInteger(settings.guideSessionId)) settings.guideSessionId = null;
  if (!Number.isInteger(settings.mascotFirstSessionId)) settings.mascotFirstSessionId = null;
  settings.mascotFirstSessionEnded = settings.mascotFirstSessionEnded === true;
  if (!Number.isInteger(settings.mascotSilencedSession)) settings.mascotSilencedSession = null;
  settings.motion = MOTIONS.includes(settings.motion) ? settings.motion : DEFAULTS.motion;
  // Types of tips the user hid ("Don't show again"): { kind: true }.
  const muted = settings.mascotMuted;
  settings.mascotMuted = muted && typeof muted === 'object' && !Array.isArray(muted) ? muted : {};
  return settings;
}

// Blocked reads (no storage permission) do not prevent startup: treat as nothing saved.
function read() {
  try {
    return localStorage.getItem(STORAGE);
  } catch {
    return null;
  }
}

// One ref per window: components in the same window see the same change immediately (the
// `storage` event reaches only other windows).
let shared = null;

export function useSettings() {
  if (shared) return shared;
  const replica = createReplica({ read, write: (text) => localStorage.setItem(STORAGE, text) });
  const saved = replica.doc();
  const version = finite(saved.defaultsVersion, 0);
  if (version < DEFAULTS_VERSION) {
    const { theme, opacity, fontScale } = DEFAULTS;
    const changes = version < 1 ? { theme, opacity, fontScale } : {};
    // Each v2 branch may already have saved one of these choices. Fill only the missing one.
    if (!MASCOT_MODES.includes(saved.mascotMode)) changes.mascotMode = saved.showMascot === false ? 'off' : 'guide';
    if (!LANGUAGES.includes(saved.language)) changes.language = Object.keys(saved).length ? LEGACY_LANGUAGE : initialRendererLanguage();
    // Timestamp 1 loses to any choice the other window has already made.
    replica.change({ ...changes, defaultsVersion: DEFAULTS_VERSION }, 1);
  }
  shared = ref(normalize(replica.doc()));
  watch(() => shared.value.language, setLanguage, { immediate: true, flush: 'sync' });
  const known = {}; // what was already saved or received, by key: only deviations are choices made in this window
  const note = (keys) => keys.forEach((key) => (known[key] = JSON.stringify(shared.value[key])));
  note(Object.keys(shared.value));
  // Keys saved by the other window appear on screen and are not written back to disk.
  function adopt(keys) {
    const fresh = normalize(replica.doc());
    const visibleKeys = keys.filter((key) => Object.hasOwn(fresh, key));
    for (const key of visibleKeys) shared.value[key] = fresh[key];
    note(visibleKeys);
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
