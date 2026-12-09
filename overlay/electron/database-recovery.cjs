const { t } = require('./i18n.cjs');

const ACTIONS = {
  restore: ['dashboard.recovery.restoreLatest', 'dashboard.recovery.confirmRestore'],
  'new-db': ['dashboard.recovery.startEmpty', 'dashboard.recovery.confirmEmpty'],
};
const FAILURE_REASONS = new Set([
  'engine.recovery.healthy',
  'engine.recovery.engine_open',
  'engine.recovery.busy',
  'engine.recovery.disk_full',
  'engine.recovery.no_copy',
]);

function failureReason(stdout, action) {
  try {
    const reply = JSON.parse(stdout);
    const expected = action === 'restore' ? 'db_restore' : 'db_new';
    if (reply?.type === expected && reply.ok === false && FAILURE_REASONS.has(reply.code)) return reply.code;
  } catch {
    // A process that times out or fails to start might not return a reply.
  }
  return null;
}

function createDatabaseRecovery({ supervisor, launch, run, dialog, window, quitting, log }) {
  let busy = false;
  const refused = { status: 'refused' };

  async function recover(action) {
    if (busy || quitting() || typeof action !== 'string' || !Object.hasOwn(ACTIONS, action)) return refused;
    const problem = supervisor.recoveryProblem();
    if (!problem || problem.kind === 'backup_integrity' || (action === 'restore' && !problem.backups?.length)) return refused;
    const parent = window();
    if (!parent || parent.isDestroyed()) return refused;
    busy = true;
    const [label, detail] = ACTIONS[action];
    try {
      const { response } = await dialog.showMessageBox(parent, {
        type: 'warning',
        message: t(label),
        detail: t(detail),
        buttons: [t('dashboard.backupsSection.cancel'), t(label)],
        defaultId: 0,
        cancelId: 0,
        noLink: true,
      });
      if (response !== 1 || quitting() || supervisor.recoveryProblem() !== problem) return { status: 'cancelled' };
      const { command, args, cwd } = launch(action);
      const result = await new Promise((resolve) => {
        run(command, args, { cwd, windowsHide: true, timeout: 600_000, maxBuffer: 65536 }, (error, stdout) => resolve({ error, stdout }));
      });
      if (result.error) {
        log(`Falha ao recuperar o banco: ${result.error.code ?? result.error.name}`);
        return { status: 'failed', reason: failureReason(result.stdout, action) };
      }
      supervisor.restart();
      return { status: 'done' };
    } catch (error) {
      log(`Falha ao recuperar o banco: ${error.code ?? error.name}`);
      return { status: 'failed' };
    } finally {
      busy = false;
    }
  }

  return { busy: () => busy, recover };
}

module.exports = { createDatabaseRecovery };
