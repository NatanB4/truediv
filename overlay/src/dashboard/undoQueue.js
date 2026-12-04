// "Undo" queue (A1 of UI abuse QA): two deletions in a row preserve undo for the first.
// The notice shows the latest; undo it to bring the previous one back. When the notice expires on its own,
// the queue clears (removed items remain in "Removed from loot", with "Restore").
export const UNDO_KEEP = 5;

// Only "Not a drop" goes into this queue: the startup notice ("Start new") and absolute undos (tablet)
// would otherwise reappear under the cursor and do something else.
const queueable = (notice) => notice?.undo?.cmd === 'loot_restore' && !notice.opening;

export function pushUndo({ current, backlog }, next) {
  const kept = queueable(current) ? [...backlog, current].slice(-UNDO_KEEP) : backlog;
  return { current: next, backlog: kept };
}

export function popUndo({ backlog }) {
  return { current: backlog[backlog.length - 1] || null, backlog: backlog.slice(0, -1) };
}
