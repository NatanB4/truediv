// What happens to a command the engine does not receive: overlay/electron/engine-mailbox.cjs. Imported by
// command_fields_test.mjs (does not run on its own).
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { checkCommand } = require('../overlay/electron/engine-commands.cjs');
const { MESSAGES, createEngineMailbox } = require('../overlay/electron/engine-mailbox.cjs');

function mailbox() {
  const state = { engine: null };
  const pipe = () => ({ lines: [], callbacks: [], stdin: null });
  const start = () => {
    const target = pipe();
    target.stdin = {
      write: (line, done) => {
        target.lines.push(JSON.parse(line));
        target.callbacks.push(done);
      },
    };
    state.engine = target;
    box.onStart();
    return target;
  };
  const stop = () => {
    state.engine = null;
    box.onEnd();
  };
  const box = createEngineMailbox({ engine: () => state.engine });
  const page = () => {
    const received = [];
    return { received, send: (_channel, message) => received.push(message), isDestroyed: () => false };
  };
  const ask = (cmd, extra, sender) => box.send(checkCommand('dashboard', cmd, extra), sender);
  return { box, start, stop, page, ask, state };
}

test('comando que muda dado com o motor parado: só quem mandou é avisado, e nada é entregue depois por conta própria', () => {
  const m = mailbox();
  const [sender, other] = [m.page(), m.page()];
  assert.equal(m.ask('session_delete', { id: 1, confirm: true }, sender), false);
  assert.deepEqual(sender.received, [{ type: 'error', message: MESSAGES.stopped, undelivered: 'session_delete' }]);
  assert.deepEqual(other.received, []);
  assert.deepEqual(m.start().lines, [], 'uma exclusão nunca é refeita sozinha no motor seguinte');
});

test('consulta com o motor parado não vira erro na tela (a dashboard pede de novo na volta)', () => {
  const m = mailbox();
  const sender = m.page();
  for (const cmd of ['history', 'sessions', 'stats', 'state']) m.ask(cmd, {}, sender);
  assert.deepEqual(sender.received, []);
});

test('A2: cópia que não chegou ao motor devolve o identificador do pedido', () => {
  const m = mailbox();
  const sender = m.page();
  const backup_id = 'f7b65064-1e42-462e-851c-6cb28a5ab007';
  assert.equal(m.ask('backup_now', { backup_id }, sender), false);
  assert.deepEqual(sender.received, [{ type: 'error', message: MESSAGES.stopped, undelivered: 'backup_now', backup_id }]);
});

test('pedido de catálogo com o motor parado: vai ao motor seguinte, um por escopo, e para depois da resposta', () => {
  const m = mailbox();
  const sender = m.page();
  m.ask('catalog', {}, sender);
  m.ask('catalog', {}, sender);
  m.ask('catalog', { scope: 'label' }, sender);
  const first = m.start();
  assert.deepEqual(first.lines, [{ cmd: 'catalog' }, { cmd: 'catalog', scope: 'label' }]);
  m.box.onMessage({ type: 'catalog', items: [] });
  m.stop(); // crashed before responding to the other command
  assert.deepEqual(m.start().lines, [{ cmd: 'catalog', scope: 'label' }]);
  m.box.onMessage({ type: 'catalog', scope: 'label', items: [] });
  m.stop();
  assert.deepEqual(m.start().lines, []);
  assert.deepEqual(sender.received, [], 'a espera do catálogo não vira erro');
});

test('escolha da sessão engolida pelo reinício planejado: avisa quem escolheu, uma vez', () => {
  const m = mailbox();
  m.start();
  const sender = m.page();
  m.ask('session_open_choice', { choice: 'new', remember: false }, sender);
  m.box.onMessage({ type: 'state', session_prompt: { id: 1 } }); // a state from before the choice does not confirm it
  m.box.onMessage({ type: 'sessions', sessions: [] });
  m.stop();
  assert.deepEqual(sender.received, [{ type: 'error', message: MESSAGES.choice, undelivered: 'session_open_choice' }]);
  assert.deepEqual(m.start().lines, [], 'a escolha não é refeita sozinha: a pergunta volta e o jogador decide');
  m.stop();
  assert.equal(sender.received.length, 1);
});

test('escolha confirmada pelo motor (state sem a pergunta): a queda seguinte não avisa nada', () => {
  const m = mailbox();
  m.start();
  const sender = m.page();
  m.ask('session_open_choice', { choice: 'continue' }, sender);
  m.box.onMessage({ type: 'state', session_prompt: null });
  m.stop();
  assert.deepEqual(sender.received, []);
});

test('escolha com o motor já de saída: avisa na hora e não repete quando ele sai', () => {
  const m = mailbox();
  const sender = m.page();
  m.ask('session_open_choice', { choice: 'new' }, sender);
  m.box.onEnd();
  assert.deepEqual(
    sender.received.map((x) => x.message),
    [MESSAGES.stopped],
  );
});

test('o pipe que quebra na escrita também conta como não entregue; janela fechada não recebe nada', () => {
  const m = mailbox();
  const target = m.start();
  const sender = m.page();
  m.ask('loot_exclude', { item_id: 'x' }, sender);
  target.callbacks[0](null);
  assert.deepEqual(sender.received, [], 'escrita normal');
  m.ask('loot_exclude', { item_id: 'x' }, sender);
  target.callbacks[1](new Error('EPIPE'));
  assert.deepEqual(
    sender.received.map((x) => x.undelivered),
    ['loot_exclude'],
  );
  m.state.engine = null;
  m.ask('loot_exclude', { item_id: 'x' }, { isDestroyed: () => true, send: () => assert.fail('janela destruída: o Electron lançaria') });
});

test('comando do processo principal diz se foi entregue', () => {
  const m = mailbox();
  assert.equal(m.box.command({ cmd: 'support_bundle', path: 'C:/x.zip' }), false);
  const target = m.start();
  assert.equal(m.box.command({ cmd: 'quit' }), true);
  assert.deepEqual(target.lines, [{ cmd: 'quit' }]);
});

test('a escolha que o pipe perdeu avisa uma vez só, venha primeiro a saída do motor ou o erro do pipe', () => {
  for (const order of [['fim', 'pipe'], ['pipe', 'fim'], ['fim', 'pipe', 'pipe']]) {
    const m = mailbox();
    const target = m.start();
    const sender = m.page();
    m.ask('session_open_choice', { choice: 'new' }, sender);
    for (const step of order) step === 'fim' ? m.stop() : target.callbacks[0](new Error('EPIPE'));
    assert.equal(sender.received.length, 1, order.join());
  }
});

test('duas escolhas seguidas: o erro de pipe da primeira não apaga a espera da segunda', () => {
  const m = mailbox();
  const target = m.start();
  const [first, second] = [m.page(), m.page()];
  m.ask('session_open_choice', { choice: 'new' }, first);
  m.ask('session_open_choice', { choice: 'continue' }, second);
  target.callbacks[0](new Error('EPIPE'));
  m.stop();
  assert.deepEqual(
    [first, second].map((page) => page.received.map((x) => x.message)),
    [[MESSAGES.stopped], [MESSAGES.choice]],
  );
});

test('mudança que entrou no pipe de um motor que saiu sem falar mais nada: avisa que pode não ter sido feita', () => {
  const m = mailbox();
  m.start();
  const sender = m.page();
  m.ask('session_delete', { id: 1 }, sender);
  m.ask('history', {}, sender);
  m.ask('loot_exclude', { item_id: 'x' }, sender);
  m.stop();
  assert.deepEqual(
    sender.received.map((x) => [x.undelivered, x.message]),
    [
      ['session_delete', MESSAGES.unsure],
      ['loot_exclude', MESSAGES.unsure],
    ],
    'só o que muda dado',
  );
  m.start();
  m.stop();
  assert.equal(sender.received.length, 2, 'uma vez');
});

test('motor que falou depois da mudança: vale como recebida; a seguinte, sem resposta, é avisada', () => {
  const m = mailbox();
  m.start();
  const sender = m.page();
  m.ask('session_delete', { id: 1 }, sender);
  m.box.onMessage({ type: 'notice', message: 'Sessão excluída.' });
  m.stop();
  assert.deepEqual(sender.received, []);
  m.start();
  m.ask('loot_exclude', { item_id: 'x' }, sender);
  m.box.onMessage({ type: 'state' });
  m.ask('loot_restore', { item_id: 'x' }, sender);
  m.stop();
  assert.deepEqual(
    sender.received.map((x) => x.undelivered),
    ['loot_restore'],
  );
});
