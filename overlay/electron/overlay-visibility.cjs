// Transparent, unfocused window: hide() + showInactive() can restore only mouseup
// on Windows. Hiding with opacity keeps the native window and lets the mouse pass through.
const WM_MOUSEACTIVATE = 0x0021;
const WM_MOUSEMOVE = 0x0200;
const MK_BUTTONS = 0x0001 | 0x0002 | 0x0010;
const WAKE_GAP_MS = 500;

function createOverlayVisibility({ getOverlay, setHidden, boundsOf, broadcast }) {
  let visible = false;
  const watched = new WeakSet();
  let lastWake = 0;
  const alive = (target) => target && !target.isDestroyed();

  // Chromium sometimes hides the child window that receives mouse input after the overlay is minimized or covered.
  // Changing the width rebuilds the child. Uses the requested rectangle to avoid accumulating DPI rounding errors.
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
