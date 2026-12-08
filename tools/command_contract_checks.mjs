// The full contract between screens and engine, by command and field: removing, renaming, or adding any of them in
// overlay/electron/engine-commands.cjs fails here. Imported by command_fields_test.mjs (does not run on its own).
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';

const ROOT = new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const { COMMANDS, NEVER_FROM_PAGE, checkCommand } = createRequire(import.meta.url)('../overlay/electron/engine-commands.cjs');

// What each command carries. A query does not change data: nobody is notified if the engine does not receive it.
const READS = {
  state: '',
  catalog: 'scope',
  history: 'range session',
  stats: 'session league',
  map_drops: 'range session league',
  sessions: '',
  session_receipt: 'session',
  session_csv: 'session language',
  session_forget_preview: 'id',
  unreadable_runs: 'range session league',
  unreadable_preview: 'key',
  capture_health: 'session',
  run_check: 'started_at seed',
  support_preview: '',
  data_usage: '',
  backups: '',
  price_confirmation_status: 'price_request_id',
};
const WRITES = {
  backup_now: 'backup_id',
  backup_restore: 'name confirm',
  league_set: 'league include_session',
  session_new: 'name',
  session_rename: 'id name',
  session_activate: 'id',
  session_delete: 'id confirm protected mark',
  unreadable_delete: 'key confirm maps',
  unreadable_repair: 'key',
  session_open_choice: 'choice remember',
  session_open_mode: 'value',
  session_open_recent: 'value',
  loot_exclude: 'started_at seed item_id',
  loot_restore: 'started_at seed item_id',
  profile_save: 'id profile profile_request_id profile_creation_id',
  profile_delete: 'id confirm',
  profile_activate: 'id',
  run_cost: 'started_at seed source profile_id',
  tablet_new: 'id key',
  tablet_restore: 'id key spent',
  price_source: 'value',
  suggest_price: 'item_id price kind',
  price_confirm: 'league item_id source unit price_request_id',
  price_unconfirm: 'league item_id source unit price_request_id',
  refresh_prices: '',
  set_pause_hideout: 'on',
  cell_label: 'id item_id quantity cell_request_id',
  cell_dismiss: 'id confirm cell_request_id',
  cell_restore: 'id cell_request_id',
  run_base_set: 'started_at seed entry read_id',
  run_base_reset: 'started_at seed entry',
  label_upload_set: 'on',
  notice_dismiss: 'id',
  data_retention_set: 'days confirm mark',
  captures_clear: 'confirm mark',
  capture_protect_set: 'on confirm mark',
  inventory_key_set: 'key confirmed',
  unique_identify: 'started_at seed id item_id',
  unique_unidentify: 'id',
};
const CONTRACT = Object.fromEntries(Object.entries({ ...READS, ...WRITES }).map(([cmd, text]) => [cmd, text.split(' ').filter(Boolean)]));
// Read by the engine in a file that does not mention the command by name.
const READ_ELSEWHERE = { map_drops: 'engine_commands.py', unique_identify: 'engine_quality.py' };
// Fields that the UI already sends and the engine has yet to validate.
const AHEAD = [];

// A value that passes scope validation, for fields with such a check.
const SAMPLES = {
  scope: 'label',
  range: 'week',
  session: 7,
  league: 'Runes of Aldur',
  include_session: true,
  backup_id: 'f7b65064-1e42-462e-851c-6cb28a5ab007',
  cell_request_id: '7a2a8451-8fc2-4698-914b-15760bfc96e0',
  profile_request_id: '79322c86-b721-4059-a988-1d3ff235c155',
  profile_creation_id: '846cf80e-1278-4da9-bdd1-7d4803e8050c',
  price_request_id: '04560cd3-80ac-41ef-a39b-e194375bdbea',
  unit: 2,
};
const sample = (field) => SAMPLES[field] ?? `valor de ${field}`;

function engineFiles(dir = join(ROOT, 'truediv')) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return engineFiles(path);
    return name.endsWith('.py') && !name.startsWith('demo') ? [{ name, text: readFileSync(path, 'utf8') }] : [];
  });
}
const reads = (text, field) => new RegExp(`\\bmessage(?:\\.get\\(|\\[)["']${field}["']`).test(text);

for (const [cmd, fields] of Object.entries(CONTRACT)) {
  test(`contrato: ${cmd}(${fields.join(', ')}) chega inteiro ao motor, sozinho e junto, e nada além disso`, () => {
    const all = Object.fromEntries(fields.map((field) => [field, sample(field)]));
    const sent = checkCommand('dashboard', cmd, { ...all, path: 'C:/x', outro: 1 });
    assert.equal(sent.ok, true);
    assert.deepEqual(JSON.parse(sent.line), { cmd, ...all });
    for (const field of fields) assert.equal(JSON.parse(checkCommand('dashboard', cmd, { [field]: sample(field) }).line)[field], sample(field), field);
    assert.deepEqual([...COMMANDS[cmd].fields].sort(), [...fields].sort());
    assert.equal(sent.changes, cmd in WRITES);
    assert.equal(checkCommand('overlay', cmd, all).ok, cmd === 'state');
  });
}

test('contrato: a tabela tem todos os comandos e nenhum a mais', () => {
  assert.deepEqual(Object.keys(COMMANDS).sort(), Object.keys(CONTRACT).sort());
  for (const cmd of NEVER_FROM_PAGE) assert.ok(!(cmd in CONTRACT), cmd);
});

test('contrato: cada campo é lido pelo motor no código daquele comando', () => {
  const files = engineFiles();
  const missing = [];
  for (const [cmd, fields] of Object.entries(CONTRACT)) {
    const homes = files.filter(({ name, text }) => new RegExp(`["']${cmd}["']`).test(text) || name === READ_ELSEWHERE[cmd]);
    for (const field of fields) if (!homes.some(({ text }) => reads(text, field))) missing.push(`${cmd}.${field}`);
  }
  assert.deepEqual(
    missing.filter((item) => !AHEAD.includes(item)),
    [],
  );
});

test('contrato: todo campo que o motor lê de um comando passa por uma origem conhecida', () => {
  // `path` and `language` come from main. `type` and `message` come from the engine itself.
  const known = new Set([...Object.values(CONTRACT).flat(), 'cmd', 'path', 'language', 'type', 'message']);
  const found = engineFiles().flatMap(({ text }) => [...text.matchAll(/\bmessage(?:\.get\(|\[)["'](\w+)["']/g)].map(([, field]) => field));
  assert.ok(found.length > 60, `a busca no motor achou só ${found.length}`);
  assert.deepEqual([...new Set(found)].filter((field) => !known.has(field)), []);
});
