// Tocador dos sons do Breu sem os arquivos (mascot-sound.js passa as URLs): testado em tools/mascot_sound_test.mjs.
import { watch } from 'vue';
import { canPlay, pickVariant } from './mascot-sound-rules.js';

// Sem dispositivo ou bloqueado: ignora em silêncio, só no log.
const quiet = (name) => (error) => console.warn('[breu] som não tocou:', name, error?.name || error);

/**
 * @param urls       { arquivo: url } dos sons.
 * @param getContext () => contexto de canPlay sem `now` (lido na hora de tocar).
 * @param getVolume  () => 0..1 (Sons do Breu, padrão 30%).
 */
export function createPlayer(urls, getContext, getVolume, { makeAudio = (url) => new Audio(url) } = {}) {
  const lastAt = {};
  const lastFile = {};
  let current = null;
  const volume = () => {
    const { enabled = true, mascot = true } = getContext();
    return enabled && mascot ? Math.min(1, Math.max(0, Number(getVolume()) || 0)) : 0;
  };

  function play(group) {
    const now = Date.now();
    if (!volume() || !canPlay(group, { ...getContext(), now }, lastAt)) return false;
    const file = pickVariant(group, lastFile[group]);
    if (!urls[file]) return false;
    current?.pause();
    const audio = makeAudio(urls[file]);
    audio.volume = volume();
    const drop = () => {
      if (current === audio) current = null;
    };
    audio.onended = audio.onerror = drop;
    lastAt[group] = now;
    lastFile[group] = file;
    current = audio;
    audio.play().catch((error) => {
      drop();
      quiet(file)(error);
    });
    return true;
  }

  // A preferência mudou: o que está tocando segue o volume novo; desligado ou em zero, para na hora.
  function sync() {
    if (!current) return;
    const level = volume();
    if (!level) {
      current.pause();
      current = null;
      return;
    }
    current.volume = level;
  }

  return { play, sync };
}

// Liga o tocador às preferências do Breu (as mesmas que o `getContext` e o `getVolume` leem).
export function bindMascotSound(sound, settings) {
  return watch(
    () => [settings.value.mascotSound, settings.value.mascotVolume, settings.value.showMascot],
    () => sound.sync(),
    { flush: 'sync' },
  );
}
