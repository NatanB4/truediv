// Mensagens do supervisor para as janelas, com o último engine_status guardado (A1 da revisão de janelas): a janela aberta depois da
// queda pede o estado ao carregar e recebe o que perdeu. Sem Electron aqui: as janelas e o relógio são injetados.
function createEngineRelay({ windows, now = Date.now }) {
  let last = null; // { message, at }: só o mais novo; um motor que voltou ('running') apaga a queda anterior

  const alive = (target) => Boolean(target && !target.isDestroyed());

  // A contagem até a próxima tentativa é relativa ao envio: quem recebe depois recebe o que falta.
  function current() {
    if (!last) return null;
    const { message, at } = last;
    if (!Number.isFinite(message.restart_in)) return message;
    const left = message.restart_in - Math.max(0, now() - at) / 1000;
    return { ...message, restart_in: Math.max(0, Math.ceil(left)) };
  }

  return {
    send(message) {
      if (message.type === 'engine_status') last = { message, at: now() };
      for (const target of windows()) if (alive(target)) target.webContents.send('engine', message);
    },
    // Resposta a quem pediu o estado (`webContents` da página), antes de o motor responder.
    replay(sender) {
      const message = current();
      if (message && !sender.isDestroyed?.()) sender.send('engine', message);
    },
  };
}

module.exports = { createEngineRelay };
