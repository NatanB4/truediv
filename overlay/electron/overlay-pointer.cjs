// Mouse over the overlay, determined by the main process from the cursor position.
// The drag bar does not generate mousemove on the page (even when forwarded with "click-through")
// and also fires mouseleave, so the page does not know where the cursor is by itself.
// The mouse-ignore state is kept here alone: the page sends the settings and whether the
// cursor is over a body button; this module calls setIgnoreMouseEvents.
const { screen } = require('electron');

const IDLE_MS = 120;
// When part of the window is click-through, polling depends on distance: frequent only if the cursor is inside or nearby (decide
// before the click without a mouse hook), infrequent when far away, and the usual interval when there is nothing to decide.
const FAR_MS = 33;
const NEAR_MS = 8;
const NEAR_PX = 150;

// Distance from the point (on screen) to the window, per axis; 0 = inside.
const distance = (point, b) => Math.max(b.x - point.x, point.x - (b.x + b.width - 1), b.y - point.y, point.y - (b.y + b.height - 1), 0);

function createOverlayPointer(getWindow) {
  let config = { on: false, barHeight: 0, wholeBar: false };
  let interactive = false; // cursor over a button/input in the body, detected by the page's mousemove
  let ignoring = false;
  let forwarding = false; // mouse forwarding is a global Windows hook: enable it only when the cursor is inside the window
  let hover = false;
  let onBar = false;
  let cursor = null; // position relative to the window, or null if outside
  let landing = false; // cursor outside and, at its current speed, on the bar by the next reading
  let last = null; // previous reading (screen position and time until this reading), to determine the speed
  let timer = null; // null = polling has yet to start
  let hidden = false; // hidden overlay (opacity 0): the mouse always passes through
  let previousWindow = null;

  function window() {
    const win = getWindow();
    if (!win || win.isDestroyed()) return null;
    if (win !== previousWindow) {
      previousWindow = win;
      ignoring = forwarding = hover = onBar = interactive = landing = false;
      cursor = last = null;
    }
    return win;
  }

  function setIgnore(win, next, forward = false) {
    if (next === ignoring && forward === forwarding) return;
    ignoring = next;
    forwarding = forward;
    win.setIgnoreMouseEvents(next, forward ? { forward: true } : undefined);
  }

  function apply(win) {
    const bar = Boolean(cursor) && (config.wholeBar || cursor.y < config.barHeight);
    if (config.on && bar !== onBar) {
      onBar = bar;
      win.webContents.send('overlay-bar', bar);
    } else if (!config.on && onBar) {
      onBar = false;
      win.webContents.send('overlay-bar', false);
    }
    if (hidden) setIgnore(win, true);
    // "Click-through" off and nothing below the bar: the window receives mouse input except in up to 3 px of excess below the
    // minimal bar (barHeight 0 = entire window, extended and compact). From far away it ignores nothing, so rapid clicks are not lost.
    else if (!config.on) setIgnore(win, Boolean(cursor && config.barHeight && cursor.y >= config.barHeight));
    else if (cursor) setIgnore(win, !(bar || interactive), !(bar || interactive));
    // Outside the window, the idle state is to ignore input: nothing below the bar swallows the click. On approach to the bar, it receives input.
    else setIgnore(win, !landing);
  }

  // Reads the cursor, decides, and schedules the next reading. New settings and show/hide read immediately: the stored position may
  // be as old as the polling interval.
  function tick() {
    clearTimeout(timer);
    const win = window();
    let wait = IDLE_MS;
    if (win) {
      const shown = win.isVisible() && !hidden; // when hidden, treat the cursor as outside: the page cannot see the mouse
      const at = screen.getCursorScreenPoint();
      const b = win.getBounds();
      const inside = shown && distance(at, b) === 0;
      const step = { x: last ? at.x - last.x : 0, y: last ? at.y - last.y : 0 };
      const near = distance(at, b) <= NEAR_PX;
      if (shown && (config.on || config.barHeight)) wait = near ? NEAR_MS : config.on ? FAR_MS : IDLE_MS;
      const pace = last ? Math.min(1, wait / last.wait) : 0;
      const next = { x: at.x + step.x * pace, y: at.y + step.y * pace };
      cursor = inside ? { x: at.x - b.x, y: at.y - b.y } : null;
      if (!inside) interactive = false; // the cursor left the button behind: on return, the page reports it again (the page also resets when notified about the exit)
      landing = distance(next, { ...b, height: config.barHeight }) === 0;
      last = { ...at, wait };
      if (inside !== hover) {
        hover = inside;
        win.webContents.send('overlay-hover', inside);
      }
      apply(win);
    }
    timer = setTimeout(tick, wait);
  }

  return {
    start: tick,
    // { on, barHeight (px), wholeBar }: the page sends this on mount and when mode or scale changes.
    configure(next) {
      config = {
        on: Boolean(next?.on),
        barHeight: Number.isFinite(next?.barHeight) ? Math.max(0, Math.min(200, next.barHeight)) : 0,
        wholeBar: Boolean(next?.wholeBar),
      };
      interactive = false; // the page resets when sending the setting
      if (timer) tick();
    },
    // Overlay hidden or minimized by the system.
    setHidden(value) {
      hidden = Boolean(value);
      if (timer) return tick();
      const win = window();
      if (win) apply(win);
    },
    setInteractive(value) {
      interactive = Boolean(value);
      // Late mousemove request arriving after the cursor left: the page is told again about the exit. Otherwise the page would think
      // it is capturing clicks after this module has forgotten it, and a click on returning to the button would go to the game.
      if (timer) tick();
      if (value && !cursor) window()?.webContents.send('overlay-hover', false);
      const win = window();
      if (win) apply(win);
    },
  };
}

module.exports = { createOverlayPointer };
