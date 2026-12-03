// Comportamento comum dos diálogos da dashboard: Esc fecha (ouvido na window, vale com o
// foco em qualquer lugar), Tab preso quando modal, foco inicial no [data-autofocus] (ou no
// primeiro botão, o de fechar) e volta ao elemento de origem ao fechar (ou a `returnTo`).
import { onBeforeUnmount, onMounted } from 'vue';

// Pilha dos diálogos abertos: só o de cima ouve o Esc e o Tab (o Recibo por cima das Configurações
// fecha sozinho, e o foco volta para as Configurações).
const stack = [];
export const dialogStack = {
  open: (id) => stack.push(id),
  close: (id) => {
    const index = stack.lastIndexOf(id);
    if (index >= 0) stack.splice(index, 1);
  },
  isTop: (id) => stack[stack.length - 1] === id,
};

// Fundo escuro que fecha o diálogo: só com mousedown, mouseup e click no próprio fundo (arrastar de dentro para fora ou
// de fora para dentro não fecha), e não logo depois de abrir (o 2º clique de um duplo clique no botão que abriu cairia
// no fundo e fecharia na hora).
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
// Alcançável pelo Tab: na tela, habilitado, fora de área inerte; num grupo de rádios, só o marcado.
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

// Para onde o Tab vai com o foco preso; null = o navegador segue sozinho. `active` pode ser um elemento de dentro que não é
// parada do Tab (a seção que a busca focou): vale a posição dele na página.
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

// Devolve o foco quando um diálogo fecha. Fechado por baixo de outro: o foco fica no de cima, que passa a devolver para a
// origem deste. Cada diálogo: { origin, holds(el) }.
export function handFocus(self, mounted, top) {
  for (const other of mounted) if (self.holds(other.origin)) other.origin = self.origin;
  if (top && self.origin?.isConnected) self.origin.focus({ preventScroll: true });
}

// Diálogos montados, para o foco voltar certo com janelas empilhadas.
const mounted = new Set();

export function useDialog(panel, { close, modal = () => true, returnTo = () => null }) {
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

  // preventScroll: o painel ainda está entrando (fora da tela ou em escala); sem outline ao abrir pelo mouse.
  onMounted(() => {
    self.origin = returnTo() || document.activeElement;
    dialogStack.open(id);
    mounted.add(self);
    (panel.value?.querySelector('[data-autofocus]') || tabStops(panel.value)[0])?.focus({ preventScroll: true, focusVisible: hadKey });
    window.addEventListener('keydown', onKeydown);
  });
  onBeforeUnmount(() => {
    window.removeEventListener('keydown', onKeydown);
    const top = dialogStack.isTop(id);
    dialogStack.close(id);
    mounted.delete(self);
    handFocus(self, mounted, top);
  });
}
