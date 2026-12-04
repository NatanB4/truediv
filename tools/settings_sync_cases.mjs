// Cases imported by tools/mascot_sound_test.mjs: preferences in two windows (settingsSync.js and settings.js).
// Chromium's model: each window has its own copy of localStorage, which the `storage` event updates after a delay.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { nextTick } from '../overlay/node_modules/vue/index.mjs';
import { createReplica, mergeSaved, parseSaved } from '../overlay/src/settingsSync.js';
import { mascotVisible } from '../overlay/src/mascot-visibility.js';

const KEY = 'truediv.settings';
let copy = 0;
async function twoWindows(saved = JSON.stringify({ defaultsVersion: 3, opacity: 0.88 }), blocked = false) {
  const wins = [];
  const queue = [];
  for (let i = 0; i < 2; i += 1) {
    const me = { cache: saved, listeners: [], writes: [], blocked };
    const storage = {
      getItem: () => {
        if (me.blocked) throw new Error('SecurityError');
        return me.cache;
      },
      setItem: (_key, text) => {
        me.writes.push(text);
        if (text === me.cache) return; // the browser sends no notification if the value is unchanged
        me.cache = text;
        queue.push([1 - i, text]);
      },
    };
    me.use = () => {
      globalThis.localStorage = storage;
      globalThis.window = { addEventListener: (_type, fn) => me.listeners.push(fn) };
    };
    me.use();
    const { useSettings } = await import(`../overlay/src/settings.js?janela=${(copy += 1)}`);
    me.settings = useSettings();
    assert.equal(useSettings(), me.settings, 'uma referência por janela');
    me.writes.length = 0;
    wins.push(me);
  }
  const set = async (i, values) => {
    wins[i].use();
    Object.assign(wins[i].settings.value, values);
    await nextTick();
  };
  const deliver = async () => {
    const [to, text] = queue.shift();
    wins[to].use();
    wins[to].cache = text;
    wins[to].listeners.forEach((fn) => fn({ key: KEY, newValue: text }));
    await nextTick();
  };
  const drain = async () => {
    let turns = 0;
    while (queue.length) {
      assert.ok((turns += 1) < 50, 'laço de eco entre as janelas');
      await deliver();
    }
    return turns;
  };
  queue.length = 0;
  const seen = (key) => wins.map((w) => w.settings.value[key]);
  const disk = (key) => wins.map((w) => JSON.parse(w.cache)[key]);
  return { wins, queue, set, deliver, drain, seen, disk };
}

test('sons do Breu começam desligados quando a preferência está ausente', async () => {
  const w = await twoWindows('{}');
  assert.deepEqual(w.seen('mascotSound'), [false, false]);
  assert.deepEqual(w.disk('mascotSound'), [undefined, undefined]);
});

test('v1 migra Breu nas duas janelas, preservando o guia e as escolhas feitas após atualizar', async () => {
  for (const [showMascot, guide, expected] of [[true, 'done', 'guide'], [true, 'paused', 'guide'], [false, 'paused', 'off'], [undefined, 'new', 'guide']]) {
    const w = await twoWindows(JSON.stringify({ defaultsVersion: 1, showMascot, guide, opacity: 0.71, theme: 'original', fontScale: 1.3 }));
    assert.deepEqual(w.disk('defaultsVersion'), [3, 3]);
    assert.deepEqual(w.disk('language'), ['pt-BR', 'pt-BR']);
    assert.deepEqual(w.seen('mascotMode'), [expected, expected]);
    assert.deepEqual(w.seen('guide'), [guide, guide]);
    if (guide === 'done') assert.ok(w.wins.every(({ settings }) => !mascotVisible(settings.value, 1)));
    assert.deepEqual([w.seen('opacity'), w.seen('theme'), w.seen('fontScale')], [[0.71, 0.71], ['original', 'original'], [1.3, 1.3]]);
    for (const mode of ['on', 'off']) {
      await w.set(0, { mascotMode: mode });
      await w.drain();
      const reopened = await twoWindows(w.wins[0].cache);
      assert.deepEqual(reopened.seen('mascotMode'), [mode, mode]);
    }
  }
});

test('sons do Breu preservam os valores salvos, inclusive em configurações antigas', async () => {
  for (const enabled of [true, false]) {
    const w = await twoWindows(JSON.stringify({ defaultsVersion: 2, mascotSound: enabled }));
    assert.deepEqual(w.seen('mascotSound'), [enabled, enabled]);
    await w.set(0, { opacity: 0.75 });
    await w.drain();
    assert.deepEqual(w.disk('mascotSound'), [enabled, enabled]);
  }
});

test('duas janelas: arrastar numa, com a outra recebendo atrasada, nunca perde o valor final e a outra não grava', async () => {
  for (let lag = 0; lag < 8; lag += 1) {
    const w = await twoWindows();
    for (let i = 0; i < 8; i += 1) {
      await w.set(0, { opacity: 0.7 + i * 0.02 });
      if (i >= lag && w.queue.length) await w.deliver();
    }
    const turns = await w.drain();
    const want = 0.7 + 7 * 0.02;
    assert.deepEqual([...w.seen('opacity'), ...w.disk('opacity')], [want, want, want, want], `atraso ${lag}`);
    assert.equal(w.wins[1].writes.length, 0, 'quem recebe não regrava');
    assert.ok(turns <= 8);
  }
});

test('duas janelas: ajustes diferentes ao mesmo tempo ficam os dois, nas duas telas e no disco', async () => {
  const w = await twoWindows();
  await w.set(0, { opacity: 0.6 });
  await w.set(1, { lootTipDismissed: true }); // had yet to see the new opacity
  await w.set(0, { theme: 'original' });
  const turns = await w.drain();
  for (const [key, want] of [['opacity', 0.6], ['lootTipDismissed', true], ['theme', 'original']]) assert.deepEqual([...w.seen(key), ...w.disk(key)], [want, want, want, want], key);
  assert.ok(turns <= 8, `converge: ${turns}`);
  const writes = w.wins.map((x) => x.writes.length);
  await w.drain();
  assert.deepEqual(w.wins.map((x) => x.writes.length), writes, 'parado, ninguém grava');
});

test('duas janelas mexendo ao mesmo tempo em qualquer ordem: acabam iguais, na tela e no disco, sem laço', async () => {
  for (let seed = 1; seed <= 25; seed += 1) {
    let n = seed * 7919;
    const rnd = () => (n = (n * 1664525 + 1013904223) >>> 0) / 4294967296;
    const w = await twoWindows();
    for (let i = 0; i < 12; i += 1) {
      const key = ['opacity', 'fontScale', 'uiVolume'][Math.floor(rnd() * 3)];
      if (rnd() < 0.5 && w.queue.length) await w.deliver();
      else await w.set(rnd() < 0.5 ? 0 : 1, { [key]: 0.7 + Math.floor(rnd() * 20) / 100 });
    }
    await w.drain();
    assert.deepEqual(JSON.parse(JSON.stringify(w.wins[0].settings.value)), JSON.parse(JSON.stringify(w.wins[1].settings.value)), `semente ${seed}`);
    for (const key of ['opacity', 'fontScale', 'uiVolume']) if (w.disk(key)[0] !== undefined) assert.deepEqual(w.disk(key), w.seen(key), `semente ${seed}`);
  }
});

test('duas janelas: a mesma chave nas duas, vale a escolha mais nova', async () => {
  const w = await twoWindows();
  await w.set(1, { fontScale: 1.2 });
  await new Promise((done) => setTimeout(done, 3));
  await w.set(0, { fontScale: 1.4 });
  await w.drain();
  assert.deepEqual([...w.seen('fontScale'), ...w.disk('fontScale')], [1.4, 1.4, 1.4, 1.4]);
});

test('gravação: só as chaves que mudaram, e campo de uma versão mais nova continua lá', async () => {
  const w = await twoWindows(JSON.stringify({ defaultsVersion: 3, opacity: 0.8, doFuturo: { a: 1 }, fontScale: 9 }));
  assert.deepEqual(w.seen('fontScale'), [1.6, 1.6], 'fora da faixa: a tela usa o limite');
  await w.set(0, { opacity: 0.5 });
  const saved = JSON.parse(w.wins[0].cache);
  assert.deepEqual(saved.doFuturo, { a: 1 });
  assert.equal(saved.fontScale, 9, 'o que a janela não mudou não é regravado, nem corrigido');
  assert.deepEqual(Object.keys(saved._at), ['opacity']);
  await w.drain();
  // the other window belongs to a newer version and writes a new field; this one changes something else next
  const newer = JSON.parse(w.wins[1].cache);
  newer.outroDoFuturo = 7;
  newer._at.outroDoFuturo = 5;
  w.queue.push([0, JSON.stringify(newer)]);
  await w.deliver();
  await w.set(0, { opacity: 0.45 });
  assert.equal(JSON.parse(w.wins[0].cache).outroDoFuturo, 7);
  assert.equal(w.wins[0].settings.value._at, undefined, 'a hora das escolhas não vai para a tela');
});

test('o disco mudou antes de o aviso chegar: quem muda relê, mostra o que veio e não apaga; fora da faixa, a tela limita', async () => {
  const w = await twoWindows();
  const theirs = { ...JSON.parse(w.wins[0].cache), theme: 'original', fontScale: 9, _at: { theme: 7, fontScale: 7 } };
  w.wins[0].cache = JSON.stringify(theirs);
  await w.set(0, { opacity: 0.5 });
  const { theme, fontScale, opacity } = w.wins[0].settings.value;
  assert.deepEqual({ theme, fontScale, opacity }, { theme: 'original', fontScale: 1.6, opacity: 0.5 });
  const saved = JSON.parse(w.wins[0].cache);
  assert.deepEqual([saved.theme, saved.fontScale, saved.opacity, saved._at.theme], ['original', 9, 0.5, 7]);
  w.queue.length = 0;
  w.queue.push([1, JSON.stringify({ ...theirs, fontScale: 0.1, _at: { theme: 7, fontScale: 8 } })]);
  await w.deliver();
  assert.equal(w.wins[1].settings.value.fontScale, 0.7);
  assert.equal(JSON.parse(w.wins[1].cache).fontScale, 0.1, 'o limite é da tela: quem recebe não corrige o disco');
});

test('gravado corrompido, vazio, de outro tipo ou com horas estragadas continua abrindo e gravando', async () => {
  for (const bad of ['{quebrado', '', 'null', '[1]', '"x"', '7', JSON.stringify({ defaultsVersion: 2, _at: 'x' }), JSON.stringify({ defaultsVersion: 2, _at: { opacity: 'ontem' } })]) {
    const w = await twoWindows(bad);
    assert.deepEqual(w.seen('opacity'), [0.88, 0.88], bad);
    await w.set(0, { opacity: 0.5 });
    await w.drain();
    assert.deepEqual([...w.seen('opacity'), ...w.disk('opacity')], [0.5, 0.5, 0.5, 0.5], bad);
  }
});

test('leitura bloqueada: o app abre com os padrões, a escolha vale na tela e as janelas não entram em laço', async () => {
  const w = await twoWindows(undefined, true);
  assert.deepEqual([w.seen('opacity'), w.seen('theme')], [[0.88, 0.88], ['black', 'black']]);
  await w.set(0, { opacity: 0.5 });
  await w.set(1, { theme: 'original' });
  await w.set(0, { fontScale: 1.2 });
  await w.drain();
  for (const [key, want] of [['opacity', 0.5], ['theme', 'original'], ['fontScale', 1.2]]) assert.deepEqual(w.seen(key), [want, want], key);
  const broken = await twoWindows(undefined, true);
  for (const win of broken.wins) {
    win.blocked = false; // reads recovered during use
  }
  await broken.set(0, { opacity: 0.6 });
  await broken.drain();
  assert.deepEqual(broken.seen('opacity'), [0.6, 0.6]);
});

test('migração dos padrões: uma vez só, e perde de uma escolha que a outra janela já fez', async () => {
  const w = await twoWindows(JSON.stringify({ opacity: 0.92, theme: 'original', fontScale: 1.3, showMascot: false }));
  assert.deepEqual([w.seen('opacity'), w.seen('theme'), w.seen('fontScale'), w.seen('mascotMode')], [[0.88, 0.88], ['black', 'black'], [1, 1], ['off', 'off']]);
  assert.deepEqual(JSON.parse(w.wins[0].cache)._at, { theme: 1, opacity: 1, fontScale: 1, mascotMode: 1, language: 1, defaultsVersion: 1 }, 'a hora da migração perde de qualquer escolha');
  await w.set(0, { opacity: 0.5, language: 'ja', mascotMode: 'on' });
  w.queue.push([0, w.wins[1].cache]); // the other window's migration arrives late
  await w.drain();
  assert.deepEqual(w.seen('language'), ['ja', 'ja']);
  assert.deepEqual(w.seen('mascotMode'), ['on', 'on']);
  assert.deepEqual(w.seen('opacity'), [0.5, 0.5]);
  const reopened = await twoWindows(w.wins[0].cache);
  assert.deepEqual(reopened.seen('opacity'), [0.5, 0.5], 'não migra de novo');
  assert.equal(reopened.wins[0].writes.length, 0);
  assert.equal(reopened.wins[0].settings.value._at, undefined);
});

test('mudança dentro de um objeto (dicas escondidas), outra chave e remoção: nada se perde nem vira eco', async () => {
  const w = await twoWindows();
  w.wins[0].use();
  w.wins[0].settings.value.mascotMuted.tip = true;
  await nextTick();
  await w.drain();
  assert.deepEqual(w.seen('mascotMuted'), [{ tip: true }, { tip: true }]);
  w.wins[1].use();
  const call = (event) => w.wins[1].listeners.forEach((fn) => fn(event));
  call({ key: 'outra', newValue: JSON.stringify({ opacity: 0.3, mascotMuted: {}, _at: { opacity: 9e15, mascotMuted: 9e15 } }) });
  w.wins[1].cache = null;
  call({ key: KEY, newValue: null });
  call({ key: null, newValue: null });
  await nextTick();
  assert.equal(w.wins[1].writes.length, 0);
  assert.deepEqual(w.seen('mascotMuted'), [{ tip: true }, { tip: true }]);
});

test('réplica preserva idioma e modo escolhidos entre a leitura e a gravação da migração', () => {
  const old = { defaultsVersion: 2 };
  let text = JSON.stringify(old);
  const replica = createReplica({ read: () => text, write: (value) => (text = value) });
  text = JSON.stringify({ ...old, language: 'ja', mascotMode: 'on', _at: { language: 100, mascotMode: 101 } });
  replica.change({ language: 'pt-BR', mascotMode: 'guide', defaultsVersion: 3 }, 1);
  assert.deepEqual(JSON.parse(text), { defaultsVersion: 3, language: 'ja', mascotMode: 'on', _at: { language: 100, mascotMode: 101, defaultsVersion: 1 } });
});

test('réplica: o que relê, o que devolve e quando grava', () => {
  const disk = { text: '{}', writes: 0 };
  const replica = createReplica({ read: () => disk.text, write: (text) => Object.assign(disk, { text, writes: disk.writes + 1 }) }, () => 10);
  disk.text = JSON.stringify({ theme: 'x', opacity: 0.1, _at: { theme: 5, opacity: 5 } });
  assert.deepEqual(replica.change({ opacity: 0.5 }), ['theme'], 'as chaves da outra, não as próprias');
  assert.deepEqual(JSON.parse(disk.text), { theme: 'x', opacity: 0.5, _at: { theme: 5, opacity: 10 } });
  // the event supplies one key and disk already has another: both apply
  const event = JSON.stringify({ ...JSON.parse(disk.text), a: 1, _at: { theme: 5, opacity: 10, a: 20 } });
  disk.text = JSON.stringify({ ...JSON.parse(event), b: 2, _at: { theme: 5, opacity: 10, a: 20, b: 30 } });
  assert.deepEqual(replica.receive(event).sort(), ['a', 'b']);
  assert.equal(disk.writes, 1, 'nada a consertar: não grava');
  // old event, complete disk: do not write; disk lacks what the event brought: write once
  replica.receive('{}');
  assert.equal(disk.writes, 1);
  replica.receive(JSON.stringify({ c: 3, _at: { c: 40 } }));
  replica.receive(disk.text);
  assert.deepEqual([disk.writes, JSON.parse(disk.text).c], [2, 3]);
});

test('disco cheio ou bloqueado: a escolha vale na tela e a próxima gravação leva tudo', () => {
  let text = '{}';
  let full = true;
  const replica = createReplica(
    {
      read: () => text,
      write: (next) => {
        if (full) throw new Error('QuotaExceededError');
        text = next;
      },
    },
    () => 10,
  );
  replica.change({ opacity: 0.5 });
  assert.equal(text, '{}');
  full = false;
  replica.change({ theme: 'black' });
  assert.deepEqual(JSON.parse(text), { opacity: 0.5, theme: 'black', _at: { opacity: 10, theme: 10 } });
});

test('réplica: relógio que anda para trás não faz a escolha nova perder; empate chega ao mesmo valor dos dois lados', () => {
  let text = JSON.stringify({ a: 1, _at: { a: 1000 } });
  const replica = createReplica({ read: () => text, write: (next) => (text = next) }, () => 5);
  replica.change({ a: 2 });
  assert.deepEqual(JSON.parse(text), { a: 2, _at: { a: 1001 } });
  const x = { v: 'x', _at: { v: 9 } };
  const y = { v: 'y', _at: { v: 9 } };
  assert.deepEqual(mergeSaved(x, y).doc, mergeSaved(y, x).doc);
  for (const [a, b] of [[1, 2], [2, 1]]) assert.deepEqual(mergeSaved({ v: a }, { v: b }).taken, ['v'], 'sem hora nos dois (versão antiga): vale o que chegou');
  assert.deepEqual(mergeSaved({ v: 1, _at: { v: 'ontem' } }, { v: 2, _at: { v: 3 } }).taken, ['v'], 'hora estragada vale zero');
  assert.deepEqual(mergeSaved({ _at: { v: 9 } }, { v: 1, _at: { v: 9 } }).taken, ['v'], 'hora sem valor não conta');
  assert.deepEqual(mergeSaved({ v: 1, _at: { v: 3 } }, { v: 2 }).taken, [], 'sem hora não passa por cima de uma escolha');
  assert.deepEqual(mergeSaved({ v: 1, _at: { v: 3 } }, { v: 1, _at: { v: 4 } }).doc, { v: 1, _at: { v: 4 } });
  assert.deepEqual([parseSaved(null), parseSaved('[]'), parseSaved('{"a":1}')], [{}, {}, { a: 1 }]);
});
