import { freeClock, holdClock, mount, text } from './click_dom.mjs';
import { clientRenderer } from './render_kit.mjs';

const noOp = () => {};
let page = 0;
export async function open(t, saved, { settingsOnly = false, mode = 'extended', dashboard = true, dashboardControls = false } = {}) {
  holdClock();
  t.after(freeClock);
  let stored = saved && JSON.stringify(saved);
  const listeners = [];
  const commands = [];
  const audio = [];
  const frames = new Map();
  let frameId = 0;
  const media = () => ({
    matches: false,
    addEventListener: noOp,
    removeEventListener: noOp,
  });
  const globals = {
    document: {
      hidden: false,
      body: {},
      hasFocus: () => true,
      querySelector: () => null,
      addEventListener: noOp,
      removeEventListener: noOp,
    },
    localStorage: {
      getItem: () => stored ?? null,
      setItem: (_key, value) => (stored = value),
    },
    sessionStorage: { getItem: () => null, setItem: noOp },
    matchMedia: media,
    requestAnimationFrame: (fn) => (frames.set(++frameId, fn), frameId),
    cancelAnimationFrame: (id) => frames.delete(id),
    ResizeObserver: class {
      observe() {}
      disconnect() {}
    },
    Audio: class {
      paused = true;
      constructor() {
        audio.push(this);
      }
      play() {
        this.paused = false;
        return Promise.resolve();
      }
      pause() {
        this.paused = true;
      }
    },
    window: {
      innerWidth: 1280,
      innerHeight: 720,
      addEventListener: noOp,
      removeEventListener: noOp,
      matchMedia: media,
      getComputedStyle: () => ({}),
      truediv: {
        getMode: () => mode,
        getOverlayVisible: () => true,
        onEngine: (fn) => listeners.push(fn),
        onHighContrast: noOp,
        onOverlayMode: noOp,
        onOverlayHover: noOp,
        onOverlayBar: noOp,
        command: (cmd, data) => commands.push([cmd, data]),
        setPointer: noOp,
        fitSize: noOp,
      },
    },
  };
  let unmount = noOp;
  const previous = Object.keys(globals).map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  t.after(() => {
    unmount();
    for (const [name, descriptor] of previous) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
    }
  });
  for (const [name, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, name, {
      configurable: true,
      writable: true,
      value,
    });
  }
  const client = await clientRenderer(
    {
      App: 'App.vue',
      Dashboard: 'dashboard/Dashboard.vue',
      Controls: 'components/MascotSettings.vue',
      DashboardControls: 'dashboard/settings/MascotSection.vue',
    },
    ["export { useSettings } from '@src/settings.js';", "export { setLanguage } from '@src/i18n/index.js';", `export const page = ${++page};`],
  );
  const { h, nextTick, ref } = client;
  const settings = client.useSettings();
  const sessionId = ref(null);
  const showsDashboard = ref(dashboard);
  const view = mount(() => {
    const controlProps = { modelValue: settings.value, sessionId: sessionId.value };
    return [
      !settingsOnly && h(client.App),
      !settingsOnly && showsDashboard.value && h(client.Dashboard),
      (settingsOnly || dashboardControls) && h(client.DashboardControls, controlProps),
      h(client.Controls, controlProps),
    ];
  }, client);
  unmount = view.unmount;
  await nextTick();
  const tick = async () => {
    await nextTick();
    for (let i = 0; i < 2; i += 1) {
      const callbacks = [...frames.values()];
      frames.clear();
      for (const callback of callbacks) callback(performance.now());
      await nextTick();
    }
  };
  const inOverlay = (el) => {
    for (let parent = el.parent; parent; parent = parent.parent) {
      if (typeof parent.props.class === 'string' && parent.props.class.split(' ').includes('ov')) return true;
    }
    return false;
  };
  return {
    ...view,
    audio,
    commands,
    settings,
    nextTick,
    async receive(event) {
      for (const receive of listeners) receive(event);
      await tick();
    },
    async setLanguage(language) {
      client.setLanguage(language);
      await tick();
    },
    async openDashboard() {
      showsDashboard.value = true;
      await tick();
    },
    async click(el, ms) {
      await view.click(el, ms);
      await tick();
    },
    mascot: () => view.find((el) => 'data-frame' in el.props),
    pet: () => view.find((el) => el.props.title === 'Breu'),
    bubble: () => view.find((el) => el.props['aria-label'] === 'Silenciar o Breu nesta sessão'),
    choice: (label) => view.button(label).find((el) => text(el).trim() === label),
    choices: (label) => view.button(label).filter((el) => text(el).trim() === label),
    guideText: () => text(view.find((el) => el.props.id === 'guide-text')),
    notice: (prefix) => view.find((el) => el.props.role === 'status' && el.props.title?.startsWith(prefix) && inOverlay(el)),
    line: (pattern) => view.find((el) => el.tag === '#t' && pattern.test(text(el))),
    async state(id, extra = {}) {
      sessionId.value = id;
      const state = {
        type: 'state',
        location: 'hideout',
        session_info: id == null ? null : { id },
        session_prompt: null,
        capture: { phase: 'base' },
        prices: { ninja_at: new Date().toISOString() },
        baseline_read_at: null,
        ...extra,
      };
      for (const receive of listeners) receive(state);
      await tick();
    },
  };
}
