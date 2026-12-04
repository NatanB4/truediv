// New engine (after a crash or planned restart): repeat any dashboard requests to the previous engine that went unanswered,
// or switching periods or sessions while the engine is down would leave "Loading…" indefinitely.
// `settings`: if Settings is open, also request what only it requests on open (M2/M4 of the UI review).
export function askAgain({ api, history, sessions, requestDrops, settings = null }) {
  history.load({ keepSelection: true });
  sessions.refresh();
  sessions.requestStats();
  requestDrops();
  if (!settings) return;
  settings.reset();
  api.command('backups');
  api.command('data_usage');
}
