// Janela transparente e sem foco: hide() + showInactive() pode devolver só o mouseup
// no Windows. Ocultar por opacidade mantém a janela nativa e libera a passagem do mouse.
const WM_MOUSEACTIVATE = 0x0021;
const WM_MOUSEMOVE = 0x0200;
const MK_BUTTONS = 0x0001 | 0x0002 | 0x0010;
const WAKE_GAP_MS = 500;

function createOverlayVisibility({ getOverlay, setHidden, boundsOf, broadcast }) {
  let visible = false;
  const watched = new WeakSet();
  let lastWake = 0;
  const alive = (target) => target && !target.isDestroyed();

  // O Chromium às vezes oculta a janela filha que recebe o mouse após minimizar ou cobrir o overlay.
  // Variar a largura remonta a filha. Usa o retângulo pedido para evitar acumular o arredondamento de DPI.
  function wakeInput(target) {
    if (!alive(target) || target.isMinimized()) return;
    const bounds = boundsOf();
    target.setBounds({ ...bounds, width: bounds.width + 1 });
    target.setBounds(bounds);
  }

  function watchInput(target) {
    if (watched.has(target) || typeof target.hookWindowMessage !== 'function') return;
    watched.add(target);
    const wake = () => {
      const now = Date.now();
      if (!visible || now - lastWake < WAKE_GAP_MS) return;
      lastWake = now;
      setImmediate(() => wakeInput(target));
    };
    target.hookWindowMessage(WM_MOUSEMOVE, (wParam) => {
      if (!(wParam.readUInt32LE(0) & MK_BUTTONS)) wake();
    });
    target.hookWindowMessage(WM_MOUSEACTIVATE, wake);
  }

  function setVisible(next) {
    if (visible === next) return;
    visible = next;
    setHidden(!visible);
    broadcast(visible);
  }

  function shownBySystem() {
    const target = getOverlay();
    if (!alive(target) || target.isMinimized()) return;
    target.setOpacity(1);
    wakeInput(target);
    watchInput(target);
    setVisible(true);
  }

  return {
    show() {
      const target = getOverlay();
      if (!target.isVisible()) target.showInactive();
      else if (!visible) shownBySystem();
    },
    hide() {
      const target = getOverlay();
      if (!visible || !alive(target)) return;
      target.setOpacity(0);
      setVisible(false);
    },
    shownBySystem,
    hiddenBySystem: () => setVisible(false),
    isVisible: () => Boolean(visible && alive(getOverlay())),
  };
}

module.exports = { createOverlayVisibility };
