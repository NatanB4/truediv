const RENDERER_TIMEOUT_MS = 2_000;
const CHOICES = ['quit', 'minimize', 'cancel'];

function createDashboardClose({ dialog, quit, log }) {
  let pending = null;

  function reset() {
    if (!pending) return;
    const request = pending;
    pending = null;
    clearTimeout(request.timer);
    request.native?.abort();
  }

  function complete(request, choice, native = false) {
    if (pending !== request) return;
    reset();
    if (choice === 'minimize') request.window.minimize();
    if (choice === 'quit') quit(native ? request.window : null);
  }

  async function fallback() {
    const request = pending;
    if (!request || request.native) return;
    clearTimeout(request.timer);
    request.native = new AbortController();
    try {
      request.window.webContents.send('dashboard-close-requested', false);
      const { response } = await dialog.showMessageBox(request.window, {
        type: 'none',
        title: 'TrueDiv',
        message: 'Fechar ou minimizar o TrueDiv?',
        detail: 'Fechar encerra o TrueDiv. Minimizar mantém o acompanhamento ativo.',
        buttons: ['Fechar', 'Minimizar', 'Cancelar'],
        defaultId: 1,
        cancelId: 2,
        noLink: true,
        signal: request.native.signal,
      });
      request.native = null;
      complete(request, CHOICES[response], true);
    } catch (error) {
      if (pending !== request) return;
      reset();
      log(`diálogo de fechamento: ${error?.stack ?? error}`);
    }
  }

  return {
    request(window) {
      if (pending) return;
      pending = { window, timer: setTimeout(fallback, RENDERER_TIMEOUT_MS), native: null };
      window.webContents.send('dashboard-close-requested', true);
    },
    shown() {
      if (pending) clearTimeout(pending.timer);
    },
    choose(choice) {
      if (pending && !pending.native && CHOICES.includes(choice)) complete(pending, choice);
    },
    fallback,
    reset,
  };
}

module.exports = { createDashboardClose };
