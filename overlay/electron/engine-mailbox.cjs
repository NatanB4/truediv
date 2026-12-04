const { t } = require('./i18n.cjs');
// O que as janelas mandam ao motor, quando ele não está lá para receber (parado, subindo ou trocando o Client.txt):
// - comando que muda dado e não pôde ser escrito: quem mandou recebe um aviso, uma vez;
// - comando que muda dado, escrito num motor que saiu sem falar mais nada: avisa que pode não ter sido feito. O protocolo não
//   confirma comando: se o motor falou qualquer coisa depois, vale como recebido, e aí um que se perdeu não é avisado;
// - escolha da sessão: vale só depois que o motor manda um `state` sem a pergunta. Se ele sair antes, avisa;
// - pedido de catálogo: fica guardado até a resposta e vai de novo ao motor seguinte (senão a tela carregaria para sempre).
// Sem Electron aqui: `engine` devolve o processo que aceita comandos agora, ou null.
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
  const catalogs = new Map(); // escopo -> linha do pedido ainda sem resposta
  let choice = null; // { sender, cmd }: quem escolheu a sessão e ainda não teve confirmação
  let unheard = []; // { sender, cmd }: mudanças escritas depois da última linha do motor

  const scopeOf = (message) => (message.scope === 'label' ? 'label' : 'default');

  // `undelivered`: o comando que não chegou, para a tela poder voltar o que mostrou. Um aviso só por comando.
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
    // O motor pode morrer entre a conferência e a escrita: o erro do pipe também conta como não entregue.
    target.stdin.write(line, (error) => error && onLost());
    return true;
  }

  return {
    // Comando já conferido (engine-commands.cjs) de uma página (`sender`: o webContents dela). Devolve se foi entregue.
    send({ message, line, changes }, sender) {
      const { cmd, backup_id, cell_request_id } = message;
      const sent = {
        sender,
        cmd,
        reply: { ...(backup_id && { backup_id }), ...(cell_request_id && { cell_request_id }) },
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
    // Comando do próprio processo principal (sair, salvar o relatório). Devolve se foi entregue.
    command: (message) => deliver(`${JSON.stringify(message)}\n`),
    // Cada mensagem que o motor manda.
    onMessage(message) {
      unheard = [];
      if (message.type === 'catalog') catalogs.delete(scopeOf(message));
      if (message.type === 'state' && !message.session_prompt) choice = null;
    },
    // Motor novo no ar.
    onStart() {
      for (const line of catalogs.values()) deliver(line);
    },
    // Fim de um motor (queda, reinício planejado ou banco restaurado).
    onEnd() {
      for (const sent of unheard.splice(0)) warn(sent, MESSAGES.unsure);
      const chosen = choice;
      choice = null;
      if (chosen) warn(chosen, MESSAGES.choice);
    },
  };
}

module.exports = { MESSAGES, createEngineMailbox };
