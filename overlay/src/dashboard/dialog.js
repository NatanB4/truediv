// Shared dashboard dialog behavior: Esc closes (listened for on window, works regardless of
// focus), Tab is trapped in modal dialogs, initial focus goes to [data-autofocus] (or the
// first button, Close), and returns to the originating element on close (or to `returnTo`).
import { onBeforeUnmount, onMounted } from 'vue';

// Stack of open dialogs: only the top one listens for Esc and Tab (a Receipt above Settings
// closes on its own, and focus returns to Settings).
const stack = [];
export const dialogStack = {
  open: (id) => stack.push(id),
  close: (id) => {
    const index = stack.lastIndexOf(id);
    if (index >= 0) stack.splice(index, 1);
  },
  isTop: (id) => stack[stack.length - 1] === id,
};

// Dark backdrop that closes the dialog: only when mousedown, mouseup, and click all land on the backdrop itself (dragging out from inside or
// in from outside does not close it), and never right after opening (the second click of a double-click on the opener would land
// on the backdrop and close it immediately).
export const BACKDROP_GRACE_MS = 400;
export function useBackdrop(close, { now = () => performance.now(), grace = BACKDROP_GRACE_MS } = {}) {
  const opened = now();
  let down = false;
  const own = (event) => event.target === event.currentTarget;
  return {
    mousedown: (event) => (down = own(event)),
    mouseup: (event) => (down = down && own(event)),
    click: (event) => {
      const ok = down && own(event) && now() - opened >= grace;
      down = false;
      if (ok) close();
    },
  };
}

const FOCUSABLE = 'button, input, select, textarea, summary, [href], [tabindex]';
// Reachable by Tab: on screen, enabled, outside inert areas; in a radio group, only the checked one.
function reachable(el, all) {
  if (el.tabIndex < 0 || el.matches(':disabled') || el.closest('[inert]')) return false;
  if (!el.getClientRects().length || (el.checkVisibility && !el.checkVisibility({ visibilityProperty: true }))) return false;
  const radio = el.type === 'radio' && el.name && !el.checked;
  return !(radio && all.some((other) => other.type === 'radio' && other.name === el.name && other.checked));
}
export function tabStops(root) {
  const all = [...(root?.querySelectorAll(FOCUSABLE) || [])];
  return all.filter((el) => reachable(el, all));
}

// Where Tab goes when focus is trapped; null = let the browser proceed. `active` may be an element inside that is not
// a tab stop (the section focused by search): use its position on the page.
const PRECEDING = 2;
export function trapTarget(stops, active, { shift = false, inside = true } = {}) {
  const [first, last] = [stops[0] ?? null, stops[stops.length - 1] ?? null];
  if (!inside) return shift ? last : first;
  const index = stops.indexOf(active);
  const position = index >= 0 ? index : stops.filter((el) => active.compareDocumentPosition(el) & PRECEDING).length - 0.5;
  if (shift) return position <= 0 ? last : null;
  return position >= stops.length - 1 ? first : null;
}

let hadKey = false;
if (typeof window !== 'undefined') {
  window.addEventListener(
    'keydown',
    (event) => {
      if (!['Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) hadKey = true;
    },
    true,
  );
  window.addEventListener(
    'pointerdown',
    () => {
      hadKey = false;
    },
    true,
  );
}

// Restore focus when a dialog closes. If it closes below another, focus stays on the top one, which now restores focus to this
// dialog's origin. Each dialog: { origin, holds(el) }.
export function handFocus(self, mounted, top) {
  for (const other of mounted) if (self.holds(other.origin)) other.origin = self.origin;
  if (top && self.origin?.isConnected) self.origin.focus({ preventScroll: true });
}

// Mounted dialogs, so focus returns correctly with stacked windows.
const mounted = new Set();

export function useDialog(panel, { close, modal = () => true, returnTo = () => null, manual = false }) {
  const id = Symbol('dialog');
  const self = { origin: null, holds: (el) => Boolean(el && panel.value?.contains(el)) };

  function onKeydown(event) {
    if (!dialogStack.isTop(id)) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== 'Tab' || !modal() || !panel.value) return;
    const stops = tabStops(panel.value);
    const target = trapTarget(stops, document.activeElement, { shift: event.shiftKey, inside: self.holds(document.activeElement) });
    if (!target && stops.length) return;
    event.preventDefault();
    target?.focus();
  }

  // preventScroll: the panel is still entering (off screen or scaling); no outline when opened with the mouse.
  function activate() {
    self.origin = returnTo() || document.activeElement;
    dialogStack.open(id);
    mounted.add(self);
    (panel.value?.querySelector('[data-autofocus]') || tabStops(panel.value)[0])?.focus({ preventScroll: true, focusVisible: hadKey });
    window.addEventListener('keydown', onKeydown);
  }
  function deactivate() {
    if (!mounted.has(self)) return;
    window.removeEventListener('keydown', onKeydown);
    const top = dialogStack.isTop(id);
    dialogStack.close(id);
    mounted.delete(self);
    handFocus(self, mounted, top);
  }
  if (!manual) onMounted(activate);
  onBeforeUnmount(deactivate);
  return { activate, deactivate };
}
