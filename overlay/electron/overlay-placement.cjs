// Overlay size and position. The player chooses the location (by dragging or selecting a corner) and the page requests the size; every change
// comes from these two values, never from the `getBounds()` size. Two reasons:
// - at 125% and 150% `getBounds()` returns 1 or 2 px more than requested: each round trip used to make the window bigger;
// - when the overlay grows near the edge it moves up to fit, and when it shrinks it must return to the selected location.
// The overlay never moves on its own after the player drags it unless it cannot fit on the screen.
const { screen } = require('electron');
const { CORNERS, ROUNDING, fitted, onScreen, relativePosition, startBounds } = require('./screen-fit.cjs');

// Initial size of each mode at 100% font size; the page then adjusts it (fit).
const SIZES = { extended: { width: 325, height: 185 }, compact: { width: 286, height: 90 }, minimal: { width: 280, height: 40 } };
const MODES = Object.keys(SIZES);
// Smaller than the minimal bar at 70% font size. Windows still allows no window less than 39 physical pixels high.
const MIN = { width: 160, height: 24 };
const MAX = { width: 600, height: 900 };
// The drag ends on 'moved'. If it never arrives, the drag expires on its own.
const DRAG_MS = 60_000;

const clamp = (value, min, max) => Math.max(min, Math.min(max, Math.ceil(value)));
const close = (a, b, keys) => Boolean(a && b) && keys.every((key) => Math.abs(a[key] - b[key]) <= ROUNDING);
const sized = (a, b) => a.width === b.width && a.height === b.height;

function createOverlayPlacement({ getWindow, load, save, now = Date.now }) {
  let asked = null; // requested size; null: initial size of the saved mode
  let last = null; // last requested rectangle
  let dragged = -Infinity; // time of the last drag step
  let grabbed = null; // where the window was when the drag began
  let home = null; // location selected in this session: { x, y, corner, display }

  function window() {
    const win = getWindow();
    return win && !win.isDestroyed() ? win : null;
  }
  const dragging = () => now() - dragged < DRAG_MS;

  function mode() {
    const saved = load().mode;
    return MODES.includes(saved) ? saved : 'extended';
  }

  const size = () => asked ?? SIZES[mode()];

  function place() {
    if (home) return home;
    const saved = load();
    const corner = CORNERS.includes(saved.corner) ? saved.corner : null;
    // Without a corner, use the minimum size: the mode's initial size, larger than the content, would push up an overlay placed at the bottom.
    const bounds = startBounds(saved, corner ? size() : MIN);
    home = { x: bounds.x, y: bounds.y, corner, display: relativePosition(bounds).display };
    return home;
  }

  const position = (win) => {
    const [x, y] = win.getPosition();
    return { x, y };
  };

  // Where the window should be now. While dragging, it stays where the player puts it instead of moving out from under the cursor.
  function current() {
    const win = window();
    if (win && dragging()) return { ...position(win), ...size() };
    return startBounds(place(), size());
  }

  // The location is wherever the window is: if Windows or another program moved it (a scale change, for example), a window that is not in
  // a corner stays where it was put. Wait while dragging because Esc can undo the drag.
  function follow(win) {
    if (dragging() || !last) return;
    const at = position(win);
    if (!close(at, last, ['x', 'y'])) home = { ...place(), ...at };
  }

  function apply() {
    const win = window();
    if (!win) return;
    // While minimized, Windows would save this as the restored position: apply it when the window returns.
    if (win.isMinimized()) return;
    follow(win);
    const next = current();
    const still = last && sized(last, next) && close(position(win), next, ['x', 'y']);
    last = next;
    if (!still) win.setBounds(next);
  }

  // Monitor or scale changed, or the player asked for the overlay back. If the selected location no longer exists, the new location is where it fit.
  function settle() {
    const win = window();
    if (!win) return;
    apply();
    if (!last) return;
    const { corner, x, y } = place();
    if (corner) home = { ...home, display: relativePosition(last).display };
    else if (!close(fitted({ x, y, ...MIN }), { x, y }, ['x', 'y'])) home = { ...home, x: last.x, y: last.y };
  }

  return {
    mode,
    start: () => (last = current()), // the window is created here
    screenChanged: settle,
    // Rectangle that overlay-visibility.cjs applies to restore clicks without displacing the window.
    resting() {
      const win = window();
      if (win) follow(win);
      return (last = current());
    },
    setMode(next) {
      if (!MODES.includes(next)) return false;
      save({ mode: next });
      asked = SIZES[next];
      apply();
      return true;
    },
    // Size requested by the content (measured by the page).
    fit(width, height) {
      if (!Number.isFinite(width) || !Number.isFinite(height)) return;
      asked = { width: clamp(width, MIN.width, MAX.width), height: clamp(height, MIN.height, MAX.height) };
      apply();
    },
    setCorner(corner) {
      const win = window();
      if (!win || !CORNERS.includes(corner)) return;
      dragged = -Infinity;
      // On the display where the overlay is located.
      const { display } = win.isMinimized() ? place() : relativePosition(win.getBounds()); // when minimized, Windows moves it far away
      const next = startBounds({ ...place(), corner, display }, size());
      home = { corner, display, x: next.x, y: next.y };
      save({ corner, x: next.x, y: next.y, ...relativePosition(next) });
      apply();
    },
    willMove() {
      const win = window();
      if (!dragging()) grabbed = win && position(win); // observed position: at 125% it can differ from the requested position by 1 px
      dragged = now();
    },
    // End of drag: this becomes the location (without a corner), fully on the screen. A cancelled drag (Esc) changes nothing.
    moved() {
      dragged = -Infinity;
      const win = window();
      if (!win) return;
      const at = position(win);
      last = last && { ...last, ...at }; // the window is where it was dropped, and the location is decided here
      if (grabbed && at.x === grabbed.x && at.y === grabbed.y) return apply();
      const placed = fitted({ ...at, ...size() });
      home = { x: placed.x, y: placed.y, corner: null, display: relativePosition(placed).display };
      save({ corner: null, x: placed.x, y: placed.y, ...relativePosition(placed) });
      apply();
    },
    // Resized by the edge: the size comes from the page and the location is unchanged.
    resized() {
      const win = window();
      if (win) win.setBounds(current());
    },
    // Bring it onto the screen no matter what ("Show overlay", second launch of the app).
    bringBack() {
      dragged = -Infinity;
      settle();
    },
    // W6: display scale and whether the overlay exists and fits fully on one display (what the page occupies, excluding unused window space).
    check(visible) {
      const win = window();
      const bounds = win && { ...position(win), ...size() };
      const display = bounds ? screen.getDisplayMatching(bounds) : screen.getPrimaryDisplay();
      return {
        scale: display.scaleFactor,
        displays: screen.getAllDisplays().length,
        overlay_visible: Boolean(bounds) && visible,
        overlay_on_screen: Boolean(bounds) && onScreen(bounds, display.workArea),
      };
    },
  };
}

module.exports = { MAX, MIN, MODES, SIZES, createOverlayPlacement };
