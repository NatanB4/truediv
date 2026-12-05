const path = require('node:path');
const { writeFileAtomic } = require('./atomic-file.cjs');
const { MESSAGES: MAILBOX_MESSAGES } = require('./engine-mailbox.cjs');
const { t } = require('./i18n.cjs');

function registerSaveDialogs({ ipc, app, dialog, getDashboard, mailbox, send, logEngine }) {
  const saveDialogs = new Set();
  async function saveWithDialog(channel, fileName, options, save) {
    if (saveDialogs.has(channel)) return { ok: false, message: t('electron.main.saveDialogAlreadyOpenCompleteCancel') };
    saveDialogs.add(channel);
    let errorMessage = t('electron.main.couldAccessDocumentsFolderCheckAvailable');
    try {
      const defaultPath = path.join(app.getPath('documents'), fileName);
      errorMessage = t('electron.main.couldOpenSaveDialogTry');
      const result = await dialog.showSaveDialog(getDashboard(), { ...options, defaultPath });
      if (result.canceled || !result.filePath) return { ok: null };
      errorMessage = t('electron.main.couldSaveFileChooseAnotherFolder');
      return save(result.filePath);
    } catch (error) {
      logEngine(`${channel}: ${error?.stack ?? error}`);
      return { ok: false, message: errorMessage };
    } finally {
      saveDialogs.delete(channel);
    }
  }

  // Problem report (W4): only the dashboard requests it; the user chooses where to save it and the engine writes
  // the .zip there (the path never comes from the page). Nothing is sent.
  ipc.handle('save-support-bundle', () => {
    const day = new Date().toISOString().slice(0, 10);
    return saveWithDialog(
      'save-support-bundle',
      `truediv-relatorio-${day}.zip`,
      { title: t('electron.main.saveProblemReport'), filters: [{ name: 'Zip', extensions: ['zip'] }] },
      (filePath) => {
        const target = filePath.toLowerCase().endsWith('.zip') ? filePath : `${filePath}.zip`;
        if (mailbox.command({ cmd: 'support_bundle', path: target })) return { ok: true };
        send('engine', { type: 'error', message: MAILBOX_MESSAGES.stopped, undelivered: 'support_bundle' });
        return { ok: false, message: MAILBOX_MESSAGES.stopped };
      },
    );
  });
  // Session receipt CSV: only the dashboard requests it, the user chooses where to save it, and only text is written.
  const CSV_MAX_CHARS = 5_000_000;
  ipc.handle('save-csv', async (_event, name, text) => {
    if (typeof text !== 'string' || text.length > CSV_MAX_CHARS) return { ok: false, message: t('electron.main.fileTooLargeExport') };
    const safe = String(name || 'truediv.csv')
      .replace(/[^A-Za-z0-9_.-]+/g, '-')
      .replace(/^\.+/, '')
      .slice(0, 60);
    const fileName = safe.toLowerCase().endsWith('.csv') ? safe : `${safe}.csv`;
    return saveWithDialog(
      'save-csv',
      fileName,
      { title: t('electron.main.exportSessionMaps'), filters: [{ name: 'CSV', extensions: ['csv'] }] },
      (filePath) => {
        writeFileAtomic(filePath, text);
        return { ok: true, message: t('electron.main.saved', { value1: path.basename(filePath) }) };
      },
    );
  });
}

module.exports = { registerSaveDialogs };
