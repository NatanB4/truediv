// Messages from the supervisor to the windows, retaining the last engine_status (A1 of the window review): a window opened after the
// crash requests state on load and receives what it missed. No Electron here: the windows and clock are injected.
function createEngineRelay({ windows, now = Date.now }) {
  let last = null; // { message, at }: latest only; a recovered engine ('running') clears the previous crash
  let interrupted = null;
  let dashboardSender = null;

  const alive = (target) => Boolean(target && !target.isDestroyed());

  // The countdown to the next attempt is relative to when it is sent: late recipients receive the remaining time.
  function current() {
    if (!last) return null;
    const { message, at } = last;
    if (!Number.isFinite(message.restart_in)) return message;
    const left = message.restart_in - Math.max(0, now() - at) / 1000;
    return { ...message, restart_in: Math.max(0, Math.ceil(left)) };
  }

  function showInterrupted() {
    if (!interrupted || !dashboardSender || dashboardSender.isDestroyed?.()) return;
    dashboardSender.send('engine', interrupted);
    interrupted = null;
  }

  return {
    send(message) {
      if (message.type === 'restore_interrupted') {
        interrupted = message;
        showInterrupted();
        return;
      }
      if (message.type === 'engine_status') last = { message, at: now() };
      for (const target of windows()) if (alive(target)) target.webContents.send('engine', message);
    },
    // Response to the state requester (the page's `webContents`), before the engine responds.
    replay(sender, isDashboard = false) {
      const message = current();
      if (message && !sender.isDestroyed?.()) sender.send('engine', message);
      if (isDashboard) {
        dashboardSender = sender;
        showInterrupted();
      }
    },
  };
}

module.exports = { createEngineRelay };
