const { t } = require('./i18n.cjs');
// Comandos que as páginas podem mandar ao motor: a janela que pode mandar, os campos aceitos e o tamanho. O que não está
// aqui é recusado (negar por padrão); o Python valida o conteúdo. Sem Electron, para os testes.

const DASHBOARD = ['dashboard'];
// O overlay só mostra: pede o estado e não muda nem apaga dado nenhum.
const ANY_WINDOW = ['overlay', 'dashboard'];
const HISTORY_RANGES = ['today', 'week', 'month', 'all'];
// O motor descarta calado a linha acima de 1 MiB (truediv/engine_loop.py, MAX_LINE_BYTES). O maior comando da tela tem
// poucos KB: acima deste limite ele nem sai daqui, e quem mandou recebe o erro.
const MAX_COMMAND_BYTES = 256 * 1024;

// `read` só consulta. `write` muda, grava ou apaga: se o motor não receber, quem mandou é avisado (engine-mailbox.cjs).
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
  session_csv: read(['session']),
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
  // Liga em que o jogador joga (W7): escolha ou confirmação dele, nunca automática.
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
  profile_save: write(['id', 'profile']),
  profile_delete: write(['id', 'confirm']),
  profile_activate: write(['id']),
  run_cost: write(['started_at', 'seed', 'source', 'profile_id']),
  // Contagem do tablet zerada na estratégia e o desfazer (truediv/cost_desk.py).
  tablet_new: write(['id', 'key']),
  tablet_restore: write(['id', 'key', 'spent']),
  price_source: write(['value']),
  suggest_price: write(['item_id', 'price', 'kind']),
  refresh_prices: write(),
  set_pause_hideout: write(['on']),
  // Confiança do lucro: rotular ou descartar células, escolher a base, envio opcional.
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
  // Nome escolhido para o único a confirmar e o desfazer (truediv/engine_uniques.py).
  unique_identify: write(['started_at', 'seed', 'id', 'item_id']),
  unique_unidentify: write(['id']),
};

// Nunca vêm de uma página. `quit` e `support_bundle` (o caminho sai do "Salvar como" do sistema) são do processo
// principal; `reset` é o nome antigo do session_new, que o motor ainda entende e nenhuma tela manda (F17).
const NEVER_FROM_PAGE = ['quit', 'support_bundle', 'reset'];

const tooBig = () => t('electron.engineCommands.tooLargeTruedivStoreNothingChanged');

const ruleFor = (cmd) => (typeof cmd === 'string' && Object.hasOwn(COMMANDS, cmd) ? COMMANDS[cmd] : null);

// O que a página mandou, só com os campos conhecidos e os valores de escopo conferidos.
function fieldsOf(cmd, rule, extra) {
  const given = extra !== null && typeof extra === 'object' ? extra : {};
  const payload = {};
  for (const field of rule.fields) if (Object.hasOwn(given, field)) payload[field] = given[field];
  if (cmd === 'history' && !HISTORY_RANGES.includes(payload.range)) payload.range = 'today';
  if (cmd === 'map_drops' && !HISTORY_RANGES.includes(payload.range)) payload.range = 'all';
  // Catálogo: só o escopo da conferência ('label', ampliado); qualquer outro valor vira o padrão.
  if (cmd === 'catalog' && payload.scope !== 'label') delete payload.scope;
  // Sessão: id inteiro ou 'all'; qualquer outra coisa vira a sessão ativa (campo ausente).
  if ('session' in payload && payload.session !== 'all' && !Number.isInteger(payload.session)) delete payload.session;
  // Liga: um nome curto; o motor confere se ela existe. Fora disso o campo some (vale a liga em uso).
  if ('league' in payload && (typeof payload.league !== 'string' || !payload.league.trim() || payload.league.length > 100)) delete payload.league;
  if ('include_session' in payload && payload.include_session !== true) delete payload.include_session;
  for (const field of ['backup_id', 'cell_request_id']) {
    if (field in payload && (typeof payload[field] !== 'string' || payload[field].length !== 36)) delete payload[field];
  }
  return payload;
}

// Uma linha do protocolo, ou null se o valor não vira JSON (BigInt ou objeto circular, que o IPC aceita).
function toLine(message) {
  try {
    return `${JSON.stringify(message)}\n`;
  } catch {
    return null;
  }
}

// `{ ok, message, line, changes }` pronto para o motor, ou `{ ok: false, reason, error? }` (`error`: o que dizer a quem
// mandou). `from`: 'overlay', 'dashboard' ou null.
function checkCommand(from, cmd, extra) {
  const rule = ruleFor(cmd);
  if (!rule) return { ok: false, reason: 'comando desconhecido' };
  if (!rule.from.includes(from)) return { ok: false, reason: `${cmd} de janela sem permissão (${from ?? 'desconhecida'})` };
  const message = { cmd, ...fieldsOf(cmd, rule, extra) };
  const line = toLine(message);
  if (line === null) return { ok: false, reason: `${cmd} com valor que não vira JSON` };
  if (Buffer.byteLength(line) > MAX_COMMAND_BYTES) return { ok: false, reason: `${cmd} grande demais`, error: tooBig() };
  return { ok: true, message, line, changes: rule.changes };
}

module.exports = { COMMANDS, MAX_COMMAND_BYTES, NEVER_FROM_PAGE, tooBig, checkCommand, toLine };
