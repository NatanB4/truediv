// Sound tests: Breu's rules and player (mascot-sound-*.js), UI sounds (uiSounds.js), and preferences (settings.js).
// Run: node --test tools/mascot_sound_test.mjs
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { test } from 'node:test';
import './settings_sync_cases.mjs'; // preferences in two windows (runs here so the package.json test list stays unchanged)
import {
  SAME_GROUP_GAP_MS, SOUND_GROUPS, VOICE_GROUPS, VOICE_READY, canPlay, pickVariant, soundForTip,
} from '../overlay/src/mascot-sound-rules.js';
import { bindMascotSound, createPlayer } from '../overlay/src/mascot-sound-player.js';
import { mascotVisible } from '../overlay/src/mascot-visibility.js';

test('a pasta sfx contém exatamente os arquivos dos grupos', () => {
  const dir = new URL('../overlay/src/assets/mascot/sfx/', import.meta.url);
  const files = readdirSync(dir).filter((file) => file.endsWith('.wav')).sort();
  const expected = Object.values(SOUND_GROUPS).flat().map((name) => `${name}.wav`).sort();
  assert.deepEqual(files, expected);
});

test('som de cada fala; calada e várias entradas são mudas', () => {
  assert.equal(soundForTip({ kind: 'loot-base', text: 'x' }), 'tip');
  assert.equal(soundForTip({ kind: 'stale-baseline', text: 'x' }), 'alert');
  assert.equal(soundForTip({ kind: 'inventory-full', text: 'x' }), 'alert');
  assert.equal(soundForTip({ kind: 'jackpot', text: 'x' }), 'happy');
  assert.equal(soundForTip({ kind: 'loss', text: 'x' }), 'sad');
  assert.equal(soundForTip({ kind: 'new-session', text: 'x' }), 'mrrp');
  assert.equal(soundForTip({ kind: 'multi-entry', text: 'x' }), null);
  assert.equal(soundForTip({ kind: 'stale-baseline', text: '', silent: true }), null);
  assert.equal(soundForTip(null), null);
});

test('variações sem repetir a última do grupo', () => {
  let last = null;
  for (let i = 0; i < 50; i += 1) {
    const file = pickVariant('meow', last);
    assert.notEqual(file, last);
    last = file;
  }
  assert.equal(pickVariant('tip', 'tip'), 'tip', 'grupo de um arquivo repete');
});

test('quando pode tocar', () => {
  const now = 100_000;
  assert.equal(canPlay('tip', { now }), true);
  assert.equal(canPlay('tip', { now, enabled: false }), false, 'Sons do Breu desligado');
  assert.equal(canPlay('tip', { now, mascot: false }), false, 'mascote escondido');
  assert.equal(canPlay('alert', { now, location: 'map' }), false, 'nunca durante o mapa');
  assert.equal(canPlay('tip', { now, dashboard: true, windowHidden: true }), false, 'dashboard escondida');
  assert.equal(canPlay('tip', { now, windowHidden: true }), true, 'overlay toca');
  assert.equal(canPlay('tip', { now }, { tip: now - SAME_GROUP_GAP_MS + 1 }), false, '10 s no mesmo grupo');
  assert.equal(canPlay('tip', { now }, { tip: now - SAME_GROUP_GAP_MS }), true);
  assert.equal(canPlay('nope', { now }), false);
});

test('vozes mudas até as gravações finais; toques tocam', () => {
  const now = 100_000;
  for (const group of VOICE_GROUPS) assert.equal(canPlay(group, { now }), VOICE_READY, group);
  assert.equal(canPlay('tip', { now }), true);
});

// ---- Breu's player: sound and gesture in progress follow the volume ----
function stage(prefs = {}) {
  const made = [];
  const blocked = { on: false };
  const makeAudio = (url) => {
    const audio = { url, volume: 1, paused: false, play: () => (blocked.on ? Promise.reject(new Error('bloqueado')) : Promise.resolve()), pause: () => (audio.paused = true) };
    made.push(audio);
    return audio;
  };
  const state = { enabled: true, mascot: true, location: 'hideout', volume: 0.6, ...prefs };
  const urls = Object.fromEntries(Object.values(SOUND_GROUPS).flat().map((file) => [file, file]));
  const player = createPlayer(urls, () => state, () => state.volume, { makeAudio });
  return { made, blocked, state, player, audible: () => made.filter((a) => !a.paused && a.volume > 0) };
}

test('Breu: catálogo de vozes e toque de dica', () => {
  assert.deepEqual(Object.keys(SOUND_GROUPS).sort(), ['alert', 'happy', 'meow', 'mrrp', 'sad', 'tip']);
  const { made, player } = stage();
  assert.equal(player.play(soundForTip({ kind: 'jackpot', text: 'Jackpot!' })), VOICE_READY);
  assert.deepEqual(Object.keys(player).sort(), ['play', 'sync']);
  assert.equal(made.length, Number(VOICE_READY));
});

test('Breu: desligado, escondido ou com volume zero não cria som nenhum', () => {
  for (const prefs of [{ volume: 0 }, { enabled: false }, { mascot: false }]) {
    const { made, player } = stage(prefs);
    assert.equal(player.play('tip'), false);
    assert.equal(made.length, 0, JSON.stringify(prefs));
  }
});

test('Breu: volume a zero ou desligado cala o que está soando', () => {
  for (const change of [{ volume: 0 }, { enabled: false }, { mascot: false }]) {
    const { made, state, player, audible } = stage();
    player.play('tip');
    assert.equal(audible().length, 1);
    Object.assign(state, change);
    player.sync();
    assert.equal(audible().length, 0, JSON.stringify(change));
    assert.ok(made.every((a) => a.paused));
  }
});

test('Breu: o som em andamento segue o volume novo', () => {
  const { made, state, player } = stage();
  player.play('tip');
  state.volume = 0.2;
  player.sync();
  assert.equal(made[0].volume, 0.2);
});

test('Breu: o som novo pausa o anterior e só o novo acompanha o volume', (t) => {
  t.mock.timers.enable({ apis: ['Date'], now: 100_000 });
  const { made, state, player, audible } = stage();
  assert.equal(player.play('tip'), true);
  t.mock.timers.tick(SAME_GROUP_GAP_MS);
  assert.equal(player.play('tip'), true);
  assert.equal(made[0].paused, true);
  assert.deepEqual(audible(), [made[1]]);
  state.volume = 0.2;
  player.sync();
  assert.deepEqual(made.map(({ volume }) => volume), [0.6, 0.2]);
});

// ---- UI sounds and preferences ----
function fakePage(saved) {
  const store = new Map(saved === undefined ? [] : [['truediv.settings', saved]]);
  globalThis.localStorage = { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const nodes = [];
  const param = () => ({ value: 1, setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} });
  class FakeAudio {
    constructor() {
      FakeAudio.opened += 1;
      this.state = 'running';
      this.currentTime = 0;
      this.sampleRate = 100;
      this.destination = { out: true };
    }
    node(kind) {
      const node = { kind, to: null, started: false, gain: param(), frequency: param(), Q: param() };
      Object.assign(node, { connect: (to) => (node.to = to), disconnect: () => (node.to = null), start: () => (node.started = true), stop() {} });
      nodes.push(node);
      return node;
    }
    createGain() { return this.node('gain'); }
    createOscillator() { return this.node('osc'); }
    createBufferSource() { return this.node('src'); }
    createBiquadFilter() { return this.node('filter'); }
    createBuffer() { return { getChannelData: () => new Float32Array(4) }; }
  }
  FakeAudio.opened = 0;
  globalThis.window = { AudioContext: FakeAudio, addEventListener() {} };
  // A sound plays if it has started and still reaches the output through a gain greater than zero.
  const reaches = (node) => {
    for (let at = node; at; at = at.to) {
      if (at.out) return true;
      if (at.kind === 'gain' && at.gain.value <= 0) return false;
    }
    return false;
  };
  return { FakeAudio, level: () => nodes.find((n) => n.kind === 'gain' && n.to?.out)?.gain.value, audible: () => nodes.filter((n) => n.started && reaches(n)).length, stored: () => JSON.parse(store.get('truediv.settings')) };
}
let copy = 0;
const fresh = (file) => import(`../overlay/src/${file}?v=${(copy += 1)}`); // each test starts with clean module state

test('preferências: sons da interface ligados por padrão, limites e JSON estranho', async () => {
  fakePage();
  const { useSettings, OPACITY_MIN, OUTLINE_BELOW } = await fresh('settings.js');
  assert.deepEqual([OPACITY_MIN, OUTLINE_BELOW], [0.4, 0.7]);
  const settings = useSettings();
  assert.deepEqual([settings.value.uiSound, settings.value.uiVolume], [true, 0.55]);
  const load = async (saved) => {
    fakePage(typeof saved === 'string' ? saved : JSON.stringify({ defaultsVersion: 1, ...saved }));
    return (await fresh('settings.js')).useSettings().value;
  };
  assert.equal((await load({ opacity: 0.1 })).opacity, 0.4, 'abaixo do mínimo volta para 40%');
  assert.equal((await load({ opacity: 0.5 })).opacity, 0.5, 'entre 40% e 70% vale');
  assert.equal((await load({ uiVolume: 0 })).uiVolume, 0, 'zero é uma escolha, não falta de valor');
  assert.equal((await load({ uiVolume: 9 })).uiVolume, 1);
  assert.equal((await load({ uiVolume: null })).uiVolume, 0.55);
  assert.equal((await load({ uiSound: false })).uiSound, false);
  for (const odd of ['x', 1, null]) assert.equal((await load({ uiSound: odd })).uiSound, true, 'só `false` desliga');
  for (const odd of [true, [1.3], {}, '', ' ', 'x']) {
    const got = await load({ uiVolume: odd, mascotVolume: odd, opacity: odd, fontScale: odd, freeCellsLimit: odd, guideStep: odd });
    assert.deepEqual(
      [got.uiVolume, got.mascotVolume, got.opacity, got.fontScale, got.freeCellsLimit, got.guideStep],
      [0.55, 0.3, 0.88, 1, 6, 0],
      `${JSON.stringify(odd)} não é número`,
    );
  }
  assert.equal((await load({ uiVolume: '0.4' })).uiVolume, 0.4, 'texto com número continua valendo');
  assert.equal((await load('null')).uiVolume, 0.55, '"null" gravado não derruba a abertura');
  assert.equal((await load('{quebrado')).uiVolume, 0.55);
});

test('sons da interface: desligado ou volume zero não abre o áudio nem toca; em andamento, corta na hora', async () => {
  const { ref } = await import('../overlay/node_modules/vue/index.mjs');
  for (const off of [{ uiSound: false }, { uiVolume: 0 }]) {
    const page = fakePage();
    const { bindUiSound, playUiSound } = await fresh('uiSounds.js');
    const settings = ref({ uiSound: true, uiVolume: 0.5, ...off });
    bindUiSound(settings);
    playUiSound('click');
    assert.deepEqual([page.FakeAudio.opened, page.audible()], [0, 0], JSON.stringify(off));
    Object.assign(settings.value, { uiSound: true, uiVolume: 0.5 });
    playUiSound('confirm');
    assert.ok(page.audible() > 0, 'ligado, toca');
    Object.assign(settings.value, off); // dragged volume to zero or turned sound off while it was playing
    assert.equal(page.audible(), 0, 'o som em andamento para');
    playUiSound('tick');
    playUiSound('toggleOff');
    assert.equal(page.audible(), 0);
  }
  const page = fakePage();
  const { bindUiSound, playUiSound } = await fresh('uiSounds.js');
  const prefs = ref({ uiSound: true, uiVolume: 0.5 });
  bindUiSound(prefs);
  playUiSound('confirm');
  prefs.value.uiVolume = 0.2;
  assert.equal(page.level(), 0.2, 'o som no ar segue o volume novo');
  const before = page.audible();
  playUiSound('inexistente');
  assert.equal(page.audible(), before);
});

test('Breu: o tocador ouve as três preferências na hora (ligado, volume e Breu à vista)', async () => {
  const { ref } = await import('../overlay/node_modules/vue/index.mjs');
  const settings = ref({ mascotSound: true, mascotVolume: 0.3, mascotMode: 'on' });
  let synced = 0;
  bindMascotSound({ sync: () => synced++ }, settings, () => mascotVisible(settings.value, 1));
  settings.value.mascotVolume = 0;
  settings.value.mascotSound = false;
  settings.value.mascotMode = 'off';
  assert.equal(synced, 3);
});

test('concluir o guia corta o som que já tocava e impede novos sons no modo automático', async () => {
  const { ref } = await import('../overlay/node_modules/vue/index.mjs');
  const settings = ref({ mascotSound: true, mascotVolume: 0.3, mascotMode: 'guide', guide: 'running' });
  const { made } = stage();
  const visible = () => mascotVisible(settings.value, 1);
  const player = createPlayer({ tip: 'tip' }, () => ({ mascot: visible() }), () => settings.value.mascotVolume, {
    makeAudio: (url) => {
      const sound = { url, paused: false, play: () => Promise.resolve(), pause() { this.paused = true; } };
      made.push(sound);
      return sound;
    },
  });
  bindMascotSound(player, settings, visible);
  assert.equal(player.play('tip'), true);
  settings.value.guide = 'done';
  assert.equal(made[0].paused, true);
  assert.equal(player.play('tip'), false);
});

test('Breu: som que acaba, falha ou é bloqueado sai do conjunto, e mexer no volume não toca nele', async () => {
  const quiet = console.warn;
  console.warn = () => {};
  for (const end of [(a) => a.onended(), (a) => a.onerror(), null]) {
    const { made, blocked, state, player } = stage();
    blocked.on = end === null;
    player.play('tip');
    end?.(made[0]);
    await new Promise((done) => setTimeout(done, 0));
    state.volume = 0.1;
    player.sync();
    assert.equal(made[0].volume, 0.6, 'fora do conjunto: o volume novo não chega nele');
    state.volume = 0;
    player.sync();
    assert.equal(made[0].paused, false);
  }
  console.warn = quiet;
});

test('sons da interface: religar usa uma saída nova no volume de agora, e todo som passa por ela', async () => {
  const { ref } = await import('../overlay/node_modules/vue/index.mjs');
  const page = fakePage();
  const { bindUiSound, playUiSound } = await fresh('uiSounds.js');
  const prefs = ref({ uiSound: true, uiVolume: 0.5 });
  bindUiSound(prefs);
  playUiSound('click'); // noise + tone: both play through the single output
  const first = page.audible();
  assert.equal(first, 2);
  assert.equal(page.level(), 0.5, 'a saída nasce no volume escolhido');
  prefs.value.uiSound = false;
  assert.equal(page.audible(), 0, 'cortar a saída cala o ruído e o tom');
  prefs.value.uiSound = true;
  prefs.value.uiVolume = 0.3;
  assert.equal(page.audible(), 0, 'religar não traz de volta o som cortado');
  playUiSound('click');
  assert.deepEqual([page.audible(), page.level()], [2, 0.3]);
});

test('sons da interface: volume fora da faixa é limitado', async () => {
  const { ref } = await import('../overlay/node_modules/vue/index.mjs');
  const page = fakePage();
  const { bindUiSound, playUiSound } = await fresh('uiSounds.js');
  const prefs = ref({ uiSound: true, uiVolume: 5 });
  bindUiSound(prefs);
  playUiSound('click');
  assert.equal(page.level(), 1);
  prefs.value.uiVolume = -1;
  assert.equal(page.audible(), 0);
});
