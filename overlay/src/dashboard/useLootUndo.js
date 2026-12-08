// "Not a drop", restore, and the notice with "Undo" (the engine supplies the ready-made undo command).
import { ref, watch } from 'vue';
import { createClickGuard } from './clickGuard.js';
import { popUndo, pushUndo } from './undoQueue.js';

// `run`: () => selected map. `onExclude(item)`: before removal (closes the item panel).
// `newSession`: () => starts the session from the startup notice ("Start new"); false = a request is already on its way.
export function useLootUndo({ api, run, onExclude, newSession, guard = createClickGuard() }) {
  const notice = ref(null);
  const backlog = ref([]); // older undos still valid (the A1 queue)
  const focus = ref(null); // item restored by "Undo": its card receives focus

  function notDrop(item) {
    if (!run()) return;
    onExclude(item);
    api.command('loot_exclude', { started_at: run().started_at, seed: run().seed, item_id: item.id });
  }
  // Removed item the player restores from "Removed from loot" (after the notice disappears).
  function restore(item) {
    if (!run()) return;
    focus.value = item.id;
    api.command('loot_restore', { started_at: run().started_at, seed: run().seed, item_id: item.id });
  }

  // Review High 1: the prior notice returns under the cursor; the second click of a double-click on
  // "Undo" would undo the earlier deletion too. The lock applies every time the notice changes.
  watch(notice, () => guard.hold());
  function undo({ cmd, ...extra }) {
    if (!notice.value || guard.blocked()) return; // expired notice still leaving the screen: its button is no longer valid
    const fresh = cmd === 'session_new';
    if (fresh && !newSession()) return;
    ({ current: notice.value, backlog: backlog.value } = popUndo({ backlog: backlog.value }));
    focus.value = extra.item_id ?? null;
    if (!fresh) api.command(cmd, extra);
  }
  function push(next) {
    ({ current: notice.value, backlog: backlog.value } = pushUndo({ current: notice.value, backlog: backlog.value }, next));
  }
  function clearBaseUndo({ started_at, seed, entry }) {
    const action = notice.value?.undo;
    if (action?.cmd !== 'run_base_reset' || action.started_at !== started_at || action.seed !== seed || action.entry !== entry) return;
    ({ current: notice.value, backlog: backlog.value } = popUndo({ backlog: backlog.value }));
  }
  function clear() {
    notice.value = null;
    backlog.value = [];
  }
  return { notice, backlog, focus, notDrop, restore, undo, push, clearBaseUndo, clear };
}
