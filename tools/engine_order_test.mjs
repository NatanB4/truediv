// Real supervisor: a single engine that never goes silent, and out-of-order messages (before and after exit).
// Run: node --test tools/engine_order_test.mjs
import assert from 'node:assert/strict';
import { spawn as realSpawn } from 'node:child_process';
import fs from 'node:fs';
import { test } from 'node:test';
import {
  DB_MESSAGE,
  screen,
  supervised,
  giveUp,
  neverStarts,
  crashes,
  DB_BUSY_EXIT,
  DB_PROBLEM_EXIT,
  MAX_FAILURES,
  MESSAGES,
  createEngineSupervisor,
} from './engine_exit_kit.mjs';
import { ADVICE, LABELS, engineDown } from '../overlay/src/engineTexts.js';

// ---------- Supervisor: a single engine that never goes silent ----------

test("erro do processo depois do 'spawn', com ele vivo: não sobe outro, e o state dele continua chegando", async () => {
  const h = supervised();
  h.last().emit('spawn');
  h.last().emit('error', Object.assign(new Error('kill EPERM'), { code: 'EPERM' }));
  assert.equal(h.procs.length, 1);
  assert.equal(h.clock.fn, null, 'nenhum reinício marcado');
  assert.equal(h.supervisor.current(), h.last());
  await h.last().say({ type: 'state' });
  assert.equal(screen(h.sent).kind, 'running');
  assert.ok(h.logs.some((line) => line.includes('EPERM')));
  h.last().die(1); // now it does
  assert.equal(screen(h.sent).kind, 'stopped');
  h.run();
  assert.equal(h.procs.length, 2);
});

test('kill negado na troca do Client.txt: continua um motor só, falando', async () => {
  const h = supervised();
  const proc = h.last();
  proc.emit('spawn');
  proc.kill = () => proc.emit('error', Object.assign(new Error('kill EPERM'), { code: 'EPERM' }));
  h.supervisor.restart();
  assert.equal(h.procs.length, 1);
  assert.equal(h.clock.fn, null);
  await proc.say({ type: 'state' });
  assert.equal(screen(h.sent).kind, 'running');
  proc.die(1);
  assert.equal(screen(h.sent).kind, 'stopped', 'a queda seguinte é queda, não a troca pedida antes');
});

test('restart diz se o motor vai mesmo ser trocado: kill negado devolve false e o antigo volta a aceitar comandos', () => {
  const h = supervised();
  const proc = h.last();
  proc.emit('spawn');
  assert.equal(h.supervisor.accepting(), proc);
  proc.kill = () => proc.emit('error', Object.assign(new Error('kill EPERM'), { code: 'EPERM' }));
  assert.equal(h.supervisor.restart(), false);
  assert.equal(h.supervisor.accepting(), proc);
  proc.kill = () => {}; // accepted: exit comes later
  assert.equal(h.supervisor.restart(), true);
  assert.equal(h.supervisor.accepting(), null, 'de saída: um comando mandado agora se perderia');
  proc.die(null);
  assert.equal(h.supervisor.accepting(), null);
  h.run();
  assert.equal(h.supervisor.accepting(), h.last());
  h.last().kill = () => h.last().die(null); // exit comes immediately
  assert.equal(h.supervisor.restart(), true);
});

test('restart sem motor sobe outro na hora e diz que sim; pipe fechado não aceita comando', () => {
  const h = supervised();
  giveUp(h, neverStarts);
  assert.equal(h.supervisor.accepting(), null);
  assert.equal(h.supervisor.restart(), true);
  h.last().stdin.writable = false;
  assert.equal(h.supervisor.accepting(), null);
});

test('spawn que lança na hora (exe bloqueado pelo antivírus no Windows): conta como não subiu, sem derrubar o app', () => {
  const h = supervised({
    spawn: () => {
      throw Object.assign(new Error('spawn UNKNOWN'), { code: 'UNKNOWN' });
    },
  });
  for (let i = 1; i < MAX_FAILURES; i += 1) h.run();
  assert.equal(h.statuses().at(-1).reason, 'start');
  assert.equal(screen(h.sent).engine.gaveUp, true);
  assert.ok(h.logs.some((line) => line.includes('UNKNOWN')));
});

test('comando escrito num motor que acabou de morrer (EPIPE) não derruba o app', () => {
  const h = supervised();
  h.last().emit('spawn');
  h.last().stdin.emit('error', Object.assign(new Error('write EPIPE'), { code: 'EPIPE' }));
  assert.ok(h.logs.some((line) => line.includes('EPIPE')));
});

test('cada engine_status tem seq maior que o anterior, e cada parada diz o motivo dela', () => {
  for (const [fail, reason] of [
    [crashes, 'crash'],
    [neverStarts, 'start'],
  ]) {
    const h = supervised();
    giveUp(h, fail);
    const seqs = h.statuses().map((m) => m.seq);
    assert.deepEqual(
      seqs,
      seqs.map((_, i) => i + 1),
    );
    const reasons = h
      .statuses()
      .filter((m) => m.status === 'stopped')
      .map((m) => m.reason);
    assert.deepEqual(reasons, Array(MAX_FAILURES).fill(reason));
  }
});

test('db_problem atrasado só vale para a saída 76 e nunca depois de fechar o app', async () => {
  const other = supervised();
  other.last().emit('spawn');
  other.last().die(1);
  const before = other.statuses().length;
  await other.last().say({ type: 'db_problem', message: DB_MESSAGE });
  assert.equal(other.statuses().length, before, 'saída 1: o reinício segue como estava');
  const closing = supervised();
  closing.last().emit('spawn');
  closing.supervisor.quit();
  closing.last().die(DB_PROBLEM_EXIT);
  await closing.last().say({ type: 'db_problem', message: DB_MESSAGE });
  assert.equal(closing.statuses().length, 1);
});

test('restart com a pasta de dados falhando: o db_problem atrasado do motor anterior não fala por esta tentativa', async () => {
  const h = supervised({
    launch: (tries) => {
      if (tries > 0) throw Object.assign(new Error('EPERM'), { code: 'EPERM' });
      return { command: 'motor', args: [], cwd: '.' };
    },
  });
  const old = h.last();
  old.emit('spawn');
  old.die(DB_PROBLEM_EXIT);
  h.supervisor.restart();
  const before = h.statuses().length;
  await old.say({ type: 'db_problem', message: DB_MESSAGE });
  assert.equal(h.statuses().length, before);
  assert.equal(h.statuses().at(-1).reason, 'start');
});

// ---------- Message order ----------

test('state atrasado do motor morto não vai para as janelas; as outras linhas dele vão', async () => {
  const h = supervised();
  h.last().emit('spawn');
  await h.last().say({ type: 'state', n: 1 });
  h.last().die(1);
  await h.last().say({ type: 'state', n: 2 });
  await h.last().say({ type: 'backup_restored', message: 'ok' });
  assert.deepEqual(
    h.sent.filter((m) => m.type === 'state').map((m) => m.n),
    [1],
  );
  assert.equal(h.sent.filter((m) => m.type === 'backup_restored').length, 1);
  assert.equal(screen(h.sent).kind, 'stopped');
});

test('state atrasado do motor antigo não chega nem com o novo já rodando', async () => {
  const h = supervised();
  const old = h.last();
  old.emit('spawn');
  old.die(1);
  h.run();
  h.last().emit('spawn');
  await old.say({ type: 'state', n: 'velho' });
  await h.last().say({ type: 'state', n: 'novo' });
  assert.deepEqual(
    h.sent.filter((m) => m.type === 'state').map((m) => m.n),
    ['novo'],
  );
  assert.equal(screen(h.sent).problem, null);
});

test('na tela: um state depois da saída não vira "rodando"; só o engine_status do motor novo', () => {
  const stopped = { type: 'engine_status', seq: 2, status: 'stopped', code: 1, restart_in: null, reason: 'crash', message: 'x' };
  assert.equal(screen([{ type: 'state' }]).engine.status, 'running', 'sem aviso nenhum, o state basta');
  assert.equal(screen([{ type: 'state' }, stopped, { type: 'state' }]).kind, 'stopped');
  assert.equal(screen([{ type: 'state' }, stopped, { type: 'state' }]).engine.gaveUp, true, 'o Tentar de novo não some');
  assert.equal(screen([stopped, { type: 'engine_status', seq: 3, status: 'running' }, { type: 'state' }]).kind, 'running');
});

test('na tela: um engine_status mais velho que o atual não sobrepõe o motor que voltou', () => {
  const old = { type: 'engine_status', seq: 2, status: 'stopped', code: 1, restart_in: null, message: 'x' };
  const back = { type: 'engine_status', seq: 3, status: 'running' };
  assert.equal(screen([old, back]).problem, null);
  assert.equal(screen([back, old]).problem, null);
  assert.equal(screen([back, old, { type: 'state' }]).recovered, 0);
  assert.equal(screen([back, { ...old, seq: 4 }]).kind, 'stopped', 'a queda nova vale');
});

test('db_problem que chega depois da saída 76 troca a mensagem padrão pela do motor, sem subir outro', async () => {
  const h = supervised();
  h.last().emit('spawn');
  h.last().die(DB_PROBLEM_EXIT);
  assert.equal(screen(h.sent).text, MESSAGES.database);
  await h.last().say({ type: 'db_problem', message: DB_MESSAGE });
  assert.equal(screen(h.sent).text, DB_MESSAGE);
  assert.equal(h.procs.length, 1);
  assert.equal(h.clock.fn, null);
});

test('db_problem atrasado de um motor antigo não vira a mensagem do novo', async () => {
  const h = supervised();
  const old = h.last();
  old.emit('spawn');
  old.die(DB_PROBLEM_EXIT);
  h.supervisor.restart(); // Client.txt switched
  h.last().emit('spawn');
  await old.say({ type: 'db_problem', message: 'velha' });
  assert.equal(screen(h.sent).problem, null);
  h.last().die(DB_PROBLEM_EXIT);
  assert.equal(screen(h.sent).text, MESSAGES.database);
});

test('processo de verdade que escreve o db_problem e sai com 76 na mesma hora: fica a mensagem do motor', async () => {
  const sent = [];
  const code = `process.stdout.write(${JSON.stringify(`${JSON.stringify({ type: 'db_problem', message: DB_MESSAGE })}\n`)}); process.exitCode = ${DB_PROBLEM_EXIT};`;
  await new Promise((resolve) => {
    createEngineSupervisor({
      launch: () => ({ command: process.execPath, args: ['-e', code], cwd: process.cwd(), env: process.env }),
      spawn: (...args) => realSpawn(...args).on('close', () => setTimeout(resolve, 50)),
      send: (message) => sent.push(message),
      log: () => {},
      onLine: () => {},
    }).start();
  });
  assert.equal(screen(sent).text, DB_MESSAGE);
});

// ---------- Database busy with another program (exit 77): unavailable for now, never a reason to give up ----------

const busy = (h) => {
  h.last().emit('spawn');
  h.last().die(DB_BUSY_EXIT);
};
const stops = (h) => h.statuses().filter((m) => m.status === 'stopped');

test('banco ocupado: espera sem desistir, de 3 s a 15 s entre tentativas, um motor por vez', () => {
  const h = supervised();
  const delays = [];
  for (let i = 0; i < MAX_FAILURES * 10; i += 1) {
    busy(h);
    delays.push(h.clock.delay);
    assert.equal(typeof h.clock.fn, 'function', 'sempre há uma próxima tentativa');
    assert.equal(h.procs.length, i + 1);
    h.run();
  }
  assert.deepEqual(delays.slice(0, 5), [3000, 6000, 12000, 15000, 15000]);
  assert.ok(delays.slice(3).every((ms) => ms === 15000));
  assert.deepEqual(
    stops(h).map((m) => [m.restart_in, m.reason, m.code]),
    delays.map((ms) => [ms / 1000, 'busy', DB_BUSY_EXIT]),
  );
});

test('banco ocupado: a tela diz a verdade o tempo todo, sem botão nem reinstalar, e não pisca "rodando" a cada tentativa', () => {
  const h = supervised();
  const check = () => {
    const { text, engine, kind, recovered, prompt } = screen(h.sent);
    assert.equal(kind, 'stopped');
    assert.equal(text, MESSAGES.busy);
    assert.equal(engineDown(engine), false);
    assert.equal(recovered, 0);
    assert.equal(prompt.retry, null);
    assert.ok(prompt.text.startsWith(MESSAGES.busy), prompt.text);
    assert.doesNotMatch(text + prompt.text, /reinstal|reinici|corromp|feche|antiv[ií]rus/i);
    for (const part of [...Object.values(ADVICE), LABELS.retry, LABELS.leave]) assert.ok(!(text + prompt.text).includes(part), part);
  };
  busy(h);
  for (let i = 0; i < 8; i += 1) {
    check(); // waiting
    h.run();
    h.last().emit('spawn');
    check(); // retrying
    h.last().die(DB_BUSY_EXIT);
  }
  assert.equal(h.sent.filter((m) => m.type === 'log').length, 1, 'um aviso só no rodapé');
  assert.equal(h.logs.length, 1, 'uma linha só no engine.log');
  assert.ok(h.logs[0].includes(String(DB_BUSY_EXIT)));
});

test('banco liberado: volta sozinho no primeiro state, uma vez só, com o "rodando" antes dele', async () => {
  const h = supervised();
  for (let i = 0; i < MAX_FAILURES * 2; i += 1) {
    busy(h);
    h.run();
  }
  h.last().emit('spawn');
  const from = h.sent.length;
  await h.last().say({ type: 'log', message: 'cita "state"' }); // only state proves that the database opened
  assert.equal(screen(h.sent).kind, 'stopped');
  await h.last().say({ type: 'state' });
  await h.last().say({ type: 'state' });
  assert.deepEqual(
    h.sent.slice(from).map((m) => m.status ?? m.type),
    ['log', 'running', 'state', 'state'],
  );
  const { kind, engine, recovered } = screen(h.sent);
  assert.equal(kind, 'running');
  assert.equal(engine.ready, true);
  assert.equal(recovered, 1);
  assert.equal(h.supervisor.accepting(), h.last());
});

test('depois de liberado, o "rodando" volta a valer no spawn: a troca do Client.txt não fica muda', async () => {
  const h = supervised();
  busy(h);
  h.run();
  h.last().emit('spawn');
  await h.last().say({ type: 'state' });
  h.supervisor.restart();
  h.last().die(null);
  h.run();
  const from = h.statuses().length;
  h.last().emit('spawn');
  assert.deepEqual(
    h
      .statuses()
      .slice(from)
      .map((m) => m.status),
    ['running'],
  );
});

test('trava que volta logo depois de abrir não vira laço apertado; motor estável zera a espera', async () => {
  const h = supervised();
  for (const expected of [3000, 6000, 12000, 15000, 15000]) {
    h.last().emit('spawn');
    await h.last().say({ type: 'state' });
    h.last().die(DB_BUSY_EXIT);
    assert.equal(h.clock.delay, expected);
    h.run();
  }
  h.last().emit('spawn');
  await h.last().say({ type: 'state' });
  h.clock.now += 60_000;
  h.last().die(DB_BUSY_EXIT);
  assert.equal(h.clock.delay, 3000);
});

test('esperar não conta como queda nem perdoa as quedas: a 5ª queda de verdade ainda desiste', () => {
  const h = supervised();
  for (let i = 1; i < MAX_FAILURES; i += 1) {
    crashes(h.last());
    h.run();
    busy(h);
    h.run();
  }
  assert.equal(screen(h.sent).engine.gaveUp, false);
  crashes(h.last());
  assert.equal(h.clock.fn, null);
  assert.equal(screen(h.sent).engine.gaveUp, true);
  assert.equal(h.statuses().at(-1).reason, 'crash');
});

test('espera depois de uma queda comum: recomeça dos 3 s e avisa de novo; a queda no meio da espera aparece como queda', () => {
  const h = supervised();
  busy(h);
  h.run();
  busy(h);
  h.run();
  crashes(h.last());
  assert.equal(screen(h.sent).text, MESSAGES.restarting);
  h.run();
  busy(h);
  assert.equal(h.clock.delay, 3000);
  assert.equal(h.sent.filter((m) => m.type === 'log' && m.message === MESSAGES.busy).length, 2);
});

test('motor que rodou bem e perdeu o banco zera as quedas de antes', () => {
  const h = supervised();
  for (let i = 1; i < MAX_FAILURES; i += 1) {
    crashes(h.last());
    h.run();
  }
  h.last().emit('spawn');
  h.clock.now += 60_000;
  h.last().die(DB_BUSY_EXIT);
  h.run();
  crashes(h.last());
  assert.equal(screen(h.sent).engine.gaveUp, false);
});

test('fechar o app no meio da espera ou da tentativa não sobe motor nem fala com a tela', () => {
  const h = supervised();
  busy(h);
  h.supervisor.quit();
  assert.equal(h.clock.fn, null);
  const closing = supervised();
  closing.last().emit('spawn');
  closing.supervisor.quit();
  const before = closing.sent.length;
  closing.last().die(DB_BUSY_EXIT);
  assert.equal(closing.sent.length, before);
  assert.equal(closing.clock.fn, null);
});

test('banco corrompido continua parando de vez, mesmo depois de uma espera', async () => {
  const h = supervised();
  busy(h);
  h.run();
  h.last().emit('spawn');
  await h.last().say({ type: 'db_problem', message: DB_MESSAGE });
  h.last().die(DB_PROBLEM_EXIT);
  assert.equal(h.clock.fn, null);
  assert.equal(screen(h.sent).text, DB_MESSAGE);
  assert.equal(screen(h.sent).engine.dbProblem, true);
});

test('corrompido depois de uma espera: o motor que o jogador pede em seguida volta a dizer "rodando" no spawn', () => {
  const h = supervised();
  busy(h);
  h.run();
  h.last().emit('spawn');
  h.last().die(DB_PROBLEM_EXIT);
  h.supervisor.restart();
  const from = h.statuses().length;
  h.last().emit('spawn');
  assert.deepEqual(
    h
      .statuses()
      .slice(from)
      .map((m) => m.status),
    ['running'],
  );
});

test('state atrasado do motor que saiu pela espera não diz que o banco abriu, nem esperando nem já tentando', async () => {
  const h = supervised();
  const old = h.last();
  busy(h);
  const from = h.sent.length;
  await old.say({ type: 'state' });
  h.run();
  h.last().emit('spawn');
  await old.say({ type: 'state' });
  assert.deepEqual(h.sent.slice(from), []);
  assert.equal(screen(h.sent).text, MESSAGES.busy);
  h.last().die(DB_BUSY_EXIT);
  assert.equal(h.logs.length, 1, 'a espera é a mesma: não avisa de novo');
});

test('o código da espera é o mesmo no motor e no supervisor', () => {
  const source = fs.readFileSync(new URL('../truediv/db_busy.py', import.meta.url), 'utf8');
  assert.equal(Number(/^DB_BUSY_EXIT = (\d+)/m.exec(source)[1]), DB_BUSY_EXIT);
});
