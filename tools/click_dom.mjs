// Mounts a real .vue component (compiled) in a fake DOM and clicks it with a controlled clock. Used by
// tools/capture_confirm_cases.mjs and tools/session_delete_cases.mjs.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const src = new URL('../overlay/src/', import.meta.url);
const require = createRequire(new URL('../package.json', src));
const resolve = (name) => pathToFileURL(require.resolve(name)).href;
export const vue = await import(resolve('vue'));

// The lock clock (`performance.now`); the system clock (`Date.now`) stays as is.
export const time = { now: 10000 };
const realNow = performance.now;
export const holdClock = () => (performance.now = () => time.now);
export const freeClock = () => (performance.now = realNow);

// `path`: relative to overlay/src.
export async function component(path) {
  return (await import(await componentUrl(new URL(path, src)))).default;
}

async function componentUrl(file) {
  const sfc = await import(resolve('@vue/compiler-sfc'));
  const { descriptor } = sfc.parse(readFileSync(file, 'utf8'));
  const { content } = sfc.compileScript(descriptor, { id: file.pathname, inlineTemplate: true });
  const imports = new Map();
  for (const [, , name] of content.matchAll(/from\s+(['"])([^'"]+)\1/g)) {
    const url = name[0] === '.' ? new URL(name, file) : null;
    imports.set(name, url?.pathname.endsWith('.vue') ? await componentUrl(url) : (url?.href ?? resolve(name)));
  }
  const code = content.replace(/from\s+(['"])([^'"]+)\1/g, (_, quote, name) => `from '${imports.get(name)}'`);
  return `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
}

const node = (tag, text = '') => ({ tag, text, kids: [], props: {}, parent: null });
let focused = null;
export const focus = () => focused;
const detach = (el) => el.parent && el.parent.kids.splice(el.parent.kids.indexOf(el), 1);
const ops = {
  createElement(tag) {
    const el = Object.assign(node(tag), {
      addEventListener() {},
      select() {},
      getBoundingClientRect: () => ({ left: 100, right: 120, top: 100, bottom: 120, width: 20, height: 20 }),
      getRootNode: () => ({}),
      querySelector: () => null,
      querySelectorAll: () => [],
      classList: { add() {}, remove() {} },
      ownerDocument: globalThis.document,
      contains: (child) => all(el, (node) => node === child).length > 0,
      getBoundingClientRect: () => ({ top: 0, bottom: 0, left: 0, width: 0, height: 0 }),
    });
    if (tag === 'select') Object.defineProperty(el, 'options', { get: () => el.kids.filter((child) => child.tag === 'option') });
    el.focus = () => (focused = el);
    if (tag === 'dialog') {
      let before;
      el.showModal = () => {
        before = focused;
        (all(el, (child) => Object.hasOwn(child.props, 'autofocus'))[0] ?? el).focus();
      };
      el.close = () => (focused = before);
    }
    return Object.defineProperty(el, 'disabled', { get: () => el.props.disabled === true });
  },
  createText: (text) => node('#t', text),
  createComment: () => node('#c'),
  setText: (el, text) => (el.text = text),
  setElementText: (el, text) => (el.kids = text ? [Object.assign(node('#t', text), { parent: el })] : []),
  insert(el, parent, anchor) {
    detach(el);
    el.parent = parent;
    parent.kids.splice(anchor ? parent.kids.indexOf(anchor) : parent.kids.length, 0, el);
  },
  remove: (el) => (detach(el), (el.parent = null)),
  parentNode: (el) => el.parent,
  nextSibling: (el) => el.parent.kids[el.parent.kids.indexOf(el) + 1] ?? null,
  patchProp(el, key, old, value) {
    el.props[key] = value;
    if (key === 'type') el.type = value;
  },
  insertStaticContent(html, parent, anchor) {
    const el = node('#s', html);
    ops.insert(el, parent, anchor);
    return [el, el];
  },
};
const all = (el, ok, found = []) => (ok(el) && found.push(el), el.kids.forEach((kid) => all(kid, ok, found)), found);
export const text = (el) => el.text + el.kids.map(text).join('');
export async function settle() {
  for (let i = 0; i < 5; i += 1) await vue.nextTick();
}

// `render`: the render function. After `ms`, `click` activates the element like the browser does: disabled elements do not respond.
export function mount(render, runtime = vue, confirmationRole = 'alertdialog') {
  const root = node('root');
  const app = runtime.createRenderer({ ...ops, querySelector: (selector) => (selector === 'body' ? root : null) }).createApp({ render });
  app.mount(root);
  const buttons = (el = root) => all(el, (one) => one.tag === 'button');
  const dialog = () => all(root, (el) => el.props.role === confirmationRole)[0];
  return {
    dialog,
    button: (label) => buttons().filter((el) => text(el).includes(label)),
    find: (match) => all(root, match)[0],
    cancel: () => buttons(dialog())[0],
    yes: () => buttons(dialog())[1],
    unmount: () => app.unmount(),
    async click(el, ms = 0) {
      time.now += ms;
      if (el && !el.disabled) el.props.onClick({ currentTarget: el });
      await runtime.nextTick();
      await settle();
    },
  };
}
