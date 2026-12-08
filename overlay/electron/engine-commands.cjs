const { t } = require('./i18n.cjs');
// Commands the pages can send to the engine: which window may send them, accepted fields, and size. Anything missing
// here is rejected (deny by default). Python validates the contents. No Electron dependency, for testing.

const DASHBOARD = ['dashboard'];
// The overlay only displays information: it requests state and never changes or deletes data.
const ANY_WINDOW = ['overlay', 'dashboard'];
const HISTORY_RANGES = ['today', 'week', 'month', 'all'];
// The engine silently drops lines larger than 1 MiB (truediv/engine_loop.py, MAX_LINE_BYTES). The largest command from the UI is
// only a few KB: anything over this limit never goes out, and the sender receives the error.
const MAX_COMMAND_BYTES = 256 * 1024;

// `read` only queries. `write` changes, saves, or deletes: if the engine cannot receive it, the sender is notified (engine-mailbox.cjs).
const read = (fields = [], from = DASHBOARD) => ({ from, fields, changes: false });
const write = (fields = [], from = DASHBOARD) => ({ from, fields, changes: true });

const COMMANDS = {
  state: read([], ANY_WINDOW),
  catalog: read(['scope']),
  history: read(['range', 'session']),
  stats: read(['session', 'league']),
  map_drops: read(['range', 'session', 'league']),
  sessions: read(),
  session_receipt: read(['session']),
  session_csv: read(['session', 'language']),
  session_forget_preview: read(['id']),
  unreadable_runs: read(['range', 'session', 'league']),
  unreadable_preview: read(['key']),
  capture_health: read(['session']),
  run_check: read(['started_at', 'seed']),
  support_preview: read(),
  data_usage: read(),
  backups: read(),
  backup_now: write(['backup_id']),
  backup_restore: write(['name', 'confirm']),
  // League the player is playing in (W7): always chosen or confirmed by the player, never automatically.
  league_set: write(['league', 'include_session']),
  session_new: write(['name']),
  session_rename: write(['id', 'name']),
  session_activate: write(['id']),
  session_delete: write(['id', 'confirm', 'protected', 'mark']),
  unreadable_repair: write(['key']),
  unreadable_delete: write(['key', 'confirm', 'maps']),
  session_open_choice: write(['choice', 'remember']),
  session_open_mode: write(['value']),
  session_open_recent: write(['value']),
  loot_exclude: write(['started_at', 'seed', 'item_id']),
  loot_restore: write(['started_at', 'seed', 'item_id']),
  profile_save: write(['id', 'profile', 'profile_request_id', 'profile_creation_id']),
  profile_delete: write(['id', 'confirm']),
  profile_activate: write(['id']),
  run_cost: write(['started_at', 'seed', 'source', 'profile_id']),
  // Tablet count reset in the strategy and its undo (truediv/cost_desk.py).
  tablet_new: write(['id', 'key']),
  tablet_restore: write(['id', 'key', 'spent']),
  price_source: write(['value']),
  suggest_price: write(['item_id', 'price', 'kind']),
  price_confirm: write(['league', 'item_id', 'source', 'unit', 'price_request_id']),
  price_unconfirm: write(['league', 'item_id', 'source', 'unit', 'price_request_id']),
  price_confirmation_status: read(['price_request_id']),
  refresh_prices: write(),
  set_pause_hideout: write(['on']),
  // Profit confidence: label or discard cells, choose the baseline, opt in to submissions.
  cell_label: write(['id', 'item_id', 'quantity', 'cell_request_id']),
  cell_dismiss: write(['id', 'confirm', 'cell_request_id']),
  cell_restore: write(['id', 'cell_request_id']),
  run_base_set: write(['started_at', 'seed', 'entry', 'read_id']),
  run_base_reset: write(['started_at', 'seed', 'entry']),
  label_upload_set: write(['on']),
  notice_dismiss: write(['id']),
  data_retention_set: write(['days', 'confirm', 'mark']),
  captures_clear: write(['confirm', 'mark']),
  capture_protect_set: write(['on', 'confirm', 'mark']),
  inventory_key_set: write(['key', 'confirmed']),
  // Name chosen for the unique item to confirm, and undo (truediv/engine_uniques.py).
  unique_identify: write(['started_at', 'seed', 'id', 'item_id']),
  unique_unidentify: write(['id']),
};

// Never come from a page. `quit` and `support_bundle` (whose path comes from the system "Salvar como" dialog) belong to the main
// process. `reset` is the old name for session_new, which the engine still understands and no screen sends (F17).
const NEVER_FROM_PAGE = ['quit', 'support_bundle', 'reset', 'ui_language'];

const tooBig = () => t('electron.engineCommands.tooLargeTruedivStoreNothingChanged');

const ruleFor = (cmd) => (typeof cmd === 'string' && Object.hasOwn(COMMANDS, cmd) ? COMMANDS[cmd] : null);

// What the page sent, keeping only known fields and validating scope values.
function fieldsOf(cmd, rule, extra) {
  const given = extra !== null && typeof extra === 'object' ? extra : {};
  const payload = {};
  for (const field of rule.fields) if (Object.hasOwn(given, field)) payload[field] = given[field];
  if (cmd === 'history' && !HISTORY_RANGES.includes(payload.range)) payload.range = 'today';
  if (cmd === 'map_drops' && !HISTORY_RANGES.includes(payload.range)) payload.range = 'all';
  // Catalog: only the review scope ('label', expanded); any other value falls back to the default.
  if (cmd === 'catalog' && payload.scope !== 'label') delete payload.scope;
  // Session: an integer ID or 'all'; anything else falls back to the active session (field omitted).
  if ('session' in payload && payload.session !== 'all' && !Number.isInteger(payload.session)) delete payload.session;
  // League: a short name; the engine checks that it exists. Otherwise omit the field (use the current league).
  if ('league' in payload && (typeof payload.league !== 'string' || !payload.league.trim() || payload.league.length > 100)) delete payload.league;
  if ('include_session' in payload && payload.include_session !== true) delete payload.include_session;
  for (const field of ['backup_id', 'cell_request_id', 'profile_request_id', 'price_request_id']) {
    if (field in payload && (typeof payload[field] !== 'string' || payload[field].length !== 36)) delete payload[field];
  }
  return payload;
}

// A protocol line, or null if the value cannot be serialized as JSON (a BigInt or circular object, which IPC accepts).
function toLine(message) {
  try {
    return `${JSON.stringify(message)}\n`;
  } catch {
    return null;
  }
}

// `{ ok, message, line, changes }` ready for the engine, or `{ ok: false, reason, error? }` (`error`: what to tell the
// sender). `from`: 'overlay', 'dashboard', or null.
function checkCommand(from, cmd, extra) {
  const rule = ruleFor(cmd);
  if (!rule) return { ok: false, reason: 'comando desconhecido' };
  if (!rule.from.includes(from)) return { ok: false, reason: `${cmd} de janela sem permissão (${from ?? 'desconhecida'})` };
  const message = { cmd, ...fieldsOf(cmd, rule, extra) };
  const line = toLine(message);
  if (line === null) return { ok: false, reason: `${cmd} com valor que não vira JSON` };
  if (Buffer.byteLength(line) > MAX_COMMAND_BYTES) {
    const { profile_request_id, price_request_id } = message;
    return {
      ok: false,
      reason: `${cmd} grande demais`,
      error: tooBig(),
      ...(profile_request_id && { profile_request_id }),
      ...(price_request_id && { price_request_id }),
    };
  }
  return { ok: true, message, line, changes: rule.changes };
}

module.exports = { COMMANDS, MAX_COMMAND_BYTES, NEVER_FROM_PAGE, tooBig, checkCommand, toLine };
