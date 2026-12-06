// Exercise the overlay's command, mailbox, supervisor and relay with a headless dashboard IPC endpoint.
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const { checkCommand } = require('../overlay/electron/engine-commands.cjs');
const { createEngineMailbox } = require('../overlay/electron/engine-mailbox.cjs');
const { createEngineRelay } = require('../overlay/electron/engine-relay.cjs');
const { createEngineSupervisor } = require('../overlay/electron/engine-supervisor.cjs');

const [command, script, folder, base] = process.argv.slice(2);
const input = createInterface({ input: process.stdin });
const log = (line) => process.stderr.write(`${line}\n`);
const sender = { send: (_channel, message) => process.stdout.write(`${JSON.stringify(message)}\n`) };
const relay = createEngineRelay({ windows: () => [{ isDestroyed: () => false, webContents: sender }] });
const mailbox = createEngineMailbox({ engine: () => supervisor.accepting(), log });
const supervisor = createEngineSupervisor({
  launch: () => ({ command, args: ['-u', script, folder, base], cwd: folder }),
  spawn: (exe, args, options) => spawn(exe, args, { ...options, windowsHide: true }),
  send: relay.send,
  log,
  onLine: (line) => {
    const message = JSON.parse(line);
    mailbox.onMessage(message);
    relay.send(message);
  },
  onStart: mailbox.onStart,
  onEnd: mailbox.onEnd,
});

supervisor.start();
const child = supervisor.current();
child.once('close', (code) => {
  supervisor.quit();
  input.close();
  process.stdin.destroy();
  process.exitCode = code ?? 1;
});
input.on('line', (line) => {
  const { cmd, ...fields } = JSON.parse(line);
  const checked = checkCommand('dashboard', cmd, fields);
  if (!checked.ok || !mailbox.send(checked, sender)) throw new Error(`Dashboard command failed: ${cmd}`);
});
input.on('close', () => {
  supervisor.quit();
  if (child.exitCode !== null || child.signalCode !== null) return;
  mailbox.command({ cmd: 'quit' });
  child.stdin.end();
  const deadline = setTimeout(() => child.kill(), 5000);
  child.once('close', () => clearTimeout(deadline));
});
