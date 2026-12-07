import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRenderer, h, nextTick, provide, ref } from '../overlay/node_modules/vue/index.mjs';
import { REDUCED_MOTION, tierOf, useBoom, useCountUp, useReducedMotion } from '../overlay/src/effects.js';
import { component, mount as mountDom, settle, text, vue } from './click_dom.mjs';
import { clientRenderer } from './render_kit.mjs';

test('consecutive overlay gains pair the dashboard icon with the item and reserve a fallback for unavailable icons', async (t) => {
  const LootRevelation = await component('components/LootRevelation.vue');
  const LootList = await component('components/LootList.vue');
  const withIcon = (id, name, quantity, total) => ({ id, name, icon: `file:///synthetic/${id}.png`, quantity, total });
  const divine = withIcon('orb', 'Divine Orb', 2, 2);
  const broken = withIcon('broken', 'Synthetic Shard', 6, 0.05);
  const longName = withIcon('relic', 'Synthetic Relic with an Extremely Long Name', 14, 0.02);
  const missing = { id: 'missing', name: 'Synthetic Fragment', quantity: 3, total: 0.01 };
  const items = [divine, broken, longName, missing];
  const result = { items, profit_divine: 2.08, reference_divine: 10 };
  const progress = t.mock.fn();

  t.mock.timers.enable({ apis: ['setTimeout'] });
  const page = mountDom(() => vue.h('div', [vue.h(LootRevelation, { result, onProgress: progress }), vue.h(LootList, { run: { loot: items } })]));
  t.after(page.unmount);
  const reveal = () => page.find((el) => el.tag === 'aside');
  const icon = () => reveal().kids[0].kids.find((el) => el.tag === 'img');
  const fallback = () => reveal().kids[0].kids.find((el) => el.props.class?.includes('drop-icon') && el.props['aria-hidden'] === 'true');

  for (const [index, item] of [...items].reverse().entries()) {
    t.mock.timers.tick(index === 0 ? 100 : 120);
    await settle();
    const announcement = text(reveal());
    assert.ok(announcement.includes(item.name));
    assert.ok(announcement.includes(`×${item.quantity}`));
    if (item.icon) {
      assert.equal(icon()?.props.src, item.icon);
      if (item === broken) {
        icon().props.onError({ currentTarget: { getAttribute: () => item.icon } });
        await settle();
        assert.equal(icon(), undefined);
        assert.ok(fallback());
      }
    } else {
      assert.equal(icon(), undefined);
      assert.ok(fallback());
    }
  }
  assert.deepEqual(
    progress.mock.calls.map(({ arguments: args }) => args[1]),
    [120, 120, 120, 120],
  );
  const recent = page.find((el) => el.tag === 'section');
  const recentIcon = page.find((el) => el.tag === 'img' && el.parent?.parent?.parent === recent);
  assert.equal(recentIcon?.props.src, divine.icon);
});

const renderer = createRenderer({ createComment: () => ({}), insert() {}, remove() {}, parentNode: () => null });

function mount(setup, parentSetup) {
  let result;
  const child = {
    setup() {
      result = setup();
      return () => null;
    },
  };
  const app = renderer.createApp(parentSetup ? { setup: () => parentSetup(child) } : child);
  app.mount({});
  return { result, unmount: () => app.unmount() };
}

function motionEnvironment(t, reduced = false) {
  const frames = new Map();
  const media = Object.assign(new EventTarget(), { matches: reduced });
  const mediaRemove = t.mock.method(media, 'removeEventListener');
  let frameId = 0;
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  const globals = {
    matchMedia(query) {
      assert.equal(query, '(prefers-reduced-motion: reduce)');
      return media;
    },
    requestAnimationFrame(callback) {
      frames.set(++frameId, callback);
      return frameId;
    },
    cancelAnimationFrame(id) {
      frames.delete(id);
    },
  };
  for (const [name, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { configurable: true, writable: true, value });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, name, previous);
      else delete globalThis[name];
    });
  }
  return {
    frames,
    mediaRemove,
    step(time) {
      now = time;
      for (const [id, callback] of [...frames]) {
        frames.delete(id);
        callback(time);
      }
    },
    setReduced(value) {
      media.matches = value;
      media.dispatchEvent(new Event('change'));
    },
  };
}

function mountHero({ createRenderer: create, HeroProfit, h: render, nextTick: tick, ref: reactiveRef }, initial) {
  const element = () => ({ children: [], props: {}, parent: null, getAnimations: () => [] });
  const root = element();
  const props = reactiveRef(initial);
  const host = create({
    createElement: element,
    createText: element,
    createComment: element,
    setText() {},
    setElementText() {},
    parentNode: (node) => node.parent,
    nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
    patchProp: (node, key, previous, value) => (node.props[key] = value),
    insert(node, parent, anchor) {
      const siblingIndex = anchor ? parent.children.indexOf(anchor) : parent.children.length;
      parent.children.splice(siblingIndex, 0, node);
      node.parent = parent;
    },
    remove(node) {
      node.parent.children.splice(node.parent.children.indexOf(node), 1);
      node.parent = null;
    },
  });
  const app = host.createApp({ render: () => render(HeroProfit, props.value) });
  app.mount(root);
  const flatten = (node) => [node, ...node.children.flatMap(flatten)];
  return {
    findClass: (name) => flatten(root).filter((node) => node.props.class?.split(/\s+/).includes(name)),
    async set(changes) {
      props.value = { ...props.value, ...changes };
      await tick();
    },
    unmount: () => app.unmount(),
    tick,
  };
}

test('HeroProfit reage ao loot da mesma run e reserva o pulso do jackpot para o fim da revelação', async (t) => {
  const client = await clientRenderer({ HeroProfit: 'components/HeroProfit.vue' });
  const motion = motionEnvironment(t);
  const hero = mountHero(client, { value: -6, trigger: 1, runKey: 1 });
  t.after(hero.unmount);
  const particles = () => hero.findClass('particle');

  await hero.set({ value: -5 });
  assert.equal(particles().length, 0, 'editar o custo não dispara');
  assert.equal(hero.findClass('boom-shake').length, 0, 'editar o custo não treme');
  await hero.set({ reveal: { value: -4, duration: 120 }, trigger: 2 });
  await hero.set({ reveal: { value: -3, duration: 120 } });
  assert.equal(particles().length, 0, 'as etapas da revelação não disparam');
  assert.equal(hero.findClass('boom-pulse').length, 0);
  assert.equal(hero.findClass('profit-landed').length, 0);
  await hero.set({ reveal: null, value: -5, trigger: 3 });
  assert.equal(particles().length, 0, 'o loot aplicado no fechamento não repete a revelação');

  const scheduleBurst = t.mock.method(globalThis, 'setTimeout');
  await hero.set({ value: -3, trigger: 5 });
  const burst = particles();
  assert.equal(scheduleBurst.mock.callCount(), 1, 'a subida dispara uma única rajada');
  assert.equal(burst.length, 7);
  assert.equal(hero.findClass('particle-green').length, burst.length, 'subir de −5 a −3 é ganho');
  assert.equal(hero.findClass('boom-pulse').length, 1);
  await hero.set({ value: -2 });
  assert.equal(scheduleBurst.mock.callCount(), 1, 'o mesmo loot mantém a rajada original');
  await hero.set({ runKey: 2, value: 1, trigger: 8 });
  assert.equal(particles().length, 0, 'trocar de mapa não dispara');

  await hero.set({ reveal: { value: 9, duration: 300 }, trigger: 16 });
  await hero.set({ reveal: { value: 9, duration: 300, pulse: true }, celebrated: true });
  assert.equal(hero.findClass('profit-landed').length, 0, 'o jackpot espera a contagem');
  motion.step(16);
  motion.step(300);
  await hero.tick();
  assert.equal(hero.findClass('profit-landed').length, 1);
  assert.equal(hero.findClass('profit-neon').length, 1);
  assert.equal(particles().length, 0);
  motion.setReduced(true);
  await hero.tick();
  assert.equal(hero.findClass('profit-landed').length, 0);
  motion.setReduced(false);
  await hero.tick();
  assert.equal(hero.findClass('profit-landed').length, 0, 'o jackpot já concluído não repete');
  await hero.set({ reveal: null, value: 9 });
  assert.equal(hero.findClass('profit-neon').length, 1, 'o brilho continua após fechar a revelação');
});

test('durações de 120 e 300 ms vencem no tempo da revelação, incluindo o atraso do primeiro frame', async (t) => {
  const motion = motionEnvironment(t);
  const target = ref(0);
  const duration = ref(120);
  const { result: shown, unmount } = mount(() => useCountUp(target, duration));
  t.after(unmount);

  for (const [start, span, end] of [
    [0, 120, 2],
    [120, 300, 12],
  ]) {
    duration.value = span;
    target.value = end;
    await nextTick();
    motion.step(start + 16);
    motion.step(start + span - 1);
    assert.ok(shown.value < end);
    motion.step(start + span);
    assert.equal(shown.value, end);
    assert.equal(motion.frames.size, 0);
  }
});

test('a contagem desacelera, chega exatamente ao destino e reinicia em outro mapa', async (t) => {
  const motion = motionEnvironment(t);
  const target = ref(1);
  const runKey = ref('primeiro');
  const { result: shown, unmount } = mount(() =>
    useCountUp(
      () => target.value,
      undefined,
      () => runKey.value,
    ),
  );
  t.after(unmount);

  target.value = 11;
  await nextTick();
  assert.equal(shown.value, 1);
  motion.step(0);
  motion.step(399);
  assert.ok(shown.value > 6 && shown.value < 11);
  motion.step(1099);
  assert.ok(shown.value < 11);
  motion.step(1100);
  assert.equal(shown.value, 11);
  assert.equal(motion.frames.size, 0);

  target.value = 12;
  await nextTick();
  motion.step(1200);
  motion.step(1450);
  const interrupted = shown.value;
  target.value = 11.25;
  await nextTick();
  motion.step(1460);
  assert.equal(shown.value, interrupted);
  motion.step(1950);
  assert.equal(shown.value, 11.25);

  target.value = 3;
  runKey.value = 'segundo';
  await nextTick();
  assert.equal(shown.value, 3);
  assert.equal(motion.frames.size, 0);
});

test('os limiares de ganho em Div incluem o limite inferior da faixa', () => {
  assert.equal(tierOf(0.349), 'neutral');
  assert.equal(tierOf(0.35), 'green');
  assert.equal(tierOf(2.499), 'green');
  assert.equal(tierOf(2.5), 'gold');
  assert.equal(tierOf(8.999), 'gold');
  assert.equal(tierOf(9), 'red');
  assert.equal(tierOf(undefined), 'neutral');
  assert.equal(tierOf(4, 4), 'gold');
});

test('o ganho usa quadrados de 2 a 4 px, com teto mesmo após disparos rápidos', (t) => {
  motionEnvironment(t);
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { result: boom, unmount } = mount(useBoom);
  t.after(unmount);

  let previousCount = 0;
  for (const [gain, shakes] of [
    [0.1, false],
    [1, false],
    [3, true],
    [20, true],
  ]) {
    boom.fire(gain);
    assert.equal(boom.pulse.value, true);
    assert.equal(boom.shake.value, shakes);
    assert.ok(boom.particles.value.length > previousCount);
    previousCount = boom.particles.value.length;
  }
  for (let index = 0; index < 10; index += 1) boom.fire(1000);
  assert.equal(boom.particles.value.length, 20);
  assert.ok(boom.particles.value.every(({ style }) => /^[234]px$/.test(style['--pixel-size'])));
  t.mock.timers.tick(1000);
  assert.equal(boom.particles.value.length, 0);
  assert.equal(boom.pulse.value, false);
  assert.equal(boom.shake.value, false);
  assert.equal(boom.tier.value, 'red');

  boom.fire(-0.2);
  assert.equal(boom.tier.value, 'loss');
  assert.equal(boom.shake.value, true);
  assert.equal(boom.pulse.value, false);
  assert.equal(boom.particles.value.length, 0);
});

test('movimento reduzido cancela a contagem e deixa só o valor final e a faixa', async (t) => {
  const motion = motionEnvironment(t, true);
  const target = ref(1);
  const { result: shown, unmount } = mount(() => useCountUp(target));
  const { result: boom, unmount: unmountBoom } = mount(useBoom);
  t.after(unmount);
  t.after(unmountBoom);

  target.value = 4;
  boom.fire(3);
  await nextTick();
  assert.equal(shown.value, 4);
  assert.equal(motion.frames.size, 0);
  assert.equal(boom.tier.value, 'gold');
  assert.equal(boom.pulse.value, false);
  assert.equal(boom.shake.value, false);
  assert.equal(boom.particles.value.length, 0);

  motion.setReduced(false);
  target.value = 8;
  await nextTick();
  boom.fire(4);
  assert.equal(motion.frames.size, 1);
  assert.ok(boom.particles.value.length > 0);
  motion.setReduced(true);
  await nextTick();
  assert.equal(shown.value, 8);
  assert.equal(motion.frames.size, 0);
  assert.equal(boom.particles.value.length, 0);
  assert.equal(boom.pulse.value, false);
  assert.equal(boom.shake.value, false);
});

test('desmontar remove a escuta, cancela o frame e limpa o temporizador e as partículas', async (t) => {
  const motion = motionEnvironment(t);
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const clearTimer = t.mock.method(globalThis, 'clearTimeout');
  const target = ref(0);
  const settings = ref({ motion: 'full' });
  const { result, unmount } = mount(
    () => ({ shown: useCountUp(target), boom: useBoom() }),
    (child) => {
      provide(REDUCED_MOTION, useReducedMotion(settings));
      return () => h(child);
    },
  );
  target.value = 5;
  await nextTick();
  result.boom.fire(5);
  assert.equal(motion.frames.size, 1);
  assert.ok(result.boom.particles.value.length > 0);

  unmount();
  assert.equal(motion.mediaRemove.mock.callCount(), 1);
  assert.equal(motion.frames.size, 0);
  assert.equal(clearTimer.mock.callCount(), 1);
  assert.equal(result.boom.particles.value.length, 0);
});
