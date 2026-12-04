// Overlay mouse input. With click-through on, the top bar and buttons still receive mouse input; the
// rest of the window passes clicks to the game. The main process toggles mouse input based on cursor position
// (overlay-pointer.cjs: it can see the drag bar); the page sends the bar height and whether the cursor is over a body button.
import { ref } from 'vue';

// Up to 3 px below the bar belong to the outline and window rounding, rather than content.
const SLACK_PX = 3;
// What the page sends the main process. In minimal mode, anything below the bar (warning, reveal, Breu's speech,
// space left by the minimum window height) passes clicks to the game, regardless of the click-through setting: the window
// height decides this, without a list of contents. `barHeight` with `on` off: strip below the minimal bar; 0 = none.
export function pointerConfig({ passthrough, settingsOpen, minimal, barBottom, windowBottom }) {
  const below = Boolean(minimal && windowBottom - barBottom > SLACK_PX);
  const on = !settingsOpen && Boolean(passthrough || below);
  return { on, barHeight: on || minimal ? barBottom : 0, wholeBar: false };
}
// A cursor over a control (button, field, or Breu's entire bubble) captures clicks. In minimal mode, in a map, nothing below the
// bar captures clicks, even the bubble; buttons beside the bar (`onBar`) capture over their full height, even if taller than the bar.
export function holdsClick({ minimal, inMap, barBottom }, y, control, onBar = false) {
  return Boolean(control && (onBar || !(minimal && inMap && y >= barBottom)));
}

// `read`: () => pointerConfig and holdsClick fields, read on demand.
export function useOverlayPointer(api, read) {
  const hovered = ref(false);
  let sent = null;
  let on = false;
  let interactive = false;
  let point = null; // last point where the page saw the mouse

  // Does what is under the mouse capture the click?
  function look() {
    const control = document.elementFromPoint(point.x, point.y)?.closest('button, input, select, [data-interactive="true"]');
    const next = holdsClick(read(), point.y, control, Boolean(control?.closest('[data-bar]')));
    if (next === interactive) return;
    interactive = next;
    api.setInteractive(next);
  }
  function send() {
    const state = read();
    const config = pointerConfig(state);
    const key = JSON.stringify([config, Boolean(state.inMap)]); // entering a map releases the button the cursor was holding
    if (key === sent) {
      // The button disappeared under the stationary mouse: release it. Only release, never capture: the page cannot see the mouse over the drag bar, and the
      // last point may be stale.
      if (interactive) look();
      return;
    }
    sent = key;
    on = config.on;
    interactive = false; // the main process also resets when it receives the configuration
    api.setPointer(config);
  }
  function onMouseMove(event) {
    hovered.value = true;
    point = { x: event.clientX, y: event.clientY };
    if (on) look();
  }
  // The main process saw the cursor leave: both sides forget the button (if only one did, the one on return would not be sent).
  function leave() {
    hovered.value = false;
    interactive = false;
  }
  return { hovered, send, onMouseMove, leave };
}
