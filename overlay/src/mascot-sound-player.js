// Breu sound player without the files (mascot-sound.js passes the URLs): tested in tools/mascot_sound_test.mjs.
import { watch } from 'vue';
import { canPlay, pickVariant } from './mascot-sound-rules.js';

// No device or playback blocked: skip silently, with a log entry only.
const quiet = (name) => (error) => console.warn('[breu] som não tocou:', name, error?.name || error);

/**
 * @param urls       { file: url } for the sounds.
 * @param getContext () => canPlay context without `now` (read at playback).
 * @param getVolume  () => 0..1 (Breu sounds, 30% by default).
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

  // Preference changed: current playback follows the new volume; turning it off or setting it to zero stops it immediately.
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

// Connect the player to Breu's preferences (the same ones read by `getContext` and `getVolume`).
export function bindMascotSound(sound, settings, visible) {
  return watch([() => settings.value.mascotSound, () => settings.value.mascotVolume, visible], () => sound.sync(), { flush: 'sync' });
}
