// Casos importados por tools/dashboard_interactions_test.mjs: travas até a resposta (useActionLocks.js) e Desfazer (useLootUndo.js).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createClickGuard } from '../overlay/src/dashboard/clickGuard.js';
import { NO_ANSWER, RESTORE_NO_ANSWER, useActionLocks } from '../overlay/src/dashboard/useActionLocks.js';
import { useLootUndo } from '../overlay/src/dashboard/useLootUndo.js';

function clock() {
  const state = { t: 1000 };
  return { now: () => state.t, advance: (ms) => (state.t += ms) };
}

function lockHarness({ answer = true } = {}) {
  const time = clock();
  const timers = { list: new Map(), next: 0, asked: [], setTimeout: (fn, ms) => (timers.list.set(++timers.next, fn), timers.asked.push(ms), timers.next), clearTimeout: (id) => timers.list.delete(id) };
  const log = { sent: [], flashed: [], asked: 0 };
  const guard = createClickGuard({ now: time.now });
  const locks = useActionLocks({
    api: { command: (cmd, extra) => log.sent.push([cmd, extra]) },
    flash: (text, kind) => log.flashed.push([text, kind]),
    ask: () => ((log.asked += 1), answer),
    current: () => 7,
    timers,
    guard,
  });
  return { time, timers, log, locks, expire: () => [...timers.list].forEach(([id, fn]) => timers.list.delete(id) && fn()) };
}

test('item 12: excluir estratégia manda um pedido só até a estratégia sair da lista, e o prazo destrava', () => {
  const { time, log, locks, expire } = lockHarness();
  locks.deleteProfile(3);
  locks.deleteProfile(3);
  time.advance(1000);
  locks.deleteProfile(4); // outra estratégia também espera
  assert.deepEqual(log.sent, [['profile_delete', { id: 3, confirm: true }]]);
  assert.equal(log.asked, 1);
  locks.onMessage({ type: 'state', profiles: [{ id: 3 }, { id: 4 }] });
  assert.equal(locks.busy.profile, 3, 'ainda na lista: continua travado');
  locks.onMessage({ type: 'state', profiles: [{ id: 4 }] });
  assert.equal(locks.busy.profile, false);
  time.advance(1000);
  locks.deleteProfile(4);
  assert.equal(log.sent.length, 2);
  expire();
  assert.deepEqual(log.flashed, [[NO_ANSWER, 'error']]);
  assert.equal(locks.busy.profile, false, 'sem resposta, o prazo destrava');
});

test('item 12: começar sessão espera a sessão nova do motor; recusar a confirmação não trava', () => {
  const { time, log, locks } = lockHarness();
  assert.equal(locks.newSession(), true);
  time.advance(1000);
  assert.equal(locks.newSession(), false);
  assert.equal(locks.newSession({ confirmed: true }), false, '"Começar nova" do aviso usa a mesma trava');
  locks.onMessage({ type: 'state', session_info: { id: 7 } });
  assert.equal(locks.busy.session, 7, 'estado da sessão de antes não é a resposta');
  locks.onMessage({ type: 'state', session_info: { id: 8 } });
  assert.equal(locks.busy.session, false);
  assert.deepEqual(log.sent, [['session_new', undefined]]);
  const refused = lockHarness({ answer: false });
  assert.equal(refused.locks.newSession(), false);
  assert.deepEqual([refused.log.sent, refused.locks.busy.session], [[], false]);
});

test('item 12: restaurar cópia manda um pedido só; lista nova não destrava, resposta e erro destravam', () => {
  const { log, locks, expire } = lockHarness();
  const restore = () => locks.backup('backup_restore', { name: 'a.db', confirm: true });
  restore();
  restore();
  locks.backup('backup_now');
  assert.deepEqual(log.sent, [['backup_restore', { name: 'a.db', confirm: true }]]);
  locks.onMessage({ type: 'backups', items: [] });
  assert.equal(locks.busy.backup, 'backup_restore');
  locks.onMessage({ type: 'backup_restored' });
  assert.equal(locks.busy.backup, false);
  restore();
  assert.equal(locks.restoring.value, 'a.db', 'o nome da cópia sobrevive a fechar e reabrir as Configurações');
  locks.onMessage({ type: 'error', message: 'x' });
  assert.equal(locks.busy.backup, false, 'motor que não diz o nome do comando: o comportamento de antes');
  restore();
  for (const other of [{ cmd: 'price_source' }, { undelivered: 'session_rename' }, { cmd: 'profile_delete' }, { cmd: 'backup_now' }]) {
    locks.onMessage({ type: 'error', message: 'x', ...other });
    assert.equal(locks.busy.backup, 'backup_restore', `erro de outro comando não destrava: ${JSON.stringify(other)}`);
  }
  locks.onMessage({ type: 'error', message: 'x', undelivered: 'backup_restore' });
  assert.equal(locks.busy.backup, false, 'não chegou ao motor');
  restore();
  locks.onMessage({ type: 'error', message: 'x', cmd: 'backup_restore' });
  assert.equal(locks.busy.backup, false, 'o motor respondeu com erro');
  restore();
  locks.onMessage({ type: 'error', message: 'aviso do banco' });
  assert.equal(locks.busy.backup, 'backup_restore', 'motor que já disse nomes: erro sem nome não é resposta de ninguém');
  expire();
  assert.deepEqual(log.flashed, [[RESTORE_NO_ANSWER, 'error']], 'o prazo destrava; resultado incerto: pede para conferir');
  restore();
  locks.reset(); // motor reiniciado
  assert.equal(locks.busy.backup, false);
  locks.backup('backup_now');
  locks.onMessage({ type: 'backups', backup_id: log.sent.at(-1)[1].backup_id, items: [] });
  assert.equal(locks.busy.backup, false, 'a cópia termina com a lista nova');
});

test('A2: só a resposta da cópia atual destrava o botão', () => {
  const { log, locks, expire } = lockHarness();
  locks.backup('backup_now');
  locks.onMessage({ type: 'backups', items: [] }); // consulta feita ao abrir as Configurações
  locks.backup('backup_now');
  locks.backup('backup_now');
  assert.equal(log.sent.length, 1);
  assert.equal(locks.busy.backup, 'backup_now');

  const first = log.sent[0][1].backup_id;
  expire();
  assert.equal(locks.busy.backup, false);
  assert.match(locks.copyFeedback.value.text, /Confira a lista de cópias/);
  assert.equal(log.flashed[0][0], locks.copyFeedback.value.text);
  locks.backup('backup_now');
  assert.equal(locks.copyFeedback.value, null);
  const second = log.sent[1][1].backup_id;
  assert.notEqual(first, second);
  locks.onMessage({ type: 'backups', backup_id: first, items: [] });
  locks.onMessage({ type: 'error', cmd: 'backup_now', backup_id: first });
  locks.onMessage({ type: 'notice', backup_id: first, message: 'Cópia feita: antiga.db.' });
  assert.equal(locks.busy.backup, 'backup_now');
  locks.onMessage({ type: 'backups', backup_id: second, items: [] });
  assert.equal(locks.busy.backup, false);
  expire();
  assert.equal(log.flashed.length, 1);
  locks.backup('backup_now');
  locks.onMessage({ type: 'error', undelivered: 'backup_now', backup_id: log.sent.at(-1)[1].backup_id });
  assert.equal(locks.busy.backup, false);
});

test('A2: o resultado atrasado da última cópia substitui o aviso do prazo', () => {
  for (const outcome of [
    { type: 'notice', message: 'Cópia feita: truediv-exemplo-manual.db.' },
    { type: 'notice', message: 'Cópia já feita agora: truediv-exemplo-manual.db.' },
    { type: 'error', cmd: 'backup_now', message: 'Não foi possível fazer a cópia agora.' },
  ]) {
    const { log, locks, expire } = lockHarness();
    locks.backup('backup_now');
    const { backup_id } = log.sent[0][1];
    expire();
    assert.equal(locks.busy.backup, false);
    locks.onMessage({ type: 'error', message: 'Aviso do banco.' });
    locks.backup('backup_restore', { name: 'a.db', confirm: true });
    locks.onMessage({ ...outcome, backup_id });
    locks.onMessage({ type: 'backups', backup_id, items: [] });
    assert.deepEqual(locks.copyFeedback.value, { text: outcome.message, kind: outcome.type });
    assert.equal(locks.busy.backup, 'backup_restore');
  }
});

test('Desfazer: aviso expirado (ainda saindo da tela) não aceita clique; "Começar nova" usa a trava da sessão', () => {
  const sent = [];
  let free = false;
  const guard = { blocked: () => false, hold() {} };
  const undo = useLootUndo({ api: { command: (cmd, extra) => sent.push([cmd, extra]) }, run: () => null, onExclude() {}, newSession: () => free, guard });
  undo.push({ text: 'x', undo: { cmd: 'loot_restore', item_id: 'chaos' } });
  const { undo: command } = undo.notice.value;
  undo.clear(); // o prazo acabou
  undo.undo(command);
  assert.deepEqual(sent, [], 'expirado: o clique no botão que está saindo não faz nada');
  undo.push({ text: 'x', undo: { cmd: 'loot_restore', item_id: 'chaos' } });
  undo.undo(undo.notice.value.undo);
  assert.deepEqual(sent, [['loot_restore', { item_id: 'chaos' }]]);
  assert.deepEqual([undo.notice.value, undo.focus.value], [null, 'chaos']);
  undo.push({ text: 'Continuando', undo: { cmd: 'session_new' }, opening: true });
  undo.undo({ cmd: 'session_new' });
  assert.ok(undo.notice.value, 'sessão já pedida: o aviso fica');
  free = true;
  undo.undo({ cmd: 'session_new' });
  assert.equal(undo.notice.value, null);
  assert.equal(sent.length, 1, 'quem manda o session_new é a trava, uma vez só');
});

test('item 12: duplo clique em cima da pergunta não pergunta de novo, e com o pedido no ar nem pergunta', () => {
  for (const act of [(l) => l.newSession(), (l) => l.deleteProfile(3)]) {
    const no = lockHarness({ answer: false });
    act(no.locks);
    no.time.advance(100);
    act(no.locks);
    assert.equal(no.log.asked, 1, 'o 2º clique do duplo clique, depois de recusar');
    no.time.advance(1000);
    act(no.locks);
    assert.equal(no.log.asked, 2, 'passado o instante, vale de novo');
    const yes = lockHarness();
    act(yes.locks);
    yes.time.advance(1000);
    act(yes.locks);
    assert.equal(yes.log.asked, 1, 'pedido no ar: nem pergunta');
    assert.equal(yes.timers.list.size, 1);
    yes.locks.reset();
    assert.equal(yes.timers.list.size, 0, 'resposta solta o prazo: não avisa "não respondeu" depois');
  }
});

test('item 12: erro da exclusão ou da sessão destrava só o pedido dele', () => {
  const { time, locks } = lockHarness();
  locks.deleteProfile(3);
  time.advance(1000);
  locks.newSession();
  locks.onMessage({ type: 'error', cmd: 'profile_delete' });
  assert.deepEqual([locks.busy.profile, locks.busy.session], [false, 7]);
  locks.onMessage({ type: 'error', undelivered: 'session_new' });
  assert.equal(locks.busy.session, false);
});

test('Desfazer: o aviso que volta embaixo do cursor não aceita o 2º clique do duplo clique', async () => {
  const time = clock();
  const sent = [];
  const undo = useLootUndo({
    api: { command: (cmd, extra) => sent.push(extra.item_id) },
    run: () => null,
    onExclude() {},
    newSession: () => true,
    guard: createClickGuard({ now: time.now }),
  });
  const push = async (item_id) => {
    undo.push({ text: item_id, undo: { cmd: 'loot_restore', item_id } });
    await Promise.resolve();
    time.advance(1000);
  };
  await push('chaos');
  await push('exalted');
  undo.undo(undo.notice.value.undo);
  await Promise.resolve();
  time.advance(100);
  undo.undo(undo.notice.value.undo); // 2º clique: o do Chaos acabou de voltar para o mesmo lugar
  assert.deepEqual(sent, ['exalted']);
  time.advance(1000);
  undo.undo(undo.notice.value.undo);
  assert.deepEqual(sent, ['exalted', 'chaos']);
});

test('erro que não chegou ao motor (undelivered) não prova que o motor diz nomes', () => {
  const { locks } = lockHarness();
  locks.onMessage({ type: 'error', undelivered: 'price_source' });
  locks.backup('backup_now');
  locks.onMessage({ type: 'error', message: 'x' });
  assert.equal(locks.busy.backup, 'backup_now');
  locks.backup('backup_restore');
  assert.equal(locks.busy.backup, 'backup_now');
  locks.reset();
  locks.backup('backup_restore');
  locks.onMessage({ type: 'error', message: 'x' });
  assert.equal(locks.busy.backup, false);
});

test('travas: prazos, sessão confirmada sem pergunta, cópia sem nome e estado sem os campos', () => {
  const { time, timers, log, locks } = lockHarness();
  assert.equal(locks.newSession({ confirmed: true }), true);
  assert.equal(log.asked, 0, 'o aviso da abertura já é a escolha');
  time.advance(1000);
  locks.deleteProfile(3);
  locks.backup('backup_now', { name: 'ignorado' });
  assert.deepEqual([timers.asked, locks.restoring.value], [[8000, 8000, 60_000], null]);
  locks.onMessage({ type: 'state' });
  assert.deepEqual([locks.busy.session, locks.busy.profile], [7, 3], 'estado sem sessão nem estratégias não é resposta');
  locks.onMessage({ type: 'error', cmd: 'backup_now', backup_id: log.sent.at(-1)[1].backup_id });
  assert.equal(locks.busy.backup, false);
});

test('Desfazer: fechar o aviso esvazia a fila', () => {
  const undo = useLootUndo({ api: { command() {} }, run: () => null, onExclude() {}, newSession: () => true });
  for (const item_id of ['chaos', 'exalted']) undo.push({ text: item_id, undo: { cmd: 'loot_restore', item_id } });
  assert.equal(undo.backlog.value.length, 1);
  undo.clear();
  assert.deepEqual([undo.notice.value, undo.backlog.value], [null, []]);
});

test('"não foi drop" e "devolver": o comando certo, com o mapa escolhido', () => {
  const sent = [];
  const closed = [];
  let run = null;
  const undo = useLootUndo({ api: { command: (...args) => sent.push(args) }, run: () => run, onExclude: (item) => closed.push(item.id), newSession: () => true });
  undo.notDrop({ id: 'chaos' });
  undo.restore({ id: 'chaos' });
  assert.deepEqual([sent, closed], [[], []], 'sem mapa escolhido não manda nada');
  run = { started_at: '2026-11-30T10:00:00Z', seed: 7 };
  undo.notDrop({ id: 'chaos' });
  undo.restore({ id: 'exalted' });
  assert.deepEqual(sent, [
    ['loot_exclude', { started_at: run.started_at, seed: 7, item_id: 'chaos' }],
    ['loot_restore', { started_at: run.started_at, seed: 7, item_id: 'exalted' }],
  ]);
  assert.deepEqual([closed, undo.focus.value], [['chaos'], 'exalted']);
});
