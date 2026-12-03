// Sons do Breu nas janelas: os arquivos e o tocador (mascot-sound-player.js). As regras ficam em mascot-sound-rules.js.
import { createPlayer } from './mascot-sound-player.js';

export { soundForTip } from './mascot-sound-rules.js';
export { bindMascotSound } from './mascot-sound-player.js';

const URLS = Object.fromEntries(
  Object.entries(import.meta.glob('./assets/mascot/sfx/*.wav', { eager: true, query: '?url', import: 'default' })).map(([path, url]) => [
    path.split('/').pop().replace('.wav', ''),
    url,
  ]),
);

export const createSoundPlayer = (getContext, getVolume) => createPlayer(URLS, getContext, getVolume);
