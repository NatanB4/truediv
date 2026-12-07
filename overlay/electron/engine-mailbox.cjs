const { t } = require('./i18n.cjs');
// What windows send to the engine when it is unavailable (stopped, starting, or switching Client.txt):
// - a command that changes data and could not be written: the sender receives one notice;
// - a command that changes data, written to an engine that exited without saying anything else: warn it might not have run. The protocol
//   does not acknowledge commands: any subsequent message counts as receipt, so a lost command then gets no notice;
// - session selection: only takes effect after the engine sends a `state` without the prompt. If it exits first, warn the sender;
// - catalog request: keep until the response and resend to the next engine (otherwise the screen would load forever).
// No Electron here: `engine` returns the process that accepts commands now, or null.
const CHOICE = 'session_open_choice';

const MESSAGES = {
  get stopped() {
    return t('electron.engineMailbox.engineDidnTReceiveBecauseStopped');
  },
  get unsure() {
    return t('electron.engineMailbox.engineClosedJustAfterReceivingMay');
  },
  get choice() {
    return t('electron.engineMailbox.engineRestartedBeforeConfirmingSessionChoice');
  },
};

function createEngineMailbox({ engine, log = () => {} }) {
  const catalogs = new Map(); // scope -> request line still awaiting a response
  let choice = null; // { sender, cmd }: who selected the session and has yet to receive confirmation
  let unheard = []; // { sender, cmd }: changes written since the engine's last line

  const scopeOf = (message) => (message.scope === 'label' ? 'label' : 'default');

  // `undelivered`: the command that never arrived, so the page can revert what it showed. One notice per command.
  function warn(sent, message) {
    if (sent.told) return;
    sent.told = true;
    log(`comando não entregue ao motor: ${sent.cmd}`);
    if (sent.sender && !sent.sender.isDestroyed?.()) {
      sent.sender.send('engine', { type: 'error', message, undelivered: sent.cmd, ...sent.reply });
    }
  }

  function deliver(line, onLost = () => {}) {
    const target = engine();
    if (!target) return false;
    // The engine can die between the check and the write: a pipe error also counts as undelivered.
    target.stdin.write(line, (error) => error && onLost());
    return true;
  }

  return {
    // Command from a page, already validated (engine-commands.cjs). `sender` is its webContents. Returns whether it was delivered.
    send({ message, line, changes }, sender) {
      const { cmd, backup_id, cell_request_id, profile_request_id, price_request_id } = message;
      const sent = {
        sender,
        cmd,
        reply: {
          ...(backup_id && { backup_id }),
          ...(cell_request_id && { cell_request_id }),
          ...(profile_request_id && { profile_request_id }),
          ...(price_request_id && { price_request_id }),
        },
      };
      if (cmd === 'catalog') catalogs.set(scopeOf(message), line);
      const lost = () => {
        if (choice === sent) choice = null;
        if (changes) warn(sent, MESSAGES.stopped);
      };
      if (cmd === CHOICE) choice = sent;
      else if (changes) unheard.push(sent);
      const delivered = deliver(line, lost);
      if (!delivered) lost();
      return delivered;
    },
    // Command from the main process itself (quit, save the report). Returns whether it was delivered.
    command: (message) => deliver(`${JSON.stringify(message)}\n`),
    // Each message the engine sends.
    onMessage(message) {
      unheard = [];
      if (message.type === 'catalog') catalogs.delete(scopeOf(message));
      if (message.type === 'state' && !message.session_prompt) choice = null;
    },
    // A new engine is running.
    onStart() {
      for (const line of catalogs.values()) deliver(line);
    },
    // End of an engine process (crash, planned restart, or database restored).
    onEnd() {
      for (const sent of unheard.splice(0)) warn(sent, MESSAGES.unsure);
      const chosen = choice;
      choice = null;
      if (chosen) warn(chosen, MESSAGES.choice);
    },
  };
}

module.exports = { MESSAGES, createEngineMailbox };
